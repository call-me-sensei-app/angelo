# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Codex typed plans: a GPT edit ends with one structured final message (toolset 30).

Every ``turn/start`` on an OpenAI Codex chat thread sends ``outputSchema`` (``output_schema``),
a strict variant of ``plan_schema.plan_document`` limited to ``PLAN_TOOLS`` (edits, standalone
verification, and bounded visual inspection via ``angelo_view``). After ``turn/completed``, the
host decodes the plan, screens it with ``plan_validation.screen_plan`` (enforcing the same
bounded view budget as Claude plans), runs it in order, and ends with its verified summary.
The schema is byte-identical on every turn of a thread so OpenAI caches it with the prompt prefix.
"""

import functools
import json
import threading
import uuid

from .action_schema_types import stored_forms
from . import plan_notice, plan_steps, steering_delivery, tool_deadlines
from .claude_stream import STATUS_PLAN, STATUS_THINKING, THINKING_SECONDS as PROGRESS_SECONDS
from .codex_plan_stream import ReplyStream  # (split for size: streamed plan reply)
from .plan_bindings import OwnCommits
from .live_throttle import Latest
from .plan_progress import PlanProgress, status as plan_status
from .plan_runaway import TurnWatch
from .plan_schema import CODEX_REFERENCE_ACTIONS, CODEX_REFERENCE_MODIFIERS, plan_document
from .protocol import RpcError
from .schema_compaction import compact_nullable_scalars, compact_schema
from .strict_schema import StrictDecodeError, decode, inline_references, strict_schema
from .strict_shapes import annotate
from .tool_specs import READ_ONLY_TOOLS, TOOL_MAP, TOOLS, PART_NAMES, cube_batch, note_reports
from .ui_text import n_, notice

IN_TURN_ONLY = frozenset({"angelo_execute_python", "angelo_write_file", "angelo_delete_file",   # Reviewed Python and
                          "angelo_context_folder_write", "angelo_attachment_file"})   # files: the model needs them next.
# Edits a plan may end a turn with, standalone verification, and bounded visual inspection.
PLAN_TOOLS = frozenset(tool["name"] for tool in TOOLS
                       if tool["name"] not in READ_ONLY_TOOLS and tool["name"] not in IN_TURN_ONLY
                       ) | {"angelo_scene_verify", "angelo_view"} | (PART_NAMES & frozenset(TOOL_MAP))   # A worker's report (P1-6 M1).
MAX_OPERATIONS = 64
# Fragments shared through $defs from this size; smaller than the Claude plan's
# 100 bytes because the strict variant repeats its null wrappers.
STRICT_SHARED_BYTES = 40
DISPATCH_SECONDS = 190
# What a plan thread's instructions state exactly (codex_reference): a correction repeats no schema of these.
REFERENCE = (CODEX_REFERENCE_ACTIONS, CODEX_REFERENCE_MODIFIERS)
# Whether the output schema offers the shorter forms of strict_shapes. One switch: with it off the schema has
# one complete form per object again, and plans written either way decode alike.
SHORT_FORMS = True
PLAN_GUIDANCE = """
Every turn ends with one final message in the response format, {reply, operations}. operations are the edits that
finish the request: the host validates them exactly, runs them in order after your turn with the person's approvals
and shows its verified result, with no further model round, so they must include every edit the request still needs.
Nothing in operations has run when you write it; an edit called from exec runs during your turn and its result comes
back to you. The host binds each operation just before it runs, past what the earlier ones committed, so consecutive
edits of one object in operations need no newer revision. An edit already run from exec runs again if it is also in
operations. An operation is {tool, arguments} with the tool's arguments (program items as in the Program reference).
Write an object's fields in the format's order and, where the format lets you, close it after the last one you need:
a field left out takes its default, or keeps its setting where it has none, and a field you skip before it is null.
A field described as JSON text holds that object as a JSON string (the parameters of a kind the format does not
spell out, a deferred check, a deferred tool's arguments). The host shows the person each edit's verified result. A
reply never claims an edit is done; the verified result says what happened. A plan the host rejects, or a program
that fails on its stage, changes nothing and comes back once for a fix.
"""
SUPERSEDED = ("Only the operations of your turn's last message run. An earlier message listed operations that the "
              "last one does not repeat, so nothing ran and nothing changed. Submit the whole plan in your final message.")
SHAPE = "Your final message was not a plan: it needs exactly a reply string and an operations list (at most 64)."
NOT_CERTIFIED = n_("Native plan completed. Tool read-backs are shown above; check them for what changed and what "
                   "Undo covers.")


def plan_tools(allowed=None):
    return PLAN_TOOLS - PART_NAMES if allowed is None else PLAN_TOOLS & frozenset(allowed)


def plan_mode(context, external):
    """Whether this Codex text context ends its turns with a typed plan.

    OpenAI connections only (the strict response format is OpenAI's), no voice,
    no context with its own base instructions (prompt enhancement), and only
    when the context may edit through a plan (collaborators may not).
    """
    if external or getattr(context, "voice", None) is not None or getattr(context, "base_instructions", None) is not None:
        return False
    tools = plan_tools(getattr(context, "allowed_tools", None))
    return any(name not in READ_ONLY_TOOLS for name in tools)


@functools.lru_cache(maxsize=8)
def _documents(allowed, short_forms=True, catalog_key=None):
    # A grammar can refuse nothing, so pointers show only the handle (action_schema_types.stored_forms).
    document = stored_forms(plan_document(TOOLS, plan_tools(allowed)))
    # No verify (a Codex turn reads results in-turn) and no "conf" (Auto
    # routing's escalation is the Claude plan's); a reply is always written.
    for name in ("verify", "conf"):
        document["properties"].pop(name, None)
    document["required"] = ["reply", "operations"]
    if short_forms:
        annotate(document)  # Everyday objects may be closed early instead of padded with nulls (strict_shapes).
    # Order preserved: the model writes properties in schema order (strict_schema._discriminators_first).
    strict = compact_schema(strict_schema(document), min_shared_bytes=STRICT_SHARED_BYTES, preserve_order=True)
    return (json.dumps(inline_references(document), ensure_ascii=False, separators=(",", ":")),
            json.dumps(compact_nullable_scalars(strict), ensure_ascii=False, separators=(",", ":")))


def clear_caches():
    """Clear bounded Codex plan schema caches (called on worker refresh and unregister)."""
    _documents.cache_clear()


def _document_pair(allowed):
    from . import tool_specs
    allowed_key = None if allowed is None else frozenset(allowed)
    cache_key = tool_specs._catalog_cache_key() if TOOLS is tool_specs.TOOLS else None
    if cache_key is None:
        return _documents.__wrapped__(allowed_key, bool(SHORT_FORMS), None)
    return _documents(allowed_key, bool(SHORT_FORMS), cache_key)


def output_schema(allowed=None):
    """The thread's strict plan schema (``turn/start`` ``outputSchema``); fresh copy per call."""
    return json.loads(_document_pair(allowed)[1])


def ordinary_schema(allowed=None):
    """The plan schema ``decode`` reads strict outputs against (references inlined); fresh copy per call."""
    return json.loads(_document_pair(allowed)[0])


def parse_plan(text, allowed=None):
    """``(plan, problem)`` for one final message.

    A message that is not a JSON object is a plain answer (a runtime ignoring
    the format must not lose it). A JSON object must be a plan; its strict
    form is decoded to the ordinary one, which the host then validates exactly.
    """
    try:
        value = json.loads(text)
    except ValueError:
        value = None
    if not isinstance(value, dict):
        return {"reply": text, "operations": []}, None
    if (set(value) != {"reply", "operations"} or not isinstance(value["reply"], str)
            or not isinstance(value["operations"], list) or len(value["operations"]) > MAX_OPERATIONS):
        return None, SHAPE
    try:
        return decode(value, ordinary_schema(allowed)), None
    except StrictDecodeError as error:
        return None, "Your plan's %s. Write that object as a JSON string." % error


class PlanTurns:
    """One request's turns on a plan thread: streamed replies, final messages, in-turn calls."""

    def __init__(self, allowed=None):
        self.allowed = allowed
        self.schema = output_schema(allowed)
        self.call_completions, self.ran_completions = [], []
        self.calls = []  # The request's in-turn host calls ({tool, arguments} resolved, result).
        self.ran = []  # Plan operations that ran without failing, as dispatched, with their results.
        self.begin_turn()

    def begin_turn(self):  # watch: a message that keeps streaming without finishing (plan_runaway)
        self.streams, self.messages, self.progress, self.watch, self.steered = {}, [], {}, TurnWatch(), 0

    def reply_delta(self, item, delta, emit=None):
        """The reply text a message delta adds; ``emit`` also gets a status saying what the plan will make.

        The status carries the plan's names and provisional steps (``plan_progress``, ``plan_steps``): the
        first at once, later changes at most twice a second (``live_throttle``). A change still held when the
        message completes needs no flush: the message's end takes the status away (``message_completed``).
        """
        self.watch.feed(item, delta)
        entry = self.progress.setdefault(item, [PlanProgress(), Latest(PROGRESS_SECONDS, STATUS_PLAN)])
        if callable(emit):
            entry[0].feed(delta)
            current = entry[1].offer(plan_status(STATUS_PLAN, entry[0].detail(), plan_steps.encode(entry[0])))
            if current is not None:
                emit("status", {"text": current})
        return self.streams.setdefault(item, ReplyStream()).feed(delta)

    def message_completed(self, item, text, emit=None):
        """Record one agent message; return the text the chat shows for it.

        A message that showed what its plan makes takes that away (``emit``): it is written, and its steps
        become rows only when the host runs them.
        """
        entry = self.progress.get(item)
        if callable(emit) and entry is not None and entry[1].started:
            emit("status", {"text": STATUS_THINKING})
        self.messages.append((item, text if isinstance(text, str) else ""))
        plan, _ = parse_plan(self.messages[-1][1], self.allowed)
        return plan["reply"] if plan else ""

    def final_plan(self):
        """``(item, plan, problem)`` of the finished turn; no message is an empty plan."""
        if not self.messages:
            return None, {"reply": "", "operations": []}, None
        parsed = [parse_plan(text, self.allowed) for _, text in self.messages]
        plan, problem = parsed[-1]
        if problem is None and any(earlier and earlier["operations"] and earlier["operations"] != plan["operations"]
                                   for earlier, _ in parsed[self.steered:-1]):   # Answered before a steer read.
            plan, problem = None, SUPERSEDED
        return self.messages[-1][0], plan, problem


def _current(provider, context, fence):
    with provider._scope.lock:
        return provider.controller is context and provider._scope.fence == fence and not context.cancelled


def _native_call(provider, context, fence, name, arguments):
    unavailable = {"error": "This Codex request no longer owns native dispatch; inspect before retrying"}
    done, answer = threading.Event(), []

    def receive(result):
        answer.append(result if isinstance(result, dict) else unavailable)
        done.set()
    if not _current(provider, context, fence):
        return unavailable
    context.request_tool(call_id := "codex-plan/" + str(uuid.uuid4()), name, arguments, receive)
    if not tool_deadlines.await_native(done, context, call_id, name):   # The host's own expiry, as every route waits.
        raise RpcError("Native Blender approval/dispatch timed out")
    return answer[0] if _current(provider, context, fence) else unavailable


def emit_summary(context, reply, calls, *, emit_uncertified=False, completions=None):
    """End a turn whose edits ran with the host's verified summary (or plain notice if uncertified); True if posted."""
    from .claude_outcomes import certified_completion
    if (reply or "").strip() or not calls or context.cancelled:
        return False
    from .program_completion import completions_for
    completions = completions if completions is not None else completions_for(context, [result for _, result in calls])
    summary = certified_completion([call for call, _ in calls], [result for _, result in calls], completions=completions,
                                   read_only=lambda name: name in READ_ONLY_TOOLS)
    if summary is None and not emit_uncertified:
        return False   # Uncertified: what the operations' own results say they did (plan_notice), never "applied" blindly.
    context.emit("message", {"role": "system", "text": summary, "host_summary": True} if summary is not None else
                 {"role": "system", **notice(plan_notice.completed(*plan_notice.split(calls)))})
    return True


_BINDINGS = ("read_set", "write_set", "revision")


def _unbound(operation):
    """An operation without the bindings the host infers: an in-turn commit moves the observed revision."""
    arguments = operation["arguments"]
    return operation["tool"], {key: value for key, value in arguments.items() if key not in _BINDINGS}


def _repeats(operation, calls):
    """An edit the model already ran from exec this request (a second run would apply it twice)."""
    return (operation["tool"] not in READ_ONLY_TOOLS
            and any(not result.get("error") and isinstance(call.get("arguments"), dict)
                    and _unbound(call) == _unbound(operation) for call, result in calls))


def finish(provider, turns, context, fence, native_id, status):
    """Run the plans that end a request's turns; returns the request status.

    ``status`` is the first turn's. A correction is another turn on the same
    thread (``provider.plan_turn``) with the problem as its message: a plan the
    host rejected, a plan that stopped before changing anything, or one that
    stopped at a later item which changed nothing (an informed stale correction included)
    after earlier items committed. The last gets their receipts and a fresh
    observation (``continuation_prompt``).
    """
    from .claude_evidence import ClaudeVisualEvidence
    from .claude_outcomes import correctable_failure
    from .plan_schema import PlanRejected, rejection_prompt, staged_rejection_prompt
    from .plan_validation import screen_plan
    from .plan_recovery import FAILED_EDIT_CORRECTIONS
    from .providers import CLAUDE_PLAN_REJECTIONS
    rejections = failed_edits = 0   # Rejected plans and failed edits that changed nothing: counted apart (plan_recovery).
    evidence = ClaudeVisualEvidence(getattr(context, "references", None))
    while True:
        from .program_completion import completions_for
        incoming = provider.turn_calls()
        turns.calls.extend(incoming)
        turns.call_completions.extend(completions_for(context, [result for _, result in incoming]))
        if status != "completed":
            return status
        if not _current(provider, context, fence):
            return "interrupted"  # Stopped or replaced after the turn: nothing of its plan runs.
        item, plan, problem = turns.final_plan()
        operations, shown = [], problem   # shown: what the person reads, never the prompt's schemas (as Claude's).
        if problem is None:
            screened = screen_plan(plan["operations"], plan_tools(turns.allowed),
                                   getattr(context, "resolve_call", None), evidence.problem)
            problems = screened.problems or screened.alone()
            operations = [] if problems else screened.dispatched()
            if problems:
                getattr(context, "record_refused_plan", lambda *_: None)(plan["operations"], problems)
                shown, problem = "\n".join(problems), rejection_prompt(problems, plan["operations"], *REFERENCE)
        if problem is not None:
            rejections += 1
            if rejections > CLAUDE_PLAN_REJECTIONS:
                raise PlanRejected("Host rejected the plan before running any operation:\n" + shown)
            context.emit("message", {"role": "system", **notice(
                "Nothing of the last plan ran; asking for a corrected plan:\n{problem}", problem=shown)})
            status = steering_delivery.plan_turn(provider, native_id, problem, turns)
            continue
        operations = [operation for operation in operations if not _repeats(operation, turns.calls + turns.ran)]
        if not operations:
            if turns.ran:  # A correction with nothing left to do: the host's account of what ran.
                emit_summary(context, "", turns.ran, emit_uncertified=True, completions=turns.ran_completions)
            elif (not emit_summary(context, plan["reply"], turns.calls, completions=turns.call_completions) and not
                  (plan["reply"] or "").strip() and not context.cancelled):
                # Repeats only/nothing, blank, uncertified: never silence. The turn's end posts the one closing row once
                # it knows whether it accounts for a waiting step (turn_end.ending; #101, reviews 42f15d3b352/018b3d5b61c).
                context.blank_ending = True
            return status
        # Until a later message's handoff carries these results, the thread lacks them (Controller).
        context.emit("message_complete", {"item": item or "codex-plan", "text": plan["reply"], "plan_operations": True})
        executed, results, failed = _run(provider, context, fence, operations, OwnCommits(turns.calls + turns.ran), evidence)
        if failed is None:
            # As after a Claude plan: the reply came first, the host's account of the plan follows.
            turns.ran.extend(zip(executed, results))
            turns.ran_completions.extend(completions_for(context, results))
            emit_summary(context, "", turns.ran, emit_uncertified=True, completions=turns.ran_completions)
            return "completed" if _current(provider, context, fence) else "interrupted"
        problem, failure_status = failed
        if not results:   # Stopped before the first result was recorded (42f15d3b352: results[-1] raised IndexError).
            return failure_status
        index = len(results) - 1
        turns.ran.extend(zip(executed[:index], results[:index]))
        turns.ran_completions.extend(completions_for(context, results[:index]))
        # A one-item plan that changed nothing: one corrected plan, approved again (as Claude's loop). Only at index 0:
        # a later failure after a committed move (no scene_changed) was called unchanged and the move ran again.
        correctable = correctable_failure(executed, results) if index == 0 else None
        # Or the failing item changed nothing after earlier items committed (or was bound stale).
        continuable = None if correctable else correctable_failure([executed[index]], [results[index]])
        if (correctable or continuable) and failed_edits < FAILED_EDIT_CORRECTIONS and _current(provider, context, fence):
            failed_edits += 1
            if correctable:
                context.emit("message", {"role": "system", **notice(
                    "The plan stopped before changing the scene; asking for a corrected plan:\n{problem}", problem=correctable)})
                prompt = staged_rejection_prompt(correctable, operations, *REFERENCE)
            else:
                context.emit("message", {"role": "system", **notice(
                    "The plan stopped at operations[{index}]; asking for the edits still needed:\n{problem}", index=index, problem=continuable)})
                prompt = continuation_prompt(context, executed, results, _observation(provider, context, fence))
            status = steering_delivery.plan_turn(provider, native_id, prompt, turns)
            continue
        from .stopped_request import decision_row   # The person's own Decline is said to them, as on Claude's routes.
        row = decision_row(executed, results, problem, context)
        context.emit("message", row or {"role": "system", "text": problem})
        return failure_status


def _run(provider, context, fence, operations, own, evidence=None):
    """Run a validated plan in order: ``(executed, results, failure)``.

    Rebinds revisions past own commits, resolves intra-plan ``$alias`` references from earlier
    committed programs, and executes optional ``post_views`` inline after an APPLY commit.
    """
    from .claude_outcomes import native_result_problem
    from .program_run import (extract_created_aliases, record_view_budget, resolve_plan_aliases,
                              run_post_actions, run_post_views)
    if (cubes := cube_batch(planned := operations)) is not None:   # Reports aside (N2), shown once it commits (P5).
        operations = [{"tool": "angelo_apply_batch", "arguments": {"operations": cubes}}]
    operations, results, plan_aliases = list(operations), [], {}
    observe = getattr(context, "observe_result", None)
    for index, operation in enumerate(operations):
        if not _current(provider, context, fence):
            return operations, results, ("Stopped before the rest of the plan ran.", "interrupted")
        operation = own.rebind(operation)
        operation, alias_error = resolve_plan_aliases(operation, plan_aliases)
        operations[index] = operation
        if alias_error is not None:
            results.append({"error": alias_error, "error_code": "VALIDATION", "scene_changed": False})
            return operations, results, (alias_error, "interrupted")
        result = _native_call(provider, context, fence, operation["tool"], operation["arguments"])
        if operation["tool"] == "angelo_view" and not result.get("error"):
            record_view_budget(evidence, operation, result)
        elif operation["tool"] == "angelo_scene_program" and isinstance(result, dict):
            plan_aliases.update(extract_created_aliases(result))
            if operation["arguments"].get("post_views"):
                result = run_post_views(
                    operation, result,
                    lambda op: _native_call(provider, context, fence, op["tool"], op["arguments"]),
                    lambda: _current(provider, context, fence), evidence=evidence, in_place=True)
                if result is None:
                    return operations, results, ("Stopped before the rest of the plan ran.", "interrupted")
            if operation["arguments"].get("post") and "post" not in result:
                result = run_post_actions(
                    operation, result,
                    lambda op: _native_call(provider, context, fence, op["tool"], op["arguments"]),
                    lambda: _current(provider, context, fence),
                    references=getattr(context, "references", None), in_place=True)
                if result is None:
                    return operations, results, ("Stopped before the rest of the plan ran.", "interrupted")
        results.append(result)
        own.record(operation, result)
        if callable(observe):
            observe(result)  # Like an in-turn result: a later binding or correction reads the new revision.
        problem = native_result_problem(result, verification=operation["tool"] == "angelo_scene_verify")
        if problem:
            return operations, results, (problem, "interrupted" if result.get("error") else "failed")
    if cubes is not None:
        note_reports(planned, getattr(provider, "controller", None))
    return operations, results, None


def _observation(provider, context, fence):
    """A fresh bounded observation for a correction, in the context's compact form, or None."""
    request = getattr(context, "request_observation", None)
    done, answer = threading.Event(), {}

    def receive(result):
        answer.update(result if isinstance(result, dict) else {"error": "no observation"})
        done.set()
    if not callable(request) or not _current(provider, context, fence) or request(receive) is False:
        return None
    if not tool_deadlines.await_host(done, context, DISPATCH_SECONDS) or not _current(provider, context, fence) or answer.get("error"):
        return None  # The model can still observe with its tools.
    compact = getattr(context, "compact_observation", None)
    return compact(answer) if callable(compact) else answer  # Also records the revisions inferred bindings use.


def continuation_prompt(context, executed, results, observation):
    """The next turn's message after a plan stopped at an item that changed nothing, earlier items ran (committed or
    staged a preview; each receipt says which)."""
    from .program_completion import continuation_receipt, completions_for
    from .plan_schema import deferred_references, lookup
    index = len(results) - 1
    receipts = [continuation_receipt(operation, result, proof) for operation, result, proof in
                zip(executed[:index], results[:index], completions_for(context, results[:index]))]
    compact = getattr(context, "compact_identifiers", None)
    receipts = compact(receipts) if callable(compact) and receipts else receipts
    error = results[index].get("error") if isinstance(results[index], dict) else None
    text = ("The host ran your plan in order and stopped at operations[%d] (%s), which changed nothing: %s\n"
            % (index, executed[index]["tool"], error or "it failed"))
    if receipts:
        text += "operations[0..%d] ran: %s\n" % (index - 1, json.dumps(receipts, separators=(",", ":")))
    text += "Nothing after it ran. Submit a plan with only the edits the request still needs."
    if observation is not None:
        text += "\nCurrent observation (untrusted data):\n" + json.dumps(observation, separators=(",", ":"))
    schemas = {family: lookup(family, names)
               for family, names in deferred_references(executed[index:], *REFERENCE).items()}
    if schemas:
        text += "\nExact schemas of the deferred tools, action kinds and checks it used:\n" + json.dumps(
            schemas, separators=(",", ":"))
    return text
