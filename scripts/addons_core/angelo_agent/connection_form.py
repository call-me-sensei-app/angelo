# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The New connection and Enter API Key forms' property updates and credential destination binding.

Split from ``ui`` (its size cap), which imports these hooks for ``ANGELO_OT_new_connection``,
``ANGELO_OT_api_key``, ``ANGELO_OT_connection_check``, and in-memory key route tracking.
Every destination or auth-method change immediately clears the buffered key and its bound route;
every save/check verifies the key's bound route against the target destination + auth method.
"""

from . import credential_binding
from .provider_registry import methods, provider_choice_items, spec_for

_UNSET = object()
_form_bindings = {}       # _form_token(op) -> bound route dict (or None if entered on a non-keyed route)
_form_key_sources = {}    # _form_token(op) -> last seen key_source value
_memory_key_routes = {}   # connection_id or legacy mode -> normalized route dict


def _form_token(op):
    ptr = getattr(op, "as_pointer", None)
    if callable(ptr):
        try:
            value = ptr()
            if value:
                return ("ptr", value)
        except Exception:
            pass
    return ("id", id(op))


def _record_of(op):
    connection_id = getattr(op, "connection_id", "")
    if not connection_id:
        return None
    try:
        from . import ui
        return ui.connections().records.get(connection_id)
    except Exception:
        return None


def form_route_of(op):
    """Normalized destination + auth route for ``ANGELO_OT_new_connection``'s current target, or None."""
    record = _record_of(op)
    if record:
        return credential_binding.provider_route(record["mode"])
    group = getattr(op, "group", "")
    provider = getattr(op, "provider", "")
    supported = methods(group, provider)
    if not supported:
        return None
    method = getattr(op, "method", "")
    method = method if method in supported else supported[0]
    return credential_binding.form_route(group, provider, method)


def clear_form_binding(op):
    token = _form_token(op)
    _form_bindings.pop(token, None)
    _form_key_sources.pop(token, None)


def _clear_new_connection_key(op):
    clear_form_binding(op)
    if getattr(op, "api_key", ""):
        op.api_key = ""


def _fix_method(op):
    supported = methods(op.group, op.provider)
    if supported and op.method not in supported:
        op.method = supported[0]


def new_connection_group_changed(self, context):
    _clear_new_connection_key(self)
    self.provider = provider_choice_items(self.group)[0][0]
    _fix_method(self)


def new_connection_provider_changed(self, context):
    _clear_new_connection_key(self)
    _fix_method(self)


def new_connection_method_changed(self, context):
    _clear_new_connection_key(self)


def new_connection_key_source_changed(self, context):
    token = _form_token(self)
    current = getattr(self, "key_source", "")
    previous = _form_key_sources.get(token, _UNSET)
    _form_key_sources[token] = current
    if current not in ("", "NEW") or (previous is not _UNSET and previous != current):
        _form_bindings.pop(token, None)
        if getattr(self, "api_key", ""):
            self.api_key = ""


def new_connection_api_key_changed(self, context):
    token = _form_token(self)
    if not (getattr(self, "api_key", "") or "").strip():
        _form_bindings.pop(token, None)
        return
    _form_bindings[token] = form_route_of(self)


def cancel_new_connection(op):
    clear_form_binding(op)
    op.api_key = ""


def take_form_secret(op):
    """Pop entry-time binding BEFORE clearing ``op.api_key`` (so clearing doesn't erase the popped route)."""
    token = _form_token(op)
    bound = _form_bindings.pop(token, _UNSET)
    _form_key_sources.pop(token, None)
    secret = (getattr(op, "api_key", "") or "").strip()
    return bound, secret, ""


def enforce_form_key(mode, secret, bound=_UNSET):
    """Enforce destination binding + issuer validation for ``ANGELO_OT_new_connection.execute``."""
    target = credential_binding.provider_route(mode)
    effective_bound = target if bound is _UNSET else bound
    return credential_binding.enforce_binding(secret, effective_bound, target, mode=mode)


def _api_key_mode_of(op, prefs=None):
    mode = getattr(op, "mode", "") or (getattr(prefs, "provider", "") if prefs else "")
    if not mode:
        try:
            from . import ui
            prefs = ui.preferences()
            mode = getattr(prefs, "provider", "") if prefs else ""
        except Exception:
            mode = ""
    return mode


def api_key_bind_target(op, prefs=None):
    """Capture the target mode when ``ANGELO_OT_api_key`` opens so a background provider switch cannot retarget it."""
    token = _form_token(op)
    _form_bindings.pop(token, None)
    mode = _api_key_mode_of(op, prefs)
    if mode in {"codex_api", "claude_api"}:
        _form_bindings[token] = credential_binding.provider_route(mode)


def api_key_mode_changed(self, context):
    clear_form_binding(self)
    if getattr(self, "key", ""):
        self.key = ""


def api_key_changed(self, context):
    token = _form_token(self)
    if not (getattr(self, "key", "") or "").strip():
        _form_bindings.pop(token, None)
        return
    if token not in _form_bindings:
        mode = _api_key_mode_of(self)
        _form_bindings[token] = credential_binding.provider_route(mode) if mode in {"codex_api", "claude_api"} else None


def cancel_api_key(op):
    clear_form_binding(op)
    op.key = ""


def take_api_key(op):
    """Pop entry-time binding BEFORE clearing ``op.key``."""
    token = _form_token(op)
    bound = _form_bindings.pop(token, _UNSET)
    secret = (getattr(op, "key", "") or "").strip()
    return bound, secret, ""


def enforce_api_key(mode, secret, bound=_UNSET):
    """Enforce destination binding + issuer validation for ``ANGELO_OT_api_key.execute``."""
    if not secret:
        return ""
    target = credential_binding.provider_route(mode)
    effective_bound = target if bound is _UNSET else bound
    return credential_binding.enforce_binding(secret, effective_bound, target, mode=mode)


def set_memory_route(identity, mode):
    route = credential_binding.route_for_mode(mode) if mode else None
    if route is not None:
        _memory_key_routes[identity] = route
    else:
        _memory_key_routes.pop(identity, None)


def drop_memory_route(identity):
    _memory_key_routes.pop(identity, None)


def clear_memory_routes():
    _memory_key_routes.clear()
    _form_bindings.clear()
    _form_key_sources.clear()


def bound_memory_key(record, memory_keys):
    """Return ``record``'s in-memory key only if its bound route matches ``record``'s current destination."""
    identity, mode = record["id"], record["mode"]
    key = memory_keys.get(identity, "")
    target = credential_binding.provider_route(mode)
    if identity in _memory_key_routes:
        return credential_binding.enforce_binding(key, _memory_key_routes[identity], target, mode=mode)
    return credential_binding.clean_key(key, mode=mode, route=target)


def memory_route_of(identity):
    return _memory_key_routes.get(identity)
