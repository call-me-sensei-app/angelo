# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A chat's Gemini subscription runtime: one official ``agy acp`` process per chat, Angelo's tools by MCP.

Contract: doc/angelo/ai_providers.rst, "Gemini subscription". The controller uses this as it uses
``providers.ClaudeProvider`` (``connect``, ``run_request``, ``bind_request``, ``stop_request``, ``close``,
``list_models``), and a request runs as Claude's direct-tools route does (``claude_direct.run``: the scene first, then
one turn in which the agent calls Angelo's tools one at a time through ``claude_direct.DirectRequest`` and
``Controller.request_tool``, then the host's closing account). What differs:

* **Admission** (``_admit``): refused before anything starts in a worker chat (hosted in a worker, or a lane of the
  lead's: ``remote_executor``), unless the person is eligible (``gemini_subscription.require_eligible``; while work
  runs, ``end_ineligible`` reads the machine's policy again every ``POLICY_SECONDS``), and unless
  this connection's home was signed in through Angelo (``antigravity_signin.signed_in_here``); a turn also needs the
  person's own send (``_persons_send`` exactly True on the chat: never Angelo's request, a goal round, a connected
  app's task or a send whose sender is unknown). Every launch is revocable: ``close`` (``end_ineligible``,
  ``end_connection``) moves the provider's epoch, and a launch that finds the epoch moved or the person ineligible
  when it would publish its process ends it instead.
* **Launch** (``_open``): the checked CLI (``antigravity_cli``) in the connection's home, the isolation check
  (``antigravity_signin.isolated``) run beside it before and after the session starts, ``initialize``, Angelo's tool
  server, then ``session/load`` of the chat's session or a new one (a saved session the CLI can't load is a
  ``ContextLost``: the controller sends the whole handoff to a new one), then ``antigravity_session.configure``. The
  generation and its home come from one read of the mark (``antigravity_home.binding``); a process serves exactly
  that generation, checked again when the launch completes and at every prompt's admission: a newer sign-in (this
  Angelo's or another's) ends the process instead of sending to it. The session's boundary exists from the answer
  that names the session, so nothing it reports while being configured is missed.
* **A turn** is one ``session/prompt``, queued under the provider's wire lock, which Stop shares, so a Stop either
  keeps the prompt from being sent or follows it on the wire. The effort's thinking level is applied and verified
  first. ``cancelled`` is an interrupted request; ``refusal`` and the limits fail it with a translated reason; an end
  before the prompt reached the CLI is a lost runtime with nothing sent; a malformed message or a boundary violation
  (``antigravity_session.Boundary``) ends the process and fails the request.
* **Tool calls** (``_tool_call``): each MCP request is bound, as it arrives, to the turn current then, and only on
  the tool server of the process current then (a listener of an ended process binds nothing); it runs only while that
  turn and its process are current, once per call id for the life of the session, and a call admitted before the
  process ended reaches no dispatch after it (``_native_call``). An admitted call (once per id) is what lets one
  completion of that tool count as Angelo's (``Boundary.served``). The turn's queued work is closed as its terminal
  reply is read, before any thread wakes for it.
* Stop sends ``session/cancel`` and ends the process ``STOP_GRACE`` seconds later unless the turn ended.
"""

import threading
import time
import uuid
import weakref

from . import antigravity_home, gemini_subscription
from .antigravity_launch import MODEL, Launches  # noqa: F401  (MODEL: re-exported)
from .antigravity_mcp import run_call
from .antigravity_rpc import AcpEnded
from .antigravity_turns import Turns, instructions  # noqa: F401  (instructions: re-exported)
from .protocol import RpcError

WORKER = "A worker chat can't run this connection; use it in Angelo's own chat"   # i18n: English, as runtime errors
_calling = threading.local()   # The turn an MCP request thread is running a call for (``_tool_call``).
_live = weakref.WeakSet()
_live_lock = threading.Lock()
POLICY_SECONDS, _policy_read = 2.0, [0.0]   # While Gemini work runs, ``end_ineligible`` re-reads the policy this often.


def _providers():
    """The providers with a process starting or running: one closed, or never started, has nothing to end."""
    with _live_lock:
        providers = list(_live)
    return [provider for provider in providers if provider.running()]   # Its own lock, never inside _live_lock.


def end_ineligible(reason=None):
    """End every Gemini subscription process (sessions, sign-ins and status checks) while the person is not eligible
    (``gemini_subscription.eligibility``), or always with ``reason``. How many ended."""
    from . import antigravity_signin
    providers = _providers()
    if not providers and not antigravity_signin.running():
        return 0
    fresh = time.monotonic() - _policy_read[0] >= POLICY_SECONDS   # An administrator's policy added while it runs.
    _policy_read[0] = time.monotonic() if fresh else _policy_read[0]
    why = reason or gemini_subscription.eligibility(fresh_policy=fresh)
    if why is None:
        return 0
    for provider in providers:
        provider.close()
    return len(providers) + antigravity_signin.end_all(why if isinstance(why, str) else None)   # Said by each.


def end_connection(connection_id, generation=None):
    """End the connection's sessions (signed out or removed): every one, or with ``generation`` only those serving
    that generation, started or starting (a newer sign-in's sessions are never a stale check's to end)."""
    for provider in _providers():
        if provider.settings.get("connection_id") == connection_id:
            provider.close(generation)


def _host(context):
    return getattr(context, "host", context)


class AcpProvider:
    """Shared ownership, native dispatch, replay protection and teardown for Angelo's ACP chats."""

    remote = False

    def __init__(self, controller, settings):
        from .claude_transport import context_fence
        self.controller, self.settings = controller, settings
        self._lock, self._wire = threading.RLock(), threading.Lock()
        self._bound_fence = context_fence(controller)
        self._connection = self._tools = self._boundary = None
        self._session = self._workspace = None
        self._wanted, self._effort, self._options, self._model = {}, None, [], None
        self._starting = self._generation = self._executable = None
        self._epoch = 0
        self._fresh = self._loadable = self._images = False
        self._direct = None       # The request whose tool calls this session's turn may make (claude_direct).
        self._active = None
        self._seen_calls = {}     # MCP call id -> the turn that used it: another turn's repeat never runs.
        self._watching = None     # The session whose updates the boundary sees, from the answer that names it.
        self._replaying = False   # A session/load's history is arriving: configuration and mode only.
        self._level_set = False   # The session's thinking level was set and verified (not the CLI's own).

    # Ownership (as ClaudeProvider) ---------------------------------------------------------------------------

    def _current(self, owner, connection=None):
        return (owner.owns_request() and self.controller is owner.controller and self._bound_fence == owner.fence
                and (connection is None or (self._connection is connection and connection.alive())))

    def bind_request(self, context):
        from .claude_transport import context_fence
        with self._lock:
            turn = self._active
            if turn is not None and turn.owner.owns_request():
                raise RpcError("Stop the active turn before binding another request")
            self.controller, self._bound_fence = context, context_fence(context)

    @property
    def needs_connect(self):
        """Always: every request passes ``connect``'s checks before it runs (``Controller._connect_runtime``)."""
        return True

    def running(self):
        """Whether a process of this provider's is starting or running."""
        with self._lock:
            return self._connection is not None or self._starting is not None

    def generation(self):
        """The sign-in generation this provider's process serves (set when the process is registered), or None."""
        with self._lock:
            return self._generation

    def has_warm_runtime(self):
        with self._lock:
            return self._connection is not None and self._connection.alive() and self._session is not None

    def start_prewarm(self, owner):
        return False   # A launch is a session on the person's plan: only their sent message starts one.

    def _emit(self, owner, kind, data):
        with self._lock:
            if self._current(owner):
                owner.controller.emit(kind, data)

    def _native_call(self, name, arguments, *, owner):
        from .tool_deadlines import await_native
        controller = owner.controller
        unavailable = {"error": "This ACP request no longer owns native dispatch; inspect before retrying"}

        scoped = getattr(_calling, "turn", None)   # An agent's call on an MCP request thread (``_tool_call``).

        def allowed():
            if not self._current(owner):
                return False
            if scoped is None:
                return self._direct is None   # The request's own scene read, before the turn; never an agent's.
            # An agent's call: only while the very turn it arrived in, and its process, are current.
            return (self._active is scoped and scoped.owner.same_request(owner) and scoped.delivery.current()
                    and not scoped.cancel_sent and self._current(owner, scoped.connection))
        if not allowed():
            return unavailable
        done, answer = threading.Event(), []

        def receive(result):
            answer.append(result if self._current(owner) else unavailable)
            done.set()
        call_id = "native-acp/" + str(uuid.uuid4())
        with self._lock:
            if not allowed():
                return unavailable
            if scoped is None:
                controller.request_tool(call_id, name, arguments, receive)
            else:   # Queued work ends with its turn or process (``_Turn.delivery``).
                controller.request_tool(call_id, name, arguments, receive, delivery_owner=scoped.delivery)
        if not await_native(done, controller, call_id, name):
            raise RpcError("Native Blender approval/dispatch timed out")
        return answer[0] if self._current(owner) else unavailable

    def _tool_turn(self, server):
        """The turn an MCP request is bound to as it arrives (``antigravity_mcp``), or None outside a turn or on a
        tool server that is not the current process's (a listener of an ended process binds nothing)."""
        with self._lock:
            turn = self._active
            if self._tools is not server or turn is None or turn.connection is not self._connection:
                return None
            return turn

    def _tool_call(self, identity, name, arguments, turn):
        """One MCP ``tools/call`` bound to ``turn`` (module docstring): an id another turn used is refused; the same
        id again in its own turn gets that call's answer (``claude_direct.DirectRequest.admit``)."""
        from .claude_direct_notes import NOT_CURRENT
        with self._lock:   # Every ownership check first: only then may the call claim its id and give credit.
            state, current = self._direct, self._active
            used_by = self._seen_calls.get(identity)
            admitted = (turn is not None and current is turn and state is not None and used_by in (None, turn)
                        and not state.closed   # A request that ended admits no new call (DirectRequest._call).
                        and state.owner.same_request(turn.owner) and self._current(turn.owner, turn.connection)
                        and turn.delivery.current()   # A turn whose final answer arrived admits nothing more,
                        and not turn.cancel_sent)     # nor one the person stopped.
            boundary = self._boundary
            if admitted and used_by is None:   # Only an admitted call claims its id: a stale one never blocks it.
                self._seen_calls[identity] = turn
                if boundary is not None and isinstance(name, str) and isinstance(arguments, dict) and name in {
                        tool["name"] for tool in self._tool_list()}:   # Only a call the request allows now may
                    boundary.served(name, arguments)   # earn the one completion of it that counts as Angelo's.
        if not admitted:
            from . import claude_direct
            return claude_direct._error(NOT_CURRENT)
        _calling.turn = turn
        try:
            return run_call(state, identity, name, arguments)
        finally:
            _calling.turn = None

    # Close ---------------------------------------------------------------------------------------------------

    def _close_parts(self, generation=None):
        with self._lock:   # Compare and detach together; the parts end outside the lock.
            if generation is not None and self._generation != generation:
                return
            connection, tools, starting, direct = self._connection, self._tools, self._starting, self._direct
            self._connection = self._tools = self._boundary = self._starting = None
            self._session, self._epoch, self._generation, self._watching = None, self._epoch + 1, None, None
            self._model = None
        if direct is not None:
            direct.close("the ACP session ended.")   # Calls already admitted run no further.
        for part in (tools, connection, starting):
            if part is not None:
                part.close()

    def close(self, generation=None):
        """End the process; with ``generation``, only while it serves that generation (decided under the provider
        lock, so a reconnect to a newer sign-in in between is never closed by a stale revocation)."""
        self._close_parts(generation)


class AntigravityProvider(AcpProvider, Launches, Turns):
    """One chat's Antigravity session (module docstring)."""

    def __init__(self, controller, settings):
        super().__init__(controller, settings)
        with _live_lock:
            _live.add(self)

    # Admission ------------------------------------------------------------------------------------------------

    def _state_dir(self, context):
        return self.settings.get("auth_directory", context.store.directory)

    def _admit(self, context, *, turn):
        from . import antigravity_signin, cli_runtime
        host = _host(context)
        if (cli_runtime.relay is not None or getattr(host, "remote_executor", None) is not None
                or getattr(host, "hosted_in_worker", False) is True):
            raise RpcError(WORKER)
        if turn and getattr(host, "_persons_send", None) is not True:
            raise gemini_subscription.failure(gemini_subscription.PERSON_ONLY, not_sent=True)
        gemini_subscription.require_eligible(fresh_policy=True)   # Before any process: the policy as it is now.
        connection_id = self.settings.get("connection_id")
        if not connection_id or not antigravity_signin.signed_in_here(self._state_dir(context), connection_id):
            raise gemini_subscription.failure(gemini_subscription.SIGN_IN, not_sent=True)
        return connection_id

    def _enforce_policy(self, context):
        from . import policy_deny_read, policy_gate
        with self._lock:
            connection = self._connection
        process = getattr(connection, "process", None)
        try:
            decision = policy_gate.note_projects(process, context)
            if decision is None:
                decision = policy_deny_read.require(policy_gate.GEMINI, getattr(context, "workspace", None),
                                                    projects=policy_gate.chat_folders(context))
        except policy_deny_read.DenyReadRefused:
            self.close()
            raise
        policy_deny_read.notify_skipped(context, decision)

    def connect(self, *, turn=True):
        from . import policy_deny_read, policy_gate
        context = self.controller
        connection_id = self._admit(context, turn=turn)
        bound = antigravity_home.binding(self._state_dir(context), connection_id)
        generation = bound[0] if bound is not None else None
        with self._lock:
            warm = self.has_warm_runtime() and generation is not None and generation == self._generation
        if not warm:
            policy_deny_read.require(policy_gate.GEMINI, getattr(context, "workspace", None),
                                     projects=policy_gate.chat_folders(context))
            self._open(context, connection_id)   # Cold, or a sign-in replaced the one this process was started on.
        else:
            with self._lock:
                connection, session = self._connection, self._session
            if connection is not None and session is not None:
                try:
                    self._settle_model(context, connection, session)
                except AcpEnded as ended:
                    self.close()
                    raise self._lost(ended) from None
        self._enforce_policy(context)
        return self._session
