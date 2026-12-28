# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cross-platform unattended & pairing-code connect for external AI apps (macOS, Windows, Linux).

Pure standard library, no ``bpy``. Supports two safe connect paths without weakening ``grant_guard``:
1. Admin-managed machine-wide policy (``PreapprovedExternalApps`` via macOS MDM device plist, Windows HKLM, or
   Linux ``/etc/angelo/policy.json``), enforcing machine-root-only authorization for ``--auto-connect``.
2. Expiring single-use pairing code minted inside Angelo behind ``grant_guard.entry`` / ``angelo.external_app_pair_code``,
   stored HMAC-hashed against a separate owner-only 32-byte server secret file (``<state>/mcp/pairing_secret.key``),
   constant-time verified, and consumed atomically on first use.

Threat model honesty:
- Local file-backed pairing (``--pair``) shares the local CLI's same-user local threat model (doc/angelo/external_mcp.rst):
  any process running as the same OS user can read files under ``<state>/mcp``. Pairing provides explicit opt-in UX,
  short-lived single-use codes, attribution, and an audit trail; **approvals inside Angelo remain the security boundary**.
  Both ``--pair`` and ``--auto-connect`` are capped at ``ASK`` or ``READ_ONLY`` (never ``AUTO_BOUNDED``), never weaken an
  existing stricter floor, preserve ``goal_ended``, refuse to hijack another app's label, and honor ``RequireAskForEdits``
  and ``AllowExternalAppSteering``.
- Only machine-wide OS admin policy (``PreapprovedExternalApps``) enforces machine-root-only authorization: per-user
  plists, Windows HKCU, and ``ANGELO_POLICY_FILE`` are never accepted for pre-approval.
Every create, redeem, auto-connect, and refusal is logged to the size-capped ``<state>/mcp/pairing_audit.jsonl``.
"""

import argparse, hashlib, hmac, json, os, secrets, shlex, stat, subprocess, sys, time, uuid  # noqa: E401
from pathlib import Path

from . import app_policy, engine_link_protocol, external_cli_protocol as protocol, managed_policy, owned_paths
from . import product_env, shared_replace, state_paths, team_lock, windows_private
from . import grant_guard as _grant_guard
from .app_policy import APPS
from .external_app_names import DEFAULT_CLIENT
from .external_clients import AppRegistry

PAIRING_FILE = "pairing_codes.json"
PAIRING_SECRET_FILE = "pairing_secret.key"
PAIRING_LOCK = "pairing.lock"
AUDIT_FILE = "pairing_audit.jsonl"
DEFAULT_TTL_SECONDS = 300
MAX_TTL_SECONDS = 900
MAX_ACTIVE_CODES = 32
MAX_PAIRING_FILE_BYTES = 64 * 1024
MAX_AUDIT_BYTES = 512 * 1024
MAX_AUDIT_LINES = 1000
ALLOWED_MODES = {"ask": "ASK", "read_only": "READ_ONLY"}
_HMAC_CONTEXT = "angelo-pair/1"


class PairingError(PermissionError):
    """Raised when pairing or unattended admin-policy connect is refused or invalid."""


def normalize_mode(mode):
    """Validate unattended connect trust level: only ``'ask'`` or ``'read_only'`` (never auto-approve)."""
    clean = str(mode or "").strip().lower()
    if clean not in ALLOWED_MODES:
        raise ValueError(f"Unsupported pairing mode {mode!r}: expected 'ask' or 'read_only'")
    return clean


def effective_approval(policy, mode):
    """Return ``'ASK'`` or ``'READ_ONLY'`` honoring ``AllowExternalAppSteering`` and ``RequireAskForEdits``."""
    norm = normalize_mode(mode)
    return "READ_ONLY" if not getattr(policy, "allow_external_app_steering", True) else ALLOWED_MODES[norm]


def auto_connect_allowed(policy, app):
    """Whether machine-wide admin policy pre-approves ``app`` AND allows it to connect."""
    return app_policy.preapproved(managed_policy.current() if policy is None else policy, app)


def listener_status(state_dir, *, policy=None, environ=None):
    """Inspect whether a live Angelo local CLI listener is active for ``state_dir`` -> ``(listening, reason)``."""
    env = os.environ if environ is None else environ
    kill_val, kill_var = product_env.lookup("DISABLE_LOCAL_CLI", env)
    if kill_val == "1":
        return False, f"Disabled by {kill_var}=1"
    eff = managed_policy.current() if policy is None else policy
    if not getattr(eff, "allow_local_cli_access", True):
        return False, "Disabled by organization policy"
    endpoint = Path(state_dir) / "cli" / protocol.ENDPOINT_FILE
    try:
        protocol.check_private_directory(endpoint.parent)
        record = protocol.read_endpoint(endpoint)
    except FileNotFoundError:
        return False, "Angelo local CLI access is turned off in Preferences"
    except protocol.UnsafePath as error:
        return False, f"Unsafe local CLI endpoint record: {error}"
    pid = record["pid"]
    if not engine_link_protocol.process_alive(pid):
        return False, f"Angelo local CLI listener (PID {pid}) is not running; open Angelo with local CLI access on"
    if record.get("pipe") is not None:
        return (True, "") if sys.platform == "win32" else (False, "Endpoint record names a Windows pipe on a non-Windows platform")
    if sys.platform == "win32":
        return False, "Endpoint record names a Unix socket on Windows"
    sock_path = Path(record["socket"])
    try:
        protocol.check_private_directory(sock_path.parent)
        if not stat.S_ISSOCK(os.lstat(sock_path).st_mode):
            return False, "Angelo local CLI access is turned off in Preferences"
    except (FileNotFoundError, OSError, protocol.UnsafePath):
        return False, "Angelo local CLI access is turned off in Preferences"
    return True, ""


def pair_command(code, app, *, python=None, client=None, state_dir=None, server_name=None, platform=None):
    """Build a copyable cross-platform CLI command containing ``--pair <code> --app <app>``."""
    from . import external_setup
    argv = [str(python or sys.executable), "-I", str(external_setup.launcher_path()), "--pair", str(code), "--app", str(app)]
    if client and client != DEFAULT_CLIENT.get(app):
        argv += ["--client", str(client)]
    if server_name and server_name != state_paths.DEFAULT_SERVER:
        argv += ["--server-name", str(server_name)]
    elif state_dir:
        argv += ["--state-dir", str(state_dir)]
    plat = sys.platform if platform is None else platform
    return subprocess.list2cmdline(argv) if plat == "win32" else shlex.join(argv)


def _mcp_root(state_dir):
    return Path(state_dir) / "mcp"


def _ensure_private_dir(folder):
    owned_paths.require_writable(folder)
    folder.mkdir(parents=True, exist_ok=True, mode=0o700)
    if windows_private.WINDOWS:
        windows_private.make_private(folder)
    else:
        os.chmod(folder, 0o700)


def _write_private_bytes(path, data):
    _ensure_private_dir(path.parent)
    owned_paths.require_writable(path)
    tmp = path.with_name("." + path.name + "." + uuid.uuid4().hex[:12] + ".tmp")
    owned_paths.require_writable(tmp)
    flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    fd = os.open(tmp, flags, 0o600)
    try:
        if windows_private.WINDOWS:
            windows_private.make_private(tmp, directory=False)
            if not windows_private.private(tmp):
                raise windows_private.NotPrivate(5, "Pairing file is not private to this user")
        with os.fdopen(fd, "wb") as handle:
            fd = -1
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        shared_replace.replace(tmp, path)
    except BaseException:
        if fd >= 0:
            try: os.close(fd)
            except OSError: pass
        try: os.remove(tmp)
        except OSError: pass
        raise


def _write_private_json(path, payload):
    _write_private_bytes(path, json.dumps(payload, ensure_ascii=False).encode("utf-8"))


def _read_private_secret(path, *, create=False):
    """Read (or create when ``create=True``) the 32-byte owner-only pairing HMAC server secret."""
    try:
        protocol.check_private_directory(path.parent)
    except FileNotFoundError:
        if not create:
            return None
        _ensure_private_dir(path.parent)
    except protocol.UnsafePath as error:
        raise PairingError(f"Refusing unsafe pairing directory: {error}") from error
    try:
        fd = shared_replace.open_shared(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0), nofollow=True)
    except FileNotFoundError:
        if not create:
            return None
        secret = secrets.token_bytes(32)
        _write_private_bytes(path, (secret.hex() + "\n").encode("ascii"))
        return secret
    except OSError as error:
        raise PairingError(f"Cannot safely read pairing secret: {error}") from error
    try:
        info = os.fstat(fd)
        if not protocol._private_file(fd, info) or info.st_size > protocol.MAX_KEY_FILE_BYTES:
            raise PairingError("Pairing secret failed private-file permission check")
        text = os.read(fd, protocol.MAX_KEY_FILE_BYTES + 1).decode("ascii", "replace").strip()
    finally:
        os.close(fd)
    if protocol.HEX_DIGEST.fullmatch(text) is None:
        raise PairingError("Pairing secret is malformed")
    return bytes.fromhex(text)


def _read_private_codes(path):
    try:
        os.lstat(path)
    except FileNotFoundError:
        return []
    try:
        protocol.check_private_directory(path.parent)
    except protocol.UnsafePath as error:
        raise PairingError(f"Refusing unsafe pairing directory: {error}") from error
    try:
        fd = shared_replace.open_shared(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0), nofollow=True)
    except FileNotFoundError:
        return []
    except OSError as error:
        raise PairingError(f"Cannot safely read pairing store: {error}") from error
    try:
        info = os.fstat(fd)
        if not protocol._private_file(fd, info) or info.st_size > MAX_PAIRING_FILE_BYTES:
            raise PairingError("Pairing store failed private-file permission check")
        raw = os.read(fd, MAX_PAIRING_FILE_BYTES + 1).decode("utf-8")
    finally:
        os.close(fd)
    try:
        data = json.loads(raw)
    except ValueError:
        return []
    items = data.get("codes") if isinstance(data, dict) else None
    return [item for item in (items or ()) if isinstance(item, dict)]


def _compact_audit(audit_path):
    """Atomically retain at most the newest ``MAX_AUDIT_LINES`` lines within ``MAX_AUDIT_BYTES``."""
    fd = shared_replace.open_shared(audit_path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0), nofollow=True)
    try:
        chunks = []
        while (chunk := os.read(fd, 65536)):
            chunks.append(chunk)
    finally:
        os.close(fd)
    kept = b"".join(chunks).splitlines(keepends=True)[-MAX_AUDIT_LINES:]
    while len(kept) > 1 and sum(len(item) for item in kept) > MAX_AUDIT_BYTES:
        kept.pop(0)
    _write_private_bytes(audit_path, b"".join(kept))


def _append_audit(state_dir, event, **fields):
    root = _mcp_root(state_dir)
    _ensure_private_dir(root)
    audit_path = root / AUDIT_FILE
    owned_paths.require_writable(audit_path)
    entry = {"ts": round(time.time(), 3), "event": event, "pid": os.getpid(), "platform": sys.platform, **fields}
    line = (json.dumps(entry, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
    flags = os.O_WRONLY | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_BINARY", 0)
    with team_lock.held(root, timeout=5.0, name=PAIRING_LOCK):
        fd = os.open(audit_path, flags, 0o600)
        try:
            os.write(fd, line)
            size = os.fstat(fd).st_size
        finally:
            os.close(fd)
        if size > MAX_AUDIT_BYTES:
            _compact_audit(audit_path)


def _hash_code(server_secret, salt_hex, code):
    subkey = hmac.new(server_secret, bytes.fromhex(salt_hex), hashlib.sha256).digest()
    return hmac.new(subkey, f"{_HMAC_CONTEXT}\n{code}".encode("utf-8"), hashlib.sha256).hexdigest()


def _valid_record(record):
    return (isinstance(record.get("id"), str) and isinstance(record.get("app"), str)
            and isinstance(record.get("client"), str) and isinstance(record.get("mode"), str)
            and isinstance(record.get("salt"), str) and protocol.HEX_DIGEST.fullmatch(record["salt"]) is not None
            and isinstance(record.get("digest"), str) and protocol.HEX_DIGEST.fullmatch(record["digest"]) is not None
            and isinstance(record.get("expires_at"), (int, float)))


def _check_label_owner(state_dir, client_name, app):
    existing = AppRegistry(state_dir).load().get(client_name)
    if existing is not None and existing.get("app") != app:
        return f"Client label '{client_name}' is already registered for app '{existing['app']}', not '{app}'"
    return None


def create_pairing_code(state_dir, app, *, ttl_seconds=DEFAULT_TTL_SECONDS, mode="ask", client=None,
                        policy=None, now=None):
    """Mint a single-use expiring pairing code (HMAC-bound to a separate private server secret). Guarded by ``grant_guard.entry``."""
    if app not in APPS:
        raise ValueError(f"Unknown app {app!r}")
    norm_mode = normalize_mode(mode)
    if isinstance(ttl_seconds, bool) or not isinstance(ttl_seconds, (int, float)) or not (1 <= ttl_seconds <= MAX_TTL_SECONDS):
        raise ValueError(f"ttl_seconds must be between 1 and {MAX_TTL_SECONDS}")
    client_name = client or DEFAULT_CLIENT[app]
    if not protocol.valid_label(client_name):
        raise ValueError("Use a client name of 1-32 characters from [A-Za-z0-9._-]")
    eff = managed_policy.current() if policy is None else policy
    if not eff.allow_local_cli_access or not app_policy.app_allowed(eff, app):
        _append_audit(state_dir, "pairing_code_refused", ok=False, app=app, client=client_name, reason="policy")
        raise PairingError(str(app_policy.refusal(eff, app) or managed_policy.CLI_OFF))
    if (conflict := _check_label_owner(state_dir, client_name, app)) is not None:
        _append_audit(state_dir, "pairing_code_refused", ok=False, app=app, client=client_name, reason="label_in_use")
        raise PairingError(conflict)

    current_time = float(time.time() if now is None else now)
    expires_at = current_time + float(ttl_seconds)
    code, code_id, salt = "ANG-" + secrets.token_urlsafe(18), secrets.token_hex(8), secrets.token_hex(32)
    approval = effective_approval(eff, norm_mode)

    root = _mcp_root(state_dir)
    _ensure_private_dir(root)
    store_path = root / PAIRING_FILE
    with team_lock.held(root, timeout=5.0, name=PAIRING_LOCK):
        server_secret = _read_private_secret(root / PAIRING_SECRET_FILE, create=True)
        digest = _hash_code(server_secret, salt, code)
        existing = [r for r in _read_private_codes(store_path)
                    if _valid_record(r) and not r.get("used") and float(r["expires_at"]) > current_time]
        existing = existing[-(MAX_ACTIVE_CODES - 1):]
        existing.append({
            "id": code_id, "app": app, "client": client_name, "mode": norm_mode,
            "salt": salt, "digest": digest, "created_at": current_time, "expires_at": expires_at, "used": False,
        })
        _write_private_json(store_path, {"version": 2, "codes": existing})
    _append_audit(state_dir, "pairing_code_created", ok=True, code_id=code_id, app=app, client=client_name,
                  mode=norm_mode, approval=approval, ttl_seconds=float(ttl_seconds))
    return {
        "code": code, "code_id": code_id, "app": app, "client": client_name, "mode": norm_mode,
        "approval": approval, "created_at": current_time, "expires_at": expires_at, "ttl_seconds": float(ttl_seconds),
    }


create_pairing_code = _grant_guard.entry(create_pairing_code)


def _register_or_refuse(state_dir, app, client_name, approval, refuse_event):
    registry = AppRegistry(state_dir)
    try:
        registered = registry.connect(app, name=client_name, approval=approval)
    except _grant_guard.Refused:
        raise
    except PermissionError as error:
        _append_audit(state_dir, refuse_event, ok=False, app=app, client=client_name, reason="label_in_use")
        raise PairingError(str(error)) from error
    return registered, (registry.load().get(registered) or {}).get("approval") or approval


def redeem_pairing_code(state_dir, code, app, *, client=None, policy=None, now=None, environ=None):
    """Constant-time verify and consume a single-use pairing code, registering the app at ``ASK``/``READ_ONLY``."""
    if _grant_guard.inside_agent_code():
        raise _grant_guard.Refused()
    if app not in APPS:
        raise ValueError(f"Unknown app {app!r}")
    if not isinstance(code, str) or not code.strip():
        raise PairingError("Pairing code is required")
    if client is not None and not protocol.valid_label(client):
        raise ValueError("Use a client name of 1-32 characters from [A-Za-z0-9._-]")
    supplied = code.strip()
    eff = managed_policy.current() if policy is None else policy
    if not eff.allow_local_cli_access or not app_policy.app_allowed(eff, app):
        _append_audit(state_dir, "pairing_code_redeem_refused", ok=False, app=app, reason="policy")
        raise PairingError(str(app_policy.refusal(eff, app) or managed_policy.CLI_OFF))

    current_time = float(time.time() if now is None else now)
    root = _mcp_root(state_dir)
    _ensure_private_dir(root)
    store_path = root / PAIRING_FILE
    matched, failure_reason = None, "invalid_code"

    with team_lock.held(root, timeout=5.0, name=PAIRING_LOCK):
        records = _read_private_codes(store_path)
        server_secret = _read_private_secret(root / PAIRING_SECRET_FILE, create=False)
        if server_secret is None:
            failure_reason = "missing_secret" if records else "invalid_code"
        else:
            kept = []
            # Evaluate HMAC over every valid record so timing does not leak index or existence.
            for record in records:
                if not _valid_record(record):
                    continue
                is_match = hmac.compare_digest(_hash_code(server_secret, record["salt"], supplied), record["digest"])
                is_expired = current_time > float(record["expires_at"])
                if is_match:
                    if record.get("used"):
                        failure_reason = "already_used"
                    elif is_expired:
                        failure_reason = "expired"
                    elif record["app"] != app:
                        failure_reason = "wrong_app"; kept.append(record)
                    elif client is not None and client != record["client"]:
                        failure_reason = "wrong_client"; kept.append(record)
                    elif _check_label_owner(state_dir, record["client"], app) is not None:
                        failure_reason = "label_in_use"; kept.append(record)
                    else:
                        matched = record   # Consumed atomically on first use.
                elif not is_expired and not record.get("used"):
                    kept.append(record)
            if store_path.exists() or matched is not None:
                _write_private_json(store_path, {"version": 2, "codes": kept})

    if matched is None:
        _append_audit(state_dir, "pairing_code_redeem_failed", ok=False, app=app,
                      client=client or DEFAULT_CLIENT[app], reason=failure_reason)
        raise PairingError(f"Pairing code rejected ({failure_reason})")

    registered, final_approval = _register_or_refuse(
        state_dir, app, matched["client"], effective_approval(eff, matched["mode"]), "pairing_code_redeem_refused",
    )
    listening, listening_reason = listener_status(state_dir, policy=eff, environ=environ)
    _append_audit(state_dir, "pairing_code_redeemed", ok=True, code_id=matched["id"], app=app,
                  client=registered, mode=matched["mode"], approval=final_approval, listening=listening)
    return {
        "ok": True, "method": "pairing_code", "app": app, "client": registered, "approval": final_approval,
        "code_id": matched["id"], "state_dir": str(Path(state_dir)),
        "listening": listening, "listening_reason": listening_reason,
    }


def connect_preapproved(state_dir, app, *, mode="ask", client=None, policy=None, environ=None):
    """Unattended headless connect for an app pre-approved by machine-wide admin OS policy."""
    if _grant_guard.inside_agent_code():
        raise _grant_guard.Refused()
    if app not in APPS:
        raise ValueError(f"Unknown app {app!r}")
    norm_mode = normalize_mode(mode)
    client_name = client or DEFAULT_CLIENT[app]
    if not protocol.valid_label(client_name):
        raise ValueError("Use a client name of 1-32 characters from [A-Za-z0-9._-]")
    eff = managed_policy.current() if policy is None else policy
    if not auto_connect_allowed(eff, app):
        _append_audit(state_dir, "preapproved_connect_refused", ok=False, app=app,
                      client=client_name, reason="not_preapproved")
        raise PairingError(f"App '{app}' is not pre-approved by machine-wide admin policy")
    registered, final_approval = _register_or_refuse(
        state_dir, app, client_name, effective_approval(eff, norm_mode), "preapproved_connect_refused",
    )
    listening, listening_reason = listener_status(state_dir, policy=eff, environ=environ)
    _append_audit(state_dir, "preapproved_connect", ok=True, app=app, client=registered, mode=norm_mode,
                  approval=final_approval, listening=listening, sources=list(getattr(eff, "sources", ())))
    return {
        "ok": True, "method": "preapproved_policy", "app": app, "client": registered,
        "approval": final_approval, "state_dir": str(Path(state_dir)),
        "listening": listening, "listening_reason": listening_reason,
    }


def main(argv=None, environ=None, *, policy=None):
    """CLI entrypoint for ``--pair <code> --app <app>`` and ``--auto-connect --app <app>``."""
    raw_argv = list(sys.argv[1:] if argv is None else argv)
    for token in raw_argv:
        if token == "--":
            break
        if token in ("--yes", "-y") or token.startswith("--yes="):
            sys.stderr.write("angelo-pair: --yes is forbidden; use an expiring --pair code or admin-managed policy.\n")
            return 2
    env = os.environ if environ is None else environ
    parser = argparse.ArgumentParser(prog="angelo-pair", description="Pair an external AI app with Angelo.")
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--pair", metavar="CODE", help="Single-use expiring pairing code from Angelo")
    group.add_argument("--auto-connect", action="store_true",
                       help="Unattended connect authorized by machine-wide OS admin policy (PreapprovedExternalApps)")
    parser.add_argument("--app", required=True, choices=APPS, help="External AI app kind")
    parser.add_argument("--mode", choices=("ask", "read_only"), default="ask",
                        help="Initial trust floor ('ask' or 'read_only'; default 'ask')")
    parser.add_argument("--client", help="Optional client label (default for --app)")
    parser.add_argument("--state-dir", help="Explicit Angelo agent state directory")
    parser.add_argument("--server-name", help="Optional side-by-side MCP server slug (e.g. angelo-v4)")
    try:
        options = parser.parse_args(raw_argv)
    except SystemExit as exc:
        return int(exc.code) if isinstance(exc.code, int) else 2
    try:
        from . import external_places, storage
        state = state_paths.resolve_state_directory(options.state_dir, server_name=options.server_name, environ=env)
        external_places.follow(state, env)
        eff = (policy if policy is not None else managed_policy.with_kept_organization(
            managed_policy.load(environ=env), storage.connection_directory(env), env))
        if options.pair is not None:
            result = redeem_pairing_code(state, options.pair, options.app, client=options.client, policy=eff, environ=env)
        else:
            result = connect_preapproved(state, options.app, mode=options.mode, client=options.client, policy=eff, environ=env)
    except PairingError as error:
        sys.stderr.write(f"angelo-pair: refused: {error}\n")
        return 4
    except (ValueError, OSError) as error:
        sys.stderr.write(f"angelo-pair: error: {error}\n")
        return 2
    sys.stdout.write(json.dumps(result, ensure_ascii=False) + "\n")
    sys.stdout.flush()
    return 0


if __name__ == "__main__":
    sys.exit(main())
