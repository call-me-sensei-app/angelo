# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Non-writing, non-vouching setup preflight for third-party Blender MCP switch rows.

Standard library only (never imports ``bpy`` or ``external_ui``), so background worker threads can safely check
CLI availability and validate Codex's ``config.toml`` without touching Blender APIs or blocking the UI thread.
"""

import ntpath
import os
import stat
import sys
import threading
import time
from pathlib import Path

OFFERED = ("claude_code", "codex")
_MAX_CODEX_TOML = 256 * 1024
_SYNC_TOML_LIMIT = 16 * 1024
_REFRESH_INTERVAL = 5.0   # Matches providers_page_external.DISCOVERY_SECONDS while Settings stays open.

_auto_connect_cache = {}   # app -> bool updated in place off draw() for Preferences row selection.
_auto_connect_lock = threading.Lock()
_auto_connect_state = {"running": False, "redraw": False, "epoch": 0, "req": 0, "done": 0, "refreshed_at": 0.0, "state_dir": None}
_codex_toml_cache = {}   # {"sig": stat_sig, "ok": bool} to avoid re-parsing Codex TOML on the UI thread.


def set_state_directory(state_directory):
    """Record Angelo's resolved state directory from the main thread so worker preflight never imports ``bpy``."""
    value = str(state_directory) if state_directory else None
    with _auto_connect_lock:
        _auto_connect_state["state_dir"] = value


def _read_bounded_regular(path, limit=_MAX_CODEX_TOML, *, errors="strict"):
    """Read a regular UTF-8 file up to ``limit`` bytes without blocking on FIFOs or vouching paths."""
    from . import shared_replace
    fd = shared_replace.open_shared(path, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            raise OSError("not a regular file")
        chunks, total = [], 0
        while total <= limit and (chunk := os.read(fd, min(65536, limit + 1 - total))):
            chunks.append(chunk)
            total += len(chunk)
    finally:
        os.close(fd)
    if total > limit:
        raise OSError("file too large")
    return b"".join(chunks).decode("utf-8", errors=errors)


def _codex_stat(path):
    from . import change_clock
    try:
        st = os.stat(path)
    except FileNotFoundError:
        return ("missing", str(path)), 0
    except OSError:
        return None, 0
    if not stat.S_ISREG(st.st_mode):
        return ("nonreg", str(path)), 0
    return change_clock.cache_key(st, (str(path), st.st_dev, st.st_ino, st.st_mtime_ns, st.st_size)), st.st_size


def _writable_target(path):
    """Non-writing check that ``external_setup`` can create/replace ``path`` and its sibling backup/temp file."""
    from . import owned_paths
    try:
        if path.is_symlink() and owned_paths.script_made(path):
            return False   # Matches external_setup.settings_file(): refuses agent-created symlinks without vouching.
        target = path.resolve() if path.is_symlink() else path
        probe = target.parent
        while not probe.exists():
            if probe.parent == probe:
                return False
            probe = probe.parent
        if not probe.is_dir() or not os.access(probe, os.W_OK | os.X_OK):
            return False
        if target.exists():
            # external_setup._write() copies target's mode onto its temp file and atomically replaces
            # <name>.angelo-backup, so a read-only target or a directory at the backup path fails.
            st = os.stat(target)
            if not os.access(target, os.R_OK | os.W_OK) or not (st.st_mode & stat.S_IWUSR):
                return False
            backup = target.with_name(target.name + ".angelo-backup")
            try:
                bst = os.lstat(backup)
            except FileNotFoundError:
                bst = None
            if bst is not None and (stat.S_ISDIR(bst.st_mode) or (os.name == "nt" and not (bst.st_mode & stat.S_IWUSR))):
                return False
    except OSError:
        return False
    return True


def _program_refused(path):
    """Non-vouching check for known C program-launch refusals (agent-script change or changed-on-disk record)."""
    from . import owned_paths
    if not path:
        return True
    real = owned_paths._real(path)
    return bool(owned_paths.script_made(path) or owned_paths.script_made(real)
                or owned_paths.program_changed(path) or owned_paths.program_changed(real))


def _resolve_state_dir(state_directory=None, environ=None):
    """Resolve Angelo's state directory without importing ``bpy`` (explicit arg > env override > main-thread cache)."""
    from . import state_paths
    if state_directory is not None:
        return Path(state_directory) if state_directory else None
    override = state_paths.state_override(environ)[0]
    if override is not None:
        return override
    with _auto_connect_lock:
        cached = _auto_connect_state["state_dir"]
    return Path(cached) if cached else None


def _dir_creatable(path):
    """Non-writing check that ``path`` is an existing writable non-symlink directory, or can be created safely."""
    try:
        cur = Path(path)
        if cur.is_symlink():
            return False
        if cur.exists():
            return cur.is_dir() and os.access(cur, os.W_OK | os.X_OK)
        probe = cur.parent
        while not probe.exists():
            if probe.parent == probe or probe.is_symlink():
                return False
            probe = probe.parent
        return not probe.is_symlink() and probe.is_dir() and os.access(probe, os.W_OK | os.X_OK)
    except OSError:
        return False


def _file_replaceable(path):
    """Non-writing check that ``path`` is absent or a replaceable regular non-symlink file."""
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return True
    except OSError:
        return False
    if not stat.S_ISREG(st.st_mode):
        return False
    return os.name != "nt" or bool(st.st_mode & stat.S_IWUSR)


def _registry_ready(app, state_directory=None, environ=None):
    """Non-writing check that Angelo can write ``<state>/mcp/keys/<client>`` and ``<state>/mcp/clients.json``."""
    from . import external_clients, owned_paths
    state_dir = _resolve_state_dir(state_directory, environ)
    if state_dir is None:
        return True
    try:
        if state_dir.exists():
            state_dir = state_dir.resolve()
    except OSError:
        return False
    root = state_dir / "mcp"
    keys = root / "keys"
    if not (_dir_creatable(root) and _dir_creatable(keys)):
        return False
    key_file = keys / external_clients.DEFAULT_CLIENT[app]
    if not (_file_replaceable(key_file) and _file_replaceable(root / "clients.json")):
        return False
    return bool(owned_paths.may_write(root) and owned_paths.may_write(keys))


def _claude_ready(environ=None, platform=None, state_directory=None):
    """Non-writing, non-vouching readiness check for Claude Code automatic setup (POSIX + Windows launchers)."""
    from . import cli_windows, external_setup
    plat = sys.platform if platform is None else platform
    env = dict(os.environ if environ is None else environ)
    claude = (external_setup.find_cli("claude") if (environ is None and platform is None)
              else external_setup.find_cli("claude", environ=env, platform=plat))
    if not claude or _program_refused(claude):
        return False
    if plat != "win32":
        return True
    try:
        resolved = cli_windows.resolve_shim(claude, lambda: external_setup._find_node(env))
    except (OSError, PermissionError, external_setup.SetupError):
        return False
    if resolved is not None:
        program, extra = resolved
        if not program or any(not p or cli_windows.script_changed(p) or _program_refused(p) for p in program):
            return False
        if any(cli_windows.script_changed(f) for f in extra.get("NODE_PATH", "").split(";") if f):
            return False
        if len(program) == 2:
            node, script = program
            try:
                cli_windows._judged_part(cli_windows.package_root(script), Path(script).name, None)
                cli_windows._judged_part(cli_windows.PRELOAD, "Angelo", None)
                info = os.stat(node)
            except (OSError, PermissionError):
                return False
            key = (os.path.normcase(os.fspath(node)), info.st_size, info.st_mtime_ns)
            with cli_windows._NODE_HOOKS_LOCK:
                if cli_windows._NODE_HOOKS.get(key) is False:
                    return False
        return True
    shim_path = Path(claude)
    if shim_path.suffix.lower() in {"", ".ps1"} and shim_path.with_suffix(".cmd").is_file():
        shim_path = shim_path.with_suffix(".cmd")
    if shim_path.suffix.lower() not in {".cmd", ".bat"}:
        return shim_path.suffix.lower() != ".ps1" and not cli_windows.script_changed(claude)
    if '"' in str(shim_path) or "%" in str(shim_path):
        return False
    try:
        if cli_windows._TARGET.search(_read_bounded_regular(shim_path, cli_windows.SHIM_BYTES, errors="replace")):
            return False   # Broken npm/pnpm/Yarn shim whose target script is missing.
    except (OSError, ValueError):
        return False
    if Path(claude).suffix.lower() not in {".cmd", ".bat"}:
        return False
    resolved_state = _resolve_state_dir(state_directory, env)
    if not resolved_state:
        return False   # Cannot verify plain-token safety for a non-shim batch file without the real state directory.
    root = env.get("SystemRoot") or ""
    shell = ntpath.join(root if ntpath.isabs(root) else "C:\\Windows", "System32", "cmd.exe")
    if _program_refused(shell):
        return False
    cmd, args = external_setup.server_command("claude_code", sys.executable, resolved_state)
    full_args = ("mcp", "add", "--scope", "user", external_setup.SERVER, "--", cmd, *args)
    return all(cli_windows._PLAIN.fullmatch(arg) for arg in full_args)


def can_auto_connect(app, *, allow_large_sync=True, state_directory=None):
    """Non-writing, non-vouching preflight (returns ``None`` if a large Codex TOML needs async validation)."""
    from . import external_setup
    if app not in OFFERED or not _registry_ready(app, state_directory=state_directory):
        return False
    if app == "claude_code":
        return _claude_ready(state_directory=state_directory)
    home, env = Path.home(), os.environ
    if app != "codex":
        return bool(external_setup.installed(app, home=home, environ=env))
    if not external_setup.installed("codex", home=home, environ=env):
        return False
    if (path := external_setup.settings_file("codex", home=home, environ=env)) is None:
        return False
    sig, size = _codex_stat(path)
    if sig is None or sig[0] == "nonreg" or not _writable_target(path):
        return False
    if sig[0] == "missing":
        return True
    if size > _MAX_CODEX_TOML:
        return False
    with _auto_connect_lock:
        epoch = _auto_connect_state["epoch"]
        if _codex_toml_cache.get("sig") == sig:
            return bool(_codex_toml_cache["ok"])
    if not allow_large_sync and size > _SYNC_TOML_LIMIT:
        return None
    try:
        text = _read_bounded_regular(path)
        external_setup._checked_toml(external_setup._codex_with(text, "angelo", []), "angelo", text)
        ok = True
    except FileNotFoundError:
        return True
    except (OSError, ValueError, TypeError, AttributeError, RecursionError, external_setup.SetupError):
        ok = False
    with _auto_connect_lock:
        if _auto_connect_state["epoch"] == epoch:
            _codex_toml_cache.update(sig=sig, ok=ok)
    return ok


def refresh_auto_connect():
    """Refresh cached automatic-setup readiness synchronously; True when any offered app's readiness changed."""
    with _auto_connect_lock:
        epoch = _auto_connect_state["epoch"]
    updated = {app: bool(can_auto_connect(app)) for app in OFFERED}
    with _auto_connect_lock:
        if _auto_connect_state["epoch"] != epoch:
            return False
        changed = updated != _auto_connect_cache
        for stale in [k for k in _auto_connect_cache if k not in updated]:
            _auto_connect_cache.pop(stale, None)
        _auto_connect_cache.update(updated)
        _auto_connect_state["refreshed_at"] = time.monotonic()
        return changed


def consume_preflight_redraw():
    """Main-thread check/clear of pending UI redraw requested by background preflight (zero worker ``bpy`` calls)."""
    with _auto_connect_lock:
        pending = _auto_connect_state["redraw"]
        _auto_connect_state["redraw"] = False
        return pending


def start_check(refresh_fn=None):
    """Queue a fresh worker-thread preflight pass; returns an ``(epoch, token)`` handle or ``None`` if unstartable."""
    runner = refresh_auto_connect if refresh_fn is None else refresh_fn
    with _auto_connect_lock:
        epoch = _auto_connect_state["epoch"]
        token = _auto_connect_state["req"] + 1
        _auto_connect_state["req"] = token
        if _auto_connect_state["running"]:
            return (epoch, token)
        _auto_connect_state["running"] = True

    def run():
        while True:
            with _auto_connect_lock:
                ep, target = _auto_connect_state["epoch"], _auto_connect_state["req"]
            failed = False
            try:
                changed = runner()
            except Exception:  # noqa: BLE001 - fail closed: never treat stale cache as a passed verification.
                changed, failed = False, True
            with _auto_connect_lock:
                if _auto_connect_state["epoch"] == ep:
                    if failed:
                        if _auto_connect_cache:
                            changed = True
                        _auto_connect_cache.clear()
                    _auto_connect_state["refreshed_at"] = time.monotonic()
                    if changed:
                        _auto_connect_state["redraw"] = True
                    if target > _auto_connect_state["done"]:
                        _auto_connect_state["done"] = target
                if _auto_connect_state["req"] <= _auto_connect_state["done"]:
                    _auto_connect_state["running"] = False
                    return

    from . import thread_start
    if not thread_start.started(threading.Thread(target=run, daemon=True, name="AngeloMcpPreflight")):
        with _auto_connect_lock:
            _auto_connect_state["running"] = False
            _auto_connect_state["done"] = max(_auto_connect_state["done"], token)
        return None
    return (epoch, token)


def done_seq():
    """Monotonic count of completed worker preflight passes (O(1) read under lock)."""
    with _auto_connect_lock:
        return (_auto_connect_state["epoch"], _auto_connect_state["done"])


def is_ready_since(app, since):
    """True when a subsequent preflight pass after ``since`` confirmed ``app`` is ready."""
    with _auto_connect_lock:
        if not bool(_auto_connect_cache.get(app, False)):
            return False
        if not isinstance(since, tuple) or len(since) != 2:
            return True
        ep, seq = since
        return _auto_connect_state["epoch"] != ep or _auto_connect_state["done"] > seq


def check_result(app, token, *, max_age=None):
    """O(1) non-blocking read of a ``start_check()`` result (``None`` while running, ``"stale"`` if expired)."""
    if not isinstance(token, tuple) or len(token) != 2:
        return False
    ep, target = token
    with _auto_connect_lock:
        if _auto_connect_state["epoch"] != ep:
            return False
        if _auto_connect_state["done"] >= target:
            if max_age is not None and (time.monotonic() - _auto_connect_state["refreshed_at"] > max_age):
                return "stale"
            return bool(_auto_connect_cache.get(app, False))
        return None if _auto_connect_state["running"] else False


def refresh_auto_connect_later(refresh_fn=None):
    """Coalesced background refresh of automatic-setup readiness (never calls ``bpy`` from the worker thread)."""
    return start_check(refresh_fn=refresh_fn) is not None


def refresh_if_stale(refresh_fn=None, *, max_age=_REFRESH_INTERVAL):
    """Start a background refresh only if idle and the last refresh is older than ``max_age`` seconds."""
    with _auto_connect_lock:
        if _auto_connect_state["running"] or (time.monotonic() - _auto_connect_state["refreshed_at"] < max_age):
            return False
    return start_check(refresh_fn=refresh_fn) is not None


def reset():
    """Bump epoch and clear setup caches on add-on shutdown so in-flight old workers cannot pollute new state."""
    with _auto_connect_lock:
        _auto_connect_state["epoch"] += 1
        _auto_connect_state["done"] = _auto_connect_state["req"]
        _auto_connect_state["redraw"] = False
        _auto_connect_state["refreshed_at"] = 0.0
        _auto_connect_state["state_dir"] = None
        _auto_connect_cache.clear()
        _codex_toml_cache.clear()
