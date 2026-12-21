# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Browser OAuth 2.1 PKCE sign-in and live session registry for official provider MCP connections.

Standard library only; no bpy. Reuses Angelo's own permitted ``team_signin.LoopbackListener`` on
``127.0.0.1:<ephemeral>/callback`` and delegates OS Keychain persistence to ``mcp_store``.
"""

import base64
import hashlib
import secrets
import threading
import time
from urllib.parse import quote, urlencode, urlsplit

from . import grant_guard as _grant_guard  # noqa: E402
from . import connection_access, mcp_store, team_pages
from .api_connections import CheckResult
from .display_text import Text, describe_error
from .provider_registry import GENAI, PROVIDER_NAMES, is_mcp, spec_for
from .ui_text import iface_, n_

_REFRESH_SKEW = 60.0
_LOCK = threading.Lock()
_HANDLES = {}      # connection_id -> McpTokenHandle
_HEALTH = {}       # connection_id -> CheckResult
_TOOLS = {}        # connection_id -> list[dict]
_STATUS = {}       # connection_id -> Text | str
_LISTENERS = {}    # connection_id -> team_signin.LoopbackListener
_EPOCHS = {}       # connection_id -> monotonic int fenced against late workers/refreshes
_PAGE_LOCALE = ({}, "en", "ltr")


def configure_locale(catalog, language, direction):
    """Snapshot translated ``team_pages`` strings on the main thread for browser callback pages."""
    global _PAGE_LOCALE
    with _LOCK:
        _PAGE_LOCALE = (dict(catalog or {}), str(language or "en"), str(direction or "ltr"))


def configure_host(background, translate, locale):
    """Configure background Keychain policy and translated callback pages from ``ui.register``."""
    mcp_store.configure(background=background)
    configure_locale(*team_pages.translations(translate, locale))


def _bump_epoch(connection_id):
    with _LOCK:
        nxt = _EPOCHS.get(connection_id, 0) + 1
        _EPOCHS[connection_id] = nxt
        return nxt


def _epoch(connection_id):
    with _LOCK:
        return _EPOCHS.get(connection_id, 0)


def _policy_refusal():
    return connection_access.personal_refusal_now(GENAI)


def _safe_float(value, default=0.0):
    try:
        return float(value)
    except (ValueError, TypeError):
        return default


class McpTokenHandle:
    """Thread-safe refreshable OAuth token handle bound to one MCP connection and sign-in epoch."""

    def __init__(self, record, state_dir, bundle, *, http_call=None):
        spec = spec_for(record["mode"])
        self.connection_id = record["id"]
        self.record = dict(record)
        self.mode = record["mode"]
        self.mcp_url = spec["mcp_url"]
        self.allowed_hosts = frozenset(spec["mcp_hosts"])
        self.state_dir = str(state_dir)
        self._bundle = dict(bundle)
        if not self._bundle.get("session_nonce"):
            self._bundle["session_nonce"] = secrets.token_hex(16)
        self._http_call = http_call
        # Separate locks: _state_lock protects fast dict reads (never blocks main thread);
        # _refresh_lock serializes network refreshes and Keychain writes off the main thread.
        self._state_lock = threading.Lock()
        self._refresh_lock = threading.Lock()
        # Immutable raw scope string (hashed once by scope_digest() and GenerationBinding.scope_digest()).
        cid = str(self._bundle.get("client_id") or "")
        nonce = str(self._bundle["session_nonce"])
        self.scope = f"mcp|{self.mode}|{self.mcp_url}|{self.connection_id}|{cid}|{nonce}"
        self._digest = hashlib.sha256(self.scope.encode("utf-8")).hexdigest()

    def _current_token(self, stale):
        with self._state_lock:
            token = str(self._bundle.get("access_token") or "")
            expires_at = _safe_float(self._bundle.get("expires_at"), 0.0)
            ttl = max(30.0, _safe_float(self._bundle.get("ttl"), 3600.0))
        skew = min(_REFRESH_SKEW, ttl / 3.0)
        return token if (token and token != stale and time.time() < expires_at - skew) else ""

    def access_token(self, stale="", owner=None):
        from . import mcp_oauth; from .mcp_client import McpError
        if (refusal := _policy_refusal()) is not None:
            raise McpError(str(refusal), status=403)
        if (fresh := self._current_token(stale)):
            return fresh
        with self._refresh_lock:
            if (refusal := _policy_refusal()) is not None:
                raise McpError(str(refusal), status=403)
            if (fresh := self._current_token(stale)):
                return fresh
            with self._state_lock:
                refresh = str(self._bundle.get("refresh_token") or "")
                token_ep = str(self._bundle.get("token_endpoint") or "")
                client_id = str(self._bundle.get("client_id") or "")
                client_secret = str(self._bundle.get("client_secret") or "")
                auth_method = str(self._bundle.get("auth_method") or "none")
                resource = str(self._bundle.get("resource") or "")
            if not (refresh and token_ep and client_id):
                _mark_expired(self.connection_id, self)
                raise McpError(n_("Your MCP sign-in expired; sign in again in AI Providers"), status=401)
            form = {"grant_type": "refresh_token", "refresh_token": refresh}
            if resource:
                form["resource"] = resource
            try:
                renewed = mcp_oauth.token_post(
                    token_ep, form, client_id, client_secret, auth_method, self.allowed_hosts, http_call=self._http_call,
                )
            except McpError as error:
                if error.status in (400, 401, 403):
                    _mark_expired(self.connection_id, self)
                raise
            with self._state_lock:
                self._bundle["access_token"] = renewed["access_token"]
                if renewed["refresh_token"]:
                    self._bundle["refresh_token"] = renewed["refresh_token"]
                self._bundle["expires_at"] = renewed["expires_at"]
                self._bundle["ttl"] = renewed.get("ttl", 3600)
                if renewed["scope"]:
                    self._bundle["scope"] = renewed["scope"]
                snapshot = dict(self._bundle)
            with _LOCK:
                still_active = _HANDLES.get(self.connection_id) is self
            if still_active:
                try:
                    mcp_store.save_bundle(self.record, self.state_dir, snapshot)
                except Exception:
                    pass
            return snapshot["access_token"]

    def redact(self, text):
        out = str(text or "")
        with self._state_lock:
            vals = [str(self._bundle.get(k) or "") for k in ("access_token", "refresh_token", "client_secret")]
            cid = str(self._bundle.get("client_id") or "")
            csec = str(self._bundle.get("client_secret") or "")
            method = str(self._bundle.get("auth_method") or "")
        if csec and method == "client_secret_basic":
            pair = f"{quote(cid, safe='')}:{quote(csec, safe='')}"
            b64 = base64.b64encode(pair.encode("utf-8")).decode("ascii")
            vals.extend((b64, f"Basic {b64}"))
        for secret in sorted((s for s in vals if s), key=len, reverse=True):
            out = out.replace(secret, "[REDACTED]")
        return out

    def scope_digest(self):
        return self._digest


def _mark_expired(connection_id, handle):
    msg = Text(n_("Your MCP sign-in expired; sign in again in AI Providers"))
    with _LOCK:
        if _HANDLES.get(connection_id) is handle:
            _HEALTH[connection_id] = CheckResult("error", str(msg))
            _STATUS[connection_id] = msg


def _is_stopped(stopped, connection_id, epoch):
    return bool((stopped and stopped()) or _epoch(connection_id) != epoch)


def _verify_tools(record, handle, *, mcp_transport=None):
    from .mcp_client import McpClient, McpError
    spec = spec_for(record["mode"])
    client = McpClient(spec["mcp_url"], spec["mcp_hosts"], handle, transport=mcp_transport)
    client.initialize()
    tools = client.list_tools()
    if not tools:
        raise McpError(n_("The MCP server listed no tools"))
    msg = Text(n_("Connected to {name} · 1 MCP tool"), name=spec["name"]) if len(tools) == 1 else Text(
        n_("Connected to {name} · {count} MCP tools"), name=spec["name"], count=len(tools),
    )
    health = CheckResult("verified", str(msg), True, [dict(m, access="mcp") for m in spec["models"]])
    return msg, health, tools


def _publish_if_current(connection_id, epoch, handle, msg, health, tools, stopped):
    with _LOCK:
        if (stopped and stopped()) or _EPOCHS.get(connection_id, 0) != epoch:
            return False
        _HANDLES[connection_id] = handle
        _TOOLS[connection_id] = tools
        _HEALTH[connection_id] = health
        _STATUS[connection_id] = msg
    return True


def _make_pages(mcp_url):
    with _LOCK:
        catalog, language, direction = _PAGE_LOCALE
    return team_pages.Pages(
        urlsplit(mcp_url).hostname or mcp_url, catalog=catalog, language=language, direction=direction, show_devices=False,
    )


def sign_in(record, state_dir, stopped=None, *, opener=None, http_call=None, mcp_transport=None):
    """Run browser OAuth 2.1 PKCE sign-in for an MCP provider connection, verify tools, and save."""
    import webbrowser; from . import mcp_oauth, team_signin; from .mcp_client import McpError
    cid = record["id"]
    if (refusal := _policy_refusal()) is not None:
        with _LOCK:
            _STATUS[cid] = refusal
        return refusal, False
    epoch = _bump_epoch(cid)
    with _LOCK:
        _STATUS.pop(cid, None)
        _HEALTH.pop(cid, None)
        prior = _LISTENERS.pop(cid, None)
    if prior is not None:
        prior.close()
    if _is_stopped(stopped, cid, epoch):
        return Text(n_("Sign-in cancelled")), False

    spec = spec_for(record["mode"])
    mcp_url, hosts = spec["mcp_url"], frozenset(spec["mcp_hosts"])
    listener = None
    try:
        discovered = mcp_oauth.discover(mcp_url, hosts, http_call=http_call)
        if _is_stopped(stopped, cid, epoch):
            return Text(n_("Sign-in cancelled")), False
        as_meta, resource, scope = discovered["as_meta"], discovered["resource"], discovered["scope"]
        verifier, challenge = team_signin.pkce_pair()
        state = team_signin.new_state()
        expected_iss = (str(as_meta.get("issuer") or "")
                        if as_meta.get("authorization_response_iss_parameter_supported") else "")
        listener = team_signin.LoopbackListener(state, issuer=expected_iss, pages=_make_pages(mcp_url))
        listener.start()
        with _LOCK:
            if _EPOCHS.get(cid, 0) != epoch:
                listener.close()
                return Text(n_("Sign-in cancelled")), False
            _LISTENERS[cid] = listener
        client_id, client_secret, auth_method = mcp_oauth.register_client(
            as_meta, listener.redirect_uri, hosts, http_call=http_call,
        )
        if _is_stopped(stopped, cid, epoch):
            return Text(n_("Sign-in cancelled")), False
        params = {
            "response_type": "code", "client_id": client_id, "redirect_uri": listener.redirect_uri,
            "code_challenge": challenge, "code_challenge_method": "S256", "state": state,
        }
        if scope:
            params["scope"] = scope
        if resource:
            params["resource"] = resource
        sep = "&" if "?" in as_meta["authorization_endpoint"] else "?"
        auth_url = as_meta["authorization_endpoint"] + sep + urlencode(params)
        if not (opener or webbrowser.open)(auth_url):
            msg = Text(n_("Couldn't open your browser to sign in"))
            with _LOCK:
                _STATUS[cid] = msg
            return msg, False

        deadline = time.monotonic() + team_signin.TIMEOUT
        while not listener._done.wait(0.25):
            if _is_stopped(stopped, cid, epoch):
                listener.close()
                return Text(n_("Sign-in cancelled")), False
            if time.monotonic() > deadline:
                listener.close()
                msg = Text(n_("Sign-in timed out; try again"))
                with _LOCK:
                    _STATUS[cid] = msg
                return msg, False
        if _is_stopped(stopped, cid, epoch):
            listener.close()
            return Text(n_("Sign-in cancelled")), False
        answer = listener.wait()
        if "error" in answer:
            err = str(answer["error"])
            if err == "cancelled":
                return Text(n_("Sign-in cancelled")), False
            if err == "access_denied":
                listener.finish("mcp_denied", org=spec["name"])
                msg = Text(n_("Sign-in was cancelled"))
            else:
                msg = Text(n_("Sign-in failed ({error})"), error=err)
                listener.finish("error", reason=msg)
            with _LOCK:
                _STATUS[cid] = msg
            return msg, False
        if (refusal := _policy_refusal()) is not None:
            listener.finish("refused", reason=refusal)
            with _LOCK:
                _STATUS[cid] = refusal
            return refusal, False
        if _is_stopped(stopped, cid, epoch):
            listener.finish("error", reason=Text(n_("Sign-in cancelled")))
            return Text(n_("Sign-in cancelled")), False

        form = {"grant_type": "authorization_code", "code": answer["code"],
                "redirect_uri": listener.redirect_uri, "code_verifier": verifier}
        if resource:
            form["resource"] = resource
        tokens = mcp_oauth.token_post(
            as_meta["token_endpoint"], form, client_id, client_secret, auth_method, hosts, http_call=http_call,
        )
        bundle = {
            **tokens, "client_id": client_id, "client_secret": client_secret, "auth_method": auth_method,
            "token_endpoint": as_meta["token_endpoint"], "resource": resource, "mcp_url": mcp_url,
            "session_nonce": secrets.token_hex(16),
        }
        handle = McpTokenHandle(record, state_dir, bundle, http_call=http_call)
        msg, health, tools = _verify_tools(record, handle, mcp_transport=mcp_transport)
        if not _publish_if_current(cid, epoch, handle, msg, health, tools, stopped):
            listener.finish("error", reason=Text(n_("Sign-in cancelled")))
            return Text(n_("Sign-in cancelled")), False
        try:
            mcp_store.save_bundle(record, state_dir, bundle)
        except Exception:
            pass
        listener.finish("signed_in", device=team_signin.device_name(), org=spec["name"])
        return msg, True
    except McpError as error:
        desc = describe_error(error)
        if listener is not None and listener._accepted.is_set():
            listener.finish("error", reason=desc)
        with _LOCK:
            if _EPOCHS.get(cid, 0) == epoch:
                _STATUS[cid] = desc
        return desc, False
    except Exception:
        msg = Text(n_("Couldn't finish MCP sign-in; try again"))
        if listener is not None and listener._accepted.is_set():
            listener.finish("error", reason=msg)
        with _LOCK:
            if _EPOCHS.get(cid, 0) == epoch:
                _STATUS[cid] = msg
        return msg, False
    finally:
        if listener is not None:
            with _LOCK:
                if _LISTENERS.get(cid) is listener:
                    _LISTENERS.pop(cid, None)
            if not listener._accepted.is_set():
                listener.close()


def check_status(record, state_dir, stopped=None, *, interactive=False, http_call=None, mcp_transport=None):
    """Restore saved MCP OAuth tokens (memory or Keychain) and verify live MCP connectivity."""
    cid = record["id"]
    if (refusal := _policy_refusal()) is not None:
        with _LOCK:
            _HANDLES.pop(cid, None)
            _HEALTH.pop(cid, None)
            _TOOLS.pop(cid, None)
            _STATUS[cid] = refusal
        return refusal, False
    epoch = _epoch(cid)
    if _is_stopped(stopped, cid, epoch):
        return Text(n_("Not connected")), False
    with _LOCK:
        handle = _HANDLES.get(cid)
    if handle is None:
        try:
            bundle = mcp_store.load_bundle(record, state_dir, interactive=interactive)
        except Exception:
            bundle = None
        if bundle is None or _is_stopped(stopped, cid, epoch):
            with _LOCK:
                if _EPOCHS.get(cid, 0) == epoch:
                    _HEALTH.pop(cid, None)
                    _STATUS[cid] = Text(n_("Not connected"))
            return Text(n_("Not connected")), False
        handle = McpTokenHandle(record, state_dir, bundle, http_call=http_call)
    from .mcp_client import McpError
    try:
        msg, health, tools = _verify_tools(record, handle, mcp_transport=mcp_transport)
        if not _publish_if_current(cid, epoch, handle, msg, health, tools, stopped):
            return Text(n_("Not connected")), False
        return msg, True
    except McpError as error:
        desc = describe_error(error)
        with _LOCK:
            if _EPOCHS.get(cid, 0) == epoch:
                _HEALTH[cid] = CheckResult("error", str(desc))
                _STATUS[cid] = desc
        return desc, False


def exchange(record, state_dir, login, stopped=None, *, opener=None, http_call=None, mcp_transport=None):
    """Entry point invoked from ``NativeAuthentication`` for MCP subscription connections."""
    if login:
        return sign_in(record, state_dir, stopped, opener=opener, http_call=http_call, mcp_transport=mcp_transport)
    return check_status(record, state_dir, stopped, http_call=http_call, mcp_transport=mcp_transport)


def settle(connection_id, *, keep):
    """Called under ``NativeAuthentication.pump``'s fence: withdraw cancelled sign-in state."""
    if keep:
        return
    _bump_epoch(connection_id)
    with _LOCK:
        handle = _HANDLES.pop(connection_id, None)
        _HEALTH.pop(connection_id, None)
        _TOOLS.pop(connection_id, None)
        _STATUS.pop(connection_id, None)
    if handle is not None:
        mcp_store.delete_bundle_async(connection_id, handle.state_dir)


def forget(connection_id, state_dir=None):
    """Immediately clear in-memory MCP state and asynchronously delete the OS Keychain item."""
    _bump_epoch(connection_id)
    with _LOCK:
        listener = _LISTENERS.pop(connection_id, None)
        handle = _HANDLES.pop(connection_id, None)
        _HEALTH.pop(connection_id, None)
        _TOOLS.pop(connection_id, None)
        _STATUS.pop(connection_id, None)
    if listener is not None:
        listener.close()
    directory = state_dir or (handle.state_dir if handle is not None else None)
    if directory:
        mcp_store.delete_bundle_async(connection_id, directory)


def end_attempts(identity):
    _bump_epoch(identity)
    with _LOCK:
        listener = _LISTENERS.pop(identity, None)
    if listener is not None:
        listener.close()


def end_all(*, clear_sessions=False):
    with _LOCK:
        listeners = list(_LISTENERS.values())
        _LISTENERS.clear()
        for cid in list(_EPOCHS) + list(_HANDLES):
            _EPOCHS[cid] = _EPOCHS.get(cid, 0) + 1
        if clear_sessions:
            _HANDLES.clear(); _HEALTH.clear(); _TOOLS.clear(); _STATUS.clear()
    for listener in listeners:
        listener.close()


def health_results():
    with _LOCK:
        return dict(_HEALTH)

def token_handle(connection_id):
    with _LOCK:
        return _HANDLES.get(connection_id)

def cached_tools(connection_id):
    with _LOCK:
        return list(_TOOLS.get(connection_id) or ())

def connection_status(record):
    with _LOCK:
        return _STATUS.get(record["id"])

def connection_ready(record):
    with _LOCK:
        health = _HEALTH.get(record["id"])
        return bool(record["id"] in _HANDLES and health and health.state == "verified" and health.models)


def sheet_subscription_note(mode, editing=False):
    """Explanation paragraph on ``ConnectionSheet`` / ``ANGELO_OT_new_connection`` for MCP subscriptions."""
    if not (mode and is_mcp(mode)):
        return ""
    provider = PROVIDER_NAMES.get(spec_for(mode)["provider"], spec_for(mode)["name"])
    if editing:
        return iface_("Uses your {provider} subscription via OAuth (MCP). "
                      "Use Sign in again in the menu to connect or switch accounts.", provider=provider)
    return iface_("Connect opens {provider} in your browser to sign in with your subscription (MCP). "
                  "Uses your subscription credits instead of an API key.", provider=provider)


sign_in = _grant_guard.entry(sign_in)
exchange = _grant_guard.entry(exchange, widens=("login",))
forget = _grant_guard.entry(forget)
end_attempts = _grant_guard.entry(end_attempts)
end_all = _grant_guard.entry(end_all)
token_handle = _grant_guard.entry(token_handle)
