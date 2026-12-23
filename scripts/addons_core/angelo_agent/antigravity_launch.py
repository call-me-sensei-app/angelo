# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Gemini subscription chat's launch, session and what its process sends (``antigravity_provider``'s
``AntigravityProvider`` mixes this in).

Contract: doc/angelo/ai_providers.rst, "Gemini subscription"; the rules are ``antigravity_provider``'s module
docstring ("Launch", "A turn", "Tool calls"). No bpy. Every callback a process's connection makes (its updates, its
requests, an answer naming its session, a violation its boundary finds) is bound to that connection: one from a
process that is no longer the provider's current or starting one reaches nothing.
"""

from . import antigravity_cli, antigravity_home, antigravity_session, antigravity_workspaces, gemini_subscription
from .antigravity_mcp import ToolServer
from .antigravity_rpc import MALFORMED, AcpConnection, AcpEnded, AcpError
from .antigravity_session import Boundary, Refused, SignInRequired
from .protocol import TransportClosed

RUNTIME = "antigravity"
MODEL = "gemini-4-carbon"


def _declared_arguments(name):
    """The argument names Angelo's tool ``name`` declares (its input schema), or None for a tool it doesn't know."""
    from collections.abc import Mapping
    from .tool_specs import SCHEMAS   # The read-only copy taken as the tools registered (read_only).
    schema = SCHEMAS.get(name)
    properties = schema.get("properties") if isinstance(schema, Mapping) else None
    return frozenset(properties) if isinstance(properties, Mapping) else None


class Launches:
    """The launch and session half of ``AntigravityProvider``."""

    # The session ------------------------------------------------------------------------------------------------

    def _isolated_or_refuse(self, executable, base, state_dir, connection_id, generation):
        """``antigravity_signin.isolated``, run to completion; else ``generation`` (the one being launched or run) is
        revoked for every provider."""
        from . import antigravity_signin
        reason = gemini_subscription.ISOLATION
        with self._lock:
            epoch = self._epoch   # A revocation (end_ineligible, end_connection) closes the provider and moves it,
        ended = antigravity_signin.revocations()   # and ends every probe (end_all), a cold launch's included.
        try:
            isolated = antigravity_signin.isolated(executable, base, state_dir, connection_id)
        except Refused as refusal:   # The probe's handshake refused (NO_HTTP_TOOLS, say): that reason, not isolation.
            isolated, reason = False, refusal.reason
        except Exception:   # noqa: BLE001 - a check that could not run proves nothing: refused.
            isolated = False
        if not isolated:
            with self._lock:
                revoked = self._epoch != epoch or antigravity_signin.revocations() != ended
            why = gemini_subscription.eligibility(fresh_policy=True)
            if why is not None or revoked:   # Ended by a revocation (a policy, a Team seat), even one lifted since:
                self.close()                 # its reason (``_ended``); the sign-in stays.
                raise self._ended(why)
            recorded = antigravity_signin.invalidate(state_dir, connection_id, generation)   # Never used again.
            self.close()
            raise antigravity_signin.require_recorded(recorded, reason)

    def _open(self, context, connection_id):
        """Version, isolation, launch, initialize, tools, session, configuration, isolation again (docstring)."""
        from . import antigravity_signin
        from .codex_connect import ContextLost
        state_dir = self._state_dir(context)
        with self._lock:
            connection, workspace, running = self._connection, self._workspace, self._generation
        warm = connection is not None and connection.alive() and running is not None \
            and running == antigravity_home.generation(state_dir, connection_id)
        if not warm:
            self._close_parts()
            with self._lock:
                epoch = self._epoch   # This launch's own: a close from here on moves it (end_ineligible).
            executable, base = antigravity_signin.inputs()
            bound = antigravity_home.binding(state_dir, connection_id)   # One read: never two generations paired.
            if bound is None:
                raise gemini_subscription.failure(gemini_subscription.SIGN_IN, not_sent=True)
            generation, home = bound
            antigravity_signin.checked_version(executable, base, home)   # Before any ACP process starts.
            self._isolated_or_refuse(executable, base, state_dir, connection_id, generation)
            connection, workspace = self._launch(home, executable, base, epoch, generation)
            try:
                initialized = antigravity_session.initialize(connection)
                tools = ToolServer(connection.server, tools=self._tool_list, calls=self._tool_call,
                                   admit=self._tool_turn).start()
            except AcpEnded as ended:   # Ended under a close (a policy) or by itself: its reason (``_ended``).
                connection.close()
                raise self._ended(ended=ended) from None
            except Refused as refusal:   # Never the agent's own words: the reason, translated.
                connection.close()
                raise gemini_subscription.failure(refusal.reason, not_sent=True, **refusal.fields) from None
            except AcpError as error:
                connection.close()
                raise gemini_subscription.failure(gemini_subscription.PROTOCOL, not_sent=True) from error
            except BaseException:
                connection.close()
                raise
            try:   # Either spelling (``antigravity_session.field``); two that disagree refuse.
                capabilities = antigravity_session.field(initialized, "agentCapabilities")
                capabilities = capabilities if isinstance(capabilities, dict) else {}
                prompt = antigravity_session.field(capabilities, "promptCapabilities")
                loadable = antigravity_session.field(capabilities, "loadSession")
            except Refused as refusal:
                tools.close()
                connection.close()
                raise gemini_subscription.failure(refusal.reason, not_sent=True) from None
            with self._lock:
                self._starting = None
                closed = self._epoch != epoch   # Closed while it started (end_ineligible, end_connection).
                if closed:
                    tools.close()
                    connection.close()
                else:
                    self._connection, self._tools, self._workspace = connection, tools, workspace
                    self._loadable = loadable is True
                    self._images = isinstance(prompt, dict) and prompt.get("image") is True
                    self._session, self._seen_calls, self._generation = None, {}, generation
                    self._executable = (executable, base)
                    self._watching, self._replaying = None, False
                    names = [tool["name"] for tool in self._tool_list()]
                    self._boundary = Boundary(names, connection.server, declared=_declared_arguments,
                                              on_violation=lambda reason, fields, own=connection: self._violation(own))
            if closed:
                raise self._ended()
        else:
            with self._lock:
                epoch, generation = self._epoch, self._generation
        native = context.state.get("native_id")   # ``generation``: this launch's own, whatever a close clears later.
        try:
            tools = self._session_tools(connection, epoch)   # This attempt's own server and token (its own proof).
            if native and self._loadable:
                result, session = self._load(connection, workspace, native, tools), native
            elif native:
                raise ContextLost("This Gemini session can't be reopened; a new one starts with the chat's handoff")
            else:
                session, result = antigravity_session.new_session(
                    connection, workspace, tools.descriptor(),
                    on_answer=lambda waiter: self._watch_answer(waiter, connection))
        except SignInRequired:
            recorded = antigravity_signin.invalidate(state_dir, connection_id, generation)
            self.close()
            raise antigravity_signin.require_recorded(recorded, gemini_subscription.SIGN_IN) from None
        except ContextLost:
            raise
        except AcpEnded as ended:   # A close while the session was asked for (a policy, say) says its reason.
            self.close()
            raise self._ended(ended=ended) from None
        except AcpError as error:
            if native:
                raise ContextLost("This Gemini session can't be reopened; a new one starts") from error
            self.close()
            raise gemini_subscription.failure(gemini_subscription.PROTOCOL, not_sent=True) from error
        self._require_tools(connection, epoch, tools)
        staged = self._configure(context, connection, session, result, fresh=not native)   # Not published yet.
        self._isolated_or_refuse(*self._executable, state_dir, connection_id, generation)   # After, too.
        with antigravity_home.fence(state_dir, connection_id):   # Published on this generation, or not at all.
            with self._lock:   # A revocation first: its own reason, before the binding's (r33).
                revoked = self._epoch != epoch
            why = gemini_subscription.eligibility(fresh_policy=True)
            if revoked or why is not None:
                self.close()
                raise self._ended(why)
            self._require_binding(state_dir, connection_id)
            with self._lock:
                if self._epoch != epoch or gemini_subscription.eligibility(fresh_policy=True) is not None:
                    self.close()
                    raise self._ended()
                if self._boundary is not None and not self._boundary.holds():   # A failed check, not yet told.
                    self.close()
                    raise gemini_subscription.failure(gemini_subscription.NOT_KEPT, not_sent=True)
                if self._connection is not connection or not connection.alive():   # Exited during the checks.
                    self.close()
                    raise self._lost(AcpEnded("disconnected", "it ended before its session was published"))
                def publish():   # The warm state: a connect() sees all of it, or none.
                    for name, value in staged.items():
                        setattr(self, name, value)
                if self._boundary is None:
                    publish()
                elif not self._boundary.admit(publish):   # Never across a failed check (it shares their lock).
                    self.close()
                    raise gemini_subscription.failure(gemini_subscription.NOT_KEPT, not_sent=True)
            context.emit("native_session", {"id": session, "model": staged.get("_model") or MODEL})

    def _session_tools(self, connection, epoch):
        """The tool server this session attempt names, its descriptor and proof wait bound to it: the process's own,
        or, once one was named in an earlier attempt (a reopen that failed, say), a fresh one with a new path and
        token, so a proof that attempt's session gave never counts for the next. A launch closed meanwhile fails with
        its reason (``_ended``)."""
        with self._lock:
            old = self._tools if self._connection is connection and self._epoch == epoch else None
        if old is None:
            self.close()
            raise self._ended()
        if old.offered:
            fresh = ToolServer(connection.server, tools=self._tool_list, calls=self._tool_call,
                               admit=self._tool_turn).start()
            with self._lock:
                current = self._connection is connection and self._epoch == epoch and self._tools is old
                if current:
                    self._tools = fresh
            (old if current else fresh).close()
            if not current:
                self.close()
                raise self._ended()
            old = fresh
        old.offered = True
        return old

    def _require_tools(self, connection, epoch, attempt):
        """The CLI connected to this session's tool server (its MCP ``initialize``, admitted with the session's token)
        by ``TOOLS_SECONDS`` after the session's answer: the proof that this session can use Angelo's tools, whatever
        the CLI advertised (``antigravity_session``). A launch closed while it waits (``end_ineligible``, a removed or
        replaced sign-in) stops waiting at once and says why; ``NO_TOOLS`` is only a live, eligible launch's."""
        import time
        deadline, current = time.monotonic() + antigravity_session.TOOLS_SECONDS, True
        while True:
            with self._lock:
                tools = attempt if self._tools is attempt and self._connection is connection and \
                    self._epoch == epoch else None
            current = tools is not None and connection.alive()
            if not current:
                break
            left = deadline - time.monotonic()
            if tools.connected.wait(max(0.0, min(0.25, left))):
                return
            if left <= 0:
                break
        self.close()
        why = gemini_subscription.eligibility(fresh_policy=True)
        if why is not None or not current:
            raise self._ended(why)
        raise gemini_subscription.failure(gemini_subscription.NO_TOOLS, not_sent=True)

    def _ended(self, why=False, ended=None):
        """Why a launch that was closed, or found the person ineligible, failed: the eligibility's own reason (a
        machine policy, a Team seat ...), read now unless given; else the process ended under it (a removed or newer
        sign-in): a lost runtime. Nothing was sent either way."""
        why = gemini_subscription.eligibility(fresh_policy=True) if why is False else why
        if why is None:
            return self._lost(ended or AcpEnded("closed", "it ended before its session was published"))
        return gemini_subscription.failure(why if isinstance(why, str) else gemini_subscription.INDIVIDUAL_ONLY,
                                           not_sent=True)

    def _require_binding(self, state_dir, connection_id):
        """The mark still names the generation this process was started on; else the process ends and the request
        fails with nothing sent (a newer sign-in: the next request launches on it)."""
        bound = antigravity_home.binding(state_dir, connection_id)
        with self._lock:
            running = self._generation
        if bound is None or running is None or bound[0] != running:
            self.close()
            if bound is None:
                raise gemini_subscription.failure(gemini_subscription.SIGN_IN, not_sent=True)
            raise self._lost(AcpEnded("closed", "a newer sign-in replaced this process's"))

    def _watch_answer(self, waiter, connection):
        """``session/new``'s answer, on the reader's thread before any later update (``_watch``)."""
        result = waiter.result if isinstance(waiter.result, dict) else None
        self._watch(result.get("sessionId") if result is not None else None, result, connection)

    def _watch(self, session, result, connection):
        """From the answer naming ``session`` on, the boundary sees that session's updates, its options included;
        only for the provider's own process."""
        with self._lock:
            boundary = self._boundary
            if not self._own(connection):
                return
            self._replaying = False   # From the answer on, the session's updates are live, no longer its history.
            if isinstance(session, str) and session:
                self._watching = session
        options = result.get("configOptions") if result is not None else None
        if boundary is not None and isinstance(options, list):
            boundary.observe(options)

    def _launch(self, home, executable, base, epoch, generation):
        from .cli_runtime import launch
        lease = antigravity_workspaces.open_launch(home, antigravity_cli.launch_id())   # Its own workspace and lease.
        workspace, server = lease.workspace, antigravity_cli.SERVER
        try:
            env = antigravity_cli.environment(base, home, executable)
            process = launch(antigravity_cli.acp_command(executable), env=env, cwd=str(workspace),
                             **antigravity_cli.launch_options())
        except BaseException:
            lease.release()
            raise
        bound = []   # Every callback names its own connection: a retired one's reach nothing (module docstring).
        connection = AcpConnection(process, on_notification=lambda method, params: self._notification(
            method, params, bound[0]), on_request=lambda method, params: self._request(method, params, bound[0]),
            on_end=lambda _reason: lease.release(), process_group=True)   # Its lease ends with it.
        bound.append(connection)
        with self._lock:   # Registered before initialize: a revocation from now on ends it (_close_parts),
            self._starting, self._generation = connection, generation   # one of its generation included.
            closed = self._epoch != epoch
        if closed:
            connection.close()
            raise self._ended()
        connection.server = server   # Read with the connection: its tool servers and boundary use this name.
        return connection.start(), workspace

    def _lost(self, ended):
        """A process that ended before the person's message reached it: a lost runtime with nothing sent."""
        error = gemini_subscription.failure(gemini_subscription.MALFORMED if ended.reason == MALFORMED else
                                            gemini_subscription.DISCONNECTED, TransportClosed)
        error.message_not_sent = True
        return error

    def _load(self, connection, workspace, native, tools):
        from .codex_connect import ContextLost

        def watch(waiter):
            if waiter.error is None:
                self._watch(native, waiter.result if isinstance(waiter.result, dict) else None, connection)
        with self._lock:   # Watched from the request: its replay's configuration and mode count, its history not.
            self._watching, self._replaying = native, True
        try:
            result = connection.wait(connection.send("session/load", {"sessionId": native, "cwd": str(workspace),
                                                                      "mcpServers": [tools.descriptor()]},
                                                     on_answer=watch), antigravity_session.SESSION_SECONDS)
        except AcpError as error:
            if antigravity_session.signed_out(error):
                raise SignInRequired(gemini_subscription.SIGN_IN) from error
            raise ContextLost("This Gemini session can't be reopened; a new one starts") from error
        return result if isinstance(result, dict) else {}

    def _configure(self, context, connection, session, result, *, fresh):
        effort, chosen = self._request_effort(context), self._effort_chosen(context)
        requested_model = self._request_model(context)
        with self._lock:
            boundary = self._boundary
        try:
            options, wanted = antigravity_session.configure(
                connection, session, result, effort, chosen, boundary, requested_model=requested_model)
            if boundary is not None and not boundary.settle(wanted, chosen):   # What the server reported since, too.
                raise Refused(gemini_subscription.NOT_KEPT)
        except Refused as refusal:
            self.close()
            raise gemini_subscription.failure(refusal.reason, not_sent=True, **refusal.fields) from None
        except AcpEnded as ended:
            self.close()
            raise self._ended(ended=ended) from None
        except AcpError as error:   # Never the agent's own words in the chat.
            self.close()
            raise gemini_subscription.failure(gemini_subscription.PROTOCOL, not_sent=True) from error
        return {"_session": session, "_fresh": fresh, "_options": options, "_wanted": wanted, "_effort": effort,
                "_model": requested_model,
                "_level_set": antigravity_session.option_of(options, "thought_level") is not None}   # Verified.

    @staticmethod
    def _request_model(context):
        """Selected Gemini 4 model for this session (Carbon or Neon); defaults to Carbon."""
        turn_opts = getattr(context, "turn_options", None)
        state = getattr(context, "state", None)
        state_opts = state.get("options") if isinstance(state, dict) else None
        candidates = (
            turn_opts.get("model") if isinstance(turn_opts, dict) else None,
            state_opts.get("model") if isinstance(state_opts, dict) else None,
            getattr(context, "model", None),
            state.get("model") if isinstance(state, dict) else None,
        )
        for raw in candidates:
            if isinstance(raw, str) and raw.strip():
                resolved = antigravity_session.model_id(raw)
                if resolved in antigravity_session.ADMITTED_GEMINI_MODELS:
                    return resolved
        return MODEL

    @staticmethod
    def _effort_chosen(context):
        """Whether the person chose a level (a session that offers none refuses then, never a silent other level)."""
        from .chat_settings import clean_options
        return bool((context.turn_options or clean_options(context.state.get("options"))).get("effort"))

    @staticmethod
    def _request_effort(context):
        from .chat_settings import clean_options, request_effort
        return request_effort(context, context.turn_options or clean_options(context.state.get("options")), RUNTIME)

    # What the agent sends ---------------------------------------------------------------------------------------

    def _own(self, connection):
        """Under ``_lock``: ``connection`` is the provider's current or starting process."""
        return connection is not None and connection in (self._connection, self._starting)

    def _notification(self, method, params, connection):
        if method != "session/update" or not isinstance(params, dict):
            return
        with self._lock:
            if not self._own(connection):
                return   # A retired process's reader: nothing of the current one.
            session, turn, boundary = self._session or self._watching, self._active, self._boundary
            replaying = self._replaying
            at = boundary.turn if boundary is not None else None   # The turn this report is received in.
        update = params.get("update")
        if session is None or params.get("sessionId") != session or not isinstance(update, dict):
            return   # Another session's: nothing of this turn.
        if replaying:   # session/load's history: its configuration and mode only, never its old tools or text.
            if boundary is not None and update.get("sessionUpdate") in ("config_option_update", "current_mode_update"):
                boundary.update(update)
            elif boundary is not None and update.get("sessionUpdate") in ("tool_call", "tool_call_update"):
                boundary.remember_replayed(update)   # An earlier session's call: never one to approve.
            return
        if boundary is not None:
            boundary.update(update, at)
        if turn is not None:
            turn.text.update(update)

    def _request(self, method, params, connection):
        if method != "session/request_permission":
            return ("error", -32601, "Method not found")   # fs/*, terminal/*: never offered (CLIENT_CAPABILITIES).
        with self._lock:   # Decided under the lock a turn's end, a Stop and a tool call's admission are decided under.
            boundary = self._boundary if self._own(connection) else None
            if boundary is None:
                return ("result", {"outcome": {"outcome": "cancelled"}})
            turn, tools = self._active, self._tools
            roster = ()   # Only the published session's live prompt of this process (``_live_locked``): its server's
            if self._live_locked(turn, connection, params) and tools is not None:   # listed tools, among those the
                with tools.publishing:   # request allows now, read where no list answer is being written.
                    if tools.listed.is_set():
                        roster = tools.served & {tool["name"] for tool in self._tool_list()}
            outcome = boundary.permission(params, roster)   # Allowed once for exactly one of them, else rejected.
        selected = outcome[1].get("outcome") if outcome[0] == "result" else None
        if roster and isinstance(selected, dict) and selected.get("outcome") == "selected" and \
                selected.get("optionId") in boundary.allowed_options:
            def still_live():   # Checked again as the approval is admitted for writing (``antigravity_rpc``).
                with self._lock:
                    return self._live_locked(turn, connection, params)
            return outcome + (still_live,)
        return outcome

    def _live_locked(self, turn, connection, params):
        """``turn`` is this process's current prompt, written to the CLI, owned by its still-current, uncancelled
        request (``_current``), not stopped, still being delivered, and ``params`` names the published session."""
        return bool(turn is not None and turn is self._active and turn.connection is connection
                    and getattr(turn, "ticket", None) is not None and turn.ticket.waiter.written and not turn.cancel_sent
                    and turn.delivery.current() and self._current(turn.owner, connection) and not self._replaying
                    and self._session is not None and isinstance(params, dict)
                    and params.get("sessionId") == self._session)

    def _violation(self, connection):
        """The boundary of ``connection``'s process found a violation: that process ends (the prompt waiting on it
        fails at once and the turn reports it), never another one."""
        connection.close()

    def _tool_list(self):
        from .claude_direct_schema import tool_list
        return tool_list(getattr(self.controller, "allowed_tools", None))
