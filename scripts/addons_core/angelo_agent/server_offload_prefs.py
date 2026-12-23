# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Desktop compute-server preferences, OS keychain auth token, and health/capability probe (v3.1.0).

Stores non-secret settings (``url``, ``enabled``, ``default_offload``, ``timeout_s``) atomically in
``<state_dir>/compute_server.json``, and stores any Bearer auth token exclusively in the OS keychain
via ``key_store`` (never plaintext on disk).
"""

import json
import os
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path

from . import key_store, owned_paths
from .server_offload_http import NoRedirect as _NoRedirect, http_open
from .studio_state import atomic_json, read_json

CONFIG_FILENAME = "compute_server.json"
KEYCHAIN_SERVICE = "Angelo Compute Server"
KEYCHAIN_ACCOUNT = "angelo_compute_server_token"
KEYCHAIN_LABEL = "Angelo Compute Server Bearer Token"
KEYCHAIN_TIMEOUT_S = 10.0
DEFAULT_TIMEOUT_S = 300.0

DEFAULTS = {
    "url": "",
    "enabled": False,
    "default_offload": False,
    "allow_insecure_http": False,
    "timeout_s": DEFAULT_TIMEOUT_S,
}

_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_CFG_LOCK = threading.Lock()
_CFG_CACHE = None  # (path_str, mtime_ns, size, cfg_dict)
_PROBE_LOCK = threading.Lock()
_LAST_PROBE = None
_PROBE_IN_FLIGHT = False


def _state_dir():
    try:
        from . import ui
        return Path(ui.state_directory())
    except Exception:
        env = os.environ.get("ANGELO_STATE_DIR", "").strip()
        if env:
            return Path(env)
        return Path.home() / ".angelo"


def config_path():
    return _state_dir() / CONFIG_FILENAME


def normalize_server_url(raw_url, *, allow_insecure_http=False):
    text = str(raw_url or "").strip().rstrip("/")
    if not text:
        return ""
    pu = urllib.parse.urlparse(text)
    if pu.scheme not in {"http", "https"} or not pu.netloc:
        raise ValueError("Compute server URL must be a valid http:// or https:// origin")
    host = (pu.hostname or "").strip().lower()
    if pu.scheme == "http" and host not in _LOOPBACK_HOSTS and not allow_insecure_http:
        raise ValueError(
            "Non-loopback compute server URLs require https:// (or explicitly enable Allow Insecure HTTP)"
        )
    return f"{pu.scheme}://{pu.netloc}"


def env_suggested_url():
    """Return optional ANGELO_COMPUTE_SERVER_URL for pre-filling the config dialog (never auto-enables)."""
    return os.environ.get("ANGELO_COMPUTE_SERVER_URL", "").strip()


def load_config():
    """Return current desktop compute-server config (stat-cached; never silently auto-enabled via env)."""
    global _CFG_CACHE
    p = config_path()
    p_str = str(p)
    try:
        st = p.stat()
        sig = (p_str, st.st_mtime_ns, st.st_size)
    except OSError:
        sig = (p_str, 0, -1)
    with _CFG_LOCK:
        if _CFG_CACHE is not None and _CFG_CACHE[:3] == sig:
            return dict(_CFG_CACHE[3])
    data = read_json(p, None) if sig[2] >= 0 else None
    cfg = dict(DEFAULTS)
    if isinstance(data, dict):
        for k in DEFAULTS:
            if k in data:
                cfg[k] = data[k]
    with _CFG_LOCK:
        _CFG_CACHE = (*sig, dict(cfg))
    return cfg


def save_config(*, url=None, enabled=None, default_offload=None, allow_insecure_http=None, timeout_s=None):
    global _CFG_CACHE, _LAST_PROBE
    cfg = load_config()
    old_url = str(cfg.get("url") or "")
    if allow_insecure_http is not None:
        cfg["allow_insecure_http"] = bool(allow_insecure_http)
    allow_http = bool(cfg.get("allow_insecure_http", False))
    if url is not None:
        cfg["url"] = normalize_server_url(url, allow_insecure_http=allow_http) if str(url).strip() else ""
    if enabled is not None:
        cfg["enabled"] = bool(enabled)
    if default_offload is not None:
        cfg["default_offload"] = bool(default_offload)
    if timeout_s is not None:
        cfg["timeout_s"] = max(10.0, min(3600.0, float(timeout_s)))
    p = config_path()
    owned_paths.require_writable(p)
    atomic_json(p, cfg)
    with _CFG_LOCK:
        _CFG_CACHE = None
    if cfg.get("url", "") != old_url:
        with _PROBE_LOCK:
            _LAST_PROBE = None
    return cfg


def _keychain_account():
    try:
        from . import saved_keys
        return saved_keys.account_name(KEYCHAIN_ACCOUNT, saved_keys.profile_id(_state_dir()))
    except Exception:
        return KEYCHAIN_ACCOUNT


def _open_key_backend():
    opener = getattr(key_store, "open_store", None)
    if not callable(opener):
        return None
    backend, _reason = opener(background=False)
    if backend is None:
        return None
    backend.service = KEYCHAIN_SERVICE
    if hasattr(backend, "comment"):
        backend.comment = KEYCHAIN_LABEL
    return backend


def _run_key_op(func, *, timeout=KEYCHAIN_TIMEOUT_S):
    lock = getattr(key_store, "STORE_CALLS", None)
    result, error = [None], [None]
    done = threading.Event()

    def _worker():
        acquired = False
        try:
            if lock is not None:
                if not lock.acquire(timeout=timeout):
                    error[0] = TimeoutError("OS keychain busy")
                    return
                acquired = True
            result[0] = func()
        except Exception as exc:  # noqa: BLE001
            error[0] = exc
        finally:
            if acquired and lock is not None:
                lock.release()
            done.set()

    threading.Thread(target=_worker, daemon=True, name="AngeloComputeKeyStore").start()
    if not done.wait(timeout):
        raise TimeoutError("OS keychain timed out")
    if error[0] is not None:
        raise error[0]
    return result[0]


def save_token(token):
    """Store Bearer token in the OS keychain via ``key_store.open_store()`` (never plaintext JSON)."""
    cleaned = str(token or "").strip()
    if not cleaned:
        delete_token()
        return False
    # Support legacy/test shims first if patched onto key_store, else real open_store() backend.
    saver = getattr(key_store, "save_key", None) or getattr(key_store, "store", None)
    if callable(saver):
        saver(KEYCHAIN_ACCOUNT, cleaned)
        return True
    backend = _open_key_backend()
    if backend is None:
        return False
    account = _keychain_account()

    def _write():
        probe = getattr(backend, "probe", None)
        if callable(probe):
            probe()
        return bool(backend.write(account, cleaned, KEYCHAIN_LABEL, interactive=False))

    try:
        return bool(_run_key_op(_write))
    except Exception:
        return False


def load_token():
    """Load Bearer token from ``ANGELO_SERVER_AUTH_TOKEN`` env var or OS keychain."""
    env_tok = os.environ.get("ANGELO_SERVER_AUTH_TOKEN", "").strip()
    if env_tok:
        return env_tok
    loader = getattr(key_store, "load_key", None) or getattr(key_store, "load", None)
    if callable(loader):
        try:
            val = loader(KEYCHAIN_ACCOUNT)
            return str(val or "").strip()
        except Exception:
            return ""
    backend = _open_key_backend()
    if backend is None:
        return ""
    account = _keychain_account()

    def _read():
        probe = getattr(backend, "probe", None)
        if callable(probe):
            probe()
        return backend.read(account, interactive=False)

    try:
        val = _run_key_op(_read)
        return str(val or "").strip()
    except Exception:
        return ""


def delete_token():
    deleter = getattr(key_store, "delete_key", None) or getattr(key_store, "delete", None)
    if callable(deleter):
        try:
            deleter(KEYCHAIN_ACCOUNT)
        except Exception:
            pass
        return
    backend = _open_key_backend()
    if backend is None:
        return
    account = _keychain_account()

    def _delete():
        return backend.delete(account, interactive=False)

    try:
        _run_key_op(_delete)
    except Exception:
        pass


def server_ready():
    cfg = load_config()
    return bool(cfg.get("enabled") and cfg.get("url"))


def configured_origin():
    cfg = load_config()
    if not cfg.get("enabled") or not cfg.get("url"):
        return ""
    try:
        return normalize_server_url(
            cfg["url"], allow_insecure_http=bool(cfg.get("allow_insecure_http", False))
        ).lower()
    except ValueError:
        return ""


def probe_server(url=None, token=None, *, timeout=30.0, allow_insecure_http=None):
    """Check ``/health`` and authenticated ``/capabilities`` on the configured ``angelo-server``."""
    global _LAST_PROBE
    cfg = load_config()
    allow_http = bool(cfg.get("allow_insecure_http", False)) if allow_insecure_http is None else bool(allow_insecure_http)
    origin = normalize_server_url(url if url is not None else cfg.get("url", ""), allow_insecure_http=allow_http)
    if not origin:
        return {"ok": False, "error": "No angelo-server URL configured"}
    tok = token if token is not None else load_token()
    headers = {"Accept": "application/json"}
    if tok:
        headers["Authorization"] = f"Bearer {tok}"

    t0 = time.perf_counter()
    try:
        req = urllib.request.Request(f"{origin}/health", headers=headers, method="GET")
        with http_open(req, timeout=timeout) as resp:
            health = json.loads(resp.read().decode("utf-8"))
    except (urllib.error.URLError, urllib.error.HTTPError, OSError, ValueError) as exc:
        fail = {"ok": False, "url": origin, "error": str(exc), "probed_at": time.time()}
        with _PROBE_LOCK:
            _LAST_PROBE = dict(fail)
        return fail

    caps = {}
    try:
        req_c = urllib.request.Request(f"{origin}/capabilities", headers=headers, method="GET")
        with http_open(req_c, timeout=timeout) as resp_c:
            caps = json.loads(resp_c.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        if exc.code in {401, 403}:
            fail = {
                "ok": False,
                "auth_ok": False,
                "url": origin,
                "health": health,
                "error": f"Authentication failed (HTTP {exc.code}): verify your Bearer token",
                "probed_at": time.time(),
            }
            with _PROBE_LOCK:
                _LAST_PROBE = dict(fail)
            return fail
        caps = {}
    except Exception:
        caps = {}

    latency_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    result = {
        "ok": bool(health.get("ok", True)),
        "auth_ok": True,
        "url": origin,
        "latency_ms": latency_ms,
        "health": health,
        "capabilities": caps,
        "ops": list((caps.get("ops") or (caps.get("capabilities") or {}).get("ops") or ())),
        "probed_at": time.time(),
    }
    with _PROBE_LOCK:
        _LAST_PROBE = dict(result)
    return result


def last_probe():
    """Return the latest non-blocking cached server probe dict (or None)."""
    with _PROBE_LOCK:
        return dict(_LAST_PROBE) if isinstance(_LAST_PROBE, dict) else None


def probe_in_flight():
    with _PROBE_LOCK:
        return bool(_PROBE_IN_FLIGHT)


def probe_server_async(url=None, token=None, *, timeout=30.0, allow_insecure_http=None, on_done=None):
    """Run ``probe_server`` on a daemon thread so Blender UI ``draw()`` never blocks on HTTP."""
    global _PROBE_IN_FLIGHT
    with _PROBE_LOCK:
        if _PROBE_IN_FLIGHT:
            return False
        _PROBE_IN_FLIGHT = True

    def _run():
        global _PROBE_IN_FLIGHT, _LAST_PROBE
        try:
            res = probe_server(url=url, token=token, timeout=timeout, allow_insecure_http=allow_insecure_http)
            if not res.get("ok"):
                with _PROBE_LOCK:
                    _LAST_PROBE = dict(res, probed_at=time.time())
        except Exception as exc:  # noqa: BLE001
            res = {"ok": False, "error": str(exc), "probed_at": time.time()}
            with _PROBE_LOCK:
                _LAST_PROBE = dict(res)
        finally:
            with _PROBE_LOCK:
                _PROBE_IN_FLIGHT = False
        if callable(on_done):
            try:
                on_done(res)
            except Exception:  # noqa: BLE001
                pass

    threading.Thread(target=_run, daemon=True, name="AngeloComputeServerProbe").start()
    return True
