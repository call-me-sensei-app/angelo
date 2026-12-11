# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""OS credential-store persistence for provider MCP OAuth token bundles.

Standard library only; no bpy. Mirrors ``team_token_store``'s safety invariants:
* Dedicated service namespace ``<DOMAIN>.mcp-oauth``; account name uses ``saved_keys.account_name``
  with the raw connection UUID (valid UUID, profile-scoped).
* Honors ``background`` (headless Blender runs never touch the OS Keychain).
* Calls ``backend.probe()`` once per backend and acquires ``key_store.STORE_CALLS`` with a bounded
  timeout + stall fence so a hung keyring never stalls Blender's main thread.
* Deletes run asynchronously off the main thread and fall back to macOS ``backend.erase()`` on
  ``KeyStoreError(kind="approval")``.
* Compacts bundles exceeding Windows Credential Manager's 2,560-byte blob limit by omitting the
  short-lived ``access_token`` when a ``refresh_token`` is present.
"""

import json
import threading

from . import grant_guard as _grant_guard  # noqa: E402
from . import key_store, managed_policy, saved_keys
from .key_store import KeyStoreError
from .provider_registry import spec_for

MCP_SERVICE = managed_policy.DOMAIN + ".mcp-oauth"  # i18n: OS item service name, a stable identifier
MCP_COMMENT = (  # i18n: comment stored in the OS item when written
    "Saved by Angelo for one Media Studio MCP subscription connection. Removing that connection deletes this item."
)
STORE_TIMEOUT = 10.0
COMPACT_LIMIT = 2400  # Leaves headroom below Windows CRED_MAX_CREDENTIAL_BLOB_SIZE (2560 bytes).

_STATE_LOCK = threading.Lock()
_background = True   # Safe default until GUI configures background=False via configure().
_stalled = False


def configure(*, background):
    """Set whether this process runs in background mode (called from ``ui.register``)."""
    global _background, _stalled
    with _STATE_LOCK:
        _background = bool(background)
        _stalled = False


def is_background():
    with _STATE_LOCK:
        return _background


def _account_name(connection_id, state_dir):
    return saved_keys.account_name(connection_id, saved_keys.profile_id(state_dir))


def _open_backend(background=None):
    with _STATE_LOCK:
        if _stalled:
            return None
        bg = _background if background is None else bool(background)
    backend, _ = key_store.open_store(background=bg)
    if backend is None:
        return None
    backend.service = MCP_SERVICE
    if hasattr(backend, "comment"):
        backend.comment = MCP_COMMENT
    return backend


def _run_bounded(func, *, timeout=STORE_TIMEOUT):
    """Run ``func()`` under ``key_store.STORE_CALLS`` on a worker with a hard wait bound."""
    global _stalled
    result, error = [None], [None]
    done = threading.Event()

    def worker():
        global _stalled
        if not key_store.STORE_CALLS.acquire(timeout=timeout):
            error[0] = KeyStoreError("timeout", "The key store is busy")
            done.set()
            return
        try:
            result[0] = func()
        except Exception as exc:
            error[0] = exc
        finally:
            key_store.STORE_CALLS.release()
            done.set()

    threading.Thread(target=worker, daemon=True, name="AngeloMcpKeyStore").start()
    if not done.wait(timeout):
        with _STATE_LOCK:
            _stalled = True
        raise KeyStoreError("timeout", "The key store didn't respond")
    if error[0] is not None:
        raise error[0]
    return result[0]


def _probe_backend(backend):
    probe = getattr(backend, "probe", None)
    if callable(probe):
        probe()


def _serialize_envelope(record, bundle):
    spec = spec_for(record["mode"])
    envelope = {"v": 1, "mode": record["mode"], "mcp_url": spec["mcp_url"], "bundle": dict(bundle)}
    encoded = json.dumps(envelope, separators=(",", ":"))
    if len(encoded.encode("utf-8")) > COMPACT_LIMIT and bundle.get("refresh_token"):
        compact = {k: v for k, v in bundle.items() if k not in {"access_token", "scope"} and v != ""}
        compact["expires_at"] = 0
        envelope["bundle"] = compact
        encoded = json.dumps(envelope, separators=(",", ":"))
    return encoded


def save_bundle(record, state_dir, bundle, *, backend=None):
    """Persist an MCP OAuth bundle bound to ``(mode, mcp_url)``; returns True when stored."""
    store = backend if backend is not None else _open_backend()
    if store is None:
        return False
    account = _account_name(record["id"], state_dir)
    payload = _serialize_envelope(record, bundle)
    label = f"Angelo MCP · {spec_for(record['mode'])['name']}"  # i18n: OS credential item label

    def write():
        _probe_backend(store)
        return bool(store.write(account, payload, label, interactive=False))

    return _run_bounded(write)


def load_bundle(record, state_dir, *, interactive=False, backend=None):
    """Load an MCP OAuth bundle from OS Keychain, verifying exact ``(mode, mcp_url)`` binding."""
    store = backend if backend is not None else _open_backend()
    if store is None:
        return None
    account = _account_name(record["id"], state_dir)

    def read():
        _probe_backend(store)
        return store.read(account, interactive=interactive)

    raw = _run_bounded(read)
    if not raw:
        return None
    try:
        envelope = json.loads(raw)
    except (ValueError, UnicodeError, TypeError):
        return None
    spec = spec_for(record["mode"])
    if not isinstance(envelope, dict) or envelope.get("mode") != record["mode"] or envelope.get("mcp_url") != spec["mcp_url"]:
        return None
    data = envelope.get("bundle")
    if not isinstance(data, dict):
        return None
    has_access = isinstance(data.get("access_token"), str) and bool(data["access_token"])
    has_refresh = isinstance(data.get("refresh_token"), str) and bool(data["refresh_token"])
    return data if (has_access or has_refresh) else None


def delete_bundle_sync(connection_id, state_dir, *, backend=None):
    """Synchronously delete (with macOS ``erase()`` fallback) an MCP Keychain item. Worker threads only."""
    store = backend if backend is not None else _open_backend()
    if store is None:
        return False
    account = _account_name(connection_id, state_dir)

    def remove():
        _probe_backend(store)
        try:
            return bool(store.delete(account, interactive=False))
        except KeyStoreError as error:
            if error.kind == "approval" and callable(getattr(store, "erase", None)):
                return bool(store.erase(account, interactive=False))
            raise

    return _run_bounded(remove)


def delete_bundle_async(connection_id, state_dir):
    """Non-blocking Keychain removal safe to invoke from Blender's main thread."""
    if not state_dir:
        return

    def run():
        try:
            delete_bundle_sync(connection_id, state_dir)
        except Exception:
            pass

    threading.Thread(target=run, daemon=True, name="AngeloMcpKeyDelete").start()


save_bundle = _grant_guard.entry(save_bundle)
load_bundle = _grant_guard.entry(load_bundle, widens=("interactive",))
delete_bundle_sync = _grant_guard.entry(delete_bundle_sync)
delete_bundle_async = _grant_guard.entry(delete_bundle_async)
