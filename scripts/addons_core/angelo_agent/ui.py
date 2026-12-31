# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Connections belong in settings/welcome, never on the chat's editor chrome."""

import json, os, sys, threading, uuid  # noqa: E401
from pathlib import Path

import bpy
from bpy.app.handlers import persistent
from bpy.props import BoolProperty, CollectionProperty, EnumProperty, IntProperty, StringProperty
from bpy.types import AddonPreferences, Menu, Operator

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard.grant)
from . import console, docking, preferences_ui, chat_popovers, chat_titles, chat_view, saved_keys_ui, state_paths, native_suggestions, team_account_ui
from . import antigravity_signin, gemini_subscription, mcp_sessions, script_access, shared_keys_ui
from . import acp_harness_ui, agent_runtime, camera_preview_setting, runtime_bindings, document_identity, document_scene, external_ui, fab_preferences, job_desktop_prefs, live_windows, parallel_setting, pending_delivery, preference_definitions, rna_guard_prefs, script_errors, strict_protection, text_layout, worker_consent_lead, worker_dispatch, worker_mirror_reader, worker_resume
from . import agent_changes_forget, approval_wait, changes_popup, chat_changes, chat_guard, chat_pending, chat_start_states, chat_workspace_notice, conversations_ui, edit_tool_hold, goal_loop, main_wake, model_picker_ui, layout_hold, new_chat_model, project_folder_ui, timer_jobs
from .ui_kit import paragraph   # Dialog sentences wrap, so a longer translation is never clipped.
from .pump_guard import keep_alive
from .connection_access import (collaborators_allowed, connection_records, find_connection, gemini_text_binding, gemini_text_ready, generation_binding, generation_health, mode_key_usable, remember_preferred_mode, report_refusal)  # noqa: F401
from . import connection_form, credential_binding
from .model_profiles import migrate_model
from .authentication import OWN_PROFILE_MODES, NativeAuthentication, native_auth_command
from .studio_spec import STUDIO_NAMES
from .blender_tools import BlenderExecutor, track_scene_changes
from .api_connections import ApiConnections, clean_key
from .provider_registry import (CODING, GENAI, GROUPS, SPECS, MODE_BY_CONNECTION, plan_terms, billing_label, runtime_kind, HTTP_MODES, PROVIDER_NAMES, provider_choice_items, methods, custom_provider, is_coding, is_endpoint, is_mcp, is_native_signin, is_team, spec_for, uses_key)
from .references import FILE_FILTER, FILE_TYPES
from .storage import connection_directory as persistent_connection_directory
from .display_text import Text, error_message, shown
from .ui_text import iface_, n_, notice, rpt_
from .trusted_scripts_ui import (ANGELO_OT_trusted_scripts, ANGELO_MT_approval, ANGELO_OT_set_approval, ANGELO_OT_approval_policy, always_allow_get, always_allow_set, draw_always_allow)

_controller = _sessions = _connections = _catalogs = _main_window_uid = _dock_area_uid = _header_draw = _layout_timer = None
_document_serial = str(uuid.uuid4())
_header_states, _memory_keys, _controllers, _drafts = {}, {}, {}, {}
_keymaps, _dock_side, _dock_widened = [], "RIGHT", {}
_authentication = NativeAuthentication()
_api_connections, _tool_pump_cursor = ApiConnections(), 0
_tools_wait = live_windows.Wait()   # No tools while a window is between screens (bounded) or the main window has no screen.
_transient_preferences = _restoring_snapshot = _capturing_checkpoint = False

from .provider_specs import LEGACY_PROVIDERS as PROVIDERS


def preferences():
    addon = bpy.context.preferences.addons.get(__package__)
    prefs = addon.preferences if addon else None
    grant_guard.remember(prefs)   # The widening settings as saved, once (grant_guard.setting).
    return prefs


def main_window():   # The docked window, even between screens (never swapped, areas empty); once gone, a main window.
    return live_windows.find(bpy.context.window_manager, live_windows.session(_main_window_uid), live=False) or live_windows.first(bpy.context.window_manager, temporary=False) or live_windows.first(bpy.context.window_manager)


def document_key():
    window = main_window()
    # Native ID is stable across Undo and a scene rename; Save As is not a new document.
    return (_document_serial, window.scene.session_uid if window else 0)


def state_directory(*, create=True):
    override, _variable = state_paths.state_override()
    if override is not None or state_paths.session_redirect is not None:   # version_carry_over: earlier in place
        return str(override if override is not None else state_paths.session_redirect)
    return bpy.utils.user_resource("CONFIG", path=state_paths.STATE_FOLDER, create=create)


def connections():
    global _connections
    if _connections is None:
        _connections = getattr(sys.modules[__name__], "ConnectionStore")(connection_directory())
    return _connections


def connection_directory():
    return str(persistent_connection_directory())


def connection_record(controller=None):
    controller = controller or get_controller()
    return find_connection(controller.selection_connection_id)


def catalogs():
    global _catalogs
    if _catalogs is None:
        _catalogs = getattr(sys.modules[__name__], "ModelCatalogs")(state_directory())
    return _catalogs


def ready_connections():
    return [r for r in connection_records().values() if is_coding(r) and connection_ready(r)]


def generation_connections():
    """Credential-scoped media generation services, separate from coding chat."""
    return [r for r in connection_records().values() if not is_coding(r)]


def model_choices(controller):
    catalog = catalogs()
    catalog.seed(controller.state.get("connection_id"), controller.models)
    if controller._next_binding:
        catalog.seed(controller.selection_connection_id, controller.selection_models)
    choices = catalog.choices(ready_connections())
    return choices or (controller.selection_models if gemini_subscription.usable(controller.selection_provider) else [])


def model_catalog_notice(controller):
    records = ready_connections()
    catalog = catalogs()
    loading = any(r["id"] in catalog.loading for r in records) or controller.models_loading
    errors = [r["name"] + ": " + catalog.errors[r["id"]] for r in records if r["id"] in catalog.errors]
    return loading, " · ".join(errors) or chat_start_states.route_error(controller, catalog.loading)


def resolve_collaborator(connection_id):
    record = find_connection(connection_id)
    if not record or not is_coding(record) or not connection_ready(record) or not collaborators_allowed():
        raise RuntimeError("The requested collaborator connection is not available; open AI Providers")
    models = catalogs().entries.get(connection_id, [])
    if not models:
        raise RuntimeError("Refresh the collaborator's available models before delegating")
    return {"provider": record["mode"], "name": record["name"], "settings": connection_settings(record["mode"], record=record), "api_key": _memory_keys.get(record["id"], ""), "models": list(models)}


def refresh_connected_models(force=False):
    catalog = catalogs()
    for target in _controllers.values():
        catalog.seed(target.state.get("connection_id"), target.models)
    for record in ready_connections():
        catalog.refresh(record, connection_settings(record["mode"], record=record), _memory_keys.get(record["id"], ""), force)


def choose_model_connection(controller, connection_id, model="", remember=True):
    """Bind the chat to one of the person's connections and a model. ``remember``: the person's own choice also becomes
    their preferred connection; a connected app's (``external_agent``) changes only its own conversation."""
    record = find_connection(connection_id)
    if not record or not is_coding(record) or not connection_ready(record):
        raise RuntimeError(Text(n_("This connection is not available. Open AI Providers to reconnect.")))
    models = catalogs().entries.get(connection_id, [])
    if not models and connection_id == controller.state.get("connection_id"):
        models = controller.models
    controller.choose_connection(record["mode"], connection_settings(record["mode"], record=record), _memory_keys.get(record["id"], ""), connection_id, models, model)
    if remember:
        remember_preferred_mode(record["mode"])
        new_chat_model.remember(state_directory(), connection_id, model or "")   # Next new chat starts on it.
    refresh_connected_models()


choose_model_connection = grant_guard.entry(choose_model_connection)


def connection_status(record):
    if is_endpoint(record["mode"]):
        from . import endpoint_ui, personal_endpoint_ui
        return (personal_endpoint_ui if record.get("personal_endpoint") else endpoint_ui).status(record)
    if is_team(record["mode"]):
        return team_account_ui.status(record)
    if record["mode"] in HTTP_MODES:
        result = _api_connections.results.get(record["id"])
        return result.message if result else (Text(n_("Key configured · not verified")) if _memory_keys.get(record["id"]) else saved_keys_ui.missing_key_status(record["id"]) or Text(n_("Enter API key to connect")))
    if record["mode"] == "claude_api":
        return Text(n_("API key configured")) if _memory_keys.get(record["id"]) else (saved_keys_ui.missing_key_status(record["id"]) or Text(n_("Not connected")))
    if is_mcp(record["mode"]):
        return _authentication.status.get(record["id"]) if record["id"] in _authentication.running else (mcp_sessions.connection_status(record) or _authentication.status.get(record["id"], Text(n_("Not connected"))))
    identity = record["mode"] if record["reuse_native"] else record["id"]   # Gemini: only while eligible (gated).
    return gemini_subscription.gated(record["mode"], _authentication.status.get(identity, Text(n_("Not connected"))))


def connection_ready(record):
    if is_endpoint(record["mode"]):
        from . import endpoint_ui, personal_endpoint_ui
        return (personal_endpoint_ui if record.get("personal_endpoint") else endpoint_ui).ready(record)
    if is_team(record["mode"]):
        return team_account_ui.ready(record) and (not is_coding(record) or bool(_memory_keys.get(record["id"])))
    if is_mcp(record["mode"]):
        return mcp_sessions.connection_ready(record)
    if record["mode"] in HTTP_MODES:
        result = _api_connections.results.get(record["id"])
        return bool(_memory_keys.get(record["id"]) and result and result.state == "verified" and result.models)
    if record["mode"] == "claude_api":
        return bool(_memory_keys.get(record["id"]))
    status = connection_status(record)
    return status.startswith("Connected to ") or status == "Native API credential configured"


def get_controller():
    global _controller, _sessions
    if _sessions is None:
        _sessions = getattr(sys.modules[__name__], "SessionCollection")(state_directory())
    if _controller is None or _controller.state["id"] != _sessions.active:
        _controller = _controllers.get(_sessions.active)
        if _controller is None:
            _controller = getattr(sys.modules[__name__], "Controller")(state_directory(), session_id=_sessions.active)
            from .external_host import external_label
            _controller.external_client = external_label(state_directory(), _sessions.active)
            document_identity.restore(_controller, sys.modules[__name__])   # Waits for its own file, if not open.
            from .memory_project_ui import schedule
            schedule(sys.modules[__name__], _controller)
            from .crash_resume_ui import offer
            offer(_controller)   # Its newest request cut off when Angelo closed: a card with Continue (crash_resume).
            chat_workspace_notice.offer(_controller, state_directory())   # Where the shared folder's files went, once.
            _controller.api_key = _memory_keys.get(_controller.state.get("connection_id"), _memory_keys.get(_controller.state["provider"], ""))
            _controllers[_sessions.active] = _controller
            _controller.delegation_resolver = resolve_collaborator
            _controller.checkpoint_factory = lambda target=_controller: capture_checkpoint(target)
            if (record := find_connection(_controller.state.get("connection_id"))) and connection_ready(record):
                chat_start_states.bind_models(_controller, connection_settings(record["mode"], record=record), catalogs().entries.get(record["id"]), refresh=True)
    return _controller


def capture_checkpoint(controller, *, purpose="request", _retain_native=False):
    global _capturing_checkpoint
    import threading   # Its own: tests run this function alone (test_native_agent_workspace_ui).
    if threading.current_thread() is not threading.main_thread():
        raise RuntimeError("Blender snapshots must be captured on the main thread")
    from . import native_programs
    is_staging = getattr(native_programs, "runtime_is_staging", native_programs.has_active_programs)
    if is_staging():
        raise RuntimeError(Text(n_("Finish the current native program or press Stop before starting another request; its isolated stage cannot be included in a request snapshot")))
    from . import edit_tool_hold
    if edit_tool_hold.running():   # Blender's own autosave refuses this state too (edit_tool_hold).
        raise RuntimeError(Text(n_("Finish the tool you are using first: a snapshot is never taken while a tool is changing the scene")))
    original = bpy.data.filepath   # The person's file, after a Restore too (restored_document).
    from .checkpoint_policy import clean_policy
    policy = clean_policy(getattr(controller, "_turn_checkpoint_policy", None)) if purpose == "request" else clean_policy()
    window = main_window()
    if not window:
        raise RuntimeError(Text(n_("No bound Angelo window for the request snapshot")))
    from .document_checkpoint import capture
    try:
        _capturing_checkpoint = True
        result = capture(bpy, controller.checkpoints, window, original, capture_mode=policy["capture_mode"], purpose=purpose, retain_native=_retain_native, load=_document_serial)
    finally:
        _capturing_checkpoint = False
    record = result[0] if _retain_native else result
    # The full copy is already a complete snapshot. Deduplication runs later on
    # the snapshot worker and never delays or fails this capture.
    from . import snapshot_service
    snapshot_service.after_capture(controller, record)
    return result


def console_spaces():
    """Include inactive workspaces, cached spaces and native alternate inputs."""
    for screen in bpy.data.screens:
        for area in live_windows.screen_areas(screen):
            for space in area.spaces:
                if space.type == "CONSOLE":
                    yield area, space


def remember_draft(controller):
    from .editor_types import read_chat_draft
    visible = [area.spaces.active for _window, area in live_windows.window_areas(bpy.context.window_manager) if console.is_chat(area)]
    # Prefer visible editors, matching the existing multi-view policy. When all
    # chats are hidden, read their coding buffers without touching Python input.
    for space in visible or [s for _, s in console_spaces()]:
        draft = read_chat_draft(space)
        if draft is not None:
            _drafts[controller.state["id"]] = draft


def show_session(session_id):
    from .editor_types import require_chat_draft_access, write_chat_draft
    require_chat_draft_access()
    # Collection.create already records the new active ID; the displayed view
    # still belongs to the previous controller until this transition finishes.
    old = _controller or get_controller()
    from .tool_finalization import save_observed_state
    remember_draft(old)
    save_observed_state(old, leave=True)  # The chat left is one base line again, readable by any build.
    _sessions.update(old.state)
    _sessions.activate(session_id)
    controller = get_controller()
    remember_preferred_mode(controller.state["provider"])
    draft = _drafts.get(session_id, ("", 0))
    for area, space in console_spaces():
        write_chat_draft(space, draft)
        console._versions.pop(area.session_uid, None)
        area.tag_redraw()
    return controller


def create_session(mode=None, connection_id=None):
    from .editor_types import require_chat_draft_access
    require_chat_draft_access()
    current = get_controller()
    # New chats inherit a conversation's choice, not a globally exclusive account.
    identity = connection_id or (current.selection_connection_id if mode is None else None)
    record = find_connection(identity)
    if mode is None and not connection_id and (not record or not connection_ready(record)):
        record = next(iter(ready_connections()), None)
    if record:
        mode, connection_id = record["mode"], record["id"]
    mode = mode or (preferences().provider if preferences() else current.state["provider"])
    identity = _sessions.create(mode)
    controller = show_session(identity)
    controller.state["connection_id"] = connection_id
    controller.api_key = _memory_keys.get(connection_id, "")
    if record and connection_ready(record):   # Its models with it: a new chat never asks for one its connection has.
        offered = catalogs().entries.get(record["id"])
        new_chat_model.apply_new_chat(getattr(getattr(controller, "store", None), "directory", None), current, controller, record, offered)
        chat_start_states.bind_models(controller, connection_settings(record["mode"], record=record), offered)
    controller.save()
    return controller


def connection_settings(mode, prefs=None, record=None):
    prefs = prefs or preferences()
    # The executables chosen in Preferences go to the launches by ``cli_runtime.choose``, never in settings, which a
    # chat keeps for its lifetime (where a script could change them in place).
    from . import cli_runtime
    acp_harness_ui.choose_paths(cli_runtime, prefs)
    settings = {
        "model": (prefs.claude_model if mode.startswith("claude_") else prefs.codex_model) if prefs and not custom_provider(mode) else "",
        "reuse_codex_login": prefs.reuse_codex_login if prefs else True,
        "reasoning": prefs.reasoning if prefs else "low", "extended_context_1m": False,
        "auth_directory": connection_directory(),
    }
    if mode == "opencode":
        settings.update(model="", opencode_agent=getattr(prefs, "opencode_agent", "build"))
    elif mode in ("deepseek_harness", "qwen_code", "minimax_code", "kimi_code"):
        settings.update(model="")
    if record:
        settings.update(reuse_codex_login=record["reuse_native"], extended_context_1m=record.get("extended_context_1m") is True, connection_id=None if record["reuse_native"] else record["id"], record=record, model=migrate_model(record.get("model") or "", record["mode"]), native_profile=record.get("native_profile"))
    return settings


def connection_available(controller=None):   # The shown chat, or an explicit background/held chat.
    controller = controller or get_controller()
    mode = controller.selection_provider
    pending = controller.selection_connection_id != controller.state.get("connection_id")
    if controller.connection_error and not pending:
        return False
    if controller.selection_connection_id and not connection_record(controller):
        return False
    if controller.provider is not None and not pending and gemini_subscription.usable(mode):
        return True
    record = connection_record(controller) or native_suggestions.adoptable_connection(connections(), mode)
    if record:
        return connection_ready(record)
    # A detected default sign-in is only a suggestion: a chat without a connection never runs on it.
    return mode_key_usable(mode, _memory_keys)   # A mode's own key, while the policy allows personal ones.


def prepare_controller(controller=None):   # An app's External conversation (external_agent): no brief.
    prefs = preferences()
    controller = controller or get_controller()
    controller.set_document(document_key())   # A request to a chat whose scene is not shown: document_scene.refuse.
    document_identity.remember(controller, sys.modules[__name__])   # The file it works on, for a relaunch.
    from .memory_project_ui import bind_current
    bind_current(sys.modules[__name__], controller)
    from .project_rules_host import apply as apply_rules
    apply_rules(sys.modules[__name__], controller)   # The person's standing rules, read as this request starts.
    controller.apply_next_connection()
    mode = prefs.provider if prefs else "codex_subscription"
    record = connection_record(controller)
    if controller.selection_connection_id and record is None:
        raise RuntimeError(Text(n_("The saved connection is unavailable. Open AI Providers to choose a connection.")))
    if record:
        mode = record["mode"]
    else:
        active = native_suggestions.adoptable_connection(connections(), mode)
        if active:
            record = active
            # Legacy unbound chats acquire a connection without losing history.
            controller.remember_runtime()
            previous = controller.state["runtime_sessions"].pop(mode, None)
            if previous:
                controller.state["runtime_sessions"][active["id"]] = previous
        elif not mode_key_usable(mode, _memory_keys):   # A personal key: the policy refuses it as a connection.
            # Never fall back to the computer's default native sign-in; the person adds a connection first.
            if not ready_connections():
                controller.setup_required = True
            raise RuntimeError(Text(n_("This chat has no connection. Connect Claude or ChatGPT in the chat, "
                                       "or choose a model from a connected account.")))
    controller.context_rebase_tokens = int(getattr(prefs, "context_rebase_tokens", 0) or 0) if prefs else 0
    controller.helper_consent = bool(getattr(prefs, "helper_standing_consent", False)) if prefs else False
    controller.select(mode, connection_settings(mode, prefs, record),
                      _memory_keys.get(record["id"] if record else mode, ""),
                      record["id"] if record else None,
                      catalogs().entries.get(record["id"]) if record else None)
    project_folder_ui.bind_workspace(controller, prefs)
    refresh_connected_models()
    controller.collaborators = [{"connection_id": r["id"], "name": r["name"], "provider": r["mode"],
        "billing": {"API billing": "API account"}.get(billing_label(r["mode"]), billing_label(r["mode"])),
        "models": {m["id"]: m["name"] for m in catalogs().entries.get(r["id"], [])}}  # {id: name}: compact JSON (context_ledger).
        for r in ready_connections() if catalogs().entries.get(r["id"]) and collaborators_allowed()]


prepare_controller = grant_guard.entry(prepare_controller)


def draw_ai_providers(layout, context):
    from . import providers_page_host  # The canvas page (providers_page_*.py); the rest is its fallback.
    if providers_page_host.draw_panel(layout, context):
        return
    prefs, header = preferences(), layout.row()
    header.label(text="AI Providers")
    team_account_ui.draw_new_connection(header)
    if prefs is None:
        layout.operator("preferences.addon_enable", text="Enable Agent Chat").module = "angelo_agent"
        return
    from . import version_carry_over
    for title, notice in version_carry_over.attention_notices():
        (box := layout.box()).label(text=title, icon='ERROR')
        for line in text_layout.label_rows(shown(notice)):   # A Text keeps its fields.
            box.label(text=line, translate=False)
    store = connections()
    for problem in saved_keys_ui.notices():
        layout.label(text=shown(problem), icon='ERROR', translate=False)
    if agent_runtime.override() is not None:  # Which Codex runs, when the environment chose it (agent_runtime).
        layout.label(text=iface_("Agent runtime override: ANGELO_AGENT_RUNTIME={value}", value=agent_runtime.override()), icon='INFO', translate=False)
    personal = team_account_ui.draw(layout, sys.modules[__name__])  # False: only team connections may be used now.
    for group, title, description in GROUPS if personal else ():
        layout.separator()
        (row := layout.row()).label(text=iface_(title), translate=False)
        row.operator("angelo.new_connection", text="Add connection", icon='ADD').group = group
        layout.label(text="All connected accounts are options in chat and as collaborators." if group == CODING else "Image, 3D and video providers used by Media Studio and Generation Flows")
        if group == CODING and prefs is not None:
            layout.prop(prefs, "helper_standing_consent")
        if group == CODING:
            draw_native_suggestions(layout, store)
            layout.operator("angelo.connect_opencode", text="Connect OpenCode")
            acp_harness_ui.draw_connect_buttons(layout)
        from .providers_page_model import visible_records   # The feed's rule, as on the canvas.
        records = [r for r in visible_records(sys.modules[__name__], store) if spec_for(r["mode"])["group"] == group]
        if not records:
            layout.label(text="No connections yet.")
        for record in records:
            box = layout.box()
            row = box.row()
            row.label(text=record["name"], icon='KEY_HLT' if uses_key(record["mode"]) else 'USER')
            if connection_ready(record):
                row.label(text="Available in chat" if group == CODING else ("Connected (MCP)" if is_mcp(record["mode"]) else "Key verified"), icon='CHECKMARK')
            if not spec_for(record["mode"]).get("connect_only"):   # A Connect-only subscription has no form to edit.
                (edit := row.operator("angelo.new_connection", text="", icon='GREASEPENCIL')).connection_id, edit.group = record["id"], group
            row.operator("angelo.connection_menu", text="", icon='DOWNARROW_HLT').connection_id = record["id"]
            method = (n_("OpenCode account") if record["mode"] == "opencode" else
                      n_("Local CLI account") if record["method"] == "LOCAL" else
                      n_("Subscription") if record["method"] == "SUBSCRIPTION" else n_("API key"))
            box.label(text=iface_("{provider} · {method} · {status}", provider=PROVIDER_NAMES[record["provider"]], method=iface_(method), status=shown(connection_status(record))), translate=False)
            terms = plan_terms(record["mode"])
            if terms:
                box.label(text=terms["note"], icon='INFO')
            storage = saved_keys_ui.storage_label(record, bool(_memory_keys.get(record["id"])))
            if storage:
                box.label(text=shown(storage), translate=False)
            result = _api_connections.results.get(record["id"])
            if result and result.balance is not None:
                box.label(text=iface_("API credits available: {balance}", balance=format(result.balance, "g")), translate=False)
    layout.separator()
    draw_always_allow(layout, prefs)  # Outside the connection groups: a team-only organization still sees it.
    if prefs is not None:
        rna_guard_prefs.draw_preferences(layout, prefs)
    agent_changes_forget.draw_preferences(layout)
    project_folder_ui.draw_preferences(layout, prefs)
    from . import studio
    studio.draw_enhancer_settings(layout)
    layout.separator()
    from . import external_host
    external_host.draw_preferences(layout, prefs)
    from . import fab_ui
    fab_ui.draw_preferences(layout, prefs)


def draw_native_suggestions(layout, store):
    """Offer each detected default sign-in. The person confirms the prefilled form."""
    for suggestion in native_suggestions.suggestions(store, _authentication.status):
        box = layout.box()
        box.label(text=suggestion["title"], icon='INFO')
        box.label(text=native_suggestions.SUGGESTION_NOTE)
        row = box.row()
        form = row.operator("angelo.new_connection", text="Add connection", icon='ADD')
        for name, value in native_suggestions.form_properties(suggestion["mode"]).items():
            setattr(form, name, value)
        row.operator("angelo.dismiss_native_suggestion", text="Dismiss").mode = suggestion["mode"]


class ANGELO_Preferences(fab_preferences.FabPreferences, job_desktop_prefs.JobDesktopPreferences, parallel_setting.ParallelPreferences,
                         camera_preview_setting.CameraPreviewPreferences, strict_protection.StrictProtectionPreferences,
                         rna_guard_prefs.RnaGuardPreferences, AddonPreferences):
    bl_idname = __package__
    provider: EnumProperty(name="Connection", items=PROVIDERS, default="codex_subscription")
    codex_model: StringProperty(name="Codex model", default="")
    claude_model: StringProperty(name="Claude model", default="")
    reasoning: EnumProperty(name="Reasoning", items=[("low", "Low — responsive edits", ""), ("medium", "Medium", ""), ("high", "High — complex planning", "")], default="low")
    # Settings that widen take a change only from the person (grant_guard.setting: the Preferences editor, Angelo's own
    # click paths, never a script, an add-on or a keymap entry, never in background); narrowing is always taken.
    codex_path: StringProperty(name="Codex executable", subtype="FILE_PATH", update=grant_guard.setting("codex_path"))
    opencode_path: StringProperty(name="OpenCode executable", subtype="FILE_PATH", update=grant_guard.setting("opencode_path"))
    opencode_agent: StringProperty(name="OpenCode agent", default="build", update=grant_guard.setting("opencode_agent"))
    deepseek_harness_path: StringProperty(name="DeepSeek Harness executable", subtype="FILE_PATH", update=grant_guard.setting("deepseek_harness_path"))
    qwen_code_path: StringProperty(name="Qwen Code executable", subtype="FILE_PATH", update=grant_guard.setting("qwen_code_path"))
    minimax_code_path: StringProperty(name="MiniMax Code executable", subtype="FILE_PATH", update=grant_guard.setting("minimax_code_path"))
    kimi_code_path: StringProperty(name="Kimi Code executable", subtype="FILE_PATH", update=grant_guard.setting("kimi_code_path"))
    claude_path: StringProperty(name="Claude Code executable", subtype="FILE_PATH", update=grant_guard.setting("claude_path"))
    unreal_executable_path: StringProperty(name="Unreal Engine 5.9 executable", subtype="FILE_PATH", default="", update=grant_guard.setting("unreal_executable_path"))
    unreal_project_path: StringProperty(name="Unreal project (.uproject)", subtype="FILE_PATH", default="", update=grant_guard.setting("unreal_project_path"))
    default_project_folder: StringProperty(name="Default project folder", subtype="DIR_PATH", default="", update=grant_guard.setting("default_project_folder"), description="Default folder where Angelo saves renders, exports and files for new unsaved scenes")
    reuse_codex_login: BoolProperty(name="Use existing native Codex sign-in", default=True, update=grant_guard.setting("reuse_codex_login"), description="Use your CLI's existing login; configuration overrides are process-local. API-key mode always uses its own profile")
    allow_local_cli: BoolProperty(name="Allow apps on this computer to reach Angelo", default=False, update=grant_guard.setting("allow_local_cli"), description="Let AI apps and coding agents on this computer, running as you, use Angelo through its MCP server and `angelo` CLI; edits wait for your approval. Off by default")
    helper_standing_consent: BoolProperty(name="Run fast helper models without asking", default=True, update=grant_guard.setting("helper_standing_consent"), description="Let the agent consult a fast model (for example Claude Haiku) on the same connection without an approval click. Each consultation is still shown in the chat and recorded with its usage; other accounts or providers always ask")
    always_allow_scripts: BoolProperty(name="Always allow scripts", get=always_allow_get, set=always_allow_set, description=" ".join(("In chats set to Auto, connected apps' chats included, run Angelo's agent's Python scripts without asking (never code an app sends itself).", script_access.SENTENCE, "Ask before changes still asks; Read only still refuses")))
    experimental_voice: BoolProperty(name="Experimental voice", default=False, description="Show the microphone in the chat (macOS, Windows, Linux). Needs a ChatGPT (Codex) connection and ffmpeg/ffplay or optional sounddevice")
    context_rebase_tokens: IntProperty(name="Refresh Claude context at (tokens)", default=0, min=0, max=1000000, description="When a Claude chat's measured prompt reaches this size, its next message starts a fresh model session seeded from the chat's task memory, requests, recent results and open previews. 0 turns this off")

    def draw(self, context):
        self.layout.label(text="Connections are in Preferences > AI Providers.")
        self.layout.prop(self, "helper_standing_consent")
        draw_always_allow(self.layout, self)
        rna_guard_prefs.draw_preferences(self.layout, self)
        agent_changes_forget.draw_preferences(self.layout)
        draw_platform_preference(self.layout, self, "experimental_voice")
        self.layout.operator("angelo.settings", text="Open AI Providers", icon='PREFERENCES')


# Every preference's definition as imported, written anew before each registration (preference_definitions: a
# script's in-place change of a definition never reaches a later register_class).
fresh_preference_definitions = preference_definitions.keep(ANGELO_Preferences)
NOT_ON_THIS_SYSTEM = n_("Coming to this system in a later update.")


def draw_platform_preference(layout, owner, name):
    """Preference ``name``, disabled with the reason where its feature isn't built for this system (platform_features)."""
    from . import platform_features
    if platform_features.preference_supported(name):
        layout.prop(owner, name)
        return
    column = layout.column(align=True)
    column.enabled = False
    column.prop(owner, name)
    column.label(text=iface_(NOT_ON_THIS_SYSTEM), translate=False, icon='INFO')


def new_connection_providers(self, context):
    return provider_choice_items(self.group)   # Live: availability can change while the app runs.


def connection_in_use(identity):
    from . import studio
    return studio.connection_in_use(identity) or any((c.busy and c.state.get("connection_id") == identity)
               or any(job.connection_id == identity for job in c.delegate_jobs.values()) for c in _controllers.values())


def replace_connection_key(record, secret, check=True):   # check=False: dependents get the key, unchecked.
    identity, mode = record["id"], record.get("mode")
    if connection_in_use(identity) or shared_keys_ui.in_use(identity):
        raise RuntimeError(Text(n_("Stop this connection's active turns before replacing its API key")))
    secret = clean_key(secret, mode=mode) if mode else clean_key(secret)
    for controller in _controllers.values():
        controller.invalidate_runtime(identity)
        if controller.state.get("connection_id") == identity:
            if controller.provider:
                threading.Thread(target=controller.provider.close, daemon=True).start()
            controller.provider, controller.api_key, controller.models = None, secret, []
    catalogs().invalidate(identity)
    _api_connections.invalidate(identity)
    _memory_keys[identity] = secret
    if mode and "connection_form" in globals():
        connection_form.set_memory_route(identity, mode, record=record)
    runtime_bindings.retire_connection(identity)   # Its children end whichever chats are open (worker chats' too).
    shared_keys_ui.share(identity, check=check)   # Connections that use this key (shared_keys) get the new one too.


def remember_saved_key(record, remember, new_key, existing):
    """Apply the form's Remember choice (Keychain, Credential Manager or keyring) to the key now in memory.

    A new key is saved (created or replaced) when remembered; otherwise an
    existing connection's saved key is deleted so an older key cannot return
    after a restart. With no new key, the choice applies to the current key.
    """
    identity, stored = record["id"], saved_keys_ui.is_remembered(record["id"])
    if remember and _memory_keys.get(identity) and (new_key or stored is not True):
        saved_keys_ui.remember(record, _memory_keys[identity])
    elif not remember and existing and (new_key or stored is not False):
        saved_keys_ui.forget(identity)
    elif not remember:
        saved_keys_ui.mark_memory_only(identity)


class ANGELO_OT_new_connection(Operator):
    bl_idname = "angelo.new_connection"
    bl_label = "New AI Connection"
    connection_id: StringProperty(options={'SKIP_SAVE'})
    group: EnumProperty(name="Connection group", items=GROUPS, default=CODING, update=connection_form.new_connection_group_changed)
    provider: EnumProperty(name="Provider", items=new_connection_providers, update=connection_form.new_connection_provider_changed)
    method: EnumProperty(name="Connect with", items=[("SUBSCRIPTION", "Subscription", "Sign in through the provider"), ("API_KEY", "API key", "Use your own API key")], default="SUBSCRIPTION", update=connection_form.new_connection_method_changed)
    region: EnumProperty(name="Region", items=connection_form.alibaba_region_items, options={'SKIP_SAVE'}, update=connection_form.new_connection_workspace_changed)
    workspace_id: StringProperty(name="Workspace ID", description="Alibaba Cloud Model Studio workspace ID (for example llm-xxxxxxxx)", options={'SKIP_SAVE'}, update=connection_form.new_connection_workspace_changed)
    connection_name: StringProperty(name="Name", description="Optional name for this connection", options={'SKIP_SAVE'})
    api_key: StringProperty(name="API key", subtype='PASSWORD', options={'SKIP_SAVE'}, update=connection_form.new_connection_api_key_changed)
    api_secret: StringProperty(name="API secret", subtype='PASSWORD', options={'SKIP_SAVE'}, update=connection_form.new_connection_api_key_changed)
    key_source: EnumProperty(name="API key from", items=shared_keys_ui.key_source_items, options={'SKIP_SAVE'}, update=connection_form.new_connection_key_source_changed, description="One API key can serve several connections of the same account")
    remember_key: BoolProperty(name=saved_keys_ui.TEXT.remember, default=True, options={'SKIP_SAVE'}, description=saved_keys_ui.TEXT.remember_description)
    advanced: BoolProperty(name="Advanced", default=False, options={'SKIP_SAVE'})
    model: StringProperty(name="Model", options={'SKIP_SAVE'})
    runtime_path: StringProperty(name="Executable", subtype='FILE_PATH', options={'SKIP_SAVE'})
    reuse_existing: BoolProperty(name="Use existing sign-in on this computer", default=True, options={'SKIP_SAVE'})
    extended_context_1m: BoolProperty(name="1M extended context", default=False, options={'SKIP_SAVE'}, description="Use the full 1M context window instead of the default 400K efficiency cap (Claude & Codex)")

    def consent_target(self, context):
        """The connection record it completes, read again at the confirm (a removed or changed one is not what the dialog showed)."""
        record = connections().records.get(self.connection_id) if self.connection_id else None
        return [record.get("mode"), record.get("provider"), record.get("method")] if record else None

    def invoke(self, context, event):
        connection_form.clear_form_binding(self)
        record = connections().records.get(self.connection_id)
        if record:
            self.group = spec_for(record["mode"])["group"]
            self.provider, self.method = record["provider"], record["method"]
            self.connection_name, self.model = record["name"], record.get("model") or ""
            self.workspace_id, self.region = record.get("workspace_id") or "", record.get("region") or "ap-southeast-1"
            self.remember_key = saved_keys_ui.is_remembered(record["id"]) is not False
        self.extended_context_1m = (record.get("extended_context_1m") is True) if record else False
        choice = shared_keys_ui.initial_choice(record)
        if choice != shared_keys_ui.NEW:
            self.key_source = choice
        return context.window_manager.invoke_props_dialog(self, width=480, title=iface_("Edit connection") if record else iface_("New connection"), confirm_text=iface_("Save") if record else iface_("Connect"))

    def cancel(self, context):
        connection_form.cancel_new_connection(self)

    def draw(self, context):
        layout = self.layout
        layout.use_property_split = True
        layout.use_property_decorate = False
        identity = layout.column()
        identity.enabled = not bool(self.connection_id)
        identity.prop(self, "group")
        identity.prop(self, "provider")
        supported = methods(self.group, self.provider)
        if len(supported) > 1:
            identity.prop(self, "method")
        else:
            paragraph(identity, iface_("Connect with your own API key"), 420)
        layout.prop(self, "connection_name", text="Name (optional)")
        method = self.method if len(supported) > 1 else supported[0]
        mode = MODE_BY_CONNECTION[(self.group, self.provider, method)]
        if uses_key(mode):
            if method == "API_KEY" and shared_keys_ui.offers_choice(self, mode):
                layout.prop(self, "key_source")
            if method == "API_KEY" and shared_keys_ui.chosen_source(self, mode):
                paragraph(layout, iface_("Both connections use one key and one bill; replacing the key there changes it here too."), 420)
            else:
                connection_form.draw_key_fields(self, layout, mode)
                terms = plan_terms(mode)
                paragraph(layout, iface_("Leave the key blank to keep the current credential.") if self.connection_id else iface_(terms["note"]) if terms else iface_("API usage is billed to your API account."), 420)
                if mode == "codex_api":
                    paragraph(layout, iface_("The Codex CLI stores this key in its own OS keyring."), 420)
                elif saved_keys_ui.available():
                    layout.prop(self, "remember_key")
                    paragraph(layout, iface_("On: saved in {location} for this profile.", location=shown(saved_keys_ui.store_text().location)), 420)
                    paragraph(layout, iface_("Off: memory only; enter it again after restarting."), 420)
                else:
                    paragraph(layout, shown(saved_keys_ui.unavailable_reason()), 420)
                connection_form.draw_provider_extras(self, identity, layout, mode, paragraph)
        elif is_mcp(mode):
            paragraph(layout, mcp_sessions.sheet_subscription_note(mode, bool(self.connection_id)), 420)
        else:
            service = "ChatGPT" if self.provider == "OPENAI" else "Claude"
            if not self.connection_id and _authentication.status.get(mode, "").startswith("Connected to "):
                layout.prop(self, "reuse_existing")
            paragraph(layout, (iface_("Connect uses your existing native sign-in.") if self.reuse_existing and _authentication.status.get(mode, "").startswith("Connected to ") else iface_("Connect opens {service} sign-in in your browser.", service=service)) if not self.connection_id else iface_("Your subscription sign-in stays with its official runtime."), 420)
        if self.group == CODING:
            layout.separator()
            layout.prop(self, "advanced", text="Advanced", emboss=False, icon='TRIA_DOWN' if self.advanced else 'TRIA_RIGHT')
        if self.advanced and self.group == CODING:
            layout.prop(self, "model")
            layout.label(text="Blank uses the runtime's default model.")
            layout.prop(self, "extended_context_1m")
            if not (runtime_kind(mode) == "codex" and agent_runtime.present()):
                layout.prop(self, "runtime_path")  # Angelo's agent runtime runs every Codex connection.

    def execute(self, context):
        bound, secret, self.api_key = connection_form.take_form_secret(self)
        if refused := report_refusal(self):
            return refused
        record = connections().records.get(self.connection_id)
        if self.connection_id and not record:
            self.report({'ERROR'}, rpt_("This connection was removed; open a new connection form"))
            return {'CANCELLED'}
        if record:
            self.group, self.provider, self.method = spec_for(record["mode"])["group"], record["provider"], record["method"]
        supported = methods(self.group, self.provider)
        if not supported or (record and spec_for(record["mode"]).get("connect_only")):   # No form edits these.
            self.report({'ERROR'}, rpt_("Choose a provider available in this connection group"))
            return {'CANCELLED'}
        self.method = self.method if self.method in supported else supported[0]
        mode = MODE_BY_CONNECTION[(self.group, self.provider, self.method)]
        key_mode = uses_key(mode)
        source = shared_keys_ui.chosen_source(self, mode) if self.method == "API_KEY" else None
        if source or not key_mode:
            secret = ""   # The key field is hidden while another connection's key or a native sign-in is chosen.
        elif key_mode and not secret and (not record or record.get("key_from")):
            self.report({'ERROR'}, rpt_("Enter an API key to create this connection") if not record else rpt_("Enter an API key for this connection, or choose a connection whose key it uses"))
            return {'CANCELLED'}
        if secret:
            try:
                ws, reg = (record.get("workspace_id") or "", record.get("region") or "") if record else (getattr(self, "workspace_id", ""), getattr(self, "region", ""))
                secret = connection_form.enforce_form_key(mode, secret, bound, workspace_id=ws, region=reg)
                if record and connection_in_use(record["id"]):
                    raise RuntimeError(Text(n_("Stop this connection's active turns before replacing its API key")))
            except (ValueError, RuntimeError) as error:
                self.report({'ERROR'}, error_message(error))
                return {'CANCELLED'}
        try:
            if record:
                connection_form.update_record_fields(self, record, migrate_model, CODING)
                connections().save()
            else:
                record = connections().add(**connection_form.new_record_kwargs(self, mode, _authentication.status, is_native_signin))
        except ValueError as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        if self.runtime_path and preferences() and is_coding(record) and runtime_kind(record["mode"]) in ("codex", "claude"):
            setattr(preferences(), "codex_path" if runtime_kind(record["mode"]) == "codex" else "claude_path", self.runtime_path)
        mode = record["mode"]
        try:
            if self.method == "API_KEY" and source:
                if connection_in_use(record["id"]):
                    raise RuntimeError(Text(n_("Stop this connection's active turns before replacing its API key")))
                shared_keys_ui.link(record, source)
                preferences_ui.redraw()
                return {'FINISHED'}
            if self.method == "API_KEY" and secret and record.get("key_from"):
                shared_keys_ui.unlink(record)   # A key of its own replaces the shared one.
            if key_mode:
                if secret:
                    replace_connection_key(record, secret)
                if saved_keys_ui.uses_saved_key(record):
                    remember_saved_key(record, self.remember_key, bool(secret), bool(self.connection_id))
                if mode in HTTP_MODES and _memory_keys.get(record["id"]):
                    _api_connections.start(record, _memory_keys[record["id"]])
                if secret and mode == "codex_api":
                    _authentication.start(mode, connection_settings(mode, record=record), state_directory(), login=True, identity=record["id"], api_key=secret)
            elif not self.connection_id and not record["reuse_native"]:
                _authentication.start(mode, connection_settings(mode, record=record), state_directory(), login=True, identity=record["id"])
        except Exception as error:
            _authentication.status[record["id"]] = Text(n_("Not connected"))
            self.report({'ERROR'}, error_message(error))
        preferences_ui.redraw()
        return {'FINISHED'}


class ANGELO_OT_connection_use(Operator):
    bl_idname = "angelo.connection_use"
    bl_label = "Use Connection for This Chat"
    connection_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        try:
            choose_model_connection(get_controller(), self.connection_id)
            preferences_ui.redraw()
        except (RuntimeError, ValueError) as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_connection_menu(Operator):
    bl_idname = "angelo.connection_menu"
    bl_label = "Connection Actions"
    connection_id: StringProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        record = connections().records.get(self.connection_id)
        if not record:
            return {'CANCELLED'}
        def draw(menu, context):
            identity = record["mode"] if record["reuse_native"] else record["id"]
            if identity in _authentication.running:
                menu.layout.operator("angelo.cancel_signin", text="Cancel connection").mode = identity
            elif is_native_signin(record["mode"]):
                menu.layout.operator("angelo.connection_signin", text="Reconnect").connection_id = record["id"]
            if saved_keys_ui.can_load(record, bool(_memory_keys.get(record["id"]))):
                menu.layout.operator("angelo.connection_load_key", text=iface_(saved_keys_ui.store_text().load_label), translate=False).connection_id = record["id"]
            menu.layout.operator("angelo.connection_check", text="Refresh status").connection_id = record["id"]
            menu.layout.separator()
            menu.layout.operator("angelo.connection_remove", icon='X').connection_id = record["id"]
        context.window_manager.popup_menu(draw, title=record["name"])  # i18n: the connection's own name
        return {'FINISHED'}


class ANGELO_OT_connection_check(Operator):
    bl_idname = "angelo.connection_check"
    bl_label = "Check Connection"
    connection_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        record = connections().records.get(self.connection_id)
        if not record:
            return {'CANCELLED'}
        if record["mode"] in HTTP_MODES:
            try:
                _api_connections.start(record, connection_form.bound_memory_key(record, _memory_keys))
            except (RuntimeError, ValueError) as error:
                self.report({'WARNING'}, error_message(error))
            preferences_ui.redraw()
            return {'FINISHED'}
        if record["mode"] == "claude_api":
            preferences_ui.redraw()
            return {'FINISHED'}
        identity = record["mode"] if record["reuse_native"] else record["id"]
        try:
            _authentication.start(record["mode"], connection_settings(record["mode"], record=record), state_directory(), identity=identity)
        except RuntimeError as error:
            self.report({'WARNING'}, error_message(error))
        preferences_ui.redraw()
        return {'FINISHED'}


class ANGELO_OT_connection_load_key(Operator):
    bl_idname = "angelo.connection_load_key"
    bl_label = saved_keys_ui.TEXT.load_label
    bl_description = saved_keys_ui.TEXT.load_description
    connection_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        record = connections().records.get(self.connection_id)
        if not record:
            return {'CANCELLED'}
        try:
            # The one saved-key call allowed to show an OS prompt: the person asked for it.
            saved_keys_ui.load(record, interactive=True)
        except (RuntimeError, ValueError) as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        preferences_ui.redraw()
        return {'FINISHED'}


class ANGELO_OT_connection_signin(Operator):
    bl_idname = "angelo.connection_signin"
    bl_label = "Reconnect Subscription"
    connection_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        record = connections().records.get(self.connection_id)
        if not record or not is_native_signin(record["mode"]):
            return {'CANCELLED'}
        if refused := report_refusal(self): return refused
        if connection_in_use(self.connection_id):
            self.report({'ERROR'}, rpt_("Stop this connection's active turns before reconnecting")); return {'CANCELLED'}
        identity = record["mode"] if record["reuse_native"] else record["id"]
        try:
            _authentication.start(record["mode"], connection_settings(record["mode"], record=record), state_directory(), login=True, identity=identity)
        except Exception as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        preferences_ui.redraw()
        return {'FINISHED'}


class ANGELO_OT_dismiss_native_suggestion(Operator):
    bl_idname = "angelo.dismiss_native_suggestion"
    bl_label = "Dismiss Suggested Sign-In"
    bl_description = ("Stop suggesting this sign-in. You can still add it with Add connection; "
                      "the provider account stays signed in")
    mode: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        if self.mode not in native_suggestions.DISMISSIBLE:
            self.report({'ERROR'}, rpt_("Only a suggested native sign-in can be dismissed"))
            return {'CANCELLED'}
        connections().dismiss_native(self.mode)
        preferences_ui.redraw()
        return {'FINISHED'}


class ANGELO_OT_connection_remove(Operator):
    bl_idname = "angelo.connection_remove"
    bl_label = "Remove Connection"
    bl_description = saved_keys_ui.TEXT.remove_description
    connection_id: StringProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        return context.window_manager.invoke_confirm(self, event)

    def execute(self, context):
        record = connections().records.get(self.connection_id)
        catalogs().invalidate(self.connection_id)
        try:   # Saved first: a refused save (its file held open) leaves it, its sign-in, chats and key as they were.
            connections().remove(self.connection_id)
        except OSError:   # ConnectionStore.save says why.
            return self.report({'ERROR'}, rpt_("The connection was not saved")) or {'CANCELLED'}
        if record:
            _authentication.cancel(record["mode"] if record["reuse_native"] else record["id"])
        if shared_keys_ui.strand(self.connection_id):   # Connections that used its key need one of their own now.
            try:
                connections().save()
            except OSError:   # A link to a removed connection reads as no link (shared_keys.source_of) anyway.
                pass
        _api_connections.invalidate(self.connection_id)
        for controller in _controllers.values():
            controller.invalidate_runtime(self.connection_id)
            if controller.state.get("connection_id") == self.connection_id:
                controller.stop()
                if controller.provider:
                    threading.Thread(target=controller.provider.close, daemon=True).start()
                controller.provider, controller.api_key, controller.connection_error = None, "", True
        _memory_keys.pop(self.connection_id, None)
        if "connection_form" in globals():
            connection_form.drop_memory_route(self.connection_id)
        if record and saved_keys_ui.uses_saved_key(record):
            saved_keys_ui.forget(self.connection_id)
        runtime_bindings.retire_connection(self.connection_id)   # Every worker's children of it end, a closed chat's too.
        if record and record["mode"] == gemini_subscription.MODE:
            antigravity_signin.sign_out_later(connection_settings(record["mode"], record=record))
        elif record and is_mcp(record["mode"]): mcp_sessions.forget(record["id"], connection_directory())
        worker_consent_lead.changed()   # Its hosted chats' consent ends with the key.
        preferences_ui.redraw()
        return {'FINISHED'}


class ANGELO_OT_settings(Operator):
    bl_idname = "angelo.settings"
    bl_label = "Angelo Connection Settings"
    bl_description = "Connection setup lives here, not in the chat editor"

    def invoke(self, context, event):
        return self.execute(context)

    def execute(self, context):
        try:
            preferences_ui.select()
            bpy.ops.screen.userpref_show('INVOKE_DEFAULT')
            preferences_ui.redraw()
        except Exception as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_api_key(Operator):
    bl_idname = "angelo.api_key"
    bl_label = "Enter API Key"
    key: StringProperty(name="API key", subtype="PASSWORD", options={'SKIP_SAVE'}, update=connection_form.api_key_changed)
    mode: StringProperty(options={'SKIP_SAVE'}, update=connection_form.api_key_mode_changed)

    def consent_target(self, context):
        """The connection the key goes to when its form names none: the selected provider."""
        return getattr(preferences(), "provider", None)

    def invoke(self, context, event):
        connection_form.api_key_bind_target(self, preferences())
        return context.window_manager.invoke_props_dialog(self, width=500)

    def cancel(self, context):
        connection_form.cancel_api_key(self)

    def draw(self, context):
        self.layout.prop(self, "key")
        paragraph(self.layout, iface_("Never paste keys into chat. This field is not saved in a blend file."), 440)

    def execute(self, context):
        prefs = preferences()
        mode = self.mode or (prefs.provider if prefs else "")
        bound, secret, self.key = connection_form.take_api_key(self)
        if refused := report_refusal(self):   # A mode's own key is a personal one (the one rule).
            return refused
        if not prefs or mode not in {"codex_api", "claude_api"} or get_controller().busy:
            self.report({'ERROR'}, rpt_("Select an API connection in Settings, with no active turn"))
            return {'CANCELLED'}
        try:
            secret = connection_form.enforce_api_key(mode, secret, bound)
        except ValueError as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        previous = _memory_keys.get(mode, "")
        _memory_keys[mode] = secret
        connection_form.set_memory_route(mode, mode if secret else None)
        if mode == prefs.provider:
            if previous != _memory_keys[mode]:
                get_controller().invalidate_runtime()
                runtime_bindings.end_mode_key(mode)   # Worker children on the mode's own key end now.
            prepare_controller()
        preferences_ui.redraw()
        return {'FINISHED'}


class ANGELO_OT_copy_login(Operator):
    bl_idname = "angelo.copy_login"
    bl_label = "Copy Native Sign-In Command"
    bl_description = "Use the provider's own CLI/browser login; no credentials are collected by this button"
    mode: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        prefs = preferences()
        if not prefs:
            return {'CANCELLED'}
        try:
            mode = self.mode or prefs.provider
            if mode not in {"codex_subscription", "claude_subscription"}:
                self.report({'INFO'}, rpt_("Use Enter API Key for the selected API connection"))
                return {'CANCELLED'}
            import shlex
            arguments, env = native_auth_command(mode, connection_settings(mode, prefs), get_controller().store.directory, login=True)
            command = shlex.join(arguments)
            if mode == "codex_subscription" and not prefs.reuse_codex_login:
                command = "CODEX_HOME=" + shlex.quote(env["CODEX_HOME"]) + " " + command  # i18n: shell command copied to the clipboard
            context.window_manager.clipboard = command
            self.report({'INFO'}, rpt_("Native sign-in command copied. Run it in Terminal, then return to chat."))
        except Exception as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_use_connection(Operator):
    bl_idname = "angelo.use_connection"
    bl_label = "Use AI Connection"
    mode: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        prefs = preferences()
        if not prefs or get_controller().busy:
            self.report({'ERROR'}, rpt_("Stop the current turn before changing its connection"))
            return {'CANCELLED'}
        prefs.provider = self.mode
        prepare_controller()
        preferences_ui.redraw()
        return {'FINISHED'}


class ANGELO_OT_native_signin(Operator):
    bl_idname = "angelo.native_signin"
    bl_label = "Native Subscription Sign-In"
    mode: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        if any(c.busy for c in _controllers.values()):
            self.report({'ERROR'}, document_scene.busy_message(_controllers.values(), rpt_, rpt_("Stop active turns before signing in")))
            return {'CANCELLED'}
        try:
            _authentication.start(self.mode, connection_settings(self.mode), get_controller().store.directory, login=True)
            preferences_ui.redraw()
        except Exception as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_check_signin(Operator):
    bl_idname = "angelo.check_signin"
    bl_label = "Check Native Sign-In"
    mode: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        try:
            _authentication.start(self.mode, connection_settings(self.mode), get_controller().store.directory)
            preferences_ui.redraw()
        except Exception as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_cancel_signin(Operator):
    bl_idname = "angelo.cancel_signin"
    bl_label = "Cancel Native Sign-In"
    mode: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        _authentication.cancel(self.mode)
        return {'FINISHED'}


def setup_chat_area(window, area):
    from .editor_types import select_console
    select_console(window, area, coding=True)
    area.spaces.active.font_size = 18
    area.spaces.active.prompt = "Ask > "
    region = next((r for r in area.regions if r.type == "WINDOW"), None)
    if region:
        with bpy.context.temp_override(window=window, area=area, region=region):
            if not area.spaces.active.history:
                bpy.ops.console.history_append(text="", current_character=0, remove_duplicates=True)
            console.render(bpy.context, force=True)
            chat_view.ensure_input(window, area)



# -- a dock that does not fit: try the other side, then a Layout tab -------------------------

_DOCK_RETRY_MESSAGES = (
    "Not enough space beside Properties for a separate chat column",
    "Angelo could not create the outer chat column",
)


def _dock_room_error(error):
    """Whether a failed dock was refused for its geometry (not for a closed window or changed draft)."""
    return isinstance(error, ValueError) or str(error).startswith(_DOCK_RETRY_MESSAGES)


def _layout_dock_workspace(window, tried):
    """The first untried Layout workspace with a 3D Viewport; None when there is none."""
    from . import director, studio_workspaces
    for workspace in bpy.data.workspaces:
        if workspace.session_uid == window.workspace.session_uid or not workspace.name.startswith("Layout"):
            continue
        if director.is_director_workspace(workspace) or studio_workspaces.tab_kind(workspace) is not None:
            continue
        if not any((workspace.session_uid, side) not in tried for side in ("LEFT", "RIGHT")):
            continue
        if any(area.type == "VIEW_3D" for screen in workspace.screens for area in live_windows.screen_areas(screen)):
            return workspace
    return None


def _schedule_chat_dock_retry(window_pointer, side, fallback, draft_override, on_complete, on_error, failed,
                             *, after=None):
    """Schedule the next fallback dock, once its window (and optional switched workspace) is ready."""
    from .input_policy import layout_blocking

    waiting = [0]

    def step(target):
        global _layout_timer
        if target is None:   # The live_windows.deferred wait gave up, or the window closed.
            _layout_timer = None
            failed(RuntimeError("The target Angelo window closed while chat was moving"), False)
            return None
        if after is not None and target.workspace.session_uid != after:
            waiting[0] += 1
            if waiting[0] <= 40:   # Let Blender apply the workspace switch on the event loop.
                return 0.05
            _layout_timer = None
            failed(RuntimeError("The workspace changed before the chat could open"), False)
            return None
        if layout_blocking(target):
            return 0.1
        _layout_timer = None
        try:
            request_chat_dock(target, side, draft_override=draft_override, on_complete=on_complete,
                              on_error=on_error, _fallback=fallback)
        except Exception as error:   # noqa: BLE001 - a fallback must not escape its timer
            failed(error, False)
        return None

    timer = live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_pointer), step,
                                  settle=True)
    _layout_timer = timer
    bpy.app.timers.register(timer, first_interval=0.05)
    return True


def _retry_chat_dock(error, window_pointer, side, fallback, draft_override, on_complete, on_error, failed):
    """Other side in this workspace at first; then an untried Layout workspace. True when scheduled."""
    if not _dock_room_error(error):
        return False
    window = live_windows.find(bpy.context.window_manager, live_windows.session(window_pointer), live=False)
    if window is None or window.workspace is None:
        return False
    tried = fallback.setdefault("tried", set())
    uid = window.workspace.session_uid
    tried.add((uid, side))
    other = "LEFT" if side == "RIGHT" else "RIGHT"
    if (uid, other) not in tried:
        return _schedule_chat_dock_retry(window_pointer, other, fallback, draft_override, on_complete, on_error, failed)
    workspace = _layout_dock_workspace(window, tried)
    if workspace is None:
        from . import director
        origin = bpy.data.workspaces.get(fallback.get("origin", ""))
        if origin is not None and origin != window.workspace and not director.is_director_workspace(origin):
            window.workspace = origin
        return False
    try:
        window.workspace = workspace
    except Exception:   # noqa: BLE001 - a workspace cannot be switched: report the original dock error
        return False
    return _schedule_chat_dock_retry(window_pointer, side, fallback, draft_override, on_complete, on_error, failed,
                                     after=workspace.session_uid)


def request_chat_dock(window, side, *, draft_override=None, on_complete=None, on_error=None, _fallback=None):
    """Defer layout changes so a menu handler never holds a deleted region."""
    global _main_window_uid, _layout_timer
    from .input_policy import layout_blocking
    if layout_blocking(window):
        raise RuntimeError(Text(n_("Finish or cancel the active tool before moving Coding Agent")))
    if _layout_timer is not None:
        raise RuntimeError(Text(n_("The chat dock is already moving")))
    if not any(a.type == "VIEW_3D" for a in live_windows.areas(window)):
        raise RuntimeError(Text(n_("Keep a 3D Viewport open before docking chat")))
    _main_window_uid = window_pointer = window.session_uid
    existing = next((a for a in live_windows.areas(window) if console.is_chat(a)), None)
    pointer = existing.session_uid if existing else None
    space = existing.spaces.active if existing else None
    draft = space.history[-1].body if space and space.history else ""
    cursor = space.history[-1].current_character if space and space.history else 0
    font = space.font_size if space else 18
    controller = get_controller()
    session_id = controller.state["id"]
    fallback = _fallback if _fallback is not None else {}
    fallback.setdefault("origin", window.workspace.name)
    fallback.setdefault("tried", set()).add((window.workspace.session_uid, side))
    if existing:
        rects = docking.rectangles(window)
        if not any(docking.is_edge_dock(rects, pointer, edge, docking.gap()) for edge in ("LEFT", "RIGHT")):
            # A native editor choice can occupy just the Properties/Outliner
            # slot, not a full-height dock. Restore its cached editor instead of
            # attempting destructive joins against mismatched neighboring rows.
            from .editor_types import restore_previous_editor
            restore_previous_editor(window, existing)
            _dock_widened.pop(pointer, None)
            pointer = None

    def failed(error, retry=True):
        global _layout_timer
        job.close()
        _layout_timer = None
        if retry and _retry_chat_dock(error, window_pointer, side, fallback,
                                      draft_override if draft_override is not None else (draft, cursor, font),
                                      on_complete, on_error, failed):
            return
        from . import chat_launcher
        chat_launcher.settled(window_pointer)   # The chat stays hidden: corner Angelo comes back now.
        if on_error:
            on_error(error)
        else:
            controller.emit("message", {"role": "error", **notice("Chat layout: {error}", error=str(error))})

    def advance(target):   # The live window (live_windows.deferred waits while it is between screens), or None: gone.
        global _layout_timer, _dock_area_uid, _dock_side
        if target is None:
            failed(RuntimeError("The target Angelo window closed while chat was moving"))  # i18n: English detail inside the stored Chat layout notice
            return None
        if draft_override is not None and get_controller().state["id"] != session_id:
            failed(RuntimeError("The conversation changed before the draft could return to its dock"))  # i18n: English detail inside the stored Chat layout notice
            return None
        if layout_blocking(target):
            return .1
        try:   # Never resumed once a load, a quit or unregister ended it (and released the layout: timer_jobs).
            return None if timer_jobs.aborted(job) else next(job)
        except StopIteration as finished:
            try:
                area_pointer, expanded = finished.value
                area = docking.area_for(target, area_pointer)
                active = get_controller()
                if draft_override is not None and active.state["id"] != session_id:
                    raise RuntimeError("The conversation changed before the draft could return to its dock")
                if draft_override is not None:
                    value, caret, size = draft_override() if callable(draft_override) else draft_override
                elif active.state["id"] == session_id:
                    value, caret, size = draft, cursor, font
                else:
                    value, caret = _drafts.get(active.state["id"], ("", 0))
                    size = font
                active.set_document(document_key())
                setup_chat_area(target, area)
                area.spaces.active.font_size = size
                area.spaces.active.history[-1].body = value
                area.spaces.active.history[-1].current_character = caret
                _drafts[active.state["id"]] = (value, caret)
                _dock_area_uid, _dock_side = area_pointer, side
                if pointer and pointer != area_pointer:
                    _dock_widened.pop(pointer, None)
                _dock_widened[area_pointer] = expanded
                from . import chat_paint   # Reported once the chat has drawn as the chat; the move holds till then.
                chat_paint.finish_dock(target, area, on_complete)
            except Exception as error:
                failed(error)
        except Exception as error:
            failed(error)
        return None

    _layout_timer = live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(window_pointer), advance)
    job = timer_jobs.track(docking.relocate_chat(window, side, pointer, _dock_widened.get(pointer, False)),
                           layout_hold.layout(_layout_timer))
    bpy.app.timers.register(_layout_timer, first_interval=0.05)


class ANGELO_OT_open_chat(Operator):
    bl_idname = "angelo.open_chat"
    bl_label = "Angelo Chat"
    bl_description = "Open a separate editor area; never overlay the viewport"
    side: EnumProperty(items=[("RIGHT", "Right", ""), ("LEFT", "Left", "")], default="RIGHT")

    def execute(self, context):
        from .chat_toggle import open_from_menu
        try:
            open_from_menu(context.window, self.side)
        except RuntimeError as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_dock_side(Operator):
    bl_idname = "angelo.dock_side"
    bl_label = "Move Chat"
    side: EnumProperty(items=[("RIGHT", "Right", ""), ("LEFT", "Left", "")], default="RIGHT")

    def execute(self, context):
        if not console.is_chat(context.area):
            return {'CANCELLED'}
        if context.window != main_window():
            self.report({'INFO'}, rpt_("Return chat to its dock before changing sides"))
            return {'CANCELLED'}
        try:
            request_chat_dock(context.window, self.side)
        except RuntimeError as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_pop_out(Operator):
    bl_idname = "angelo.pop_out"
    bl_label = "Pop Out Chat"
    bl_description = "Move chat into a normal movable, resizable operating-system window"

    def execute(self, context):
        global _dock_area_uid
        if not console.is_chat(context.area):
            return {'CANCELLED'}
        original_window = context.window
        original = context.area
        space = original.spaces.active
        draft = space.history[-1].body if space.history else ""
        cursor = space.history[-1].current_character if space.history else 0
        font_size = space.font_size
        before = {w.session_uid for w in live_windows.every_window(context.window_manager)}
        bpy.ops.screen.area_dupli('INVOKE_DEFAULT')
        new_window = next((w for w in live_windows.windows(context.window_manager) if w.session_uid not in before), None)
        if new_window is None:
            return {'CANCELLED'}
        if original_window == main_window():
            _dock_area_uid = original.session_uid
        from .editor_types import restore_previous_editor
        restore_previous_editor(original_window, original)
        for area in live_windows.areas(new_window):
            if area.type == "CONSOLE":
                setup_chat_area(new_window, area)
                area.spaces.active.font_size = font_size
                area.spaces.active.history[-1].body = draft
                area.spaces.active.history[-1].current_character = cursor
        return {'FINISHED'}


class ANGELO_OT_return_dock(Operator):
    bl_idname = "angelo.return_dock"
    bl_label = "Return Chat to Dock"

    def execute(self, context):
        target = main_window()
        if target is None or target == context.window or not console.is_chat(context.area):
            return {'CANCELLED'}
        old_pointer = context.window.session_uid
        chat_area = context.area.session_uid   # The chat's console space: its area's (a space has no number).
        controller = get_controller()
        source = context.space_data
        draft = (source.history[-1].body, source.history[-1].current_character) if source.history else ("", 0)
        font = source.font_size
        _drafts[controller.state["id"]] = draft

        def current_draft():
            from .editor_types import read_chat_draft
            old = live_windows.find(bpy.context.window_manager, live_windows.session(old_pointer))
            if old:
                for item in live_windows.areas(old):
                    for space in item.spaces if item.session_uid == chat_area else ():
                        if space.type == "CONSOLE":
                            value = read_chat_draft(space)
                            if value is not None:
                                size = space.font_size if space.language == console.language_id else font
                                return *value, size
                raise RuntimeError("The pop-out editor changed before its draft could be transferred")
            return *draft, font

        def close_source(_window, _area):   # The pop-out closes once it has its screen: at once, or a moment later.
            def close(old):
                if len(live_windows.areas(old)) == 1 and console.is_chat(live_windows.areas(old)[0]):
                    with bpy.context.temp_override(window=old):
                        bpy.ops.wm.window_close()
            closing = live_windows.deferred(lambda: bpy.context.window_manager, live_windows.session(old_pointer), close)
            if closing() == live_windows.RETRY_S:
                bpy.app.timers.register(closing, first_interval=live_windows.RETRY_S)

        def failed(error):
            get_controller().emit("message", {"role": "error", **notice("Return to dock did not complete; the pop-out was kept open. {error}", error=str(error))})

        area = next((a for a in live_windows.areas(target) if a.session_uid == _dock_area_uid), None)
        if area:
            setup_chat_area(target, area)
            value, caret, size = current_draft()
            area.spaces.active.history[-1].body = value
            area.spaces.active.history[-1].current_character = caret
            area.spaces.active.font_size = size
            _drafts[controller.state["id"]] = (value, caret)
            close_source(target, area)
        else:
            try:
                request_chat_dock(target, _dock_side, draft_override=current_draft, on_complete=close_source, on_error=failed)
            except (RuntimeError, ValueError) as error:
                failed(error)
                self.report({'WARNING'}, rpt_("Return to dock could not start; your pop-out is still open"))
                return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_new_chat(Operator):
    bl_idname = "angelo.new_chat"
    bl_label = "New Chat"

    def execute(self, context):
        try:
            create_session()
        except RuntimeError as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_OT_switch_session(Operator):
    bl_idname = "angelo.switch_session"
    bl_label = "Switch Chat"
    session_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        try:
            document_scene.select(show_session(self.session_id), main_window(), document_key())   # Its scene back.
        except (RuntimeError, ValueError) as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_MT_sessions(Menu):
    bl_label = "Chats"

    def draw(self, context):
        current = get_controller()
        self.layout.operator("angelo.new_chat", text="New Chat", icon='ADD')   # Chats only: tools are in Chat Settings.
        self.layout.separator()
        for record in _sessions.ordered():
            controller = _controllers.get(record["id"])
            title = chat_titles.session_title(record)
            if controller and controller.pending:
                title = iface_("Approval needed · {title}", title=title)
            elif controller and controller.busy:
                title = iface_("Working · {title}", title=title)
            row = self.layout.row()
            row.operator("angelo.switch_session", text=title, translate=False, icon='CHECKMARK' if record["id"] == current.state["id"] else 'NONE').session_id = record["id"]


class ANGELO_OT_stop(Operator):
    bl_idname = "angelo.stop"
    bl_label = "Stop"
    session_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        controller = _controllers.get(self.session_id) if self.session_id else get_controller()
        if controller is None:
            return {'CANCELLED'}
        from .stop_notice import person_stop
        stopped = person_stop(controller)   # Its notice; a held goal and a lead's batch of workers end with it.
        if stopped is not None:   # None: the request already shows its closing row (turn_end.closed).
            controller.emit("message", {"role": "system", **stopped})
        return {'FINISHED'}


class ANGELO_OT_attach_reference(Operator):
    bl_idname = "angelo.attach_reference"
    bl_label = "Attach Files"
    bl_description = "Attach images, text/code, PDF or 3D assets to the next message. Dropping a file never executes it or imports it into the scene"
    filepath: StringProperty(subtype='FILE_PATH', options={'SKIP_SAVE'})
    directory: StringProperty(subtype='DIR_PATH', options={'SKIP_SAVE'})
    files: CollectionProperty(type=bpy.types.OperatorFileListElement, options={'SKIP_SAVE'})
    filter_glob: StringProperty(default=FILE_FILTER, options={'HIDDEN', 'SKIP_SAVE'})
    session_id: StringProperty(options={'SKIP_SAVE'})

    def invoke(self, context, event):
        controller = get_controller()
        if controller.busy:
            self.report({'INFO'}, rpt_("Wait for this turn to finish before attaching references"))
            return {'CANCELLED'}
        self.session_id = controller.state["id"]
        if self.filepath or self.files:
            return self.execute(context)  # Native FileHandler drop, not a picker.
        context.window_manager.fileselect_add(self)
        return {'RUNNING_MODAL'}

    def execute(self, context):
        controller = _controllers.get(self.session_id) if self.session_id else get_controller()
        if controller is None or controller.busy:
            self.report({'ERROR'}, rpt_("The target chat is no longer ready for attachments"))
            return {'CANCELLED'}
        paths = [str(Path(self.directory) / item.name) for item in self.files] or [self.filepath]
        try:
            controller.attachments.extend(controller.references.import_images(paths, controller.attachments))
            controller.version += 1
        except (OSError, ValueError) as error:
            self.report({'ERROR'}, error_message(error))
            return {'CANCELLED'}
        return {'FINISHED'}


class ANGELO_FH_references(bpy.types.FileHandler):
    bl_idname = "ANGELO_FH_references"
    bl_label = "Attach to Angelo Chat"
    bl_import_operator = "angelo.attach_reference"
    bl_file_extensions = ";".join(sorted(FILE_TYPES))

    @classmethod
    def poll_drop(cls, context):
        # Claim drops even while busy, then reject non-destructively in invoke.
        # Otherwise a .blend drop could fall through to Blender's file opener.
        return bool(context.area and console.is_chat(context.area))


class ANGELO_OT_changes(Operator):
    bl_idname = "angelo.changes"
    bl_label = "Scene Changes"
    bl_description = "Actual native read-backs from this chat; not a count of imaginary edited files"

    def invoke(self, context, event):
        return context.window_manager.invoke_popup(self, width=460)

    def execute(self, context):
        # invoke_popup draws through Blender's operator-property UI, which requires an execute callback.
        # This report is read-only; it does not register an Undo step or repeat a scene operation.
        return {'FINISHED'}

    def draw(self, context):
        layout = self.layout
        layout.label(text="Native scene changes")
        # Only mutation reports: a scene delta's "changes" is a list of observation rows.
        messages = [m for m in get_controller().state["messages"] if chat_changes.recorded(m)]
        if not messages:
            paragraph(layout, iface_("No scene changes recorded in this chat."), 410)
        for message in messages[-20:]:
            box = layout.box()
            try:   # One report never stops the popup (chat_guard): it shows plainly, the rest as designed.
                changes_popup.draw_message(box, message, chat_view.tool_title)
            except Exception as error:   # noqa: BLE001
                chat_guard.note("A change report", error)   # i18n: a log line, never drawn
                for part in chat_guard.parts(message):   # Who reported it, then what it says: two labels (N9).
                    if part:
                        box.label(text=part[:160], translate=False)
        layout.separator()
        paragraph(layout, iface_("Operation read-backs, not a live diff after manual edits/Undo."), 410)
        paragraph(layout, iface_("External effects are not tracked or undoable."), 410)


class ANGELO_OT_restore_checkpoint(Operator):
    bl_idname = "angelo.restore_checkpoint"
    bl_label = "Restore Snapshot"
    bl_description = "Return the scene, and any files the agent changed, to how they were when this snapshot was taken; the chat history is kept"
    checkpoint_id: StringProperty(options={'SKIP_SAVE'})
    recovery_transaction: StringProperty(options={'SKIP_SAVE', 'HIDDEN'})

    def invoke(self, context, event):
        if any(c.busy for c in _controllers.values()):
            self.report({'ERROR'}, document_scene.busy_message(_controllers.values(), rpt_, rpt_("Stop active requests in all chats before restoring a snapshot")))
            return {'CANCELLED'}
        from .one_file_checkpoint import refusal, terminal_checkpoint
        terminal = terminal_checkpoint()
        controller = get_controller()
        if reason := refusal(controller, self.checkpoint_id, self.recovery_transaction, terminal):
            self.report({'ERROR'}, rpt_(reason))
            return {'CANCELLED'}
        availability = controller.checkpoints.availability(self.checkpoint_id)
        if not availability["available"]:
            self.report({'ERROR'}, rpt_("Request snapshot is unavailable: {reason}", reason=availability["reason"]))
            return {'CANCELLED'}
        from .checkpoint_images import restore_review  # Read once here: the dialog redraws often.
        self._snapshot_review = restore_review(bpy, controller, self.checkpoint_id)
        self._snapshot_review["one_file_recovery"] = bool(self.recovery_transaction)
        if self.recovery_transaction:
            self._reviewed_recovery = terminal
        return context.window_manager.invoke_props_dialog(self, width=500, confirm_text=iface_("Restore"))

    def cancel(self, context):
        if hasattr(self, "_reviewed_recovery"):
            self._reviewed_recovery = None

    def draw(self, context):
        from .checkpoint_images import draw_restore  # What is restored, what is not, and the image pixels at stake.
        draw_restore(self.layout, getattr(self, "_snapshot_review", None))

    def execute(self, context):
        from .checkpoint_restore_ui import execute_restore
        return execute_restore(sys.modules[__name__], self)


class ANGELO_OT_remove_reference(Operator):
    bl_idname = "angelo.remove_reference"
    bl_label = "Remove Reference"
    index: IntProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        controller = get_controller()
        if not controller.busy and 0 <= self.index < len(controller.attachments):
            reference = controller.attachments.pop(self.index)
            try:
                controller.references.remove(reference)
            except (OSError, ValueError):
                pass
            controller.version += 1
        return {'FINISHED'}


class ANGELO_OT_approve(Operator):
    bl_idname = "angelo.approve"
    bl_label = "Approve Angelo Change"
    call_id: StringProperty(options={'SKIP_SAVE'})
    session_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        controller = _controllers.get(self.session_id) if self.session_id else get_controller()
        if worker_consent_lead.hosted(controller):   # Hosted in its worker (design A'): the worker checks the digest.
            return worker_consent_lead.approve_operator(self, controller, self.call_id)
        call = controller.pending.get(self.call_id) if controller is not None else None
        if call is None or not call.approval or document_scene.refused(self, controller):   # R5-M-1
            return {'CANCELLED'}
        if controller.expire_tool(call):
            self.report({'INFO'}, rpt_("This operation/approval expired; no change was applied"))
            return {'CANCELLED'}
        if call.name == "angelo_execute_python" and not controller.script_authorized(call):
            self.report({'INFO'}, rpt_("Read the script shown in the chat, then click Approve to run it"))
            grant_guard.clicked(bpy.ops.angelo).review_tool(call_id=call.id,   # This chat's, not the shown one.
                                                            session_id=controller.state["id"])
            return {'CANCELLED'}
        if call.name == "angelo_accept_preview":
            from .agent_workspace_ui import approval_preview_reviewed
            if not approval_preview_reviewed(controller, call):
                return bpy.ops.angelo.accept_native_preview('INVOKE_DEFAULT',
                    preview_id=call.arguments["preview_id"], call_id=call.id, session_id=controller.state["id"])
        if getattr(controller, "remote_executor", None):   # A worker Blender's chat (worker_routing): the edit and its
            # one Undo step are in the worker's document, so no Undo operator runs here; it runs on the chat's lane.
            worker_dispatch.approve(controller, call)
            return {'FINISHED'}
        if call.name == "angelo_team_library_import" and not context.preferences.edit.use_global_undo:
            controller.finish_tool(call, {"error_code": "UNSUPPORTED", "scene_changed": False, "refusal_details": {"final": True}, "error": "Enable Blender's Global Undo before applying an agent scene change"})  # i18n: tool result returned to the model
            return {'CANCELLED'}
        if call.name in {"angelo_memory_update", "angelo_discard_preview", "angelo_context_folder_write",
                         "angelo_attachment_file", "angelo_team_library_import"}:
            # Saving notes (task memory, the working folder's text files) or deleting an isolated disk stage can't become an Undo entry or need document authority.
            # Attachments and Team Library publish their own native history at import, after any pending read.
            window = main_window()
            key = (_document_serial, window.scene.session_uid if window else 0)
            controller.execute_tool(call, BlenderExecutor(window), key)
            return {'FINISHED'}
        stage_only = call.name in {"angelo_scene_program", "angelo_apply_recipe"} and call.arguments.get("mode") == "PREVIEW"
        if not stage_only and call.name not in ((STUDIO_NAMES - {"angelo_studio_import_3d"}) | {"angelo_delegate", "angelo_set_workspace_mode"}) and not context.preferences.edit.use_global_undo:
            controller.finish_tool(call, {"error_code": "UNSUPPORTED", "scene_changed": False, "refusal_details": {"final": True}, "error": "Enable Blender's Global Undo before applying an agent scene change"})  # i18n: tool result returned to the model
            return {'CANCELLED'}
        # Preparation and cooperative staging are not scene mutations. Only
        # the final commit/legacy execution operator owns the one Undo step.
        if controller.approve_tool(call, BlenderExecutor(main_window()), document_key()):
            return {'FINISHED'}
        return getattr(bpy.ops.angelo, script_errors.apply_operator(bpy, main_window(), call.name))('EXEC_DEFAULT', True,
            call_id=call.id, session_id=controller.state["id"])


class ANGELO_OT_apply_approved_tool(Operator):
    bl_idname = "angelo.apply_approved_tool"
    bl_label = "Apply Approved Angelo Change"
    bl_options = {'UNDO'}
    call_id: StringProperty(options={'SKIP_SAVE'})
    session_id: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        controller = _controllers.get(self.session_id) if self.session_id else get_controller()
        call = controller.pending.get(self.call_id) if controller else None
        if call is None or not call.approval or document_scene.refused(self, controller) or controller.expire_tool(call):
            return {'CANCELLED'}
        if call.name == "angelo_team_library_import":
            return {'CANCELLED'}  # This download must start through the non-Undo approval operator.
        if call.name == "angelo_execute_python" and not controller.script_authorized(call):
            self.report({'ERROR'}, rpt_("Review the exact privileged script before applying it"))
            return {'CANCELLED'}
        if call.name not in ((STUDIO_NAMES - {"angelo_studio_import_3d"}) | {"angelo_delegate", "angelo_set_workspace_mode"}) and not context.preferences.edit.use_global_undo:
            self.report({'ERROR'}, rpt_("Enable Global Undo before applying an agent scene change"))
            return {'CANCELLED'}
        # This internal operator is never a second route around the approval
        # gate. execute_tool repeats document/precondition checks immediately.
        result = controller.execute_tool(call, BlenderExecutor(main_window()), document_key())
        if isinstance(result, dict) and result.get("merge_waiting") is True or not call.executing:   # Only started_call sets it there.
            return {'CANCELLED'}   # Nothing ran (a merge waiting for its chat's bound edit, merge_hold; a refusal before its start, stale_binding): no Undo step.
        return {'CANCELLED'} if isinstance(result, dict) and (result.get("main_data_restored") or result.get("document_replaced")) else {'FINISHED'}  # Main was reloaded (pixels/external effects may remain), or the script replaced the document (script_document): no Undo push.


class ANGELO_OT_review_tool(Operator):
    bl_idname = "angelo.review_tool"
    bl_label = "Review Change Details"
    call_id: StringProperty(options={'SKIP_SAVE'})
    session_id: StringProperty(options={'SKIP_SAVE'})   # The card's own chat (a worker's, say), else the shown one.

    def execute(self, context):
        controller = _controllers.get(self.session_id) if self.session_id else get_controller()
        if controller is None or self.call_id not in controller.pending:
            return {'CANCELLED'}
        controller.review_script(controller.pending[self.call_id])
        for _window, area in live_windows.window_areas(context.window_manager):
            if console.is_chat(area):
                chat_view._views.setdefault(area.session_uid, {}).setdefault("expanded", set()).add(("approval", self.call_id))
                area.tag_redraw()
        return {'FINISHED'}


class ANGELO_OT_decline(Operator):
    bl_idname = "angelo.decline"
    bl_label = "Decline Angelo Change"
    call_id: StringProperty(options={'SKIP_SAVE'})
    session_id: StringProperty(options={'SKIP_SAVE'})   # The card's own chat, else the shown one.

    def execute(self, context):
        controller = _controllers.get(self.session_id) if self.session_id else get_controller()
        if worker_consent_lead.hosted(controller):
            worker_consent_lead.decline(controller, self.call_id)
        elif controller is not None:   # A chat that is gone has nothing left to decline.
            controller.decline_tool(self.call_id)
        return {'FINISHED'}


class ANGELO_OT_multiline(Operator):
    bl_idname = "angelo.multiline"
    bl_label = "Insert Chat Line Break"

    def execute(self, context):
        if console.is_chat(context.area):
            bpy.ops.console.insert(text="\n")
            return {'FINISHED'}
        return {'PASS_THROUGH'}


class ANGELO_MT_chat(Menu):
    """The chat header's settings menu (its gear), in Director and Manual modes: AI Providers and the chat's tools."""
    bl_description = ""   # No tooltip. Blender shows a class docstring as one; this one is a note for developers.
    bl_label = "Chat Settings"

    def draw(self, context):
        layout = self.layout
        layout.operator("angelo.settings", text="AI Providers…", icon='PREFERENCES')
        layout.separator()
        layout.operator("angelo.project_brief", text="Project Brief", icon='TEXT')
        layout.operator("angelo.performance_summary", text="Performance Summary", icon='TIME')
        layout.separator()
        layout.operator("angelo.checkpoint_settings", text="Snapshot Settings", icon='PREFERENCES')
        layout.operator("angelo.checkpoint_retention", text="Review Snapshot Retention", icon='TRASH')


class ANGELO_MT_view(Menu):
    bl_label = "View"

    def draw(self, context):
        layout = self.layout
        from . import director
        if director.is_director(context.window):
            layout.operator("angelo.workspace_mode", text="Show Controls").mode = "MANUAL"
            layout.prop(context.space_data, "font_size", text="Text Size")
            return
        layout.operator("angelo.workspace_mode", text="Director Mode").mode = "DIRECTOR"
        layout.separator()
        layout.operator("angelo.dock_side", text="Dock Left").side = "LEFT"
        layout.operator("angelo.dock_side", text="Dock Right").side = "RIGHT"
        layout.operator("angelo.pop_out")
        layout.operator("angelo.return_dock")
        layout.separator()
        layout.prop(context.space_data, "font_size", text="Text Size")
        layout.menu("INFO_MT_area")


def draw_header(self, context):
    from . import studio
    if studio.is_studio(context.area):
        self.layout.template_header()
        self.layout.label(text="Media Studio")
        self.layout.separator_spacer()
        self.layout.menu("INFO_MT_area", text="View")
        return
    if not console.is_chat(context.area):
        _header_draw(self, context)
        return
    layout = self.layout
    from . import director
    if not director.is_director(context.window):
        layout.template_header()
    controller = get_controller()
    title = chat_titles.session_title(_sessions.records[controller.state["id"]])
    # The title opens the chats popover on the canvas (conversations_popover); ANGELO_MT_sessions is its fallback.
    layout.operator("angelo.conversations", text=title[:36] + ("…" if len(title) > 36 else ""), translate=False)
    layout.operator("angelo.new_chat", text="", icon='ADD')
    if not director.is_director(context.window):
        layout.menu("ANGELO_MT_view")
    pending = approval_wait.awaiting(controller)  # Approved in the chat card only (the card's own call).
    if controller.busy:
        layout.operator("angelo.stop", text="", icon="CANCEL")
    layout.separator_spacer()
    layout.menu("ANGELO_MT_chat", text="", icon='PREFERENCES')
    _header_states[context.area.session_uid] = (controller.status, controller.busy, pending.id if pending else None)


_connections_seen = 0   # The store's own-save count (ConnectionStore.revision) the chats were last redrawn for.


def _redraw_after_own_save(store):
    """A connection this instance saved (the AI Providers form, a script, the chat's own connect) shows at once: the
    chats redraw, as for another instance's save (``reload_if_changed``, below), which a save of its own never
    reports. An idle window is redrawn only when what it shows changed (01565db3fa9), so nothing else would. Not
    Preferences: a redraw there closes a dialog open over the page, whose own actions redraw it."""
    global _connections_seen
    if store.revision != _connections_seen:
        _connections_seen = store.revision
        console.redraw_chats(_controllers.values())


@keep_alive(0.1)  # Blender drops a timer that raises; the chat must keep following async changes.
@edit_tool_hold.ticked   # One read of the person's operation for every stage; those touching data hold themselves.
def pump():
    global _tool_pump_cursor
    main_wake.acknowledge()  # Clear before draining so work arriving mid-tick re-arms immediate wakeup.
    try:
        housekeeping = main_wake.housekeeping_due(0.1)
        from . import always_allow, chat_workspace_retention, external_host, snapshot_service
        chat_workspace_retention.flush_saved_documents()
        always_allow.sync()  # Before any dispatch: a policy that arrives or lifts reaches the next script.
        worker_consent_lead.tick()  # Hosted worker chats: consent leases, and the kill of a turn Stop did not end.
        if housekeeping or main_wake.has_external_work(external_host):
            external_host.pump(sys.modules[__name__])
        snapshot_service.pump(sys.modules[__name__])
        if housekeeping:
            from . import memory_project_ui, one_file_cleanup, prewarm_ui, references
            memory_project_ui.pump(sys.modules[__name__])
            one_file_cleanup.pump()
            prewarm_ui.pump(sys.modules[__name__])  # The next message's runtime starts while it is written.
            if references.refresh_readers():
                console.redraw_chats(_controllers.values())
            store = connections()
            _redraw_after_own_save(store)
            previous = dict(store.records)
            if store.reload_if_changed():
                for identity in (previous.keys() - store.records.keys()) | {i for i in previous.keys() & store.records.keys() if store.records[i]["mode"] != previous[i]["mode"]}:
                    _memory_keys.pop(identity, None)
                    saved_keys_ui.discard(identity)  # The removing instance deletes the saved key.
                    _api_connections.invalidate(identity)
                    mcp_sessions.end_attempts(identity); mcp_sessions.settle(identity, keep=False)
                    catalogs().invalidate(identity)
                    runtime_bindings.retire_connection(identity)   # Removed by another instance: its children end here too.
                    for controller in _controllers.values():
                        controller.invalidate_runtime(identity)
                        if controller.state.get("connection_id") == identity:
                            controller.api_key = ""
                            controller.connection_error = True
                for identity, record in store.records.items():
                    if record != previous.get(identity) and (record["mode"] in {"codex_subscription", "codex_api", "claude_subscription"} or (is_mcp(record["mode"]) and not bpy.app.background)):
                        scope = record["mode"] if record["reuse_native"] else identity
                        if scope not in _authentication.running:
                            try:
                                _authentication.start(record["mode"], connection_settings(record["mode"], record=record), state_directory(), identity=scope)
                            except Exception:
                                _authentication.status[scope] = Text(n_("Unable to check native sign-in"))
                console.redraw_chats(_controllers.values())
                preferences_ui.redraw()
            if saved_keys_ui.pump(sys.modules[__name__]):   # A saved key loaded: the chats' connect card reads it too.
                console.redraw_chats(_controllers.values())
                preferences_ui.redraw()
            team_account_ui.pump(sys.modules[__name__])
            from . import antigravity_provider, endpoint_ui, personal_endpoint_ui
            antigravity_provider.end_ineligible()   # A policy or feed change too, not only an account change (cheap when idle).
            if endpoint_ui.pump():   # Saved endpoint keys asked for, finished Test connection checks shown.
                console.redraw_chats(_controllers.values())
                preferences_ui.redraw()
            if personal_endpoint_ui.pump():   # The person's own servers: their file, the policy, keys, checks and searches.
                console.redraw_chats(_controllers.values())
                preferences_ui.redraw()
            api_changes = _api_connections.pump()
            if api_changes:
                for identity in api_changes:
                    record = connections().records.get(identity)
                    result = _api_connections.results.get(identity)
                    if record and is_coding(record) and result and result.state == "verified":
                        catalogs().entries[identity] = list(result.models)
                        catalogs().errors.pop(identity, None)
                        for controller in _controllers.values():
                            if controller.state.get("connection_id") == identity:
                                controller.models = list(result.models)
                                controller.models_error = ""
                                controller.connection_error = False
                            if controller._next_binding and controller.selection_connection_id == identity:
                                controller._next_binding["models"] = list(result.models)
                    console.redraw_chats(_controllers.values())
                preferences_ui.redraw()
            changes = _authentication.pump()
            if changes:
                for identity, logged_in, attempt in changes:
                    if _authentication.attempt(identity) != attempt: continue
                    mode = _authentication.modes.get(identity, identity)
                    record = connections().records.get(identity)
                    if is_mcp(mode):
                        from . import studio; studio.redraw(); continue
                    status = _authentication.status.get(identity, "")
                    if identity == mode and native_suggestions.usable(status):
                        # Discovery only suggests; already-bound chats refresh their models.
                        record, waiting = native_suggestions.chats_to_refresh(connections(), _controllers.values(), mode, status)
                        for controller in waiting:
                            if _authentication.attempt(identity) != attempt: break
                            controller.settings = connection_settings(mode, record=record)
                            controller.refresh_models()
                    if _authentication.attempt(identity) != attempt: continue
                    from . import codex_runtime
                    if not logged_in and mode.startswith("codex_") and (status == "Not connected"
                                                                        or status.startswith("Different native billing mode")):
                        codex_runtime.retire_connection(record["id"]) if record else codex_runtime.retire_login(codex_runtime.login_file({}))
                        if _authentication.attempt(identity) != attempt: continue
                        runtime_bindings.end_connection(record["id"]) if record else runtime_bindings.end_modes({mode})
                    if logged_in:
                        catalogs().invalidate(record["id"]) if record else codex_runtime.retire_mode(mode)
                        if _authentication.attempt(identity) != attempt: continue
                        runtime_bindings.end_connection(record["id"]) if record else runtime_bindings.end_modes({mode})
                        if _authentication.attempt(identity) != attempt: continue
                        for controller in list(_controllers.values()):
                            if _authentication.attempt(identity) != attempt: break
                            if record: controller.invalidate_runtime(record["id"])
                            if _authentication.attempt(identity) != attempt: break
                            if controller.state["provider"] == mode and (not record or controller.state.get("connection_id") == record["id"]):
                                if controller.provider:
                                    threading.Thread(target=controller.provider.close, daemon=True).start()
                                if _authentication.attempt(identity) != attempt: break
                                controller.provider, controller.state["native_id"] = None, None
                                controller.connection_error = False
                                controller.save()
                        if _authentication.attempt(identity) == attempt:
                            _authentication.start(mode, connection_settings(mode, record=record), state_directory(), identity=identity,
                                                  continuation=attempt)
                console.redraw_chats(_controllers.values())  # A CLI found, signed in or out: the connect card changes.
                preferences_ui.redraw()
        held = _tools_wait(not live_windows.settled(bpy.context.window_manager)) or live_windows.screenless(main_window())
        if _controller:
            catalog = catalogs() if housekeeping else None
            catalog_changed = catalog.pump() if catalog is not None else False
            window = main_window()
            controllers = list(_controllers.values())
            for controller in controllers:
                if window:
                    pending_delivery.before_folder_events(controller, document_key())
                controller.pump_events()
                if controller.unsent_draft:
                    from .drafts import restore_unsent
                    from .editor_types import read_chat_draft, write_chat_draft
                    restore_unsent(controller, active=controller is _controller, spaces=[space for _, space in console_spaces()],
                                   saved=_drafts, read=read_chat_draft, write=write_chat_draft)
                chat_pending.when_idle(controller)   # A connection chosen during its turn, then its pending messages.
                if catalog is not None:
                    identity = controller.state.get("connection_id")
                    if catalog_changed:   # Every chat draws from the catalogs, bound or not: an unbound chat's model card too.
                        controller.version += 1
                    if catalog_changed and identity in catalog.entries:
                        controller.models = list(catalog.entries[identity])
                        controller.models_error = catalog.errors.get(identity, "")
                    if catalog_changed and controller._next_binding and controller.selection_connection_id in catalog.entries:
                        controller._next_binding["models"] = list(catalog.entries[controller.selection_connection_id])
                    catalog.seed(identity, controller.models)
                _sessions.note(controller.state)  # The switcher index, written at most once a second below.
            from .studio_tab_build import tools_wait   # Manual's tab build edits the window's areas: tools wait (capped).
            if window and controllers and not held and not tools_wait():
                from . import agent_target_labels
                for target in controllers if not edit_tool_hold.running() else ():   # It reads objects: never under it.
                    agent_target_labels.prepare(target, window, document_key())
                # Shared round-robin native-operation budget across chats (`pump_controller_tools`).
                def apply_mutation(target, call):
                    with bpy.context.temp_override(window=window):
                        grant_guard.automatic(bpy.ops.angelo).approve('EXEC_DEFAULT', True, call_id=call.id,
                                                        session_id=target.state["id"])
                def commit_mutation(target, call):
                    with bpy.context.temp_override(window=window):
                        return bpy.ops.angelo.commit_native_job('EXEC_DEFAULT', True, call_id=call.id, session_id=target.state["id"])
                from .controller import pump_controller_tools
                _tool_pump_cursor = pump_controller_tools(
                    controllers, _tool_pump_cursor, BlenderExecutor(window), document_key(), apply_mutation,
                    commit_mutation=commit_mutation)
            from .native_preview_images import prepare
            if not edit_tool_hold.running():   # It loads an image datablock: never under the person's operation.
                prepare([_controller, *(target for target in controllers if target is not _controller)])
            if housekeeping:
                refresh_connected_models()
                _sessions.save_if_due()
            goal_loop.pump(sys.modules[__name__], held)   # A held goal's next round, once its chat is idle (goal_mode.rst).
            # A sign-in failure shows Connect in the chat (chat_welcome); Preferences never opens by itself.
            _controller.setup_required = False
            if housekeeping:
                from . import quick_connect, write_refusal_notice
                if bool(quick_connect.pump(sys.modules[__name__])) | bool(write_refusal_notice.drain(controllers)):
                    console.redraw_chats(controllers)  # The chat's connect or write-refusal card.
            for window in live_windows.windows(bpy.context.window_manager):
                for area in live_windows.areas(window):
                    if console.is_chat(area):
                        pending = approval_wait.awaiting(_controller)
                        header_state = (_controller.status, _controller.busy, pending.id if pending else None)
                        if _header_states.get(area.session_uid) != header_state:
                            # Header layout is separate from Console textview redraws.
                            for header in area.regions:
                                if header.type == "HEADER":
                                    header.tag_redraw()
                        region = next((r for r in area.regions if r.type == "WINDOW"), None)
                        if region:
                            with bpy.context.temp_override(window=window, area=area, region=region):
                                console.render(bpy.context)
                            chat_view.ensure_input(window, area)
            if housekeeping:
                chat_view.composer_input.sweep(chat_view._views, bpy.context.window_manager)
        main_wake.set_held(held or edit_tool_hold.running())
        from .worker_merge_gate import any_asking
        waiting = worker_dispatch.any_waiting() or any_asking() or worker_mirror_reader.any_reading(_controllers.values())
        busy = any(c.busy for c in _controllers.values())
        main_wake.set_active_work(active := busy or waiting or main_wake.has_external_work(external_host))
        if any(worker_dispatch.dispatchable(c) for c in _controllers.values()) or main_wake.pending():
            return live_windows.RETRY_S if (held or edit_tool_hold.running()) else 0.001
        return 0.005 if waiting else (0.02 if busy else (0.1 if active else 0.5))
    except BaseException:
        main_wake.set_active_work(False)
        raise


@persistent
def document_load_pre(filepath, *_args):
    global _document_serial
    left = document_identity.leaving(sys.modules[__name__], filepath if isinstance(filepath, str) else "")
    _document_serial = str(uuid.uuid4())
    from . import edit_tool_hold
    edit_tool_hold.clear()   # Its nudge timers while this window manager is valid, and Angelo's own operators.
    from . import scene_queries, agent_workspace_ui, change_feed, view_cache, agent_target_labels
    scene_queries.invalidate()
    view_cache.clear()
    change_feed.document_reset("load")
    agent_workspace_ui._approval_reviews.clear()
    from .native_preview_images import clear; clear()
    agent_target_labels.clear()
    from .memory_project_ui import clear
    clear()
    _vrr = sys.modules.get(__package__ + ".view_render_runner")
    if _vrr is not None:
        _vrr.release_look_persistent()
    if _restoring_snapshot:
        return
    document_identity.follow(sys.modules[__name__], left)


@persistent
def document_load_post(_):
    from .program_cleanup import retire_native_residue_after_load
    retire_native_residue_after_load(document_key())
    document_identity.after_load(sys.modules[__name__])   # The same document rebinds its chats; another invalidates.
    # Blender drops custom font IDs on .blend load even with load_ui=False.
    # Reload before pump/redraw; invalid metrics otherwise hide chat text and
    # incorrectly suppress wrapping in subsequent native review dialogs.
    if not getattr(getattr(sys.modules.get("bpy"), "app", None), "background", False):
        chat_view.reload_fonts()
    if not _restoring_snapshot:
        from .memory_project_ui import schedule
        for controller in _controllers.values():
            schedule(sys.modules[__name__], controller)


@persistent
def document_save_post(_):
    if _capturing_checkpoint or _restoring_snapshot:
        return
    document_identity.after_save(sys.modules[__name__])   # A Save As moves the file each chat works on.
    from .memory_project_ui import schedule
    for controller in _controllers.values():
        schedule(sys.modules[__name__], controller)


def invalidate_workspace_state(reason):
    """Undo replaces live IDs; invalidate observations and historical handles."""
    from . import scene_queries, agent_workspace_ui, change_feed, view_cache, agent_target_labels, write_roots
    scene_queries.invalidate()
    view_cache.clear()
    change_feed.document_reset(reason)
    agent_workspace_ui._approval_reviews.clear()
    from .native_preview_images import clear; clear()
    agent_target_labels.clear()
    write_roots.on_undo_redo()
    try:
        from .view_render_runner import release_look_persistent
        release_look_persistent(None)
    except Exception:
        pass
    for controller in tuple(c for c in _controllers.values()  # Not a worker's, bound or hosted in it (worker_mirror).
                            if not getattr(c, "remote_executor", None) and not getattr(c, "hosted_in_worker", False)):
        controller.cancel_tools("Native state changed by " + reason + "; uncommitted work was cancelled")  # i18n: tool-result error returned to the model
        controller.invalidate_native_stages("Native state changed by " + reason)  # i18n: tool-result error returned to the model
        controller.mark_memory_stale(reason)


@persistent
def workspace_undo_post(_):
    invalidate_workspace_state("undo")


@persistent
def workspace_redo_post(_):
    invalidate_workspace_state("redo")


grant_guard.guard(ANGELO_OT_new_connection, ANGELO_OT_connection_use, ANGELO_OT_connection_load_key,
                  ANGELO_OT_connection_signin, ANGELO_OT_api_key, ANGELO_OT_use_connection, ANGELO_OT_native_signin)
grant_guard.guard(ANGELO_OT_review_tool)   # Opening a script's text approves it in C (the inventory review, M1).
grant_guard.guard(ANGELO_OT_approve, ANGELO_OT_apply_approved_tool, auto=True)   # Before CLASSES: grouped() copies it.
CLASSES = [ANGELO_Preferences, ANGELO_OT_settings, ANGELO_OT_api_key, ANGELO_OT_copy_login,
           ANGELO_OT_new_connection, ANGELO_OT_connection_use, ANGELO_OT_connection_menu,
           ANGELO_OT_connection_check, ANGELO_OT_connection_load_key, ANGELO_OT_connection_signin, ANGELO_OT_connection_remove,
           ANGELO_OT_dismiss_native_suggestion,
           ANGELO_OT_use_connection, ANGELO_OT_native_signin, ANGELO_OT_check_signin, ANGELO_OT_cancel_signin, ANGELO_OT_open_chat,
           ANGELO_OT_dock_side, ANGELO_OT_pop_out, ANGELO_OT_return_dock, ANGELO_OT_new_chat,
           ANGELO_OT_switch_session, ANGELO_MT_sessions, *conversations_ui.CLASSES,
           *model_picker_ui.CLASSES, ANGELO_MT_approval, ANGELO_OT_set_approval, ANGELO_OT_trusted_scripts,
           ANGELO_OT_approval_policy,
           ANGELO_OT_attach_reference, ANGELO_FH_references, ANGELO_OT_remove_reference, ANGELO_OT_changes, ANGELO_OT_restore_checkpoint,
           ANGELO_OT_stop, ANGELO_OT_approve, ANGELO_OT_apply_approved_tool, script_errors.grouped(ANGELO_OT_apply_approved_tool), ANGELO_OT_review_tool, ANGELO_OT_decline, ANGELO_OT_multiline,
           ANGELO_MT_chat, ANGELO_MT_view, *external_ui.CLASSES, *agent_changes_forget.CLASSES, *project_folder_ui.CLASSES]


def register():
    global _header_draw, _authentication, _api_connections, _transient_preferences
    if _authentication.closed:
        _authentication = NativeAuthentication()
    if _api_connections.closed:
        _api_connections = ApiConnections()
    fresh_preference_definitions()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    # Temporary addon enablement does not create its AddonPreferences record.
    # Give the prototype actual settings without saving/installing preferences.
    if __package__ not in bpy.context.preferences.addons:
        entry = bpy.context.preferences.addons.new()
        entry.module = __package__
        _transient_preferences = True
    from . import always_allow, chat_workspace
    chat_workspace.migrate_at_start(state_directory(), bpy.app.background)   # Before any chat loads.
    always_allow.attach(state_directory())   # The person's saved choice (off when never set).
    strict_protection.register(state_directory()); rna_guard_prefs.register()   # C's flags from saved choices.
    preferences_ui.register()
    from . import agent_workspace_ui, native_programs
    agent_workspace_ui.register()
    native_programs.register()
    chat_view.register()
    from . import narrowing_ui, quick_connect, voice_ui, intro
    quick_connect.register()
    voice_ui.register()
    narrowing_ui.register()   # Narrowing open to anything (grant_operators.rst, "Scopes").
    intro.register()
    from . import director, flow_ui, studio
    studio.register()
    flow_ui.register()
    director.register()
    connections()   # The sign-in checks start in start_native_checks, once the guard knows Angelo's own folders.
    # Prompt-free loads on the saved-key worker (Keychain, Credential Manager or keyring); results apply in pump().
    saved_keys_ui.start(sys.modules[__name__], background=bpy.app.background)
    mcp_sessions.configure_host(bpy.app.background, bpy.app.translations.pgettext_iface, bpy.app.translations.locale)
    team_account_ui.register()  # A stored team sign-in resumes on its worker; team connections appear in pump().
    from . import providers_page_endpoints, providers_page_personal
    providers_page_endpoints.register()   # The organization's model servers' key sheet and Test connection.
    providers_page_personal.register()   # The person's own model servers: their sheet and Test connection.
    team_account_ui.start(sys.modules[__name__], background=bpy.app.background)
    from . import personal_endpoint_ui
    personal_endpoint_ui.refresh(sys.modules[__name__], force=True)   # Before a restored chat resolves its mode.
    _header_draw = bpy.types.CONSOLE_HT_header.draw
    header_type = bpy.types.CONSOLE_HT_header
    bpy.utils.unregister_class(header_type)
    header_type.draw = draw_header
    bpy.utils.register_class(header_type)
    from . import editor_types, snapshot_service
    editor_types.register()
    bpy.app.handlers.load_pre.append(document_load_pre)
    bpy.app.handlers.load_post.append(document_load_post)
    bpy.app.handlers.save_post.append(document_save_post)
    project_folder_ui.register_hooks()
    bpy.app.handlers.undo_post.append(workspace_undo_post)
    bpy.app.handlers.redo_post.append(workspace_redo_post)
    bpy.app.handlers.depsgraph_update_post.append(track_scene_changes)
    bpy.app.timers.register(pump, first_interval=0.1, persistent=True)
    main_wake.bind_timer(pump)
    snapshot_service.start(state_directory())
    keyconfig = bpy.context.window_manager.keyconfigs.addon
    if keyconfig:
        keymap = keyconfig.keymaps.new(name="Console", space_type="CONSOLE")
        item = keymap.keymap_items.new("angelo.multiline", 'RET', 'PRESS', shift=True)
        _keymaps.append((keymap, item))
        # Shift+F4 must always mean Python Console, not the cached chat surface.
        if not editor_types.native_picker():
            keymap = keyconfig.keymaps.new(name="Window", space_type="EMPTY")
            item = keymap.keymap_items.new("angelo.editor_type", 'F4', 'PRESS', shift=True)
            item.properties.ui_type = "CONSOLE"
            _keymaps.append((keymap, item))


def start_native_checks():
    """Start-up sign-in checks: each mode, then each connection with its own runtime profile. Called by the add-on's
    register after ``install_app``: a check builds its private profile only in a folder C knows as Angelo's
    (``storage.private_profile``), and before that every one was refused (test_native_startup_checks_order)."""
    gemini_subscription.refresh_installed_later(state_directory(), connection_directory())   # Off this thread.
    for mode in ("codex_subscription", "claude_subscription", "codex_api"):
        try:
            _authentication.start(mode, connection_settings(mode), state_directory())
        except Exception:
            _authentication.status[mode] = Text(n_("Native runtime unavailable"))
    for record in connections().records.values():
        if not record["reuse_native"] and (record["mode"] in OWN_PROFILE_MODES or (is_mcp(record["mode"]) and not bpy.app.background)):
            try:
                _authentication.start(record["mode"], connection_settings(record["mode"], record=record), state_directory(), identity=record["id"])
            except Exception:
                _authentication.status[record["id"]] = Text(n_("Not connected"))


def unregister():
    global _controller, _layout_timer, _sessions, _transient_preferences, _connections, _catalogs
    from . import always_allow, chat_paint, director, external_host, references, worker_routing
    always_allow.detach()  # A disabled add-on keeps no consent; registering again reads the saved choice.
    strict_protection.unregister(); rna_guard_prefs.unregister()
    project_folder_ui.unregister_hooks()
    references.refresh_readers(reset=True)
    external_host.shutdown()
    worker_routing.stop_all()   # Each worker exits when its connection closes; none outlives the add-on.
    if _layout_timer is not None and bpy.app.timers.is_registered(_layout_timer):
        bpy.app.timers.unregister(_layout_timer)
    _layout_timer = None
    chat_paint.unregister()   # A dock waiting for the chat's first draw stops watching.
    director.unregister()
    _dock_widened.clear()
    # Disabling the host leaves real Python consoles, not orphaned agent
    # languages that could bootstrap the host again from their next banner.
    from . import editor_types, studio
    for window, area in live_windows.window_areas(bpy.context.window_manager):
        if console.is_chat(area) or studio.is_studio(area):
            editor_types.select_console(window, area, coding=False)
    from . import agent_workspace_ui, flow_ui, native_programs, preview_branding, view_cache, view_capture_pool
    preview_branding.uninstall()
    editor_types.unregister()
    flow_ui.unregister()
    studio.unregister()
    chat_view.unregister()
    from . import narrowing_ui, quick_connect, voice_ui, intro
    intro.unregister()
    quick_connect.unregister()
    voice_ui.unregister()
    narrowing_ui.unregister()
    from .memory_project_ui import clear
    clear()
    view_cache.clear()
    view_capture_pool.cleanup()   # Its offscreens, hooks and PNG threads go with the add-on (never at atexit).
    agent_workspace_ui.unregister()
    native_programs.unregister()
    preferences_ui.unregister()
    _authentication.close()
    _api_connections.close()
    saved_keys_ui.close()
    team_account_ui.unregister()
    from . import endpoint_ui, personal_endpoint_ui, providers_page_endpoints, providers_page_personal
    endpoint_ui.close()
    personal_endpoint_ui.close()
    providers_page_endpoints.unregister()
    providers_page_personal.unregister()
    if _catalogs:
        _catalogs.close()
        _catalogs = None
    if bpy.app.timers.is_registered(pump):
        bpy.app.timers.unregister(pump)
    main_wake.unbind_timer()
    from . import edit_tool_hold
    edit_tool_hold.clear()
    _vrr = sys.modules.get(__package__ + ".view_render_runner")
    if _vrr is not None:
        _vrr.release_look_persistent()
    if document_load_pre in bpy.app.handlers.load_pre:
        bpy.app.handlers.load_pre.remove(document_load_pre)
    if document_load_post in bpy.app.handlers.load_post:
        bpy.app.handlers.load_post.remove(document_load_post)
    if document_save_post in bpy.app.handlers.save_post:
        bpy.app.handlers.save_post.remove(document_save_post)
    if workspace_undo_post in bpy.app.handlers.undo_post:
        bpy.app.handlers.undo_post.remove(workspace_undo_post)
    if workspace_redo_post in bpy.app.handlers.redo_post:
        bpy.app.handlers.redo_post.remove(workspace_redo_post)
    if track_scene_changes in bpy.app.handlers.depsgraph_update_post:
        bpy.app.handlers.depsgraph_update_post.remove(track_scene_changes)
    if _header_draw:
        header_type = bpy.types.CONSOLE_HT_header
        bpy.utils.unregister_class(header_type)
        header_type.draw = _header_draw
        bpy.utils.register_class(header_type)
    for keymap, item in _keymaps:
        keymap.keymap_items.remove(item)
    _keymaps.clear()
    from . import snapshot_service, write_roots
    snapshot_service.stop()  # Uncommitted ingestion is discarded; full copies stay authoritative.
    write_roots.revoke_all()
    for controller in _controllers.values():
        controller.close()
        _sessions.update(controller.state)
    from . import worker_mirror_close
    worker_mirror_close.wait_closed()   # Their closes ran in parallel (A′): one bound for all, never one per chat.
    if _sessions:
        _sessions.save()
    _controllers.clear()
    _controller = _sessions = _connections = None
    _drafts.clear()
    _memory_keys.clear()
    connection_form.clear_memory_routes()
    console._versions.clear()
    console._states.clear()
    from . import change_feed
    change_feed.clear()
    _header_states.clear()
    if _transient_preferences:
        entry = bpy.context.preferences.addons.get(__package__)
        if entry:
            bpy.context.preferences.addons.remove(entry)
        _transient_preferences = False
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)

_LAZY_UI = {"Controller": ("controller", "Controller"), "pump_controller_tools": ("controller", "pump_controller_tools"), "SessionCollection": ("sessions", "SessionCollection"), "ConnectionStore": ("connections", "ConnectionStore"), "ModelCatalogs": ("catalogs", "ModelCatalogs")}

def __getattr__(name):
    target = _LAZY_UI.get(name)
    if target is not None:
        import importlib
        value = getattr(importlib.import_module("." + target[0], __package__), target[1])
        globals()[name] = value
        return value
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
