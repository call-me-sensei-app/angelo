# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Single-owner UI settlement for deferred staged program cancellations (AUD-PB-01).

Off-main-thread cancellations (voice end, cross-thread Stop)—including cancellations during ``ProgramJob`` startup—and
inline main-thread Stop ``job.cancel()`` exceptions revoke commit authority under ``host.lock`` and hand final teardown
and publication solely to the UI thread (``retire_native_cleanup``, ``complete_native_startup``, ``settle_on_close``).
Waiting callbacks receive only a provisional answer; the UI owns ``job.cancel()``, generation/document-fenced recovery
accounting, durable journal publication, task-memory recording, and activity-row updates.
"""

from contextlib import nullcontext
import json
import threading

from . import stage_recheck

_CLEAN_CANCEL_NOTE = "Uncommitted staged edits were discarded; committed user history was not undone."
_DEFERRED_CLEANUP_NOTE = "Commit ownership was revoked; staged cleanup runs on the next safe UI tick."
_DEFERRED_CLEANUP_RETRY_NOTE = "Deferred staged cleanup failed and will retry on the next safe UI tick."
_CLEAN_DEFERRED_NOTE = "Deferred staged cleanup finished on the UI thread; no live edits were applied."
_RESIDUE_DEFERRED_NOTE = ("Deferred staged cleanup finished with retained data or cleanup errors; "
                          "inspect the scene before continuing.")
_CONFIRMED_RESIDUE_KEYS = ("document_kept", "cleanup_error", "cleanup_warning",
                           "cleanup_pending", "staging_cleanup_failed", "mutation_started")
NOT_DEFERRED = object()


class _DeferredNativeFinish:
    __slots__ = ("call", "job", "base_result", "prior_cleanup", "program", "persist",
                 "epoch", "generation", "document", "request_checkpoint")

    def __init__(self, call, job, base_result, prior_cleanup, program, persist,
                 epoch, generation, document, request_checkpoint):
        self.call, self.job, self.base_result = call, job, base_result
        self.prior_cleanup, self.program, self.persist = prior_cleanup, program, persist
        self.epoch, self.generation = epoch, generation
        self.document, self.request_checkpoint = document, request_checkpoint


class _StartupReservation:
    __slots__ = ("call", "deferred")

    def __init__(self, call):
        self.call, self.deferred = call, None


def _locked(host):
    lock = getattr(host, "lock", None)
    return lock if lock is not None else nullcontext()


def _handoff_checkpoint(host, call):
    """Capture the cancelled call's own checkpoint at handoff, never a later request's."""
    if (getattr(call, "epoch", 0) == getattr(host, "_epoch", 0)
            and getattr(call, "generation", 0) == getattr(host, "_request_generation", 0)
            and getattr(call, "document", None) == getattr(host, "document", None)
            and not getattr(host, "document_invalid", False)):
        return getattr(host, "request_checkpoint", None)
    return None


def _live_request_matches(host, deferred):
    """True only while ``host`` is still on the cancelled call's exact request generation and document."""
    return (deferred.epoch == getattr(host, "_epoch", 0)
            and deferred.generation == getattr(host, "_request_generation", 0)
            and deferred.document == getattr(host, "document", None)
            and not getattr(host, "document_invalid", False))


def _make_deferred(host, call, job, result, prior, program, persist):
    base = dict(result) if isinstance(result, dict) else result
    program = program or call.program_arguments or (getattr(job, "program", None) if job is not None else None)
    return _DeferredNativeFinish(
        call, job, base, prior, program, persist,
        getattr(call, "epoch", getattr(host, "_epoch", 0)),
        getattr(call, "generation", getattr(host, "_request_generation", 0)),
        getattr(call, "document", getattr(host, "document", None)),
        _handoff_checkpoint(host, call),
    )


def _sanitize_tool_result(host, call, result):
    """Match ``Controller.finish_tool`` redaction, schema normalization and closed error_code defaults."""
    from . import chat_changes, review_again
    from .tool_finalization import serialization_failure
    try:
        result = json.loads(host.redact(json.dumps(result, ensure_ascii=False, allow_nan=False)))
        if not isinstance(result, dict):
            raise ValueError("Tool results must be objects")
    except (ValueError, TypeError, RecursionError, OverflowError):
        result = serialization_failure(host, call, result)
        result = json.loads(host.redact(json.dumps(result, ensure_ascii=False, allow_nan=False)))
    result = review_again.finished(call, dict(result, native_dispatch_wait_ms=call.dispatch_wait_ms))
    if problems := chat_changes.report_problems(result.get("changes"), result.get("file_changes")):
        result = chat_changes.drifted(call.name, problems, result)
    if result.get("error"):
        result.setdefault("error_code", "UNKNOWN")
    return result


def defer_discard(host, job):
    """Queue ``job`` for main-thread teardown under ``host.lock`` and return immediate pending facts."""
    with _locked(host):
        host._native_cleanup.append(job)
    return {"staging_cleanup_pending": True, "partial_changes_possible": True,
            **stage_recheck.stage_facts(getattr(job, "stage", None))}


def defer_retry_discard(host, call, job, retry_error):
    """Queue a job whose inline main-thread ``job.cancel()`` raised, tracking the error as transient."""
    with _locked(host):
        if job not in host._native_cleanup:
            host._native_cleanup.append(job)
    call._deferred_retry_job = job
    return {"staging_cleanup_pending": True, "partial_changes_possible": True,
            "cleanup_retry_error": retry_error, **stage_recheck.stage_facts(getattr(job, "stage", None))}


def begin_native_startup(host, call):
    """Reserve startup ownership under ``host.lock`` before journaling or invoking the adapter."""
    with host.lock:
        if (host.pending.get(call.id) is not call or not call.authorized or not call.staging
                or getattr(call, "_native_revoked", False)):
            return None
        reservation = _StartupReservation(call)
        host.__dict__.setdefault("_starting_native_jobs", {})[call.id] = reservation
        return reservation


def complete_native_startup(host, call, reservation, *, job=None, error=None):
    """Publish a newly started job or retire it through the exact deferred settlement path if revoked."""
    with host.lock:
        starting = host.__dict__.get("_starting_native_jobs")
        if starting is not None and starting.get(call.id) is reservation:
            starting.pop(call.id, None)
        deferred = reservation.deferred
        if deferred is not None:
            if job is not None:
                job.invocation_id = call.id
                deferred.job = job
                deferred.prior_cleanup = stage_recheck.merge_cleanup(
                    deferred.prior_cleanup, stage_recheck.stage_facts(getattr(job, "stage", None)))
                deferred.program = deferred.program or getattr(job, "program", None)
                host.__dict__.setdefault("_deferred_native_finishes", {})[job] = deferred
        elif job is not None:
            if host.pending.get(call.id) is call and not getattr(call, "_native_revoked", False):
                host.native_jobs[call.id], job.invocation_id, call.executing = job, call.id, True
                return False
            job.invocation_id = call.id
        else:
            return False
    if deferred is not None:
        if job is not None:
            _settle_deferred_job(host, job, deferred)
        else:
            from .program_job_state import WriterBusyError
            from .refusal_codes import refusal_code
            clean_error = (error is None or isinstance(error, WriterBusyError)
                           or (refusal_code(error) not in {"UNKNOWN", "INTERNAL_ERROR"}
                               and not getattr(error, "partial_changes_possible", False)))
            outcome = ({"cancelled": True, "scene_changed": False, "partial_changes_possible": False} if clean_error
                       else {"cleanup_error": str(error)[:1000], "cleanup_warning": True, "partial_changes_possible": True})
            _finalize_deferred_finish(host, deferred, outcome)
        return True
    _settle_deferred_job(host, job, None)
    return True


def start_native_job(host, call, document, budget, start):
    """Run startup under a reservation so concurrent revocation never strands the writer lease."""
    reservation = begin_native_startup(host, call)
    if reservation is None:
        return "continue"
    try:
        host._journal_tool(call, "staging")
        if not host._tool_available(call, document):
            return "retired" if complete_native_startup(host, call, reservation) else "continue"
        budget.executions += 1
        job = start()
        if not getattr(job, "is_program_job", False):
            raise RuntimeError("The reviewed native program adapter did not return a staged job; no timer commit is permitted")
    except Exception as error:
        if complete_native_startup(host, call, reservation, error=error):
            return "retired"
        raise
    if complete_native_startup(host, call, reservation, job=job) or not host._tool_available(call, document):
        return "retired"
    return "started"


def defer_native_finish(host, call, result, *, program=None, persist=True):
    """Off-main-thread stop/cancel: revoke commit authority atomically and hand final publication to the UI."""
    from . import main_wake, program_completion
    with host.lock:
        if host.pending.get(call.id) is not call:
            return None
        preparation = call.native_preparation or call.finished_preparation
        job = preparation.job if preparation is not None else host.native_jobs.get(call.id)
        if preparation is not None and preparation.cleanup_started:
            job = None
        starting = host.__dict__.get("_starting_native_jobs", {}).get(call.id)
        if starting is not None and starting.call is not call:
            starting = None
        if job is None and starting is None:
            call.authorized, call._native_revoked = False, True
            return NOT_DEFERRED
        if job is not None and host.native_jobs.get(call.id) is job:
            host.native_jobs.pop(call.id, None)
        if preparation is not None:
            preparation.cleanup_started = True
        call.authorized, call._native_revoked = False, True
        host.pending.pop(call.id)
        prior = stage_recheck.merge_cleanup(
            getattr(call, "staging_cleanup", None),
            stage_recheck.stage_facts(getattr(job, "stage", None)) if job is not None else None)
        call.staging_cleanup = None
        deferred = _make_deferred(host, call, job, result, prior, program, persist)
        if job is not None:
            host.__dict__.setdefault("_deferred_native_finishes", {})[job] = deferred
            host._native_cleanup.append(job)
        else:
            starting.deferred = deferred
    pending_cleanup = stage_recheck.merge_cleanup(prior, {"staging_cleanup_pending": True,
                                                          "partial_changes_possible": True})
    immediate = (stage_recheck.apply_cleanup(deferred.base_result, pending_cleanup, deferred.request_checkpoint)
                 if isinstance(deferred.base_result, dict) else deferred.base_result)
    immediate = _sanitize_tool_result(host, call, immediate)
    main_wake.wake()
    program_completion.deliver_completion(host, call, immediate, None)
    return immediate


def defer_retry_finish(host, call, result, cleanup, *, program=None, persist=True):
    """Main-thread Stop whose inline ``job.cancel()`` raised: defer settled accounting until a retry succeeds."""
    from . import main_wake, program_completion
    job = getattr(call, "_deferred_retry_job", None)
    call._deferred_retry_job = None
    with host.lock:
        if host.pending.get(call.id) is not call:
            return None
        call.authorized, call._native_revoked = False, True
        host.pending.pop(call.id)
        retry_error = cleanup.get("cleanup_retry_error") if isinstance(cleanup, dict) else None
        prior = {key: value for key, value in (cleanup or {}).items()
                 if key not in ("staging_cleanup_pending", "partial_changes_possible", "cleanup_retry_error")}
        if any(prior.get(key) for key in _CONFIRMED_RESIDUE_KEYS):
            prior["partial_changes_possible"] = True
        deferred = _make_deferred(host, call, job, result, prior, program, persist)
        if job is not None:
            host.__dict__.setdefault("_deferred_native_finishes", {})[job] = deferred
            if job not in host._native_cleanup:
                host._native_cleanup.append(job)
    immediate = _publish_deferred_retry(host, deferred, {"cleanup_retry_error": retry_error} if retry_error else {})
    main_wake.wake()
    program_completion.deliver_completion(host, call, immediate, None)
    return immediate


def _settle_deferred_job(host, job, deferred, *, closing=False):
    try:
        outcome = job.cancel()
    except Exception as error:
        with _locked(host):
            host._native_cleanup.append(job)
        record_deferred_cleanup(host, job, {"cleanup_retry_error": str(error)[:1000]},
                                pending=True, deferred=deferred, closing=closing)
    else:
        if deferred is not None:
            with _locked(host):
                host.__dict__.get("_deferred_native_finishes", {}).pop(job, None)
        record_deferred_cleanup(host, job, outcome, deferred=deferred, closing=closing)


def retire_native_cleanup(host, budget):
    """Run one deferred ``job.cancel()`` on the UI thread; the UI owns journal, memory, recovery and activity."""
    if not host._native_cleanup or budget.exhausted:
        return False
    with _locked(host):
        if not host._native_cleanup or budget.exhausted:
            return False
        job = host._native_cleanup.pop(0)
        deferred = host.__dict__.get("_deferred_native_finishes", {}).get(job)
    budget.admissions += 1
    budget.executions += 1
    _settle_deferred_job(host, job, deferred)
    return True


def _flush_close_activities(host):
    """Apply queued activity rows before final journal compaction on close or reset."""
    if not hasattr(host, "events") or not hasattr(host, "_activities"):
        return
    from . import activity_rows, event_queue
    event_queue.flush(host)
    epoch, generation, remaining = getattr(host, "_epoch", 0), getattr(host, "_request_generation", 0), []
    while True:
        try:
            kind, data = host.events.get_nowait()
        except Exception:
            break
        if kind == "activity" and data.get("_epoch", epoch) == epoch and data.get("_generation", generation) == generation:
            activity_rows.store(host, data)
        else:
            remaining.append((kind, data))
    for item in remaining:
        try:
            host.events.put_nowait(item)
        except Exception:
            break


def settle_on_close(host):
    """Snapshot queued deferred cleanups unconditionally under ``host.lock`` and settle outside the lock."""
    if threading.current_thread() is not threading.main_thread():
        return False
    queue = getattr(host, "_native_cleanup", None)
    if queue is None:
        return False
    with _locked(host):
        finishes = host.__dict__.get("_deferred_native_finishes", {})
        queued = [(job, finishes.get(job)) for job in queue]
        queue.clear()
    for job, deferred in queued:
        _settle_deferred_job(host, job, deferred, closing=True)
    _flush_close_activities(host)
    return bool(queued)


def _publish_deferred_retry(host, deferred, outcome):
    """Publish retry-pending state without mutating ``deferred`` or settling recovery/task memory prematurely."""
    call = deferred.call
    retry_facts = stage_recheck.merge_cleanup(deferred.prior_cleanup,
                                              stage_recheck.stage_facts(getattr(deferred.job, "stage", None)))
    retry_facts["staging_cleanup_pending"] = True
    retry_facts["partial_changes_possible"] = True
    interim = (stage_recheck.apply_cleanup(deferred.base_result, retry_facts, deferred.request_checkpoint)
               if isinstance(deferred.base_result, dict) else deferred.base_result)
    if isinstance(interim, dict):
        if isinstance(outcome, dict) and outcome.get("cleanup_retry_error"):
            interim["cleanup_retry_error"] = outcome["cleanup_retry_error"]
        interim["note"] = _DEFERRED_CLEANUP_RETRY_NOTE
    interim = _sanitize_tool_result(host, call, interim)
    record = {"document": repr(call.document), "invocation_digest": call.invocation_digest,
              "phase": "staging_cleanup_pending", "result": interim, "approved": call.approved, "automatic": call.automatic}
    with host.lock:
        if hasattr(host, "store"):
            from .tool_finalization import put_result
            put_result(host, call.id, record)
        else:
            host.state["results"][call.id] = record
    if hasattr(host, "save"):
        from .tool_finalization import save_observed_state
        save_observed_state(host)
    if call.activity_published:
        arguments = call.arguments if call.program_arguments is None else dict(call.arguments, program=call.program_arguments)
        host.emit("activity", {"id": call.id, "tool": call.name, "arguments": arguments,
                               "status": "failed", "result": interim})
    return interim


def _finalize_deferred_finish(host, deferred, outcome, *, closing=False):
    """Single UI owner for settled deferred cleanup: recovery barrier, journal, task memory and activity."""
    from . import call_ended, call_status
    from .failure_codes import failure_code
    from .tool_finalization import complete_result

    call = deferred.call
    facts = stage_recheck.merge_cleanup(deferred.prior_cleanup, stage_recheck.cleanup_facts(outcome))
    if isinstance(deferred.base_result, dict):
        if facts:
            result = stage_recheck.apply_cleanup(deferred.base_result, facts, deferred.request_checkpoint)
            result["staging_cleanup_pending"] = False
            result.pop("cleanup_retry_error", None)
            if result.get("note") in (_CLEAN_CANCEL_NOTE, _DEFERRED_CLEANUP_NOTE, _DEFERRED_CLEANUP_RETRY_NOTE):
                result["note"] = _RESIDUE_DEFERRED_NOTE
        else:
            result = dict(deferred.base_result)
            result["staging_cleanup_pending"] = False
            result.pop("cleanup_retry_error", None)
            clean = (isinstance(outcome, dict) and outcome.get("scene_changed") is False
                     and outcome.get("partial_changes_possible") is False
                     and not any(result.get(k) for k in _CONFIRMED_RESIDUE_KEYS)
                     and result.get("partial_changes_possible") is not True
                     and result.get("mutation_started") is not False)
            if clean:
                result["partial_changes_possible"], result["scene_changed"] = False, False
                if result.get("note") in (_CLEAN_CANCEL_NOTE, _DEFERRED_CLEANUP_NOTE, _DEFERRED_CLEANUP_RETRY_NOTE):
                    result["note"] = _CLEAN_DEFERRED_NOTE
            else:
                result["partial_changes_possible"] = True
                if result.get("scene_changed") is False:
                    result.pop("scene_changed", None)
                result.setdefault("request_checkpoint", deferred.request_checkpoint)
    else:
        result = deferred.base_result
    result = _sanitize_tool_result(host, call, result)
    if result.get("error") and call.activity_published and _live_request_matches(host, deferred):
        result = host.recovery_barrier.refused(call.name, call.arguments, result,
                                               credit=call.parent_call is None, program=deferred.program)
    with host.lock:
        result = complete_result(host, call, result, persist=deferred.persist)
    host._observe_tool_result(call.result_observer, result)
    call_status.settle(host, call)
    if call.metrics:
        call.metrics.count("tool_completions")
        if result.get("error") or result.get("success") is False:
            call.metrics.count("tool_failures")
            call.metrics.count("failure_" + failure_code(result))
    if call.activity_published:
        arguments = call.arguments if call.program_arguments is None else dict(call.arguments, program=call.program_arguments)
        host.emit("activity", {"id": call.id, "tool": call.name, "arguments": arguments,
                               "status": "failed" if result.get("error") or result.get("success") is False else "completed",
                               "result": result, **call_ended.event(call, result)})
    if call.local and _live_request_matches(host, deferred):
        host._finish_metrics("failed" if result.get("error") else "completed")
        try:
            if (not closing and deferred.persist and not host._closing
                    and threading.current_thread() is threading.main_thread()):
                host.pump_events()
        finally:
            host.busy, host.status = False, "Failed" if result.get("error") else "Completed"
    host.version += 1


def record_deferred_cleanup(host, job, outcome, *, pending=False, deferred=None, closing=False):
    """Carry the result of a deferred ``job.cancel()`` into the chat's stored result and activity row."""
    if deferred is not None:
        if pending:
            _publish_deferred_retry(host, deferred, outcome)
        else:
            _finalize_deferred_finish(host, deferred, outcome, closing=closing)
        return
    call_id, state = getattr(job, "invocation_id", None), getattr(host, "state", None)
    if not call_id or not isinstance(state, dict) or not isinstance(state.get("results"), dict):
        return
    facts = stage_recheck.cleanup_facts(outcome)
    retry_error = outcome.get("cleanup_retry_error") if isinstance(outcome, dict) else None
    if pending:
        facts["staging_cleanup_pending"] = facts["partial_changes_possible"] = True
    updated = None
    with _locked(host):
        record = state["results"].get(call_id)
        if isinstance(record, dict) and isinstance(record.get("result"), dict):
            base = dict(record["result"])
            if not pending:
                base["staging_cleanup_pending"] = False
                base.pop("cleanup_retry_error", None)
            if facts:
                updated = stage_recheck.apply_cleanup(base, facts, getattr(host, "request_checkpoint", None))
                if pending and retry_error:
                    updated["cleanup_retry_error"], updated["note"] = retry_error, _DEFERRED_CLEANUP_RETRY_NOTE
                elif not pending and updated.get("note") in (_DEFERRED_CLEANUP_NOTE, _DEFERRED_CLEANUP_RETRY_NOTE):
                    updated["note"] = _RESIDUE_DEFERRED_NOTE
            else:
                updated = base
                if (isinstance(outcome, dict) and outcome.get("scene_changed") is False
                        and outcome.get("partial_changes_possible") is False
                        and not any(updated.get(k) for k in _CONFIRMED_RESIDUE_KEYS)
                        and updated.get("mutation_started") is not False):
                    updated["partial_changes_possible"], updated["scene_changed"] = False, False
                    if updated.get("note") in (_DEFERRED_CLEANUP_NOTE, _DEFERRED_CLEANUP_RETRY_NOTE):
                        updated["note"] = _CLEAN_DEFERRED_NOTE
            redact = getattr(host, "redact", None)
            if callable(redact):
                try:
                    updated = json.loads(redact(json.dumps(updated, ensure_ascii=False, allow_nan=False)))
                except (ValueError, TypeError, RecursionError, OverflowError):
                    pass
            new_record = dict(record, result=updated)
            if hasattr(host, "store"):
                from .tool_finalization import put_result
                put_result(host, call_id, new_record)
            else:
                state["results"][call_id] = new_record
    if updated is None:
        return
    if hasattr(host, "save"):
        from .tool_finalization import save_observed_state
        save_observed_state(host)
    emit = getattr(host, "emit", None)
    if callable(emit):
        emit("activity", {"id": call_id, "status": "failed", "result": updated})
