# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Main-thread owner of local CLI access: preference, listener, External conversations.

Everything here runs from ``ui.pump`` on Blender's main thread. The listener
and connection threads (``external_cli``/``external_service``) never touch
``bpy`` or a controller; they queue ``Work`` that ``ExternalHost.drain``
claims here. Reads go through the real ``Controller.request_tool`` path under
a fenced host request and execute in the shared ``ToolDispatchBudget``.

Each client label maps to one ``External: <label>`` conversation, recorded in
``<state>/cli/clients.json``. It rotates only through ``angelo session new``.
After a document load the conversation is invalid like any chat and calls
report ``stale`` until that explicit rotation.
"""

import os
import tempfile
import time
from pathlib import Path

from . import app_policy, change_clock, managed_policy, product_env
from .external_agent import AgentChannels, AgentUi
from .external_visibility import VisibilityUi
from .external_app_names import conversation_title, display_name, first_row
from .external_clients import AppRegistry
from .display_text import DETAILS, Text, own_words, shown
from .chat_settings import clean_options
from .external_cli import LocalCliServer, TransportUnavailable, key_id
from .external_cli_reasons import held_by
from .external_requests import AuditLog, ClientRegistry, external_label  # noqa: F401 (re-exported)
from .external_service import RequestService
from .invocations import MAX_MUTATION_IDS, InvocationGuardError, document_digest
from .sessions import SessionStore
from .ui_text import iface_, n_, notice

# The listener's two steady states, shown translated in Preferences (any other status is an error, shown as written).
OFF, LISTENING = n_("Off"), n_("Listening")
# The card's status when access is off by itself, translated there (``display_text.shown``; MW-4).
UNAVAILABLE = n_("Unavailable: {reason}")
DISABLED_BY = n_("Disabled by {variable}=1")
STOPPED = n_("Access stopped after an internal error ({details}). Turn access off and on to try again.")


def status_parts():
    """``(short, reason)`` of the status for a chip: a failure's short word ("Unavailable", "Stopped", "Off") and its
    whole sentence for a line of its own, or ``(status, None)``. A sentence in the chip ran under the switch beside it
    (Windows card captures, UI audit 2.2.0)."""
    status = status_text()
    template = getattr(status, "template", None)
    short = {UNAVAILABLE: n_("Unavailable"), STOPPED: n_("Stopped"), DISABLED_BY: OFF, managed_policy.CLI_OFF: OFF,
             managed_policy.SIGN_IN_REQUIRED: OFF}.get(template)   # The policy's sentence is the card's lock line.
    return (short, status) if short else (status, None)
# ANGELO_DISABLE_LOCAL_CLI=1 (or a deprecated spelling, see product_env) keeps the listener closed.
KILL_SWITCH_NAME = "DISABLE_LOCAL_CLI"
KILL_SWITCH = product_env.names(KILL_SWITCH_NAME)[0]
# Session headers require a coding provider mode; External conversations never start one.
EXTERNAL_PROVIDER = "codex_subscription"
COMPOSER_NOTICE = "External app: approvals and Stop only"
DRAIN_ITEMS = 8
DRAIN_SECONDS = 0.004
RETRY_START_SECONDS = 5.0


class UiEnvironment(AgentUi, VisibilityUi):
    """The host's only view of ``ui``; tests substitute a bpy-free double."""

    def __init__(self, ui):
        self.ui = ui

    def state_directory(self):
        return self.ui.state_directory()

    def document_key(self):
        return self.ui.document_key()

    def controllers(self):
        return self.ui._controllers

    def sessions(self):
        self.ui.get_controller()  # Creates the index and makes ui.pump service _controllers.
        return self.ui._sessions

    def access_requested(self):
        prefs = self.ui.preferences()
        return bool(prefs is not None and getattr(prefs, "allow_local_cli", False))

    def make_controller(self, session_id):
        self.sessions()
        controller = self.ui.Controller(self.state_directory(), session_id=session_id)
        from .document_identity import restore
        restore(controller, self.ui)   # As ui.get_controller: a conversation about another file waits for it.
        # As ui.get_controller binds every chat: the snapshot an app's first approved edit is preceded by.
        controller.checkpoint_factory = lambda target=controller: self.ui.capture_checkpoint(target)
        return controller

    def describe(self):
        import bpy
        from importlib import import_module
        version = import_module(__package__).bl_info["version"]
        return {"blender_version": bpy.app.version_string, "addon_version": ".".join(map(str, version))}

    def private_roots(self):
        import bpy
        roots = [(self.state_directory(), "<angelo-state>"), (self.ui.connection_directory(), "<angelo-connections>"),
                 (tempfile.gettempdir(), "<temp>"), (str(Path.home()), "<home>")]
        if bpy.data.filepath:
            roots.append((str(Path(bpy.data.filepath).parent), "<project>"))
        return roots


class ExternalHost(AgentChannels):
    def __init__(self, environment, *, server_factory=LocalCliServer, environ=None, runtime_directory=None):
        self.env = environment
        self.server_factory = server_factory
        self.environ = os.environ if environ is None else environ
        self.runtime_directory = runtime_directory
        self.server = self.service = None
        self.status = "Off"
        self.closing = False
        self.failed = False  # After an internal error, stay off until the toggle is cycled.
        self.holder = None   # (version, pid) of another Angelo build that has access; start retries until it's free.
        self.mapping = {}
        self._retry_after = 0.0
        self._snapshot = {}
        # Connected MCP apps (external_clients): records and the listener's key view, reloaded when the
        # registry changes.
        self._apps, self._app_keys, self._apps_stamp = {}, {}, None
        # Apps working through Angelo's agent (external_agent): parked reads, recent sends, conversations each had.
        self._agent_waiters, self._sends, self._owned, self._tasks = [], {}, {}, {}
        self._goals = {}   # label -> conversation -> the goal the app's newest send carried (external_agent._state).
        self._held = {}   # label -> task -> (its pending message, the task it joined): external_status.track.
        self._looks, self._views = {}, {}   # Each app's last looks (throttle) and its viewport pictures (pruned).
        self._policy = None   # The effective policy this tick (managed_policy.current), read by every app command.

    # Lifecycle ---------------------------------------------------------------

    def wanted(self):
        reason = kill_switch_reason(self.environ)
        if reason:
            return False, reason
        if not (policy := managed_policy.current()).allow_local_cli_access:   # AllowLocalCLIAccess: socket closed.
            return False, managed_policy.off_reason(policy, "allow_local_cli_access", managed_policy.CLI_OFF)
        if not self.env.access_requested():
            return False, "Off"
        return True, ""

    def pump(self):
        self.follow_policy(managed_policy.current())
        wanted, reason = self.wanted()
        if not wanted:
            if self.server is not None:
                self.stop(reason)
            self.status, self._retry_after, self.failed, self.holder = reason, 0.0, False, None
            return
        if self.failed or self.server is None and not self.start():
            return
        failure = getattr(self.server, "failure", None)
        if failure:   # The listener stopped by itself: access is off until a fresh start (a new pipe name) succeeds.
            self.stop(Text(UNAVAILABLE, reason=own_words(failure)))
            self._retry_after = time.monotonic() + RETRY_START_SECONDS
            return
        self.publish()
        self.drain()
        self.pump_agents()

    def apps(self):
        """Connected MCP apps, name -> record (main thread)."""
        return self._apps

    def follow_policy(self, policy):
        """Take this tick's effective policy (``app_policy``). An app the new policy no longer lets work (refused
        outright, or now only looking) loses its work in Angelo at once, as on a Disconnect (``external_access``);
        the first tick only records it (nothing ran yet). Costs a tuple comparison while the policy is unchanged."""
        previous, self._policy = self._policy, policy
        from . import addon_servers   # AllowAddOnServers: the add-on side of the same policy (a comparison).
        addon_servers.follow(policy)
        addon_servers.remember_message()   # Threads refuse in the person's language too (Blender translates here only).
        from . import addon_server_notice   # An add-on's server stopped since the last tick, or its notice waiting.
        addon_server_notice.pump()
        if previous is None or app_policy.state(previous) == app_policy.state(policy):
            return
        from . import external_access
        for label, record in sorted(self._apps.items()):
            kind = record.get("app")
            for action in (None, "send"):   # Refused outright (its queued commands and parked reads too), else only
                why = app_policy.refusal(policy, kind, action)   # looking from now on (reads go on).
                if why is not None and app_policy.reason(previous, kind, action) is None:
                    if action is None:
                        if self.service is not None:
                            self.service.work.fail_label(label, self.refused(why))
                        for waiter in [w for w in self._agent_waiters if w["label"] == label]:
                            self._agent_waiters.remove(waiter)   # Answered with the policy, never "not open".
                            if waiter["work"].response is None:
                                waiter["work"].complete(self.refused(why))
                    external_access.revoke(self, label, str(why), looking=action is not None)
                    break

    def refused(self, why):
        """The answer an app gets when the organization's policy refuses its command: English only, since everything
        in it reaches the app's model (MCP has no channel for the person alone); ``reason`` names the policy. The
        person reads the reason in their language in Angelo (the External AI apps card, the conversation's notice)."""
        return {"code": "refused", "message": str(why), "result": {"reason": app_policy.REASON}}

    def reload_apps(self, force=False):
        """Re-read the app registry when it changed; a person's Connect or Disconnect takes effect on the next tick."""
        registry = AppRegistry(self.env.state_directory())
        stamps = []
        keys = sorted(registry.keys.iterdir()) if registry.keys.is_dir() else []
        for path in (registry.path, registry.keys, *keys):
            try:
                info = path.stat()   # A stat in the clock's current tick (Windows) is read again next tick.
                stamps.append(change_clock.cache_key(info, (info.st_mtime_ns, info.st_size, info.st_mode)))
            except OSError:
                stamps.append(None)
        if force or stamps != self._apps_stamp:
            before, keys = set(self._apps), dict(self._app_keys)
            self._apps, self._app_keys, self._apps_stamp = registry.load(), registry.snapshot(), stamps
            from . import external_access
            ended = {label: "This app was disconnected in Angelo" for label in before - set(self._apps)}
            ended.update({label: "This app was connected again with a new key in Angelo" for label in keys
                          if label in self._app_keys and keys[label] != self._app_keys[label]})   # A reconnect too.
            for label, why in sorted(ended.items()):   # Its work in flight and queued ends now.
                if self.service is not None:
                    self.service.work.fail_label(label, {"code": "unavailable", "message": why})
                external_access.revoke(self, label, why)

    def start(self):
        if time.monotonic() < self._retry_after:
            return False
        directory = self.env.state_directory()
        self.mapping = ClientRegistry(directory).load()
        service = RequestService(lambda: self._snapshot, audit=AuditLog(Path(directory) / "cli" / "audit.jsonl"))
        self.reload_apps(force=True)
        server = self.server_factory(directory, service.handle, describe=service.describe,
                                     runtime_directory=self.runtime_directory, apps=lambda: self._app_keys,
                                     reserved=lambda: frozenset(self._apps))
        try:
            server.start()
        except TransportUnavailable as error:
            self.status = Text(UNAVAILABLE, reason=own_words(error.args[0] if error.args else error))
            self._retry_after = time.monotonic() + RETRY_START_SECONDS
            self.holder = error.holder
            return False
        self.server, self.service, self.closing, self.holder = server, service, False, None
        self.status = LISTENING
        self.publish()
        return True

    def stop(self, reason="Off"):
        """Close the listener and end every app's access (``external_access``); queued work reports unavailable."""
        server, service = self.server, self.service
        self.server = self.service = None
        if service is not None:
            service.closing = True
            service.work.fail_all({"code": "unavailable", "message": "Local CLI access was turned off"})
        self.closing = True
        try:
            from . import external_access
            for label in sorted(set(self._apps) | set(self._owned)):
                external_access.revoke(self, label, "Access for external apps was turned off")
            self.close_agents("Access for external apps was turned off")
        finally:
            self.closing = False
            if server is not None:
                server.stop()
            self._snapshot = {}
            self.status = reason

    def publish(self):
        """Immutable view for connection threads; rebuilt only on the main thread."""
        self.reload_apps()
        self._snapshot = {"document": document_digest(repr(self.env.document_key())),
                          "conversations": dict(self.mapping),
                          "instance": getattr(self.server, "instance", None), **self.env.describe()}

    # Main-thread work ----------------------------------------------------------

    def drain(self):
        deadline = time.monotonic() + DRAIN_SECONDS
        handlers = {"status": self.handle_status, "session_new": self.handle_session_new,
                    "agent": self.handle_agent}
        for index in range(DRAIN_ITEMS):
            # The first item runs even past the deadline, so a tick that starts late still serves a waiting request.
            if self.service is None or index and time.monotonic() >= deadline:
                return
            work = self.service.work.take()
            if work is None:
                return
            if not work.claim():
                continue  # The waiter timed out first; abandoned work never runs.
            client = getattr(work, "client", None)
            if getattr(client, "app", False) and (client.label not in self._apps or
                                                  client.key != key_id(self._app_keys.get(client.label))):
                # Authorized again here, on the main thread: a command admitted before a Disconnect, or proved with a
                # key a reconnect replaced, never runs after it.
                work.complete({"code": "unavailable", "message": "This app was disconnected or connected again in "
                               "Angelo; connect it and send again"})
                continue
            if getattr(client, "app", False):   # The organization's policy, for every app command (app_policy).
                action = (app_policy.action_of(work.payload) if work.kind == "agent" else
                          "new_chat" if work.kind == "session_new" else None)
                why = app_policy.refusal(self._policy or managed_policy.current(),
                                         self._apps[client.label].get("app"), action)
                if why is not None:
                    work.complete(self.refused(why))
                    continue
            try:
                handlers[work.kind](work)
            except Exception as error:
                # Never leave a waiter hanging; the listener is optional, the chat pump is not.
                work.complete({"code": "unavailable", "message": "Angelo could not process the CLI request "
                               f"({type(error).__name__}: {error})"})
                if not isinstance(error, (OSError, ValueError, RuntimeError, InvocationGuardError)):
                    raise

    def conversation(self, label, *, create):
        directory = self.env.state_directory()
        controllers = self.env.controllers()
        identity = self.mapping.get(label)
        if identity in controllers:
            controller = controllers[identity]
        elif identity and SessionStore(directory, identity).path.is_file():
            controller = controllers[identity] = self.env.make_controller(identity)
        else:
            controller = None
        if controller is not None and controller.state.get("external_app") and label not in self._apps:
            controller = None   # A disconnected app's conversation is never a keyless client's under its name.
        if controller is None:
            if not create:
                return None
            identity = self.create_conversation(label)
            controller = controllers[identity] = self.env.make_controller(identity)
        controller.external_client = label
        if create and label in self._apps:   # The app's own message on its connection now (external_access).
            from .external_access import stamp
            stamp(controller, self._apps[label])
        return controller

    def create_conversation(self, label, previous=None, approval=None):
        """A fresh External conversation for ``label``. ``approval``: the mode of the conversation it replaces (a new
        chat, a move after a load), which a fresh one never loosens (``external_settings.stricter``)."""
        from .external_settings import stricter
        directory = self.env.state_directory()
        state = SessionStore(directory).new(EXTERNAL_PROVIDER)
        # The chat default (Approve for me: bounded typed edits run, scripts and other effects ask), as a new chat;
        # RequireAskForEdits still makes it Ask. Angelo's agent's scripts take the person's standing consents as in any
        # chat (trusted_scripts). A CLI label stays in Ask (external_cli.rst).
        state["options"] = clean_options({} if label in self.apps() else {"approval": "ASK"})
        if label in self._apps:   # Stamped from its start (a new chat, a move too): revoked holds across a restart.
            from .external_access import stamp_value
            state["external_app"] = stamp_value(directory, label, self._apps[label])
        for floor in (approval, self._apps.get(label, {}).get("approval")):   # The conversation it replaces, and the
            if floor:   # mode the app's last conversation ended in (a delete too): the person's stricter choice holds.
                state["options"]["approval"] = stricter(state["options"]["approval"], floor)
        state["messages"].append(first_row(self._apps, label))   # "External: Claude Code", never "claude-code".
        app = state["messages"][-1]["app"]
        if label in self.apps():
            note = notice("MCP app '{label}' works with Angelo's agent here. Approve or decline what the agent asks, "
                          "press Stop to end its work and Undo or restore as in any chat. The app can never approve.",
                          label=display_name(label, app))
        elif previous:
            note = notice("Local CLI client '{label}'. It reads Angelo's status only and runs no tool: no scene, file, "
                          "memory, billing or provider changes. Rotated from conversation {previous} by `angelo session "
                          "new`.", label=label, previous=previous)
        else:
            note = notice("Local CLI client '{label}'. It reads Angelo's status only and runs no tool: no scene, file, "
                          "memory, billing or provider changes.", label=label)
        state["messages"].append({"role": "system", **note})
        # The choice a new chat already inherits (``ui.new_chat``): the chat on screen's ready connection and its
        # model. An External conversation must not silently switch away from the ready connection the person chose.
        # No shown chat or ready connection leaves it unbound; approval floors above remain unchanged.
        try:
            from . import ui
            from .chat_settings import stored_options
            from .new_chat_model import inherited_model, remembered
            shown = ui.get_controller()
            record = ui.connection_record(shown) if shown is not None else None
            if record is not None and ui.connection_ready(record):
                state["provider"] = record["mode"]
                state["connection_id"] = record["id"]
                models = shown.models or shown.selection_models or []
                chosen = stored_options(shown.state.get("options")).get("model") or ""
                model = inherited_model(chosen, shown.selection_connection_id, record["id"], models)
                if not model:   # The chat on screen never picked one: the model the person last chose here.
                    model = inherited_model(remembered(directory, record["id"]), record["id"], record["id"], models)
                if model:
                    state["model"] = model
                    state["options"] = stored_options(state.get("options") | {"model": model})
        except (ImportError, RuntimeError, ValueError, AttributeError, KeyError):
            # Non-GUI hosts do not import bpy; a missing UI/ready connection leaves the chat unbound.
            pass
        SessionStore(directory, state["id"]).save(state)
        sessions = self.env.sessions()
        sessions.update(state)
        sessions.save()
        ClientRegistry(directory).save({label: state["id"]})   # Only this app's: another instance's stay as they are.
        self.mapping = dict(self.mapping, **{label: state["id"]})
        return state["id"]

    def _reply(self, work, controller, code, message, **fields):
        fields.setdefault("document", document_digest(repr(self.env.document_key())))
        fields.setdefault("conversation", controller.state["id"] if controller is not None else None)
        if fields.get("result") is not None:
            # Captured now, on the main thread: the projection must not depend on
            # a later snapshot that a concurrent stop may already have cleared.
            fields["projection_roots"] = tuple(self.env.private_roots())
        work.complete(dict(fields, code=code, message=message))

    def handle_status(self, work):
        controller = self.conversation(work.client.label, create=False)
        result = {"phase": 1, "read_only": True, "client": work.client.label, "conversation": None,
                  "commands": ["status", "session new"]}
        if controller is not None:
            identity, ledger = controller.state["id"], controller.state.get("invocations") or {}
            result["conversation"] = {
                "id": identity, "title": conversation_title(first_row(self._apps, work.client.label)),
                "policy": clean_options(controller.state.get("options"))["approval"],
                "document_valid": not controller.document_invalid and controller.document == self.env.document_key(),
                "busy": controller.busy,
                "pending_calls": len(controller.pending),
                "ledger": {"used": len(ledger.get("entries") or {}), "capacity": MAX_MUTATION_IDS,
                           "closed": bool(ledger.get("closed"))}}
        from . import headless_window_app, headless_window_reveal   # A hidden-window session names itself, and once
        if headless_window_app.session():   # shown, says whether the person can see it, and in front
            result["hidden_session"] = headless_window_app.session()   # (mcp_headless_window.rst).
        if headless_window_reveal.fact():
            result["shown"] = headless_window_reveal.fact()
        self._reply(work, controller, "ok", "Local CLI access is on (read-only phase 1)", result=result)

    def handle_session_new(self, work):
        label = work.client.label
        old = self.conversation(label, create=False)
        if old is not None and (old.pending or old.busy):
            return self._reply(work, old, "busy", "The current External conversation still has calls in flight")
        previous = old.state["id"] if old is not None else None
        identity = self.create_conversation(label, previous=previous)
        if old is not None:
            old.emit("message", {"role": "system", **notice("`angelo session new` moved client '{label}' to "
                                 "conversation {identity}. This transcript stays readable.", label=label, identity=identity)})
        controller = self.conversation(label, create=False)
        self._reply(work, controller, "ok", "Started a new External conversation",
                    result={"conversation": identity, "previous": previous})


_host = None
_notice_failed = False


def pump(ui):
    """``ui.pump`` hook. A CLI defect closes the listener; it never breaks the chat pump."""
    global _host
    if _host is None:
        _host = ExternalHost(UiEnvironment(ui))
    try:
        _host.pump()
    except Exception as error:
        from . import swallowed_errors
        swallowed_errors.report("apps' access stopped after an internal error", error, quiet=True)   # Said below.
        try:
            _host.stop(Text(STOPPED, details=Text(DETAILS)))
        except Exception:
            _host.server = _host.service = None
        _host.status = Text(STOPPED, details=Text(DETAILS))   # Its own words went to the report above (MW-4b).
        _host.failed = True
    from . import session_page   # Apps' live session pages, apart: a page's defect never touches the listener.
    session_page.pump_safely(_host)
    refresh_notice(ui)


def refresh_notice(ui):
    """The status bar's "waiting for your approval" notice (external_ui); a defect there never stops the listener."""
    global _notice_failed
    if _notice_failed:
        return
    try:
        from . import external_ui
        external_ui.refresh(ui)
    except Exception as error:  # noqa: BLE001 - cosmetic; the card in the conversation is still there.
        _notice_failed = True
        print("Angelo: the approval notice is off after an error:", type(error).__name__, error)


def shutdown():
    global _host
    if _host is not None:
        _host.stop()
    _host = None
    from . import session_page   # Every live session page ends with the apps' access.
    session_page.unregister()


def kill_switch_reason(environ=None):
    """``Disabled by <VARIABLE>=1`` naming the variable actually set, or None."""
    value, variable = product_env.lookup(KILL_SWITCH_NAME, environ)
    return Text(DISABLED_BY, variable=variable) if value == "1" else None


def status_text():
    return kill_switch_reason() or (_host.status if _host is not None else "Off")


def holder():
    """``(version, pid)`` of another Angelo build that has access while this one waits for it, or None."""
    return _host.holder if _host is not None and not kill_switch_reason() else None


def draw_preferences(layout, prefs):
    box = layout.box()
    box.label(text="External AI apps (MCP) and the angelo CLI")
    if not (policy := managed_policy.current()).allow_local_cli_access:
        box.label(text=shown(managed_policy.off_reason(policy, "allow_local_cli_access", managed_policy.CLI_OFF)),
                  icon='LOCKED', translate=False)
    elif prefs is not None:
        box.prop(prefs, "allow_local_cli")
    (status, reason), held = status_parts(), holder()
    if held is not None:   # Another build has access: the card's own sentence, in the interface language.
        status, reason = held_by(*held), None
    box.label(text=iface_("Status: {status}", status=shown(status)), translate=False)
    if reason and managed_policy.current().allow_local_cli_access:   # Locked: the lock line above says why.
        box.label(text=shown(reason), translate=False)
    box.label(text="Apps can never approve their own changes.")
    box.label(text="Private local connection with a key per app. No network port.")
