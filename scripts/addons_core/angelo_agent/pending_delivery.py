# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Transient tool calls and their pending delivery lifetimes.

Controller owns admission, execution and durable results. These helpers retain
its existing method interfaces while separating lifetime cleanup and result
observation from provider delivery callbacks. RuntimeContext retains billing and
request state. Dependencies back to those owners are resolved only when called.
"""

from contextlib import nullcontext
import queue
import threading
import time
from dataclasses import dataclass, field

from .invocations import InvocationGuardError, reserve_invocation
from . import main_wake
from .refusal_codes import refusal_code
from .tool_deadlines import folder_import
from .tool_finalization import journal_refusal

from .one_file_target import (DELIVERY_ENDED, READ_ONLY, TEAM_IMPORT, deferred_import, request_checkpoint,
                              revoke_delivery, settle_revoked)


def set_options(host, changes, stored_options, read_only_tools):
    with host.lock:
        host.state["options"] = stored_options(stored_options(host.state.get("options")) | changes)
        if changes.get("approval") != "READ_ONLY":
            return
        host._script_consent = None
        for check in getattr(host, "_folder_admissions", {}).values():
            if not check.settled and not check.call.revoked:
                check.call.revoked, check.call.delivery_refusal = READ_ONLY, "READ_ONLY"
        calls = list(host.pending.values())
        for call in calls:
            if deferred_import(call):
                revoke_delivery(host, call, READ_ONLY, "READ_ONLY")
    for call in calls:
        if deferred_import(call):
            if threading.current_thread() is threading.main_thread():
                settle_revoked(host, call)
        elif (not call.executing or call.staging) and call.name not in read_only_tools:
            host.finish_tool(call, {"error_code": "READ_ONLY", "error": READ_ONLY})


def cancel_import(host, call, reason, *, persist):
    with host.lock:
        if call.name == TEAM_IMPORT:
            job = host.media_jobs.get(call.id)
            stopped = getattr(job, "stopped_result", None)
            if stopped:
                reason = stopped["error"]
        claimed = revoke_delivery(host, call, reason)
    if claimed and threading.current_thread() is threading.main_thread():
        settle_revoked(host, call, persist=persist)


def _prewrite_result(call, result, delivery):
    """Resolve a pre-write result while the exact call and delivery still own the lock."""
    if call.revoked:
        refusal = call.delivery_refusal, call.revoked
    else:
        refusal = delivery.refusal() if delivery is not None else None
    if refusal:
        code, reason = refusal
        result = {"error_code": code, "error": reason, "scene_changed": False}
        if call.revoked:
            result["revoked"] = True
        elif code == "EXPIRED":
            result["expired"] = True
        return result
    result = dict(result, scene_changed=False)
    result.pop("partial_changes_possible", None)
    return result


def finish_team_import(host, call, result):
    """Claim the terminal result and take its exact job before releasing private files."""
    with host.lock:
        if host.pending.get(call.id) is not call or call.delivery_settling:
            return None
        job = host.media_jobs.get(call.id)
        if not call.mutation_started and (call.executing or call.revoked):
            result = _prewrite_result(call, result, getattr(job, "import_delivery", None))
        call.delivery_settling = True
        host.media_jobs.pop(call.id, None)
    if job is not None:
        job.settle(cancelled=not call.mutation_started)
    return result


def finish_folder_import(host, call, result):
    """Settle once under the write-start lock, then retire the private read."""
    with host.lock:
        if host.pending.get(call.id) is not call or call.delivery_settling:
            return None
        if not call.mutation_started:
            result = _prewrite_result(call, result, call.folder_delivery)
        call.delivery_settling = True
        job = host.delegate_jobs.pop(call.id, None)
    if job is not None:
        job.cancel()
    return result


@dataclass
class ToolCall:
    id: str
    name: str
    arguments: dict
    document: object
    callbacks: list = field(default_factory=list)
    expires: float = field(default_factory=lambda: time.monotonic() + 180)
    precondition: object = None
    approval: bool = False
    automatic: bool = False
    recovery_review: bool = False
    recovery_evidence: object = None  # Host-only facts for the exact renewed approval.
    executing: bool = False
    queued_at: float = field(default_factory=time.monotonic)
    dispatch_wait_ms: float = 0
    usage_label: str = ""
    usage_route: object = None
    epoch: int = 0
    generation: int = 0
    invocation_digest: str = ""
    submitted_arguments_digests: tuple = ()
    metrics: object = None
    authorized: bool = False
    staging: bool = False
    commit_requested: bool = False
    mutation_started: bool = False
    native_preparation: object = None
    finished_preparation: object = None
    preparation_effects_possible: bool = False
    staging_cleanup: object = None
    commit_result: object = None  # Private until the same-dispatch native Undo outcome.
    committing: bool = False
    local: bool = False
    approved: bool = False
    approval_started: object = None
    script_consent: object = None  # Host-only admission token; never serialized.
    consent_kind: str = ""  # The standing consent that approved an automatic script (its result's ``consent``).
    reviewed_script: str = ""  # Exact reviewed invocation digest.
    revoked: str = ""  # Why the turn that admitted this call ended before it ran (tool_deadlines).
    delivery_refusal: str = "CANCELLED"  # Closed code for a revoked deferred import.
    delivery_settling: bool = False  # One terminal result claimed under the write-start lock.
    delivery_owner: object = None  # Exact request/native-turn lifetime; never serialized or reused for approval.
    parent_call: object = None  # A delegated child owns this exact admission, not an invocation-key prefix.
    result_observer: object = None  # Host outcome accounting once per admission, independently of delivery waiters.
    # angelo_apply_recipe: the host-expanded canonical program, fixed at its
    # first precondition. Approval shows it and only it is ever staged.
    program_arguments: object = None
    # program_camera.staged_program: an orbit was measured from a camera that moves with time, so the
    # resolved program holds only at the approved frame (controller._frame_rebind refuses to move it).
    orbit_moves_with_time: bool = False
    # program_context recoveries: a frame-only rebind, staging restarts and a
    # wait while animation playback runs. Bounded per call.
    context_rebinds: int = 0
    staging_restarts: int = 0
    waiting_for_playback: bool = False
    chat_id: str = ""  # The chat that asked for it: what its card reads is that chat's own (worker_approval).
    merge_waits: bool = False  # An approved merge stopped at its run behind its chat's own bound edit (merge_hold).
    binds_after_merge: bool = False  # A′: an edit not bound yet, waiting for its chat's earlier merge (merge_hold).
    tool_waits: bool = False  # Stopped at its run while the person's editing tool ran; the pump runs it after (edit_tool_hold).
    folder_binding: object = None  # The selected folder's exact host-only grant.
    activity_published: bool = True  # Deferred admission can fail after its journal save.
    attachment_target: object = None  # Host-only import target, retained across edit holds and private reads.
    waited_for_tool: str = ""  # The person's tool it waited for, told to the model in its result (edit_tool_hold.noted).
    # The model step that wrote it, when its runtime names one (model_steps.record_call_step: a yielded
    # Codex exec cell's later call keeps its cell's step); None: the step it is checked in. Host-only.
    model_step: object = None
    shown_status: str = ""  # The live row's status this call set for its own work; it ends with the call (call_status).


def request_tool(self, call_id, name, arguments, callback, *, enqueue=True, request_fence=None,
                 delivery_owner=None, parent_call=None, result_observer=None, completion_sink=None, model_step=None):
    """Admit or start the folder metadata check; deliver immediate answers after our admission locks have exited.

    ``model_step``: the step that wrote the call (``ToolCall.model_step``), None for the step it is checked in."""
    from .program_completion import CompletionWaiter

    callback = CompletionWaiter(callback, completion_sink)
    answers = []
    try:
        return self._admit_tool_request(call_id, name, arguments, callback, answer=answers.append,
            enqueue=enqueue, request_fence=request_fence, delivery_owner=delivery_owner,
            parent_call=parent_call, result_observer=result_observer, model_step=model_step)
    finally:
        for result in answers:
            self._observe_tool_result(result_observer, result)
            callback(result)


def join_call(call, digest, callback, submitted_digest, delivery_owner, parent_call):
    """Join an identical invocation in either the transient check or the admitted pending set."""
    if call.delivery_owner is not delivery_owner or call.parent_call is not parent_call:
        return {"error_code": "OWNERSHIP", "error": "A pending invocation belongs to another native delivery; no work was joined"}
    if call.invocation_digest != digest:
        return {"error_code": "OWNERSHIP", "error": "A tool invocation ID cannot be reused with different operations or arguments"}
    if len(call.callbacks) >= 32:
        if call.metrics:
            call.metrics.count("rejections")
        return {"error_code": "LIMIT_EXCEEDED", "error": "Too many pending waiters for this invocation; wait for its final result"}
    call.submitted_arguments_digests += (submitted_digest,)
    call.callbacks.append(callback)
    if call.metrics:
        call.metrics.count("duplicate_pending")
    return None


def publish(self, call, fence, enqueue, protected, categories=None, *, recheck=None, authority=None):
    """Reserve the durable ID, journal it and queue the call under the admission lock."""
    authority = authority if authority is not None else nullcontext()
    with authority:
        if recheck is not None and (result := recheck()) is not None:
            return result, False
        if protected:
            try:
                reserve_invocation(self.state, call.id, call.invocation_digest, repr(call.document))
            except InvocationGuardError as error:
                if call.metrics:
                    call.metrics.count("rejections")
                return {"error_code": refusal_code(error), "error": str(error)}, False
        call.activity_published = recheck is None
        self.pending[call.id] = call
    if call.metrics:
        call.metrics.count("tool_invocations")
        if categories is not None:
            call.metrics.count_fallback(categories)
    try:
        self._journal_tool(call, "queued")
    except Exception as error:
        if self.pending.get(call.id) is not call:
            return None, True  # A reentrant cancellation already settled it.
        result = journal_refusal(error)
        if recheck is not None:
            # The permanent ID may have reached disk. Keep it and record the refusal as the terminal outcome.
            return dict(result, scene_changed=False), True
        self.pending.pop(call.id)
        return result, False
    with authority:
        if self.pending.get(call.id) is not call:
            return None, True
        if recheck is not None and (result := recheck()) is not None:
            return result, True
        if (not fence.matches(self) or self.cancelled or self.document != call.document or self.state["id"] != call.chat_id):
            return {"error_code": "OWNERSHIP", "error": "The admitted turn ended while its journal was saved; no operation was applied",
                    "scene_changed": False}, True
        call.activity_published = True
        self.emit("activity", {"id": call.id, "tool": call.name, "arguments": call.arguments, "status": "queued",
                               "_epoch": fence.epoch, "_generation": fence.generation})
        try:
            if enqueue:
                self.tools.put_nowait(call)
                main_wake.wake()
        except queue.Full:
            return {"error_code": "LIMIT_EXCEEDED", "error": "Too many queued Blender operations"}, True
    return None, True


def before_folder_events(host, shown_document):
    """Bring the folder clock current before events can admit metadata or consume a ready copy."""
    from . import document_scene, edit_tool_hold

    hold_folder_calls(host, document_scene.away(host, shown_document) or edit_tool_hold.running())


def hold_folder_calls(host, held):
    """Account for the scene/edit hold once for both transient and admitted folder calls."""
    if not held and host._folder_calls_held_at is None:
        return
    with host.lock:
        now, previous = time.monotonic(), host._folder_calls_held_at
        if previous is not None:
            calls = [check.call for check in host._folder_admissions.values() if not check.settled]
            calls.extend(call for call in host.pending.values() if folder_import(call))
            for call in calls:
                call.expires += max(0.0, now - max(previous, call.queued_at))
        host._folder_calls_held_at = now if held else None


def sweep_folder_admissions(self, cancellation=None):
    """Settle checks on the UI pump. Keep cancelled workers' slots until their filesystem calls return."""
    from .attachment_folder import problem
    from .context_folder_host import _lock
    from .program_completion import deliver_completion

    with self.lock:
        checks = tuple(self._folder_admissions.values())
    for check in checks:
        call = check.call
        with self.lock:
            if self._folder_admissions.get(call.id) is not check:
                continue
            ready = check.ready.is_set()
            if check.settled:
                if ready:
                    del self._folder_admissions[call.id]
                continue
            result = cancellation or check.refusal() or (check.error if ready else None)
            if result is None and (not ready or self._folder_calls_held_at is not None):
                continue
            if ready:
                del self._folder_admissions[call.id]
            check.settled = True
            admitted = False
            if result is None and check.enqueue and self.tools.full():
                result = problem("LIMIT_EXCEEDED", "Too many queued Blender operations")
            if result is None:
                call.folder_binding = check.binding
                call.target_labels = {"file": check.binding.label + " / " + check.binding.relative}
                result, admitted = publish(self, call, check.fence, check.enqueue, True,
                                           recheck=check.refusal, authority=_lock)
        if result is not None:
            if admitted:
                self.finish_tool(call, result)
            else:
                self._observe_tool_result(call.result_observer, result)
                deliver_completion(self, call, result, None)


def sweep_delegates(self):
    """Settle closed helper admissions and invalid folder deliveries before polling their events."""
    from .attachment_folder import sweep_delivery

    for identity, job in list(self.delegate_jobs.items()):
        if self.delegate_jobs.get(identity) is not job:
            continue
        call = self.pending.get(identity)
        if call is not job.call:
            self.delegate_jobs.pop(identity, None)
            job.cancel("The original consultation no longer owns this request; local monitoring stopped")
            continue
        if not self._end_closed_delivery(call) and folder_import(call):
            sweep_delivery(self, call, job)


def retire_native_cleanup(self, budget):
    """One deferred native cleanup (a stage stopped off the main thread, e.g. by a voice session's end:
    ``Controller._discard_native_job``) on the UI thread, before any other native work of this chat and before
    another writer can enter. Retiring it is not work on the chat's scene: it runs whatever scene is shown, so the
    writer lease the stopped stage keeps never waits for that scene (break-it R5-M-1). ``ProgramJob.cancel`` keeps
    the lease for a native preparation owner until it closes. True when it spent the tick's quantum."""
    from . import deferred_stage_cleanup
    return deferred_stage_cleanup.retire_native_cleanup(self, budget)


def end_closed_delivery(self, call):
    """Release a closed reader/monitor on the main thread before its next phase.

    Already-live atomic work retains its actual outcome. A pending monitor
    uses its own stopped-result contract; ending delivery does not claim
    that its submitted work never ran or cancel another request's jobs.
    """
    owner = call.delivery_owner
    parent_current = call.parent_call is None or self.pending.get(call.parent_call.id) is call.parent_call
    if parent_current and (owner is None or owner.current(self)):
        return False
    if (call.committing and (call.native_preparation is None or call.mutation_started)
            or call.executing and call.mutation_started):
        return False
    if deferred_import(call):
        with self.lock:
            claimed = revoke_delivery(self, call, DELIVERY_ENDED)
        return claimed and settle_revoked(self, call)
    delegate = self.delegate_jobs.get(call.id)
    if delegate is not None and delegate.call is call:
        self.delegate_jobs.pop(call.id, None)
        result = {"error": "The requesting delivery ended; the read-only consultation stopped locally. "
                           "Submitted provider work may still finish or incur usage.", "read_only": True}
        try:
            delegate.cancel(result["error"])
        except Exception as error:
            result["cleanup_error"] = str(error)[:300]
        self.finish_tool(call, result)
        return True
    job = self.media_jobs.pop(call.id, None)
    if job is not None:
        try:
            job.cancel()
            result = getattr(job, "stopped_result", None) or {
                "error": "The tool delivery ended; monitoring stopped. Submitted work may still finish; inspect its status before retrying.",
                "asset_id": job.asset_id}
        except Exception as error:
            result = {"error": "The tool delivery ended, but monitoring cleanup failed; inspect the task before retrying.",
                      "cleanup_error": str(error)[:300]}
    else:
        result = {"error": "The tool delivery ended before execution; no operation was applied"}
        if not (call.committing or call.preparation_effects_possible):   # Unstarted or only staged: nothing of it ran.
            result.update(error_code="CANCELLED", scene_changed=False)
    self.finish_tool(call, result)
    return True


def observe_tool_result(observer, result):
    if observer is not None:
        try:
            observer(result)
        except Exception:
            # Optional receipt accounting cannot strand result delivery or
            # change the durable outcome of an already-completed operation.
            pass


def request_context_tool(self, call_id, name, arguments, callback, *, delivery_owner=None, model_step=None):
    """Route one request's owned tool call without moving billing or request state; ``model_step``: the step that
    wrote it (``record_call_step``), None for the step it is checked in."""
    from . import routing

    owner = delivery_owner if delivery_owner is not None else self.delivery_owner
    if self.cancelled or not self.delivery_owner.current(self.host) or not owner.current(self.host):
        callback({"error": "This native runtime no longer owns the active request"})
        return
    allowed = getattr(self, "allowed_tools", None)
    if allowed is not None and name not in allowed:   # Every route offers only these; a call outside them never runs.
        # A closed code that says nothing ran: an unknown one read as UNKNOWN and held the request (request_recovery).
        callback({"error": f"{name} is not available in this request; this call did not run",
                  "error_code": "UNSUPPORTED", "scene_changed": False})
        return
    observer = routing.request_path.result_observer(self, name, arguments, delivery_owner=owner)
    if name == "angelo_execute_python":
        deliver, preparing = callback, True

        def script_result(result):
            if preparing:
                observer(result)  # The script budget can refuse synchronously, before host admission.
            deliver(result)

        callback = self.scripts.admit(self.emit, script_result)
        preparing = False
        if callback is None:
            return  # Answered: the request's script corrections are used.
    scope = routing.route_key(self.connection_id, self.state["provider"]) + "/" + str(self.state.get("native_id") or "connecting")
    self.program_completions.request(scope + "/" + str(call_id), name, arguments, callback,
                                     delivery_owner=owner, result_observer=observer, model_step=model_step)


def result_observer(context, name, arguments, *, delivery_owner=None):
    """Accounting callback owned by one admitted ToolCall, not by its delivery waiters."""
    from . import request_path

    def observe(result):
        path = request_path.facts(context)
        current = delivery_owner is None or delivery_owner.current(context.host)
        if path is not None and (current or request_path.scene_edit(name)):
            # Live mutation outcomes remain true even when their runtime ended.
            # Closed readers and attached images confer no new delivery facts.
            path.tool(name, arguments, result, include_images=current)
    return observe


def expire_media_job(controller, call):
    """A deferred result (``studio_agent.StudioPending``) whose call expired: True when it was finished here with its
    own result (ready at the last moment) or, when the job states one, the result that stands (``stopped_result``,
    an engine link's save: the save happened, only the wait ended), never a bare expiry the agent would read as
    "nothing happened" (break-it F6). A revoked call, or a job with neither, is cancelled and left to the generic
    expiry (False). (A turn's end never revokes such a call: it stays ``executing`` while its result is awaited.)"""
    job = controller.media_jobs.pop(call.id)
    result = None
    if not call.revoked:
        try:
            result = job.poll()
        except Exception:   # A failing last poll is no result; the job's own words, if any, still stand.
            result = None
    job.cancel()
    stood = None if call.revoked else getattr(job, "stopped_result", None)
    if result is None and not stood:
        return False
    controller.finish_tool(call, result if result is not None else dict(stood, expired=True))
    return True


def native_job_status(self, call_id):
    """A detached progress descriptor; never expose backend/stage RNA IDs (``Controller.native_job_status``)."""
    from .request_recovery import recovery_value
    call = self.pending.get(call_id)
    job = self.native_jobs.get(call_id)
    if call is None or not call.staging:
        return {}
    progress = recovery_value(getattr(job, "progress", {})) if job else {}
    return {"call_id": call.id, "state": "COMMITTING" if call.committing else "READY_TO_COMMIT" if job and job.ready_to_commit else "RUNNING" if job else "QUEUED",
            "stage_id": getattr(job, "id", ""), "progress": progress,
            "arguments": recovery_value(getattr(job, "program", call.arguments)),
            "summary": "Isolated staged work; no live changes until the undo-enabled commit", "scene_changed": False}
