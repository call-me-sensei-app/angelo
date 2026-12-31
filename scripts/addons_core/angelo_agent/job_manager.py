# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One heavy background job at a time: queue, progress, time budget and cancellation.

No Blender dependency; ``job_runners`` supplies a runner per job with this interface:

* ``start()`` applies temporary settings and starts Blender's own job. Only
  explicitly classified preconditions prove no change; unclassified native or
  cleanup failures retain uncertainty about scene effects and restoration;
* ``poll()`` returns None once Blender's job has ended, else ``{"progress": 0..1}``
  plus optional ``frames_done``/``frames_total``;
* ``stop()`` asks Blender's job to stop at its next break check;
* ``finish(stopped)`` restores the settings, publishes or discards the output and
  returns ``(status, reason, receipt)``; ``published`` is then the output's local
  path when one was published (the card's Open);
* ``abandon()`` drops the output without touching scene data (the document closed).

Everything runs on Blender's main thread from a timer (``job_ui``), never inside an
agent turn, a staged program or a commit. A request while a job runs is refused
unless it asks to queue; at most ``MAX_QUEUED`` wait.
"""

import threading
import time

from .job_spec import MAX_QUEUED, JobRequestError
from .job_store import ACTIVE, TERMINAL, new_record
from .refusal_codes import RefusalError, error_result
from .ui_text import n_

PROGRESS_SAVE_SECONDS = 2.0
# Receipt notes: English for the model, translated by the chat card where shown.
NOTHING_RAN = n_("Nothing ran, and the job's settings were restored.")
NOT_STARTED = n_("Cancelled before it started; nothing ran.")
NOT_PUBLISHED = n_("Nothing was published.")
KEPT_UNPUBLISHED = n_("Publishing its output failed, so nothing was published; the files it wrote are kept in its "
                      "hidden staging folder, which Open shows.")
KEPT_PARTLY = n_("Publishing its output failed partway: the files named as left published couldn't be moved back "
                 "and stay there; the rest it wrote is kept in its hidden staging folder, which Open shows.")
LEFT_PARTLY = n_("Publishing its output failed partway: the files named as left published couldn't be moved back "
                 "and stay there.")
FILE_CLOSED = n_("The document was closed or reloaded, which stops Angelo's jobs. Nothing was published.")
_WRITE_REFUSAL_PREFIX = "Angelo writes only where it made something"  # i18n: fixed C guard prefix (bpy_angelo_guard)
_CHOOSE_PROJECT_FOLDER_HINT = (
    "Choose this folder with Preferences > AI Providers > Project folder > Choose Project Folder… "
    "to let Angelo write there.")  # i18n: English detail inside a failed job start reason
# ETA only once it means something: some progress after a few seconds.
ETA_MIN_PROGRESS, ETA_MIN_SECONDS = 0.02, 3.0


_shared = None
deferred_scenes = set()   # Scene UIDs still owned by a main-thread restore callback.


def shared():
    """The application's manager once ``job_ui`` created it, else None (readable without Blender)."""
    return _shared


def install(manager):
    global _shared
    _shared = manager


class JobStartError(RefusalError, RuntimeError):
    """A startup failure; only explicitly classified preconditions prove no change."""


def _angelo_started():
    """``input_policy.angelo_started`` on this Blender's window manager (none outside Blender)."""
    from .edit_tool_hold import _window_manager
    from .input_policy import angelo_started
    return angelo_started(_window_manager())


def _confined_start_failure(error):
    """Preserve the guard's refusal reason when startup hits confinement, and guide write refusals to Project folder."""
    from . import script_confinement
    is_confined = isinstance(error, script_confinement.ScriptConfined) or type(error).__name__ == "ScriptConfined"
    is_read_only = isinstance(error, PermissionError) and getattr(error, "refusal_code", None) == "READ_ONLY"
    if not (is_confined or is_read_only):
        return None
    reason = " ".join(str(error).split()) or ("Angelo couldn't start the job (%s)" % type(error).__name__)
    if is_read_only or _WRITE_REFUSAL_PREFIX in reason:
        sep = " " if reason.endswith((".", "!", "?")) else ". "
        reason = "%s%s%s" % (reason, sep, _CHOOSE_PROJECT_FOLDER_HINT)
    return {"error": reason, "error_code": "READ_ONLY", "partial_changes_possible": True}


class JobManager:
    def __init__(self, store, *, clock=time.time, on_change=None, on_finish=None):
        self.store = store
        self.clock = clock
        self.on_change = on_change or (lambda record: None)
        self.on_finish = on_finish or (lambda record: None)
        self.queue = []
        self.running = None
        self.runners = {}

    # Queries -------------------------------------------------------------

    def record(self, identity):
        return self.store.get(identity)

    def active(self):
        """The running (or starting/stopping) record, or None."""
        return self.store.get(self.running) if self.running else None

    def locks_interface(self):
        runner = self.runners.get(self.running) if self.running else None
        return bool(runner is not None and getattr(runner, "locks_interface", False))

    def queued(self):
        return [self.store.get(identity) for identity in self.queue if self.store.get(identity)]

    def has_work(self):
        return bool(self.running or self.queue)

    # Requests ------------------------------------------------------------

    def admit(self, request):
        """Refuse (JobRequestError) a request that could neither start nor queue now; else the running record."""
        busy = self.active()
        if busy is not None and not request.get("queue"):
            raise JobRequestError(
                "Job %s (%s) is still running. Wait for it, cancel it, or start this one with queue=true"
                % (busy["id"], busy["kind"]), code="VALIDATION")
        if len(self.queue) >= MAX_QUEUED:
            raise JobRequestError("%d jobs are already queued; wait for one to finish" % MAX_QUEUED, code="LIMIT_EXCEEDED")
        return busy

    def submit(self, session, call_id, request, runner, identity=None):
        """Admit one validated request: start it now, queue it, or refuse (JobRequestError). ``identity``: the ID its
        approval reserved (job_host), else the next one."""
        busy = self.admit(request)
        record = new_record(identity or self.store.allocate(), session, call_id, request, now=self.clock())
        runner.identity = record["id"]
        record["detail"].update(getattr(runner, "describe", dict)())
        self.runners[record["id"]] = runner
        self.store.add(record)
        from . import edit_tool_hold
        if (busy is None and not self.queue and not edit_tool_hold.running()
                and getattr(runner, "scene_uid", None) not in deferred_scenes):
            self._start(record)
        else:   # Busy, or the person's operation runs (a click during their F12 render): poll starts it after.
            self.queue.append(record["id"])
            self.on_change(record)
        return record

    def cancel(self, identity, *, by, session=None):
        """Cancel a queued or running job; ``session`` limits an agent to its own chat's jobs."""
        record = self.store.get(identity)
        if record is None or (session is not None and record["session"] != session):
            raise JobRequestError("No job %s in this conversation" % identity, code="OWNERSHIP")
        if record["status"] in TERMINAL:
            raise JobRequestError("Job %s already ended (%s)" % (identity, record["status"]), code="VALIDATION")
        if record["status"] == "queued":
            self.queue = [item for item in self.queue if item != identity]
            self.runners.pop(identity, None)
            self._end(record, "cancelled", by, {"note": NOT_STARTED})
            return record
        if record["status"] != "stopping":
            record.update(status="stopping", reason=by, eta_s=None)
            self.store.save()
            self.on_change(record)
            try:
                self.runners[identity].stop()
            except Exception as error:  # Blender's job may have just ended; the next poll finishes it.
                record["detail"]["stop_error"] = str(error)[:200]
        return record

    # Main-thread lifecycle -----------------------------------------------

    def poll(self):
        """Advance the running job (progress, budget, end) and start the next queued one. Nothing while the person's
        operation is in progress (``edit_tool_hold``): a start, a step, a finish or a publication reads or changes
        the scene under it; the job's own thread and budget go on."""
        from . import edit_tool_hold
        if edit_tool_hold.running():
            self._pause_budget()
            if self.has_work():
                edit_tool_hold.note_waiting()
            return self.has_work()
        self._held_since = None
        record = self.active()
        if record is not None:
            self._poll_running(record)
        if self.running is None:
            while self.queue and self.running is None:
                identity = self.queue[0]
                queued = self.store.get(identity)
                if (queued is not None and queued["status"] == "queued"
                        and getattr(self.runners.get(identity), "scene_uid", None) in deferred_scenes):
                    break
                self.queue.pop(0)
                if queued is not None and queued["status"] == "queued":
                    self._start(queued)
        return self.has_work()

    def _pause_budget(self):
        """While held: a job that waits for its next step (``runner.pause_budget`` says so, and moves its own
        deadline) does not spend its budget, as a call's lifetime does not (break-it review 3, S5). A job running on
        its own thread meanwhile does: its time is real."""
        now, last = time.monotonic(), getattr(self, "_held_since", None)   # One clock: deadline_at is monotonic.
        self._held_since = now
        record = self.active()
        runner = self.runners.get(record["id"]) if record is not None else None
        pause = getattr(runner, "pause_budget", None)
        if last is not None and callable(pause) and pause(now - last) and record.get("started"):
            record["started"] += now - last

    def document_closed(self):
        """A file load or snapshot restore ends Blender's jobs: every active job is interrupted."""
        for identity in ([self.running] if self.running else []) + list(self.queue):
            record, runner = self.store.get(identity), self.runners.get(identity)
            if record is None or record["status"] not in ACTIVE:
                continue
            try:
                if runner is not None and identity == self.running:
                    keep = getattr(runner, "keep_frames", None)   # An animation's finished frames: kept, published
                    if not (callable(keep) and keep()):           # once the next document is open (job_recovery).
                        try:
                            if getattr(runner, "watching_inputs", False):
                                from .bake_maps_lifecycle import drain_inputs
                                drain_inputs(runner)
                        finally:
                            runner.abandon()
            except Exception:
                pass
            self._end(record, "interrupted", "file_closed", {"note": FILE_CLOSED},
                      retained=getattr(runner, "retained", None))
        self.queue, self.running = [], None

    def _start(self, record):
        runner = self.runners[record["id"]]
        record.update(status="starting", started=self.clock())
        self.running = record["id"]
        # A runner must establish its own pre-effect admission phase. Overrides
        # of start() cannot inherit no-change authority from construction.
        runner.startup_effects_possible, runner.startup_unrestored = True, None
        from . import job_deadline, render_device_session
        runner.device_mark = render_device_session.count()   # Its Cycles session is a later one (_device_used).
        if getattr(runner, "scene_uid", None) is not None:   # Local, never model-facing: a fit compares renders of
            record["detail"]["scene_uid"] = runner.scene_uid  # one scene only (render_device.fitted).
        try:
            # The budget also stops it from its own thread (a held-up main thread too); best effort.
            from . import edit_tool_hold
            edit_tool_hold.refuse_under("A job's start", JobStartError)   # Last line: poll waits first.
            job_deadline.arm(record, getattr(runner, "scene", None))
            job_deadline.reset_kernels()   # Its render's kernel compile only, never an earlier render's.
            with _angelo_started():   # A job's render or bake modal is Angelo's own, never the person's (edit_tool_hold).
                runner.start()
        except Exception as error:
            if isinstance(error, (JobStartError, JobRequestError)):
                failure = error_result(error, scene_changed=False)
                if getattr(error, "template", None):   # Worded from a template: the card shows it translated.
                    failure["refusal"] = {"template": error.template, "fields": dict(getattr(error, "fields", {}))}
            elif (confined := _confined_start_failure(error)) is not None:
                failure = confined
            else:
                failure = {"error": "Angelo couldn't start the job (%s)" % type(error).__name__,
                           "error_code": "UNKNOWN", "partial_changes_possible": True}
            if (runner.startup_effects_possible is not False
                    or failure["error_code"] in {"CLEANUP_FAILED", "RECOVERY_REQUIRED"}):
                failure.pop("scene_changed", None)
                failure["partial_changes_possible"] = True
            unrestored = runner.startup_unrestored
            if type(unrestored) is list and unrestored:
                failure["unrestored"] = [path[:200] for path in unrestored[:8] if type(path) is str]
            job_deadline.disarm(record, getattr(runner, "scene", None))
            message = failure.pop("error")
            failure["note"] = (n_("Job startup failed; scene effects and restoration could not be verified.")
                               if failure.get("partial_changes_possible") else NOTHING_RAN)
            self.running = None
            self._end(record, "failed", message[:500], failure)
            return
        record["status"] = "running"
        record["detail"].update(getattr(runner, "start_facts", {}))
        if getattr(runner, "staging", None) is not None:
            # Local only: a crash leaves it for the next start to remove (job_ui._reconcile).
            record["detail"]["staging"] = str(getattr(runner.staging, "path", runner.staging))
            facts = getattr(runner, "recovery_facts", None)
            facts = facts() if callable(facts) else None
            if facts:   # Local only: what keeping its finished frames after a crash needs (job_recovery).
                record["detail"]["recovery"] = facts
        self.store.save()
        self.on_change(record)

    def _poll_running(self, record):
        runner = self.runners.get(record["id"])
        now = self.clock()
        try:
            with _angelo_started():   # A step it invokes (the next bake) is Angelo's own too.
                state = runner.poll() if runner else None
        except Exception as error:
            state, record["detail"]["poll_error"] = None, str(error)[:200]
            if runner is not None and getattr(runner, "failure", False) is None:
                # A runner that reads its failure ends on it, failed and saying why, and publishes nothing after it:
                # before 2.2.0 a Bake Maps publication that raised in poll was published again by finish (audit P1-6).
                runner.failure = error
        _device_used(record, runner)
        from . import job_deadline
        job_deadline.observe_memory(record, runner)
        if state is None:
            # Its break check read the deadline, or a child render's watchdog ended it at its budget: a stop.
            if job_deadline.ended_by_budget(record) or getattr(runner, "budget_fired", False) is True:
                record.update(status="stopping", reason="time_budget", eta_s=None)
            stopped = record["status"] == "stopping"
            try:
                status, reason, receipt = runner.finish(stopped)
            except Exception as error:
                status, reason, receipt = "failed", "Finishing the job failed (%s: %s)" % (
                    type(error).__name__, str(error)[:200]), {"note": NOT_PUBLISHED}
                if getattr(runner, "unrestored", None):   # Settings Blender did not take back (Runner.finish ran them).
                    receipt["unrestored"] = runner.unrestored[:8]
                try:   # Why, in Blender's words, as a finish that returned would say (job_failure_reports).
                    from . import job_failure_reports as reports
                    receipt = reports.attach(receipt, reports.take(runner.scene, runner.job_type))
                except Exception:   # noqa: BLE001 - a runner without a scene or reports: nothing to add.
                    pass
                try:   # What it published is taken back, so the receipt says true: nothing was published.
                    staging = getattr(runner, "staging", None)
                    if staging is not None and getattr(staging, "published", None) is not None:
                        staging.unpublish()
                    if "recovery" in record["detail"] and getattr(staging, "folder", None) is not None:
                        # Rendered frames are never thrown away by a failure: the next start keeps them.
                        from .job_recovery import release
                        runner.retained = str(staging.path)
                        release(staging)
                        receipt["note"] = n_("Finishing the job failed; its finished frames are kept for the next "
                                             "start.")
                        if getattr(staging, "left_published", None):   # Moved, and never moved back: named.
                            receipt["left_published"] = staging.left_published[:20]
                    elif (kept := kept_outputs(staging)) is not None or getattr(staging, "left_published", None):
                        # What it wrote is never lost to a failed publication (FAT and exFAT: job_output_links): its
                        # staging folder stays, named, and Open shows it; what stayed published is named.
                        if kept is not None:
                            runner.published = staging.path
                        else:
                            runner.abandon()   # Empty: nothing in it to keep.
                        receipt.update(unpublished_receipt(staging, kept))
                    else:
                        runner.abandon()  # Never leave a hidden staging folder behind.
                except Exception:
                    pass
            self.running = None
            record["detail"].pop("publishing", None)   # It ended: whatever was published is said by its receipt.
            update = getattr(runner, "recovery_update", None)   # Its kept frames moved with a folder (job_recovery).
            if isinstance(update, dict) and isinstance(record["detail"].get("recovery"), dict):
                record["detail"]["recovery"].update(update)
            published = getattr(runner, "published", None)
            if published is not None:
                record["detail"]["output_path"] = str(published)  # Local only, for Open; never sent to a model.
            if record["kind"] in ("BAKE_MAPS", "BAKE_TEXTURE"):
                receipt["scene_changed"] = True   # It ran; bake-start callbacks may also have changed the scene.
            self._end(record, status, reason or (record["reason"] if stopped else ""), receipt,
                      retained=getattr(runner, "retained", None))
            return
        progress = min(1.0, max(0.0, float(state.get("progress") or 0.0)))
        elapsed = now - (record["started"] or now)
        job_deadline.observe_kernels(record, runner, elapsed)   # A one-time kernel compile: credited, said.
        record["progress"] = progress
        if progress > 0 and record["started"] and "first_progress_s" not in record["detail"]:
            # Before it: the render's setup (kernel load, scene sync, BVH), which estimates do not scale.
            record["detail"]["first_progress_s"] = round(elapsed, 3)
            if record["detail"].get("kernel_compile_s"):   # Of that setup, the compile (facts.observe; break-it F9).
                record["detail"]["kernel_compile_setup_s"] = record["detail"]["kernel_compile_s"]
        for key in ("frames_done", "frames_total"):
            if key in state:
                record["detail"][key] = state[key]
        if state.get("encoding"):   # Its frames are done and its MP4 is being made (job_render_video).
            record["detail"]["encoding"] = True
        if record["status"] == "running":
            # While its MP4 is made the frames are done, and the encode's length isn't known from them.
            record["eta_s"] = (elapsed * (1 - progress) / progress if not state.get("encoding")
                               and progress >= ETA_MIN_PROGRESS and elapsed >= ETA_MIN_SECONDS else None)
            if elapsed > job_deadline.budget_s(record):   # Its minutes, plus a kernel compile (capped).
                self.cancel(record["id"], by="time_budget")
                return
        self.store.save(throttle=PROGRESS_SAVE_SECONDS)
        self.on_change(record)

    def _end(self, record, status, reason, receipt, retained=None):
        if threading.current_thread() is not threading.main_thread():   # Before anything ends: the guard's note
            raise RuntimeError("a job ends on the main thread")       # and the callbacks below touch Blender.
        if record.get("started") is not None:   # It ran (or started): its deadline goes with it.
            from . import job_deadline
            job_deadline.disarm(record, getattr(self.runners.get(record["id"]), "scene", None))
        record.update(status=status, reason=reason or "", ended=self.clock(), eta_s=None, receipt=dict(receipt or {}))
        record["detail"].pop("staging", None)  # Published or removed by now,
        if isinstance(retained, str):   # or kept with finished frames it couldn't publish (job_recovery.pending).
            record["detail"]["staging"] = retained
        from . import job_staging_sweep   # or a clean-up thread's until its writer ends: a quit before that leaves
        job_staging_sweep.note(record, self.runners.get(record["id"]))   # it for the next start.
        if status == "done":
            record["progress"] = 1.0
        self.runners.pop(record["id"], None)
        self.store.save()
        # What it rendered, baked or simulated came into the file: a dialog's held OK was not for that (the review of
        # 69d589a, SHOULD 5). Here, where every job's end lands, never in one queue's callback.
        from . import grant_gestures
        grant_gestures.landed()
        self.on_change(record)
        self.on_finish(record)


def kept_outputs(staging):
    """A staging folder that holds files, let go of and kept (``job_recovery.release``): its path relative to the
    workspace; None only when it is shown to hold nothing. One that can't be read is kept too: a failed listing is
    never taken for an empty folder, whose clean-up could then delete what it holds (2.2.0 audit review)."""
    from . import checkpoint_filesystem as cf, job_outputs, job_recovery
    folder = getattr(staging, "folder", None)
    if folder is None:
        return None
    try:
        names = cf.list_names(folder)
    except (ValueError, OSError):
        names = None   # Unknown: kept.
    try:
        if names is not None and not any(name != job_outputs.MARKER for name in names):
            return None
        relative = staging.path.relative_to(staging.root).as_posix()
    except (ValueError, OSError):
        return None
    job_recovery.release(staging)
    return relative


def unpublished_receipt(staging, kept):
    """The receipt of a publication that failed: the staging folder kept (``kept``, ``kept_outputs``) and the files
    that stayed published because they couldn't be moved back (``Staging.left_published``)."""
    left = list(getattr(staging, "left_published", None) or [])
    receipt = {"note": (KEPT_PARTLY if kept else LEFT_PARTLY) if left else KEPT_UNPUBLISHED if kept else NOT_PUBLISHED}
    if kept:
        receipt["kept_folder"] = kept
    if left:
        receipt["left_published"] = left[:20]
    return receipt


def _device_used(record, runner):
    """The device its Cycles session really rendered on, read as the session began (render_device_session): the
    record, the card and the model then say that one, not the one measured at admission."""
    detail = record["detail"]
    if detail.get("engine") != "CYCLES" and record["kind"] not in {"BAKE_TEXTURE", "BAKE_MAPS"}:
        return   # Only Cycles renders and texture bakes have a Cycles session of their own.
    from . import job_render_child, render_device_session
    if getattr(runner, "child", None) is not None:   # A child reports its own; this process's sessions (the person's
        used = job_render_child.device_used(runner)  # F12 meanwhile) are never the job's.
    else:
        used = render_device_session.used_since(getattr(runner, "device_mark", None),
                                                getattr(runner, "scene_uid", None))
    if used is None:
        return
    from . import render_device
    facts, shown = render_device.corrected(*used)   # A GPU this launch's listing no longer has: the CPU.
    for key in ("device", "device_why", "gpu_available"):
        if facts.get(key):
            detail[key] = facts[key]
        else:
            detail.pop(key, None)
    detail["device_shown"] = shown   # The person's card only (job_chat); never in a model-facing entry.
