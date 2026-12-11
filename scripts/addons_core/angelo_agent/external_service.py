# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-connection CLI command handling on the service thread (never ``bpy``).

``RequestService.handle`` turns one authenticated request into one envelope. ``status``, ``session new``,
a connected app's ``agent`` commands, and direct ``call`` / ``tools`` requests become ``Work`` for the host's
main-thread drain and are awaited with bounded timeouts (``busy`` when the host never claimed it), never an
invented result. Keyless CLI labels without an app key keep ``status`` and ``session new`` only; connected
apps prove their key to call tools directly or talk to Angelo's agent (doc/angelo/external_mcp.rst;
doc/angelo/external_cli.rst).
"""

import threading
import uuid

from . import external_cli_protocol as protocol, main_wake
from .external_requests import MAIN_THREAD_TIMEOUT, RateLimiter, Work, WorkQueue, _digest, default_roots, project
from .routing import TOOLSET_VERSION

_delivery_local = threading.local()


def begin_delivery_capture(hooks):
    previous = getattr(_delivery_local, "hooks", None)
    _delivery_local.hooks = hooks
    return previous


def end_delivery_capture(previous):
    _delivery_local.hooks = previous


def register_delivery_hook(hook):
    hooks = getattr(_delivery_local, "hooks", None)
    if hooks is not None:
        hooks.append(hook)
        return True
    return False

# A connected app's commands to Angelo's agent (external_agent); one read never outlasts an MCP client's tool timeout.
MAX_MESSAGE = 32000
MAX_AGENT_WAIT = 50.0
MAX_GOAL = 2000
AGENT_ACTIONS = frozenset({"send", "read", "status", "stop", "image", "scene", "viewport", "settings", "new_chat",
                           "look", "window", "state", "usage"})   # The last four: external_visibility.
APPROVALS = frozenset({"ASK", "READ_ONLY", "AUTO_BOUNDED"})   # An app may ask for any; only narrowing applies.
IMAGE_TYPES = frozenset({"image/png", "image/jpeg", "image/webp"})
MAX_ATTACHMENTS = 4   # references.MAX_IMAGES: a message's attachments, as the composer takes them.
DETAILS = frozenset({"brief", "full"})


def _uuid_or_none(value):
    try:
        return str(uuid.UUID(value)) if isinstance(value, str) else None
    except ValueError:
        return None


class RequestService:
    """Owns validation, the work queue, rate limits and audit for one listener."""

    def __init__(self, snapshot, *, work=None, audit=None, limiter=None, main_thread_timeout=MAIN_THREAD_TIMEOUT):
        self.snapshot = snapshot            # callable -> the host's last published, immutable view
        self.work = work or WorkQueue()
        self.audit = audit
        self.limiter = limiter or RateLimiter()
        self.main_thread_timeout = main_thread_timeout
        self.closing = False

    def describe(self):
        view = self.snapshot()
        return {"toolset_version": TOOLSET_VERSION, "instance": view.get("instance"),
                "blender_version": view.get("blender_version"), "addon_version": view.get("addon_version")}

    def _envelope(self, code, message, client=None, **fields):
        view = self.snapshot()
        conversations = view.get("conversations") or {}
        fields.setdefault("document", view.get("document"))
        fields.setdefault("conversation", conversations.get(client.label) if client else None)
        return protocol.envelope(code, message, toolset_version=TOOLSET_VERSION, **fields)

    def handle(self, request, client):
        from . import headless_window_app
        command, args = request.get("command"), request.get("args", {})
        if self.closing:
            return self._envelope("unavailable", "Local CLI access is turning off", client)
        if headless_window_app.foreign(client.label):   # A hidden session serves only the app that started it (S5).
            return self._envelope("unavailable", headless_window_app.FOREIGN, client)
        headless_window_app.touch()   # A hidden-window session's idle limit counts from the app's last call.
        if command == "agent" and isinstance(args, dict) and args.get("action") == "send":
            headless_window_app.arm()   # The app asked the agent for work: its edits count as changes from now.
        if not isinstance(args, dict):
            return self._envelope("invalid", "Command arguments must be a JSON object", client)
        if command == "tools":
            return self._tools(args, client)
        if command == "status":
            return self._main_thread(Work("status", client, {}), client)
        if command == "session":
            if client.app:   # An app starts a fresh conversation through Angelo's agent (new_chat), keeping its floor.
                return self._envelope("refused", "Use angelo_new_chat: an app's conversations start through Angelo's "
                                      "agent", client)
            if args.get("action") != "new":
                return self._envelope("invalid", "Use `angelo session new`", client)
            return self._main_thread(Work("session_new", client, {}), client)
        if command == "agent":
            return self._agent(args, client)
        if command == "call":
            return self._call(args, client)
        return self._envelope("invalid", "Unknown command; use status, session new, tools, call or agent", client)

    def _tools(self, args, client):
        if not client.app:
            return self._envelope("refused", CONNECT_FOR_TOOLS, client)
        from .external_mcp_tools import app_tools
        catalog = app_tools()
        if args.get("presentation") == "mcp":
            return self._envelope("ok", "Tools for this app", client, result=catalog)
        return self._envelope("ok", "Direct tools for this app", client, result={"tools": catalog["tools"]})

    def _audit_call(self, client, tool, call_id, arguments, code):
        if self.audit is not None:
            safe_tool = tool if isinstance(tool, str) and len(tool) <= 96 else None
            safe_id = call_id if isinstance(call_id, str) and protocol.CALL_ID.fullmatch(call_id) else None
            self.audit.record(label=client.label, peer_uid=client.peer.uid, peer_pid=client.peer.pid,
                              command="call", tool=safe_tool, call_id=safe_id,
                              arguments_sha256=_digest(arguments), code=code)

    def _call(self, args, client):
        """A connected app's direct typed tool call (or parallel part lifecycle call) on the main thread."""
        from . import headless_window_app
        from .external_clients import DIRECT_READ_TOOLS, DIRECT_TOOLS
        from .external_mcp_tools import PART_NAMES
        tool = args.get("tool")
        arguments = args.get("arguments", {})
        call_id = args.get("id")
        if not client.app:
            self._audit_call(client, tool, call_id, arguments, "refused")
            return self._envelope("refused", CONNECT_FOR_TOOLS, client)
        if not isinstance(tool, str) or not tool or len(tool) > 96:
            self._audit_call(client, tool, call_id, arguments, "invalid")
            return self._envelope("invalid", "tool must be a non-empty tool name", client)
        if tool not in DIRECT_TOOLS and tool not in PART_NAMES:
            code = "refused" if tool.startswith("angelo_") else "invalid"
            self._audit_call(client, tool, call_id, arguments, code)
            return self._envelope(code, f"Tool {tool!r} is not available for direct external calls", client)
        if not isinstance(arguments, dict):
            self._audit_call(client, tool, call_id, arguments, "invalid")
            return self._envelope("invalid", "arguments must be a JSON object", client)
        if call_id is None:
            call_id = uuid.uuid4().hex
        elif not isinstance(call_id, str) or not protocol.CALL_ID.fullmatch(call_id):
            self._audit_call(client, tool, call_id, arguments, "invalid")
            return self._envelope("invalid", "id must be 1-128 characters from [A-Za-z0-9._:-]", client)
        wait = args.get("wait", 25.0)
        if type(wait) not in {int, float} or not 0 <= wait <= MAX_AGENT_WAIT:
            self._audit_call(client, tool, call_id, arguments, "invalid")
            return self._envelope("invalid", f"wait must be 0-{MAX_AGENT_WAIT:g} seconds", client)
        part = args.get("part")
        if part is not None and (not isinstance(part, str) or not protocol.valid_label(part)):
            self._audit_call(client, tool, call_id, arguments, "invalid")
            return self._envelope("invalid", "part must be 1-32 characters from [A-Za-z0-9._-]", client)
        if not self.limiter.allow(client.label):
            self._audit_call(client, tool, call_id, arguments, "busy")
            return self._envelope("busy", "Too many calls from this app; retry shortly", client)
        if tool not in DIRECT_READ_TOOLS and tool != "angelo_part_list":
            headless_window_app.arm()
        payload = {"tool": tool, "arguments": arguments, "id": call_id, "wait": float(wait), "part": part}
        work = Work("call", client, payload)
        if not self.work.submit(work):
            self._audit_call(client, tool, call_id, arguments, "busy")
            return self._envelope("busy", "Angelo's queue is full; retry shortly", client)
        main_wake.wake()
        if not work.wait_claimed(self.main_thread_timeout) and work.abandon():
            self._audit_call(client, tool, call_id, arguments, "busy")
            return self._envelope("busy", "Angelo's main thread did not respond in time; nothing was done", client)
        if not work.wait(self.main_thread_timeout + payload["wait"]):
            self._audit_call(client, tool, call_id, arguments, "pending")
            return self._envelope("pending", f"{tool} is still running; poll again with the same id", client,
                                  result={"call_id": call_id, "tool": tool, "state": "running"})
        envelope = self._finish(work, client)
        self._audit_call(client, tool, call_id, arguments, envelope.get("code", "unknown"))
        return envelope

    def _main_thread(self, work, client):
        if not self.work.submit(work):
            return self._envelope("busy", "Angelo's CLI queue is full; retry shortly", client)
        main_wake.wake()
        if not work.wait_claimed(self.main_thread_timeout) and work.abandon():
            return self._envelope("busy", "Angelo's main thread did not respond in time; nothing was done", client)
        if not work.wait(self.main_thread_timeout):
            return self._envelope("busy", "Angelo's main thread did not finish in time", client)
        return self._finish(work, client)

    def _finish(self, work, client):
        response = dict(work.response)
        code, message = response.pop("code"), response.pop("message")
        result = response.pop("result", None)
        on_delivered = response.pop("on_delivered", None)
        roots = tuple(response.pop("projection_roots", ())) + default_roots()
        if result is not None:
            result = project(result, roots)
        if callable(on_delivered) and not register_delivery_hook(on_delivered):
            try:
                on_delivered()
            except Exception:  # noqa: BLE001
                pass
        return self._envelope(code, message, client, result=result, **response)

    def _agent(self, args, client):
        """A connected app's command to Angelo's agent in its External conversation (``external_agent``): ``send``
        (message), ``read`` (after, wait, detail), ``status`` (task, after, wait), ``stop``, ``image`` (id), ``scene``,
        ``viewport``, ``settings`` or ``new_chat``."""
        if not client.app:
            return self._envelope("refused", "Only an app connected in Angelo (Preferences > AI Providers > External "
                                  "AI apps) can talk to Angelo's agent", client)
        action = args.get("action")
        if action not in AGENT_ACTIONS:
            return self._envelope("invalid", "Use agent send, read, status, stop, image, scene, viewport, settings, "
                                  "new_chat, look, window, state or usage", client)
        payload, wait = {"action": action}, args.get("wait", 0)
        if type(wait) not in {int, float} or not 0 <= wait <= MAX_AGENT_WAIT:
            return self._envelope("invalid", f"wait must be 0-{MAX_AGENT_WAIT:g} seconds", client)
        detail = args.get("detail", "brief")
        if detail not in DETAILS:
            return self._envelope("invalid", "detail is brief or full", client)
        conversation = args.get("conversation")
        if conversation is not None and _uuid_or_none(conversation) is None:
            return self._envelope("invalid", "conversation must be a conversation id Angelo returned", client)
        if action == "send":
            message = args.get("message")
            if not isinstance(message, str) or not message.strip() or len(message) > MAX_MESSAGE:
                return self._envelope("invalid", f"A message is 1-{MAX_MESSAGE} characters of text", client)
            payload["message"] = message
            goal = args.get("goal")
            if goal is not None and (not isinstance(goal, str) or not goal.strip() or len(goal) > MAX_GOAL):
                return self._envelope("invalid", f"goal is 1-{MAX_GOAL} characters of text", client)
            if goal is not None:
                payload["goal"] = goal
            attachments = args.get("attachments", [])
            if not isinstance(attachments, list) or len(attachments) > MAX_ATTACHMENTS or not all(
                    isinstance(item, dict) and (set(item) == {"data", "mime"} and isinstance(item["data"], str)
                                                and item["mime"] in IMAGE_TYPES
                                                or set(item) == {"path"} and isinstance(item["path"], str)
                                                and 0 < len(item["path"]) <= 4096) for item in attachments):
                return self._envelope("invalid", f"attachments: at most {MAX_ATTACHMENTS}, each an image "
                                      "{data (base64), mime (png, jpeg or webp)} or a file {path} inside the open "
                                      "project's folder", client)
            if attachments:
                payload["attachments"] = attachments
        if action == "status":
            task = args.get("task")
            if task is not None and (not isinstance(task, str) or len(task) > 128):
                return self._envelope("invalid", "task must be a task id angelo_send returned", client)
            payload["task"] = task or ""
        if action in {"read", "status"}:
            after = args.get("after")
            if after is not None and (not isinstance(after, str) or len(after) > 128):
                return self._envelope("invalid", "after must be a cursor Angelo returned", client)
            payload["after"] = after
        if action in {"settings", "send"}:
            for key, limit in (("model", 200), ("connection", 200), ("effort", 32)):
                value = args.get(key)
                if value is not None and (not isinstance(value, str) or len(value) > limit):
                    return self._envelope("invalid", f"{key} must be text of at most {limit} characters", client)
                if value is not None:
                    payload[key] = value
            approval = args.get("approval") if action == "settings" else None
            if approval is not None and approval not in APPROVALS:
                return self._envelope("invalid", "approval is ASK, READ_ONLY or AUTO_BOUNDED", client)
            if approval is not None:
                payload["approval"] = approval
        if action == "look":   # Checked here, before anything is queued (external_look_args).
            from . import external_look_args
            try:
                payload["look"] = external_look_args.validate(args.get("look", {}))
            except ValueError as error:
                return self._envelope("invalid", str(error), client)
        if action == "image":
            identity = args.get("id")
            if _uuid_or_none(identity) is None:
                return self._envelope("invalid", "id must be a picture id from the conversation's rows", client)
            payload["id"] = identity
        payload.update(wait=wait if action in {"send", "read", "status"} else 0, detail=detail,
                       conversation=_uuid_or_none(conversation))
        if action != "stop" and not self.limiter.allow(client.label):   # A Stop always goes through.
            return self._envelope("busy", "Too many calls from this app; retry shortly", client)
        work = Work("agent", client, payload)
        if not self.work.submit(work):
            return self._envelope("busy", "Angelo's queue is full; retry shortly", client)
        main_wake.wake()
        if not work.wait_claimed(self.main_thread_timeout) and work.abandon():
            return self._envelope("busy", "Angelo's main thread did not respond in time; nothing was done", client)
        if not work.wait(self.main_thread_timeout + payload["wait"]):
            if action == "send":   # Taken by Angelo, so it may have gone: never "busy", which an app would resend.
                return self._envelope("uncertain", "Angelo took the message but did not answer in time; read the "
                                      "conversation (angelo_status) before sending it again", client)
            return self._envelope("busy", "Angelo did not answer in time; read the conversation again", client)
        return self._finish(work, client)


CONNECT_FOR_TOOLS = ("Connect this app in Angelo (Preferences > AI Providers > External AI apps) to call Angelo "
                     "tools directly, or run `angelo --file <path.blend> call <tool> ...` in background mode.")
NO_TOOL_CALLS = CONNECT_FOR_TOOLS
