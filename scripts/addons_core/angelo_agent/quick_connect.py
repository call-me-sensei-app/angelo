# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One-step Connect from the chat: sign in, check and load models without leaving it.

A Connect click satisfies "auto discovery, not auto setup" (``native_suggestions.py``):
1. wait for start-up ``auth status`` check if still running;
2. reuse this mode's existing connection, or add one with ``ConnectionStore.add``;
3. run browser sign-in through ``NativeAuthentication``, then re-run status check (``ui.pump``);
4. bind this chat with ``ui.choose_model_connection`` and wait until its models load.
Failures stay inline with retry; Preferences is never opened on the person's behalf.
"""

import sys
import time
import uuid

import bpy
from bpy.props import IntProperty, StringProperty
from bpy.types import Operator

from . import grant_guard  # noqa: E402  (only the person grants: grant_guard.grant)
from . import first_run
from .display_text import error_message
from .provider_registry import CODING, is_coding, uses_key
from .ui_text import iface_, n_

# mode -> {"session", "record", "created", "phase", "reason", "fields", "bound", "started"};
# "reason" is an untranslated message id, filled from "fields" when it is drawn.
_flows = {}
_reconnects = {}  # Token -> an exact chat/record watcher; never shares the welcome mode key.
# A pending "Use an API key" form: the records that existed before it opened.
_key_form = {}
KEY_FORM_SECONDS = 1800
CHECKING_SECONDS = 60


def flow(mode):
    return _flows.get(mode)


def active_flows():
    """Shallow copy of active/failed welcome flows (read-only snapshot for Preferences UI)."""
    return dict(_flows)


def clear_key_form():
    """Forget any pending chat API-key form watcher (sheet cancelled, lost, or switched to subscription)."""
    _key_form.clear()


def feedback(mode, item):
    """Display text for a running or failed Connect row, including its retry details."""
    if item is None or item["phase"] == "done":
        return ""
    if item["phase"] == "failed":
        try:
            return iface_(item["reason"], **item["fields"])
        except (KeyError, IndexError, ValueError):
            return iface_(item["reason"])
    return iface_(first_run.phase_text(item["phase"], mode))


def _identity(record):
    return record["mode"] if record["reuse_native"] else record["id"]


def _reusable(store, mode, ready):
    """This mode's existing connection: the one reusing the computer's sign-in first, then a ready one."""
    native = store.native_connection(mode)
    if native:
        return native
    records = [r for r in store.records.values() if r["mode"] == mode]
    return next((r for r in records if ready(r)), records[0] if records else None)


def _redraw_preferences():
    """Invalidate the AI Providers page's short model cache and redraw Preferences when open."""
    host = sys.modules.get(__package__ + ".providers_page_host")
    if host is not None and hasattr(host, "_model_cache"):
        host._model_cache[:] = [0.0, None]
    prefs = sys.modules.get(__package__ + ".preferences_ui")
    if prefs is not None and hasattr(prefs, "redraw"):
        prefs.redraw()


def record_failure(mode, reason, **fields):
    """Record a synchronous refusal so Preferences and chat display it inline instead of failing silently."""
    existing = _flows.get(mode)
    if mode not in first_run.CONNECT or (existing is not None and existing.get("phase") not in {"failed", "done"}):
        return
    _flows[mode] = {"token": uuid.uuid4().hex, "session": "", "record": None, "created": False, "phase": "failed",
                    "reason": str(reason or first_run.CONNECT[mode]["retry"]), "fields": dict(fields),
                    "bound": False, "started": time.monotonic()}
    _redraw_preferences()


def start(ui, controller, mode):
    """Begin (or retry) connecting ``mode`` for ``controller``'s chat. Returns False if already running."""
    if mode not in first_run.CONNECT:
        raise ValueError("This subscription can't connect in one step")
    existing = _flows.get(mode)
    if existing is not None and existing["phase"] not in {"failed", "done"}:
        return False   # Already running (in this or another chat): avoid racing a duplicate click into an in-flight flow.
    if controller.busy:
        raise RuntimeError(iface_("Stop the current turn before connecting"))
    unavailable = _unavailable(mode, ui._authentication.status.get(mode))
    if unavailable is not None:
        raise RuntimeError(iface_(unavailable))
    item = {"token": uuid.uuid4().hex, "session": controller.state["id"], "record": None, "created": False,
            "phase": "checking", "reason": "", "fields": {}, "bound": False, "started": time.monotonic()}
    _flows[mode] = item
    try:
        _advance(ui, mode)
    except Exception:
        if _flows.get(mode) is item:
            if existing is not None:
                _flows[mode] = existing
            else:
                _flows.pop(mode, None)
        _drop_unfinished(ui, item)
        raise
    controller.version += 1
    _redraw_preferences()
    return True


start = grant_guard.entry(start)


def _unavailable(mode, status):
    """Why ``mode`` can't be connected now (untranslated), or None. A Gemini subscription is decided by one
    eligibility check, whose own reason it gives (such as an organization policy installed on this computer), then by
    its CLI having been found; ``installed() is None`` means startup discovery is still running (waited in checking)."""
    if mode == "gemini_subscription":
        from . import gemini_subscription
        reason = gemini_subscription.eligibility()
        if reason is not None:
            return reason
        return first_run.CONNECT[mode]["install"] if gemini_subscription.installed() is False else None
    return None if first_run.runtime_available(mode, status) else first_run.CONNECT[mode]["install"]


def watch_reconnect(ui, controller, connection_id):
    """Watch the exact login the operator already started, independently of other chats and welcome flows."""
    record = ui.connections().records.get(connection_id)
    if not record or record["mode"] not in first_run.CONNECT or controller.selection_connection_id != connection_id:
        return
    attempt = ui._authentication.attempt(_identity(record))
    if attempt is None:
        return  # A watcher cannot invent an accepted authentication attempt.
    for token, item in list(_reconnects.items()):
        if item["controller"] is controller and item["record"] == connection_id:
            _reconnects.pop(token)  # Only this chat's earlier retry; its old Cancel token is now inert.
    token = uuid.uuid4().hex
    _reconnects[token] = {"token": token, "mode": record["mode"], "session": controller.state["id"],
        "controller": controller, "record": connection_id, "created": False, "phase": "signing_in",
        "reason": "", "fields": {}, "bound": False, "started": time.monotonic(),
        "reconnect_identity": _identity(record), "reconnect_attempt": attempt,
        "reconnect_profile": (record["mode"], record["reuse_native"], record.get("native_profile"))}


def reconnect_flow(controller):
    return next((item for item in _reconnects.values() if item["controller"] is controller
                 and item["session"] == controller.state["id"]
                 and item["record"] == controller.selection_connection_id), None)


def cancel_reconnect(ui, controller, token):
    item = _reconnects.get(token)
    if item is None or item["controller"] is not controller or not _reconnect_current(ui, item):
        return False
    _reconnects.pop(token)
    ui._authentication.cancel(item["reconnect_identity"], attempt=item["reconnect_attempt"])
    return True


def _reconnect_current(ui, item):
    controller = ui._controllers.get(item["session"])
    record = ui.connections().records.get(item["record"])
    return bool(controller is item["controller"] and controller.state["id"] == item["session"]
                and controller.selection_connection_id == item["record"] and record
                and (record["mode"], record["reuse_native"], record.get("native_profile")) == item["reconnect_profile"]
                and controller.selection_provider == record["mode"] and _identity(record) == item["reconnect_identity"]
                and ui._authentication.attempt(item["reconnect_identity"]) == item["reconnect_attempt"])


def _advance(ui, mode, item=None):
    item = _flows[mode] if item is None else item
    store, auth = ui.connections(), ui._authentication
    if item["record"] is None:
        if mode == "gemini_subscription":
            from . import gemini_subscription
            cli_state = gemini_subscription.installed()
            if cli_state is False or (cli_state is None and time.monotonic() - item["started"] > CHECKING_SECONDS):
                _fail(ui, item, first_run.CONNECT[mode]["install"])
                return
            if cli_state is None:
                if not item.get("probing_install"):
                    item["probing_install"] = True
                    gemini_subscription.refresh_installed_later(ui.state_directory(), ui.connection_directory())
                return
        if mode in auth.running:
            if time.monotonic() - item["started"] > CHECKING_SECONDS:
                _fail(ui, item, first_run.CONNECT[mode]["retry"])
            return  # The start-up status check decides whether the sign-in can be reused.
        record = _reusable(store, mode, ui.connection_ready)
        if record is None:
            # Same rule as the Add-connection form: reuse only a signed-in default profile.
            reuse = str(auth.status.get(mode, "")).startswith("Connected to ")
            record = store.add(first_run.CONNECT[mode]["provider"], "SUBSCRIPTION", reuse_native=reuse, group=CODING)
            item["created"] = True
            item["created_record"] = dict(record)
        item["record"] = record["id"]
        if not ui.connection_ready(record):
            if _identity(record) not in auth.running:
                # The provider's own browser sign-in; completion re-checks status in ui.pump.
                item["auth_identity"] = _identity(record)
                item["auth_attempt"] = auth.start(record["mode"], ui.connection_settings(record["mode"], record=record),
                                                   ui.state_directory(), login=True, identity=item["auth_identity"])
            elif not str(auth.status.get(_identity(record), "")).startswith("Complete sign-in"):
                item["waiting_check"] = True
    record = store.records.get(item["record"])
    if record is None:
        _fail(ui, item, n_("The connection was removed. Try again."))
        return
    identity = _identity(record)
    if "reconnect_identity" in item and not _reconnect_current(ui, item):
        item["phase"] = "done"  # An old notice cannot rebind a changed chat/profile.
        return
    if identity in auth.running:
        item["phase"] = "signing_in" if str(auth.status.get(identity, "")).startswith("Complete sign-in") else "checking"
        return
    if not ui.connection_ready(record):
        if item.pop("waiting_check", False):
            # A pre-existing status check finished signed out: now start the explicit login once.
            item["auth_identity"] = identity
            item["auth_attempt"] = auth.start(record["mode"], ui.connection_settings(record["mode"], record=record),
                                               ui.state_directory(), login=True, identity=identity)
            item["phase"] = "signing_in" if str(auth.status.get(identity, "")).startswith("Complete sign-in") else "checking"
            return
        # Neither running nor signed in: the browser sign-in or its re-check failed; a Gemini refusal says its own.
        from . import gemini_subscription
        own, own_fields = (gemini_subscription.own_refusal_parts(auth.status.get(identity))
                           if mode == gemini_subscription.MODE else (None, {}))
        _fail(ui, item, own or first_run.CONNECT[mode]["retry"], **own_fields)
        return
    _bind(ui, item, record)


def _bind(ui, item, record):
    controller = ui._controllers.get(item["session"])
    if controller is None:
        item["phase"] = "done"
        return
    catalogs = ui.catalogs()
    if not item["bound"]:
        if not catalogs.entries.get(record["id"]):
            catalogs.invalidate(record["id"])   # Clear any cached empty [] or prior error so retry re-fetches.
            catalogs.errors.pop(record["id"], None)
        ui.choose_model_connection(controller, record["id"])
        item["bound"] = True
        item["phase"] = "loading"
    error = catalogs.errors.get(record["id"])
    same_chat = getattr(controller, "selection_connection_id", record["id"]) == record["id"]
    if (same_chat and controller.selection_models) or catalogs.entries.get(record["id"]):
        item["phase"] = "done"
    elif error:
        from . import gemini_subscription   # A Gemini refusal is shown whole, translated (never cut at 160).
        own, own_fields = (gemini_subscription.own_refusal_parts(error)
                           if record["mode"] == gemini_subscription.MODE else (None, {}))
        if own:
            _fail(ui, item, own, **own_fields)
        else:
            _fail(ui, item, n_("Signed in, but models didn't load: {error}"), error=str(error)[:160])
    elif record["id"] in catalogs.entries and record["id"] not in getattr(catalogs, "loading", ()):
        _fail(ui, item, n_("Your account is connected, but it offered this chat no models. Try again, or check your plan with the provider."))


def _owns_created_setup(ui, item, record):
    if not item.get("created") or record != item.get("created_record"):
        return False
    identity = item.get("auth_identity", _identity(record))
    return ui._authentication.attempt(identity) == item.get("auth_attempt")


def _drop_unfinished(ui, item):
    record = ui.connections().records.get(item.get("record")) if item.get("created") else None
    if record and _owns_created_setup(ui, item, record) and not record["reuse_native"] and not ui.connection_ready(record):
        ui.catalogs().invalidate(record["id"])
        try:
            ui.connections().remove(record["id"])
        except OSError as error:   # Not saved (its file held open): it stays listed for the person to remove.
            print("Angelo: an unfinished connection could not be removed:", type(error).__name__)
        else:
            item.update(record=None, created=False)
            _signed_out(ui, record)


def _fail(ui, item, reason, **fields):
    """Show the reason with a retry; drop a connection this click created that never became ready."""
    item.update(phase="failed", reason=reason, fields=fields)
    _drop_unfinished(ui, item)


def _signed_out(ui, record):
    """A Gemini subscription removed here goes as a removal from AI Providers does: its home and sign-in with it
    (``antigravity_signin.sign_out``)."""
    if record["mode"] == "gemini_subscription":
        from . import antigravity_signin
        settings = dict(ui.connection_settings(record["mode"], record=record))
        settings.setdefault("auth_directory", ui.state_directory())
        antigravity_signin.sign_out_later(settings)


def cancel(ui, mode, *, token=None):
    """Stop this exact welcome flow; a drawn Cancel cannot resolve a later mode-key replacement."""
    item = _flows.get(mode)
    if item is None or (token is not None and item["token"] != token):
        return False
    _flows.pop(mode)
    try:
        if not item["record"]:
            return True
        store = ui.connections()
        record = store.records.get(item["record"])
        if record is None:
            return True
        owns_attempt = (item.get("auth_attempt") is not None
                        and ui._authentication.attempt(item["auth_identity"]) == item["auth_attempt"])
        if owns_attempt:
            ui._authentication.cancel(item["auth_identity"], attempt=item["auth_attempt"])
        _drop_unfinished(ui, item)
        return True
    finally:
        _redraw_preferences()


cancel = grant_guard.entry(cancel)   # Never a script's: ACCOUNT_OPERATORS.


def watch_key_form(ui, controller):
    """Bind this chat to the coding connection the API-key form is about to create, once it is ready."""
    _key_form.clear()
    _key_form.update(session=controller.state["id"], before=set(ui.connections().records), started=time.monotonic())


def _advance_key_form(ui):
    if not _key_form:
        return
    if time.monotonic() - _key_form["started"] > KEY_FORM_SECONDS:
        _key_form.clear()
        return
    created = [r for i, r in ui.connections().records.items()
               if i not in _key_form["before"] and is_coding(r) and uses_key(r["mode"])]
    if created and ui.connection_ready(created[0]):
        item = {"session": _key_form["session"], "bound": False, "phase": "loading", "reason": "", "fields": {}}
        _key_form.clear()
        _bind(ui, item, created[0])


def _signature():
    return (tuple(sorted((mode, item["phase"], item["reason"], tuple(sorted(item.get("fields", {}).items())))
                         for mode, item in _flows.items())),
            tuple(sorted((token, item["phase"], item["reason"], tuple(sorted(item.get("fields", {}).items())))
                         for token, item in _reconnects.items())), bool(_key_form))


def pump(ui):
    """Advance every flow on the main thread (``ui.pump``); True when the chat card must redraw."""
    before = _signature()
    connected = False
    for mode in list(_flows):
        item = _flows[mode]
        if (item.get("auth_attempt") is not None
                and ui._authentication.attempt(item["auth_identity"]) != item["auth_attempt"]):
            _flows.pop(mode)  # A newer explicit login owns this identity; the earlier welcome cannot bind it.
            continue
        if item["phase"] == "failed":
            continue
        if item["phase"] != "done":
            try:
                _advance(ui, mode)
            except (RuntimeError, ValueError, OSError) as error:
                _fail(ui, item, n_("Couldn't connect: {error}"), error=str(error)[:200])
        if item["phase"] == "done":
            _flows.pop(mode, None)
            connected = True
    if connected:  # Once something connected in this chat, an earlier failed welcome attempt is no longer news.
        for mode in [m for m, item in _flows.items() if item["phase"] == "failed"]:
            _flows.pop(mode)
    for token, item in list(_reconnects.items()):
        if not _reconnect_current(ui, item):
            _reconnects.pop(token)  # A closed/switched chat cannot be rebound and releases its watcher reference.
            continue
        if item["phase"] != "failed":
            try:
                _advance(ui, item["mode"], item)
            except (RuntimeError, ValueError, OSError) as error:
                _fail(ui, item, n_("Couldn't connect: {error}"), error=str(error)[:200])
        if item["phase"] == "done":
            _reconnects.pop(token)
    try:
        _advance_key_form(ui)
    except (RuntimeError, ValueError, OSError):
        _key_form.clear()
    changed = _signature() != before
    if changed:
        _redraw_preferences()
    # A flow in progress shows a spinner, so its card redraws every pump while it runs (a team sign-in too;
    # without the team module loaded there is none).
    team = sys.modules.get(__package__ + ".team_account_ui")
    return (changed or any(item["phase"] not in {"failed", "done"} for item in _flows.values())
            or any(item["phase"] not in {"failed", "done"} for item in _reconnects.values())
            or bool(team and team.signing_in()))


def reset():
    _flows.clear()
    _reconnects.clear()
    _key_form.clear()


class ANGELO_OT_quick_connect(Operator):
    bl_idname = "angelo.quick_connect"
    bl_label = "Connect AI Account"
    bl_description = "Connect this chat to your AI subscription, signing in through the provider's own browser page"
    mode: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        from . import ui
        try:
            return {'FINISHED'} if start(ui, ui.get_controller(), self.mode) else {'CANCELLED'}
        except (RuntimeError, ValueError, OSError) as error:
            msg = error_message(error)
            record_failure(self.mode, msg)
            self.report({'ERROR'}, msg)
            return {'CANCELLED'}


class ANGELO_OT_quick_connect_cancel(Operator):
    bl_idname = "angelo.quick_connect_cancel"
    bl_label = "Cancel Connecting"
    mode: StringProperty(options={'SKIP_SAVE'})
    flow_token: StringProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        from . import ui
        cancel(ui, self.mode, token=self.flow_token)
        return {'FINISHED'}


class ANGELO_OT_chat_example(Operator):
    bl_idname = "angelo.chat_example"
    bl_label = "Use Example Prompt"
    bl_description = "Put this example in the message box; press Return to send it"
    index: IntProperty(options={'SKIP_SAVE'})

    def execute(self, context):
        from . import console, chat_view
        area = context.area
        examples = first_run.suggestions()
        if not (0 <= self.index < len(examples)) or not area or not console.is_chat(area) or not area.spaces.active.history:
            return {'CANCELLED'}
        value = examples[self.index]
        chat_view.set_draft(area.spaces.active.history[-1], value, len(value))
        return {'FINISHED'}


from .acp_harness_ui import ANGELO_OT_connect_acp_harness  # noqa: E402
from .opencode_ui import ANGELO_OT_connect_opencode  # noqa: E402

CLASSES = (ANGELO_OT_connect_acp_harness, ANGELO_OT_connect_opencode, ANGELO_OT_quick_connect,
           ANGELO_OT_quick_connect_cancel, ANGELO_OT_chat_example)


def register():
    reset()
    for cls in CLASSES:
        bpy.utils.register_class(cls)
    from . import providers_page_host  # The AI Providers canvas page's input (doc/angelo/ai_providers.rst).
    providers_page_host.register()   # The page reads its hero's art while it is shown (providers_page_model).


def unregister():
    from . import providers_page_host
    providers_page_host.unregister()
    reset()
    for cls in reversed(CLASSES):
        bpy.utils.unregister_class(cls)


grant_guard.guard(ANGELO_OT_quick_connect)   # Only the person's click grants (grant_guard).
