# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The New connection and Enter API Key forms' property updates and credential destination binding.

Split from ``ui`` (its size cap), which imports these hooks for ``ANGELO_OT_new_connection``,
``ANGELO_OT_api_key``, ``ANGELO_OT_connection_check``, and in-memory key route tracking.
Every destination or auth-method change immediately clears the buffered key and its bound route;
every save/check verifies the key's bound route against the target destination + auth method.
"""

from . import alibaba_models, credential_binding, display_text, scenario_models
from .provider_registry import HTTP_MODES, methods, provider_choice_items, spec_for
from .ui_text import iface_, n_

_UNSET = object()
_form_bindings = {}       # _form_token(op) -> bound route dict (or None if entered on a non-keyed route)
_form_key_sources = {}    # _form_token(op) -> last seen key_source value
_memory_key_routes = {}   # connection_id or legacy mode -> normalized route dict


def _form_token(op):
    target = getattr(op, "properties", None) or op
    ptr = getattr(target, "as_pointer", None)
    if callable(ptr):
        try:
            value = ptr()
            if value:
                return ("ptr", value)
        except Exception:
            pass
    return ("id", id(target))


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
        return credential_binding.record_route(record)
    group = getattr(op, "group", "")
    provider = getattr(op, "provider", "")
    supported = methods(group, provider)
    if not supported:
        return None
    method = getattr(op, "method", "")
    method = method if method in supported else supported[0]
    return credential_binding.form_route(
        group, provider, method,
        workspace_id=getattr(op, "workspace_id", ""),
        region=getattr(op, "region", ""),
    )


def clear_form_binding(op):
    token = _form_token(op)
    _form_bindings.pop(token, None)
    _form_key_sources.pop(token, None)


def _clear_new_connection_key(op):
    if getattr(op, "api_key", ""):
        op.api_key = ""
    if getattr(op, "api_secret", ""):
        op.api_secret = ""
    clear_form_binding(op)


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


def new_connection_workspace_changed(self, context):
    _clear_new_connection_key(self)


def alibaba_region_items(self, context):
    return [(region_id, label, label) for region_id, label in alibaba_models.REGIONS]


PAIR_MODES = frozenset({"higgsfield_api", "scenario_api"})


def key_label(mode, editing=False):
    if mode == "higgsfield_api":
        return iface_("New Key ID") if editing else iface_("Key ID")
    return iface_("New API key") if editing else iface_("API key")


def secret_label(mode, editing=False):
    if mode == "higgsfield_api":
        return iface_("New Key secret") if editing else iface_("Key secret")
    if mode == "scenario_api":
        return iface_("New API secret") if editing else iface_("API secret")
    return ""


def key_placeholder(mode, editing=False):
    if editing:
        return iface_("Leave blank to keep the current key")
    return {
        "higgsfield_api": iface_("Paste your Higgsfield Key ID"),
        "kling_api": iface_("Paste your Kling AI API key"),
        "scenario_api": iface_("Paste your Scenario API key"),
        "magnific_api": iface_("Paste your Freepik API key"),
    }.get(mode) or iface_("Paste your API key")


def secret_placeholder(mode, editing=False):
    if editing:
        return iface_("Leave blank to keep the current key")
    return {
        "higgsfield_api": iface_("Paste your Higgsfield Key secret"),
        "scenario_api": iface_("Paste your Scenario API secret"),
    }.get(mode, "")


def key_hint(mode):
    return {
        "higgsfield_api": iface_("Find your Key ID and Key secret in Higgsfield Cloud. Verification is deferred until generation."),
        "kling_api": iface_("Create a Kling API key in the Kling AI Developer Console (not legacy AK/SK). Verification is deferred until generation."),
        "scenario_api": iface_("Find your API key and API secret in Scenario Settings. Verification is deferred until generation."),
        "magnific_api": iface_("Freepik API key (x-freepik-api-key). Verification is deferred until generation."),
    }.get(mode, "")


def combine_credential(mode, primary, secondary=""):
    """Join 2-part key/secret credentials as ``primary:secondary`` (accepts pasted ``key:secret`` or Scenario ``Basic <b64>``)."""
    first, second = (primary or "").strip(), (secondary or "").strip()
    if mode not in PAIR_MODES or (not first and not second):
        return first if mode not in PAIR_MODES else ""
    if mode == "scenario_api" and first.startswith("Basic ") and not second:
        import base64
        try:
            decoded = base64.b64decode(first[6:].strip().encode("ascii"), validate=True).decode("ascii")
            if ":" in decoded:
                return decoded
        except (ValueError, UnicodeError):
            pass
        return first
    if first and second:
        return first if ":" in first else f"{first}:{second}"
    return first or second


def plan_secret_field(sheet, builder, mode, editing):
    """Draw the secondary secret field on ``ConnectionSheet`` for 2-part credential providers (Scenario, Higgsfield)."""
    sec = getattr(sheet, "secret", None)
    if mode not in PAIR_MODES or sec is None:
        return
    builder.gap(12)
    builder.text_field("field", "secret", sec, placeholder=secret_placeholder(mode, editing),
                       label=secret_label(mode, editing))


def sheet_check_status(record, ui, running, *, editing=False, cred_changed=True):
    """Map a saved connection's current status to ``(action, status_tuple)`` for ``ConnectionSheet._check``."""
    from .provider_registry import GENAI, uses_key
    if running:
        return "poll", ("info", iface_("Checking the connection…"), ui.shown(ui.connection_status(record)))
    if editing and not cred_changed:
        return "close", ("success", iface_("Saved"), "")
    if ui.connection_ready(record):
        group = spec_for(record["mode"])["group"]
        msg = (iface_("It works. {name} is ready in Media Studio.", name=record["name"]) if group == GENAI
               else iface_("It works. {name} is ready in the chat.", name=record["name"]))
        return "close", ("success", msg, "")
    results = getattr(getattr(ui, "_api_connections", None), "results", None) or {}
    mem_keys = getattr(ui, "_memory_keys", None) or {}
    if uses_key(record["mode"]) and mem_keys.get(record["id"]) and getattr(results.get(record["id"]), "state", None) == "configured":
        return "close", ("success", iface_("Key saved"), ui.shown(ui.connection_status(record)))
    detail = ui.shown(ui.connection_status(record)).rstrip()
    if uses_key(record["mode"]):
        sep = " " if detail.endswith((".", "!", "?", "。", "！", "？", "؟", "…")) else ". "
        body = (detail + sep if detail else "") + iface_("Paste a new key and connect again.")
        return "error_key", ("error", iface_("The key didn't work"), body)
    return "warn", ("warn", iface_("Not connected yet"), detail)


def validate_key_format(mode, secret):
    """Check provider-specific composite key formats before saving (Higgsfield and Scenario pairs)."""
    if not secret:
        return secret
    if mode == "higgsfield_api":
        key_id, sep, key_secret = secret.partition(":")
        if not sep or not key_id or not key_secret or any(ord(c) < 33 or ord(c) > 126 for c in secret):
            raise ValueError(display_text.Text(
                n_("Enter both your Higgsfield Key ID and Key secret (or paste KEY_ID:KEY_SECRET without spaces)")))
    elif mode == "scenario_api":
        scenario_models.basic_auth_header(secret)
    return secret


def enforce_sheet_key(sheet, secret):
    """Enforce destination binding and provider key format for ``ConnectionSheet.submit``."""
    target, bound = sheet._route(), sheet_bound_route(sheet)
    mode = target["mode"] if target else sheet._mode()
    cleaned = credential_binding.enforce_binding(secret, bound, target, mode=mode)
    return validate_key_format(mode, cleaned)


def draw_provider_extras(op, identity, layout, mode, paragraph):
    """Draw provider-specific setup hints and workspace identity inputs for ``ANGELO_OT_new_connection``."""
    if spec_for(mode).get("workspace_host"):
        identity.prop(op, "region")
        identity.prop(op, "workspace_id")
    if mode in HTTP_MODES:
        paragraph(layout, iface_("Connection checks never generate content or consume inference tokens."), 420)
    if mode == "seedream_api":
        paragraph(layout, iface_("BytePlus Singapore key. Verification is deferred until generation."), 420)
    elif mode == "model_studio_api":
        paragraph(layout, iface_("Alibaba Model Studio workspace key. Verification is deferred until generation."), 420)
    elif (hint := key_hint(mode)):
        paragraph(layout, hint, 420)


def draw_key_fields(op, layout, mode):
    """Draw the primary key (and secondary secret for 2-part providers) in ``ANGELO_OT_new_connection``."""
    editing = bool(op.connection_id)
    layout.prop(op, "api_key", text=key_label(mode, editing), translate=False)
    if mode in PAIR_MODES:
        layout.prop(op, "api_secret", text=secret_label(mode, editing), translate=False)


def plan_workspace_fields(sheet, builder, editing):
    """Draw Region and Workspace ID inputs on ``ConnectionSheet`` for workspace-scoped providers."""
    from . import ui_tokens as tk
    mode = sheet._mode()
    if not (mode and spec_for(mode).get("workspace_host") and hasattr(sheet, "workspace")):
        return
    regions = list(alibaba_models.REGIONS)
    region = getattr(sheet, "region", alibaba_models.DEFAULT_REGION)
    region_label = dict(regions).get(region, region)
    if editing:
        builder.gap(6)
        builder.paragraph(
            iface_("Workspace {workspace} · {region}", workspace=sheet.workspace.text, region=region_label),
            12, tk.MUTED,
        )
        return
    builder.gap(14)
    builder.select(
        "region_open", None, regions, region,
        open=lambda: not sheet.connection_id and getattr(sheet, "region_open", False),
        highlighted=sheet.highlight, label=iface_("Region"), option_action="region",
        close_action="region_close",
    )
    builder.gap(14)
    builder.text_field(
        "field", "workspace", sheet.workspace, placeholder="llm-xxxxxxxx", label=iface_("Workspace ID"),
    )
    builder.gap(4)
    builder.paragraph(iface_("Find your workspace ID in the Alibaba Model Studio console."), 12, tk.MUTED)


def sheet_target(sheet):
    """Effective connection target tuple for ``ConnectionSheet`` (includes workspace/region when workspace-scoped)."""
    mode = sheet._mode()
    if mode == "model_studio_api":
        ws = getattr(getattr(sheet, "workspace", None), "text", "").strip().lower()
        return (sheet.group, sheet.provider, sheet.method, mode, ws, getattr(sheet, "region", ""))
    return (sheet.group, sheet.provider, sheet.method, mode)


def sheet_region_act(sheet, action, value):
    """Handle region dropdown actions on ``ConnectionSheet``; True if handled."""
    if action == "region_open" and not sheet.connection_id:
        sheet.select_open, sheet.region_open = False, not sheet.region_open
        sheet.highlight = sheet.region if sheet.region_open else None
        if sheet.region_open:
            sheet._end_editing()
        return True
    if action == "region_close":
        sheet._close_select()
        return True
    if action == "region" and not sheet.connection_id:
        sheet._close_select()
        sheet._end_editing()
        if value in alibaba_models.REGION_IDS:
            sheet.region = value
        return True
    return False


def sheet_validate_workspace(sheet):
    """Return error status tuple when a new workspace-scoped sheet lacks a valid workspace ID, else None."""
    from . import display_text
    if sheet._mode() != "model_studio_api" or sheet.connection_id:
        return None
    ws = getattr(sheet, "workspace", None)
    try:
        alibaba_models.clean_workspace_id(ws.text if ws is not None else "")
    except ValueError as error:
        if ws is not None:
            ws.editing = True
        return ("error", display_text.shown(error.args[0]) if error.args else iface_("Enter a valid workspace ID"), "")
    return None


def sheet_bound_route(sheet):
    """Entry-time bound route for ``ConnectionSheet``'s buffered key."""
    if getattr(sheet, "_key_route", None):
        return sheet._key_route
    entry = getattr(sheet, "_key_target", None)
    if not (entry and len(entry) >= 4 and entry[3]):
        return None
    if len(entry) >= 6:
        return credential_binding.provider_route(entry[3], workspace_id=entry[4], region=entry[5])
    return credential_binding.provider_route(entry[3])


def update_record_fields(op, record, migrate_model, CODING):
    """Apply editable fields from ``ANGELO_OT_new_connection`` onto an existing record before ``store.save()``."""
    record["name"] = op.connection_name.strip()[:64] or record["name"]
    record["model"] = migrate_model(op.model.strip(), record["mode"])
    record["extended_context_1m"] = (getattr(op, "extended_context_1m", False) is True) and op.group == CODING


def new_record_kwargs(op, mode, auth_status, is_native_signin):
    """Keyword arguments for ``ConnectionStore.add`` from ``ANGELO_OT_new_connection``."""
    native_mode = mode if mode in {"codex_subscription", "claude_subscription"} else ""
    reuse = bool(native_mode and is_native_signin(mode) and op.reuse_existing
                 and auth_status.get(native_mode, "").startswith("Connected to "))
    return dict(
        provider=op.provider, method=op.method, name=op.connection_name, model=op.model,
        reuse_native=reuse, group=op.group,
        extended_context_1m=(getattr(op, "extended_context_1m", False) is True),
        workspace_id=getattr(op, "workspace_id", ""), region=getattr(op, "region", ""),
    )


def new_connection_key_source_changed(self, context):
    token = _form_token(self)
    current = getattr(self, "key_source", "")
    previous = _form_key_sources.get(token, _UNSET)
    _form_key_sources[token] = current
    if current not in ("", "NEW") or (previous is not _UNSET and previous != current):
        if getattr(self, "api_key", ""):
            self.api_key = ""
        if getattr(self, "api_secret", ""):
            self.api_secret = ""
        _form_bindings.pop(token, None)


def new_connection_api_key_changed(self, context):
    token = _form_token(self)
    primary = (getattr(self, "api_key", "") or "").strip()
    secondary = (getattr(self, "api_secret", "") or "").strip()
    if not primary and not secondary:
        _form_bindings.pop(token, None)
        return
    route = form_route_of(self)
    existing = _form_bindings.get(token, _UNSET)
    if existing is _UNSET or existing == route:
        _form_bindings[token] = route
    else:
        _clear_new_connection_key(self)


def cancel_new_connection(op):
    if hasattr(op, "api_secret"):
        op.api_secret = ""
    op.api_key = ""
    clear_form_binding(op)


def take_form_secret(op):
    """Pop entry-time binding BEFORE clearing fields, and never leave a stale binding after clearing."""
    token = _form_token(op)
    bound = _form_bindings.pop(token, _UNSET)
    _form_key_sources.pop(token, None)
    route = form_route_of(op)
    mode = route["mode"] if route else ""
    primary = (getattr(op, "api_key", "") or "").strip()
    secondary = (getattr(op, "api_secret", "") or "").strip()
    if getattr(op, "api_key", ""):
        op.api_key = ""
    if getattr(op, "api_secret", ""):
        op.api_secret = ""
    _form_bindings.pop(token, None)
    return bound, combine_credential(mode, primary, secondary), ""


def enforce_form_key(mode, secret, bound=_UNSET, *, workspace_id="", region=""):
    """Enforce destination binding + issuer validation for ``ANGELO_OT_new_connection.execute``."""
    target = credential_binding.provider_route(mode, workspace_id=workspace_id, region=region)
    effective_bound = target if bound is _UNSET else bound
    cleaned = credential_binding.enforce_binding(secret, effective_bound, target, mode=mode)
    return validate_key_format(mode, cleaned)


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
    bound = _form_bindings.pop(_form_token(op), _UNSET)
    return bound, (getattr(op, "key", "") or "").strip(), ""

def enforce_api_key(mode, secret, bound=_UNSET):
    """Enforce destination binding + issuer validation for ``ANGELO_OT_api_key.execute``."""
    if not secret:
        return ""
    target = credential_binding.provider_route(mode)
    return credential_binding.enforce_binding(secret, target if bound is _UNSET else bound, target, mode=mode)

def set_memory_route(identity, mode, record=None):
    route = (credential_binding.record_route(record) if record is not None
             else credential_binding.route_for_mode(mode) if mode else None)
    if route is not None:
        _memory_key_routes[identity] = route
    else:
        _memory_key_routes.pop(identity, None)

def drop_memory_route(identity):
    _memory_key_routes.pop(identity, None)

def clear_memory_routes():
    _memory_key_routes.clear(); _form_bindings.clear(); _form_key_sources.clear()


def bound_memory_key(record, memory_keys):
    """Return ``record``'s in-memory key only if its bound route matches ``record``'s current destination."""
    identity, mode = record["id"], record["mode"]
    key = memory_keys.get(identity, "")
    target = credential_binding.record_route(record)
    if identity in _memory_key_routes:
        return credential_binding.enforce_binding(key, _memory_key_routes[identity], target, mode=mode)
    return credential_binding.clean_key(key, mode=mode, route=target)


def memory_route_of(identity):
    return _memory_key_routes.get(identity)
