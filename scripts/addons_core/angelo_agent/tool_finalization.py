# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The tool-call journal: strict start records, and outcomes delivered even when final storage fails.

Admission/execution-start saves (``journal_tool``) remain strict and precede
native side effects. Completion and presentation saves are best effort: they
never retry an operation, weaken the permanent ID ledger, or auto-Undo.

``state["results"]`` changes only under ``controller.lock``, and a record is
replaced, never changed in place (the journal compares records by identity,
``session_writer``). A provider thread journals the calls it admits, and that
save encodes the request's rows and what changed since the last save (see
``Controller._pump_events``).
"""

import time

from . import save_failure
from .owned_values import owned

PERSISTENCE_ERRORS = (OSError, ValueError, TypeError, UnicodeError, RecursionError, OverflowError)
JOURNAL_WARNING = ("The actual result is available, but its final conversation journal could not be saved. "
                   "Do not repeat the operation; inspect the current scene/files and the safety snapshot before continuing.")
# Events that only change what is drawn while a round streams (the status line, a thinking summary, a script's
# newest lines).
# They never start a conversation save of their own: a save encodes the request's rows and appends and syncs a
# record on the main thread (doc/angelo/agent_execution.rst), and a thinking summary can stream for minutes.
# The next durable event, or the end of the turn, saves the row they built.
DISPLAY_EVENTS = frozenset({"status", "thinking", "thinking_started", "thinking_completed", "script_preview"})


def put_result(controller, key, record):
    """Store ``record`` as the call's result, a new object every time, and mark it for the journal: a save finds a
    replaced record by this mark (``SessionStore.touch_result``), never by comparing the whole table."""
    controller.state["results"][key] = record
    controller.store.touch_result(key)


def journal_tool(controller, call, phase):
    """Durable before-start receipt. A restart may replay it, never reapply.

    Staging owns only isolated copies. Only execution/commit-start markers
    represent a potentially incomplete live mutation after a process crash.
    """
    live = phase in {"execution_started", "commit_started"} and controller.requires_mutation_checkpoint(call.name)
    result = {"error_code": 'OWNERSHIP', "error": "This invocation ended without a durable final read-back; inspect before issuing a new invocation",
              "interrupted": True, "journal_phase": phase, "scene_changed": False}
    if live:
        result.update(partial_changes_possible=True, request_checkpoint=controller.request_checkpoint,
            recovery="Inspect the document and restore the pre-request snapshot if necessary. Do not automatically retry this invocation.")
        result.pop("scene_changed", None)
    with controller.lock:  # Admission runs on provider threads, the later phases on the main thread.
        put_result(controller, call.id, {"document": repr(call.document), "invocation_digest": call.invocation_digest,
                                         "phase": phase, "result": result, "approved": call.approved,
                                         "automatic": call.automatic})
        while len(controller.state["results"]) > 256:
            controller.state["results"].pop(next(iter(controller.state["results"])))
        controller.save(barrier=True)


def journal_refusal(error):
    """The answer to a call whose before-start receipt could not be saved (``Controller`` admission).

    ``error`` says why and what to do next (``save_failure.cause``: another Angelo process by its number, a full
    disk, no permission and so on), ``journal_cause`` is that cause's key, and ``journal_error`` the kind of the
    failure: the error's type and, when it has one, its errno's name ("OSError ENOSPC", "JournalTaken",
    "ValueError"). Never the error's text, which can hold the chat's path. The kind is printed too: before 2.0.0
    the refusal kept no cause, so neither the agent, the person nor a report of it could say what had failed.
    Admission answers with this for every error a save raises, of any type: a call is refused, never the
    provider's thread ended by an exception (a value the file cannot hold is not such an error any more:
    ``session_saveable.held`` makes it saveable and the save goes on).
    """
    kind = save_failure.label(error)
    print("Angelo: a chat's invocation journal could not be saved, so its call was not admitted:", kind)
    return {"error_code": 'INTERNAL_ERROR', "journal_error": kind, "journal_cause": save_failure.kind(error),
            "error": "The invocation journal could not be saved, so no native work was admitted. "
                     + save_failure.cause(error)}


SAVE_THROTTLE_SECONDS = 0.5   # The pump's durable saves, at most this often (Controller._pump_events).


def save_if_owed(controller, durable):
    """The pump's throttled save: a durable change is owed until a save writes it (``TranscriptRows.save`` clears it).

    One inside the throttle (a save just ran, as a file-bound chat's does just before its request row) is written by a
    later pump, idle ones included (the UI pumps every 0.1 s), never dropped. Before 1.0.8 a request whose model was
    still thinking reached disk only at its first tool row or the turn's end, so a crash lost it (dogfood B-004). A
    failed save stays owed and is retried after the throttle, not on every pump.

    Ruling B1 (1.0.8): the save compares only rows new or touched since the last write (``changes_only``), never
    the whole current request (up to 64 rows, 8.3 ms of UI-thread time per save measured on a Windows T4 VM),
    since every change in place is touched (``TranscriptRows._touched``). Every other save compares the window.
    """
    poll = getattr(controller.store, "poll_async", None)
    if callable(poll):
        with controller.lock:
            async_error = poll()
        if async_error is not None:
            controller._save_owed = True
            if isinstance(async_error, PERSISTENCE_ERRORS):
                controller.persistence_warning = JOURNAL_WARNING + " " + save_failure.cause(async_error)
    controller._save_owed = controller._save_owed or bool(durable)
    if controller._save_owed and time.monotonic() - controller._last_save > SAVE_THROTTLE_SECONDS:
        if not save_observed_state(controller, changes_only=True):
            controller._last_save = time.monotonic()


def save_or_owe_if_leased(controller):
    """Save ``controller``, or mark its save owed when another Angelo window or worker holds its file.

    Used during runtime invalidation (for example removing a connection in Preferences > AI Providers): the runtime
    is already invalidated in memory, and the pump's owed save writes it once the other holder lets go.
    """
    from .session_journal import JournalHosted
    from .session_lease import JournalLeased
    try:
        controller.save()
    except (JournalHosted, JournalLeased):
        controller._save_owed = True


def save_observed_state(controller, *, compact=False, compact_if_due=False, leave=False, changes_only=False):
    """Best-effort outcome/UI persistence, distinct from strict admission saves.

    ``compact_if_due`` (a turn's end) also rewrites the journal whole once its records outgrow the base.
    ``compact`` rewrites it now, for a chat closed (``Controller.close``); ``leave`` leaves it one base line
    for a chat left (``ui.show_session``, ``SessionStore.leave``). A failure there (a full disk, or a file
    this build will not write over: ``SessionStore.load``) must not stop the close or the switch; the file
    keeps its last save. ``changes_only`` compares only rows new or touched since the last write (``save_if_owed``).
    The warning a failure leaves says why and what to do next (``save_failure.cause``).
    """
    try:
        if compact:
            controller.save(compact=True)
        elif leave:
            controller.save(leave=True)
        elif compact_if_due:
            controller.save(compact_if_due=True)
        elif changes_only:
            controller.save(changes_only=True)
        else:
            controller.save()
    except PERSISTENCE_ERRORS as error:
        controller.persistence_warning = JOURNAL_WARNING + " " + save_failure.cause(error)
        return False
    controller.persistence_warning = ""
    return True


def serialization_failure(controller, call, source):
    """Build a recovery result when the tool's final read-back cannot be encoded."""
    from .request_recovery import recovery_value
    from .tool_specs import FILE_TOOLS, READ_ONLY_TOOLS

    result = {"error_code": 'INTERNAL_ERROR', "error": "The native operation returned a non-JSON or non-finite value. Its final read-back could not be verified.",
              "success": False, "serialization_failed": True}
    # Read-only observations can fail encoding too. They must never become
    # alleged scene edits simply because execute() was entered.
    mutating = call.name not in READ_ONLY_TOOLS
    if not mutating or not (call.mutation_started or call.preparation_effects_possible):
        return result
    source = source if isinstance(source, dict) else {}
    result.update(partial_changes_possible=True,
        request_checkpoint=controller.request_checkpoint,
        recovery="Inspect the scene and restore the pre-request snapshot if needed. Check Undo history before undoing. Do not automatically retry; external effects may not be undoable.")
    if isinstance(source.get("error"), str):
        result["execution_error"] = source["error"]
    for key in ("request_checkpoint", "recovery", "mutation_started", "mutation_stage", "mesh_revision_before", "readback_error", "file_changes", "journaled"):
        value = recovery_value(source.get(key))
        if ((key in {"request_checkpoint", "recovery", "mutation_stage", "mesh_revision_before", "readback_error"} and isinstance(value, str))
                or (key in {"mutation_started", "journaled"} and isinstance(value, bool)) or (key == "file_changes" and isinstance(value, dict))):
            result[key] = value
    raw = recovery_value(source.get("changes"))
    changes = raw if isinstance(raw, dict) else {}
    # Keep valid measured changes even when another field failed encoding.
    # Normalize the lists used by the Changes panel so malformed metadata
    # cannot cause a second exception while displaying the recovery path.
    for kind in ("added", "removed", "modified"):
        records = changes.get(kind)
        changes[kind] = [record for record in records if isinstance(record, dict)
                         and isinstance(record.get("name"), str)] if isinstance(records, list) else []
    for record in changes["added"]:
        if not isinstance(record.get("type"), str):
            record["type"] = "Unknown"
    for record in changes["modified"]:
        fields = record.get("fields")
        record["fields"] = [value for value in fields if isinstance(value, str)] if isinstance(fields, list) else ["unverified changes"]
    if not any(changes[kind] for kind in ("added", "removed", "modified")):
        files_only = call.name in FILE_TOOLS or call.name == "angelo_studio_export"
        changes["modified"] = [{"name": call.arguments.get("object", call.arguments.get("path", call.arguments.get("destination", "File" if files_only else "Scene"))),
                                 "fields": ["unverified file changes" if files_only else "unverified changes"]}]
    changes.update(uncertain=True, truncated=True,
                   scope="Final read-back could not be serialized; inspect these possible changes before continuing")
    result["changes"] = changes
    files = result.get("file_changes")
    if isinstance(files, dict):
        for kind in ("written", "deleted"):
            paths = files.get(kind)
            files[kind] = [path for path in paths if isinstance(path, str)] if isinstance(paths, list) else []
        files["uncertain"] = True
    else:
        result.pop("file_changes", None)
    return result


def on_turn_start(controller, text):
    """Capture pre-mutation auto-QA baselines and start macro turn recording on Desktop turns."""
    try:
        from . import agent_auto_qa_hooks, agent_macro_recorder
        st = getattr(controller, "state", None)
        sid = (st.get("id") if isinstance(st, dict) else None) or "desktop"
        agent_macro_recorder.begin_turn(sid, prompt=text or "")
        import bpy
        sc = getattr(bpy.context, "scene", None)
        if sc is not None:
            agent_auto_qa_hooks.capture_scene_baselines(sid, [o for o in sc.objects if getattr(o, "type", "") == "MESH"])
    except Exception:
        pass


def complete_result(controller, call, result, *, persist=True):
    """Install once in RAM, then attempt durability; caller delivers all waiters.

    Caller holds controller.lock. A failed save keeps the durable earlier
    execution marker plus permanent invocation reservation unchanged on disk.
    Detailed results are replayable in RAM with an explicit durability warning.

    The record keeps ``result``; the caller gets its own copy, sharing nothing with it at any depth
    (``owned_values``). The journal finds a changed result by its identity (``session_writer``), so a note a waiter
    adds to its answer after this (a worker's ``part_saved_again``, ``worker_script.contain``) must never land in the
    record unseen: a reload would then miss what memory holds.
    """
    # Resolve real conversation session ID (desktop controller stores it in controller.state["id"]).
    _st = getattr(controller, "state", None)
    _sess_key = (
        (_st.get("id") if isinstance(_st, dict) else None)
        or getattr(controller, "session_id", None)
        or "desktop"
    )
    # v3.1.0 Automatic Visual Self-QA on mutating desktop tool completions (only attaches if issues or checks exist).
    if isinstance(result, dict) and "auto_qa" not in result:
        try:
            from . import agent_auto_qa_hooks
            qa_rep = agent_auto_qa_hooks.run_post_mutation_qa(
                _sess_key,
                getattr(call, "name", ""),
                getattr(call, "arguments", None),
                result,
            )
            if qa_rep is not None:
                result = dict(result, auto_qa=qa_rep)
        except Exception:
            pass
    record = {"document": repr(call.document), "invocation_digest": call.invocation_digest,
              "phase": "completed", "result": result, "approved": call.approved, "automatic": call.automatic}
    put_result(controller, call.id, record)
    controller._record_memory_result(call, result)
    from . import agent_macro_recorder
    agent_macro_recorder.record_verified_call(
        _sess_key,
        getattr(call, "name", ""),
        getattr(call, "arguments", None),
        result,
        prompt=str(
            getattr(controller, "_request_text", "")
            or getattr(controller, "_turn_message", "")
            or getattr(controller, "last_user_prompt", "")
            or ""
        ),
    )
    controller.reviewed_calls.discard(call.id)
    while len(controller.state["results"]) > 256:
        controller.state["results"].pop(next(iter(controller.state["results"])))
    if not persist or not save_observed_state(controller):
        result = dict(result, journal_durable=False,
                      journal_warning=(controller.persistence_warning or JOURNAL_WARNING) if persist else
                      "This completion has not yet been saved to the conversation journal.")
        if controller.request_checkpoint:
            result.setdefault("request_checkpoint", controller.request_checkpoint)
        # A new record, never a change in place: the journal finds changed results by identity (session_writer).
        if controller.state["results"].get(call.id) is record:
            put_result(controller, call.id, dict(record, result=result))
    return owned(result)
