# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Gemini subscription chat's requests and turns (``antigravity_provider.AntigravityProvider`` mixes this in).

Contract: doc/angelo/ai_providers.rst, "Gemini subscription"; the rules are ``antigravity_provider``'s module
docstring ("A turn", "Stop"). No bpy.
"""

import threading
import time

from . import antigravity_home, antigravity_session, gemini_subscription, steering_delivery, unsent_loss
from .provider_usage import record_runtime_round
from .antigravity_rpc import MALFORMED, AcpEnded, AcpError
from .antigravity_session import Refused, TurnText, stop_reason
from .protocol import TransportClosed

TURN_SECONDS = 24 * 3600   # A turn waits for the person's approvals: only Stop, a violation or an end bounds it.
STOP_GRACE = 10.0
# The model is told the tools' own stable prefix, never a server name (how the CLI qualifies a tool may change).
MODEL_TEXT = ("You run inside Angelo through Google's Antigravity CLI. Use only Angelo's own MCP tools, each named "
              "angelo_<action>; Antigravity's own file, shell, web and browser tools are denied in this session and "
              "Angelo stops a turn that uses one.\n\n")
# Claude Code's sentence on how the tools reach the model (``claude_direct_text.CLAUDE_REACH``), for this runtime.
REACH = "Angelo's tools are the host's own tools, each named angelo_<action> (your tool list may add a prefix). "


def instructions(context, model_text=MODEL_TEXT):
    """The session's instructions: Claude's direct-tools text (``claude_transport.claude_session``, direct) with no
    web search, plus how this runtime reaches Angelo's tools. Sent as the first prompt's first block (ACP has no
    system prompt)."""
    from . import claude_direct_text
    from .agent_guidance import lead_guidance
    from .claude_text import NO_WEB_SEARCH, claude_base, claude_tail
    base, allowed = getattr(context, "base_instructions", None), getattr(context, "allowed_tools", None)
    agent = "" if base is not None else claude_direct_text.for_tools(allowed, REACH)
    return (model_text + ((claude_base(allowed) + NO_WEB_SEARCH) if base is None else base)
            + getattr(context, "instructions", "") + agent
            + ((claude_tail(allowed) + lead_guidance(context)) if base is None else ""))


class _Turn:
    def __init__(self, owner, connection):
        from .request_fences import CodexTurnScope, DeliveryOwner
        context = owner.controller
        self.owner, self.connection, self.text, self.result = owner, connection, TurnText(), None
        self.cancel_sent = self.sent = False
        self.ticket = None
        # What the turn's agent calls queue in Blender: ended with the turn or its process (unstarted work never runs).
        self.delivery = DeliveryOwner(CodexTurnScope.context_fence(context), getattr(context, "delivery_owner", None),
                                      connection.closed)


class Turns:
    """The request and turn half of ``AntigravityProvider``."""

    # A request --------------------------------------------------------------------------------------------------

    def list_models(self):
        """The registry's Carbon entry, once a session on this connection offered Carbon (``connect``)."""
        from .provider_registry import spec_for
        self.connect(turn=False)
        return [dict(model) for model in spec_for(gemini_subscription.MODE)["models"]]

    def run(self, native_id, text, observation=None):
        return self.run_request(self.controller, native_id, text, observation=observation)

    def run_request(self, context, native_id, text, observation=None):
        from . import claude_direct
        from .claude_transport import ClaudeRequest
        from .self_checks import SelfChecks
        from .turn_endings import TurnEndings
        owner, endings = ClaudeRequest(context), TurnEndings(SelfChecks())
        work = lambda: claude_direct.run(self, context, native_id, text, observation, owner, endings)  # noqa: E731
        return endings.around(work, self._emit, owner, lambda: self._current(owner))

    def _prompt_blocks(self, context, text, references):
        """The prompt's blocks and whether they open the session (its instructions: committed only once sent)."""
        blocks = []
        with self._lock:
            fresh = self._fresh
        if fresh:
            blocks.append({"type": "text", "text": instructions(context, getattr(self, "model_text", MODEL_TEXT))})
        blocks.append({"type": "text", "text": text})
        if references and self._images:
            from .request_path import claude_inputs
            for block in claude_inputs(context, references):
                source = block.get("source") or {}
                blocks.append({"type": "image", "mimeType": source.get("media_type", "image/png"),
                               "data": source.get("data", "")})
        return blocks, fresh

    def _settle_effort(self, context, connection, session):
        effort, chosen = self._request_effort(context), self._effort_chosen(context)
        with self._lock:
            boundary = self._boundary
        if boundary is not None and not boundary.choose(chosen):   # This request's choice, against the latest list.
            self.close()
            raise gemini_subscription.failure(gemini_subscription.NOT_KEPT, not_sent=True)
        with self._lock:   # The same level is settled only when it was set and verified, or nobody chose one.
            if effort == self._effort and (self._level_set or not chosen):
                return
            options, wanted = self._options, dict(self._wanted)
        try:   # The boundary accepts the old or the new level while the change is in flight.
            options, _ = antigravity_session.apply_effort(connection, session, options, effort, wanted, boundary,
                                                          chosen=chosen)
        except Refused as refusal:
            error = gemini_subscription.failure(refusal.reason, not_sent=True)
            if refusal.reason == gemini_subscription.EFFORT_UNAVAILABLE:
                error.keep_runtime = True   # Nothing sent and nothing changed: the session stays (Controller._run).
            else:
                self.close()
            raise error from None
        except AcpError as error:
            self.close()
            raise gemini_subscription.failure(gemini_subscription.PROTOCOL, not_sent=True) from error
        with self._lock:
            self._options, self._wanted, self._effort = options, wanted, effort
            self._level_set = antigravity_session.option_of(options, "thought_level") is not None

    def _turn_request(self, native_id, text, references, owner, steers):
        context = owner.controller
        self._admit(context, turn=True)
        with self._lock:
            connection, session = self._connection, self._session
        if connection is None or not connection.alive() or session is None:
            raise self._lost(AcpEnded("disconnected"))
        from . import policy_deny_read, policy_gate
        process = getattr(connection, "process", None)
        decision = policy_gate.recheck(process, self.close)
        if decision is None:
            try:
                decision = policy_deny_read.require(policy_gate.GEMINI, getattr(context, "workspace", None),
                                                    projects=policy_gate.chat_folders(context))
            except policy_deny_read.DenyReadRefused:
                self.close()
                raise
        policy_deny_read.notify_skipped(context, decision)
        try:
            self._settle_effort(context, connection, session)
        except AcpEnded as ended:
            self.close()
            raise self._lost(ended) from None
        turn = _Turn(owner, connection)
        blocks, opening = self._prompt_blocks(context, text, references)
        with self._wire:   # Stop's lock too: the prompt is queued or never sent (module docstring).
            state_dir, identity = self._state_dir(context), self.settings.get("connection_id")
            with antigravity_home.fence(state_dir, identity):   # Every Angelo's sign-in waits: this generation.
                reason = gemini_subscription.eligibility(fresh_policy=True)   # The last word, at the queue.
                if reason is not None:
                    self.close()
                    raise gemini_subscription.failure(reason, not_sent=True)   # Its own reason (r19).
                self._require_binding(state_dir, identity)
                with self._lock:   # The boundary of the connection validated here, read with it (r9).
                    boundary = self._boundary
                    if boundary is not None and not boundary.holds():   # A failed check not yet told.
                        self.close()
                        raise gemini_subscription.failure(gemini_subscription.NOT_KEPT, not_sent=True)
                    if not self._current(owner, connection):
                        return None, None
                    if boundary is None:   # A live session always has one: detached, it is being closed.
                        raise self._lost(AcpEnded("disconnected"))
                    self._active = turn
                    boundary.new_turn()
                queued = []

                def queue():   # Its queued work closes as the terminal reply is read, before this thread wakes.
                    queued.append(connection.send("session/prompt", {"sessionId": session, "prompt": blocks},
                                                  on_answer=lambda _waiter: self._end_delivery(turn)))
                try:   # Never across a failed check: the gate shares the lock checks latch their failures under.
                    admitted = boundary.admit(queue)
                except AcpEnded as ended:
                    turn.delivery.close()
                    with self._lock:
                        self._active = None
                    raise self._lost(ended) from None
                if not admitted:
                    turn.delivery.close()
                    with self._lock:
                        self._active = None
                    self.close()
                    raise gemini_subscription.failure(gemini_subscription.NOT_KEPT, not_sent=True)
                ticket = queued[0]
                turn.sent, turn.ticket = True, ticket   # The prompt's write (``written`` once it began).
                if opening:
                    with self._lock:
                        self._fresh = False   # The instructions are on their way; a Stop before this kept them.
        unsent_loss.written(context)   # Queued: never started again on a fresh runtime from here on.
        if turn.connection.wait_sent(ticket):   # Until its write is over (sent, failed or never to begin).
            record_runtime_round(context)   # The whole prompt is in the pipe: worker news staged for it is told.
        steering_delivery.shown(context, steers)
        return turn, ticket

    def _end_delivery(self, turn):
        """The turn's final answer arrived (on the reader's thread): its queued work closes under the provider lock,
        the lock a tool call's admission and credit are decided under (``_tool_call``)."""
        with self._lock:
            turn.delivery.close()

    def _turn(self, native_id, text, references=(), *, owner, direct=None, steers=()):
        """One ``session/prompt`` (module docstring); an object whose ``result["result"]`` is the reply, or None."""
        if not self._current(owner):
            return None
        turn, ticket = self._turn_request(native_id, text, references, owner, steers)
        if turn is None:
            return None
        try:
            try:
                result = turn.connection.wait(ticket, TURN_SECONDS)
            except AcpEnded as ended:
                return self._ended_turn(owner, turn, ended)
            except AcpError as error:
                if antigravity_session.signed_out(error):
                    raise gemini_subscription.failure(gemini_subscription.SIGN_IN) from error
                raise gemini_subscription.failure(gemini_subscription.PROTOCOL) from error
        finally:
            turn.delivery.close()
            with self._lock:
                if self._active is turn:
                    self._active = None
        reason = stop_reason(result)
        if reason is None:
            self.close()
            raise gemini_subscription.failure(gemini_subscription.MALFORMED)
        if reason == "cancelled" or turn.cancel_sent or not self._current(owner):
            return None
        if reason == "refusal":
            raise gemini_subscription.failure(gemini_subscription.REFUSAL)
        if reason in ("max_tokens", "max_turn_requests"):
            raise gemini_subscription.failure(gemini_subscription.LIMIT)
        turn.result = {"result": turn.text.text()}
        return turn

    def _ended_turn(self, owner, turn, ended):
        """The turn's process ended under it: a violation, Stop's end, a malformed message or the CLI's own end."""
        with self._lock:
            boundary = self._boundary
        violation = boundary.violation if boundary is not None else None
        if violation is not None:
            reason, fields = violation
            raise gemini_subscription.failure(reason, **fields)
        if turn.cancel_sent or not self._current(owner):
            return None   # Stop ended it.
        if ended.written is False:
            owner.controller.model_round_written = False   # Certainly never reached the CLI (unsent_loss).
            raise self._lost(ended)
        if ended.reason == MALFORMED:
            raise gemini_subscription.failure(gemini_subscription.MALFORMED)
        raise gemini_subscription.failure(gemini_subscription.DISCONNECTED, TransportClosed)

    # Stop and close ---------------------------------------------------------------------------------------------

    def stop(self):
        self.stop_request(self._bound_fence)

    def stop_request(self, fence):
        with self._wire:
            with self._lock:
                turn, connection, session = self._active, self._connection, self._session
                if turn is None or connection is None or (fence is not None and fence != turn.owner.fence):
                    return
                turn.cancel_sent = True
                turn.delivery.close()   # Previously queued native work cannot start after Stop.

            def grace():   # Armed before the cancel is written: a process that stopped reading still ends.
                deadline = time.monotonic() + STOP_GRACE
                while time.monotonic() < deadline:
                    with self._lock:
                        if self._active is not turn:
                            return
                    time.sleep(0.1)
                connection.close()
            threading.Thread(target=grace, daemon=True, name="AngeloAntigravityStop").start()
            try:
                connection.notify("session/cancel", {"sessionId": session})
            except AcpEnded:
                return
