# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Texture-set publication, cancellation and restoration of staged inputs."""

import errno
import threading
from contextlib import contextmanager

import bpy

from . import bake_maps_held, bake_maps_steps as steps, edit_tool_hold, guard_work, job_settings, live_target
from . import job_bake_targets as targets
from .bake_maps_emit import check_wiring
from .bake_maps_nodes import OUTPUTS_CHANGED
from .bake_maps_spec import BakeMapsError
from .job_manager import JobStartError, NOT_PUBLISHED
from .job_spec import JobRequestError
from .ui_text import n_

CONTEXT_CHANGED = n_("The bake's scene or view layer changed. Start the bake again in the intended scene.")
INPUTS_CHANGED = n_("The bake's scene, view layer or objects changed before it started. Start the bake again.")
SAMPLED_INPUTS_CHANGED = n_("The bake's inputs changed while it was running. Start the bake again.")
INPUTS_INTERRUPTED = n_("Angelo stopped the bake before an input was removed, remapped or copied.")
_copy_restorers = {}


def _input_control(job, action, **properties):
    from _bpy import _angelo_jobs
    return bool(_angelo_jobs.bake_inputs(job, action, **properties))


def open_inputs(runner, *, layer=None, restore=None, single=False):
    """Observe original inputs across every native step and through folder publication."""
    scene = runner.scene
    layers = getattr(scene, "view_layers", None) if scene is not None else None
    target_layer = layer if layer is not None else getattr(runner, "layer", None)
    action = "OPEN_SINGLE" if single else "OPEN"
    if (scene is None or (target_layer is not None and layers is not None and target_layer not in tuple(layers))
            or not _input_control(runner.identity, action, scene=scene)):
        raise JobRequestError(INPUTS_CHANGED, code="STALE_CONTEXT")
    runner.watching_inputs = True
    _copy_restorers[runner.identity] = guard_work.work(restore or (lambda: restore_for_copy(runner)))


def close_inputs(runner):
    if getattr(runner, "watching_inputs", False):
        runner.watching_inputs = False
        try:
            _input_control(runner.identity, "CLOSE")
        finally:
            _copy_restorers.pop(runner.identity, None)


def worker_running(runner):
    return getattr(runner, "watching_inputs", False) and _input_control(runner.identity, "RUNNING")


def inputs_cancelled(runner):
    return getattr(runner, "watching_inputs", False) and _input_control(runner.identity, "CANCELLED")


def inputs_committed(runner):
    return getattr(runner, "watching_inputs", False) and _input_control(runner.identity, "COMMITTED")


def stop_inputs(runner):
    if getattr(runner, "watching_inputs", False):
        _input_control(runner.identity, "STOP")


def drain_inputs(runner):
    if getattr(runner, "watching_inputs", False):
        _input_control(runner.identity, "DRAIN")


def destination_evidence(runner):
    scene = runner.scene
    if scene is not None and _input_control(runner.identity, "DESTINATIONS"):
        return targets.take_destination_evidence(scene)
    return None


def check_inputs(runner):
    """Run only when the native worker has ended. A failed set never resets its watch."""
    if (not getattr(runner, "watching_inputs", False) or runner.failure is not None
            or (runner.writer is not None and runner.writer.error is not None)):
        return   # A Stop issued in response to a failure must preserve that failure.
    if inputs_cancelled(runner):
        runner.stop_requested = True
        if runner.run is not None:
            runner.run.destination_evidence = {}
        return
    if runner.run is not None:
        runner.run.destination_evidence = destination_evidence(runner) or {}
        if runner.run.stale(read=False):
            runner.failure = BakeMapsError(steps.DESTINATION_CHANGED, code="STALE_REVISION")
            return
    if _input_control(runner.identity, "VERIFY"):
        return
    if _input_control(runner.identity, "INTERRUPTED"):
        runner.failure = JobRequestError(INPUTS_INTERRUPTED, code="STALE_REVISION")
        return
    try:
        admitted_window(runner)
    except JobRequestError as error:
        runner.failure = error
    else:
        runner.failure = JobRequestError(SAMPLED_INPUTS_CHANGED, code="STALE_REVISION")


@contextmanager
def staging_inputs(runner):
    """Allow this step's synchronous setup and teardown. Bake-start callbacks run after the scope."""
    watching = getattr(runner, "watching_inputs", False)
    if watching:
        _input_control(runner.identity, "STAGE")
    try:
        yield
    finally:
        if watching and runner.watching_inputs:
            notes = getattr(runner, "notes", None) or {}
            target_nodes = getattr(runner, "nodes", None)
            nodes = target_nodes.records if target_nodes is not None else notes.get("nodes", ())
            _input_control(runner.identity, "RESUME", nodes=targets.staged_nodes(notes, nodes))


def prepare_step(runner):
    run = runner.run
    with staging_inputs(runner):
        # The step's own settings first so target checks evaluate in the scene the bake runs.
        runner.overrides.apply({"cycles.samples": run.step.samples})
        try:
            run.prepare()
        finally:
            steps.hold_scratch(runner.scene, runner.notes)
            runner.overrides.note(steps.NOTES_KEY, runner.notes)


def copy_cleanup(job):
    """Called by the native watch after it has joined any worker, before copying original data."""
    restore = _copy_restorers.get(job)
    return isinstance(restore, guard_work.WorkItem) and bool(guard_work.run(restore))


def restore_for_copy(runner):
    if worker_running(runner):
        return False
    if runner.failure is None and (runner.writer is None or runner.writer.error is None):
        if inputs_cancelled(runner):
            runner.stop_requested = True
        else:
            runner.failure = JobRequestError(INPUTS_INTERRUPTED, code="STALE_REVISION")
    runner.run = None
    if runner.writer is not None:
        runner.writer.release_bake()
    if not restore_before_copy(runner.scene, runner.notes, runner.overrides):
        return False
    runner.notes = steps.new_notes()
    runner.overrides = None
    return True


def restore_before_copy(scene, notes, overrides, *, created=None):
    """Restore visible staging immediately and retire scratch IDs on a main-loop tick."""
    if scene is None:
        return False
    pending, clean = steps.restore_copy_notes(notes, scene)
    if not clean or (overrides is not None and overrides.restore(for_copy=True)):
        return False
    if not pending and created is None:
        return True
    held = live_target.scene_ref(scene)
    def cleanup():
        live_scene = held()
        try:
            if pending:
                restore_live(live_scene, pending, overrides)
            if created is not None:
                try:
                    remaining = targets.remove_created(created, live_scene)
                except (ReferenceError, RuntimeError):
                    remaining = created
                if remaining and overrides is not None:
                    job_settings.keep_recovery_evidence(live_scene, overrides.identity, {targets.CREATED_KEY: remaining})
        finally:
            if overrides is not None:
                overrides.retire()
        return None
    bpy.app.timers.register(edit_tool_hold.guarded(cleanup), first_interval=0, persistent=True)
    if overrides is not None:
        overrides.defer()
    return True


def restore_settings(runner):
    restore_live(runner.scene, runner.notes, runner.overrides)
    if runner.overrides is not None:
        runner.restored_early = runner.overrides.restore()
        runner.overrides = None


def admitted_window(runner):
    """A bake may launch only from its admitted window, scene and view layer."""
    window, scene, layer = runner.window, runner.scene, runner.layer
    if window is None or scene is None or layer is None or window.scene != scene or window.view_layer != layer:
        raise JobRequestError(CONTEXT_CHANGED, code="STALE_CONTEXT")
    return window


def invoke_step(runner, margin):
    """Check the staged graph on the main thread after Blender has dispatched all bake-start handlers."""
    admitted_window(runner)
    run = runner.run
    objects, target = run.objects(), run.plan.target
    properties = dict(run.operator_properties(runner.request, margin), angelo_input_job=runner.identity)
    try:
        runner._invoke(bpy.ops.object.bake, {"active_object": target, "object": target, "selected_objects": objects,
                                            "selected_editable_objects": objects, "scene": runner.scene,
                                            "view_layer": runner.layer}, **properties)
    except JobStartError:
        admitted_window(runner)   # The native operator may have refused a scene or layer removed by a callback.
        try:
            for obj in objects:
                obj.as_pointer()   # An RNA reference to a removed target or source raises ReferenceError.
        except ReferenceError:
            raise JobRequestError(INPUTS_CHANGED, code="STALE_CONTEXT") from None
        raise
    try:
        check_wiring(run.notes["graphs"], run.step.emits, run.plan.mesh)
    except ReferenceError:
        runner.failure = JobRequestError(OUTPUTS_CHANGED, code="STALE_REVISION")
    except Exception as error:   # A native job can already be in flight. Poll owns its end and cleanup.
        runner.failure = error


def writes_complete(runner):
    """Every file of the set written and closed: no write still waiting or running, and a result for each target with
    outputs (or the shared set's). Publication links every file in staging, so it never runs before this: a poll that
    raised mid-write must not publish a file an encoder still holds open (review of c3e302c142e)."""
    writer = runner.writer
    if writer is None or writer.busy():
        return False
    if runner.atlas is not None:
        return bool(writer.results)
    return all(index in writer.results for index, plan in enumerate(runner.plans) if runner._has_outputs(plan))


def failed(runner):
    """End on ``runner.failure``, re-raising ``PublicationFailed`` so finish-failure keeps staged maps."""
    if isinstance(runner.failure, PublicationFailed):
        raise runner.failure
    failure = runner.failure
    status, reason, receipt = runner._discard("failed", str(failure)[:300], NOT_PUBLISHED)
    if isinstance(failure, JobRequestError):
        receipt["error_code"] = failure.code
    return status, reason, receipt


def publish(runner, receipt):
    """Publish the set once, wrapping errors as ``PublicationFailed`` so staged maps are kept."""
    try:
        return runner._publish_folder(receipt)
    except Exception as error:
        raise PublicationFailed("%s: %s" % (type(error).__name__, error)) from error


class PublicationFailed(Exception):
    """A set's own publication raised (``failed``): to the manager's finish-failure path, which keeps its maps."""


def undone(runner, run):
    """Put back what an unwritten ``StepRun`` added, preserving earlier failures and marking stale destinations."""
    if run.stale() and runner.failure is None and runner.writer.error is None:
        runner.failure = BakeMapsError(steps.DESTINATION_CHANGED, code="STALE_REVISION")
    with staging_inputs(runner):
        undo_step(runner, run)
    return None


def undo_step(runner, run):
    """Put a drained step back. A later step must not replace the notes for an incomplete cleanup."""
    try:
        pending = run.undo()
    finally:
        runner.writer.release_bake()
        runner.overrides.note(steps.NOTES_KEY, runner.notes)
    if pending and runner.failure is None and runner.writer.error is None:
        runner.failure = JobRequestError(job_settings.RECOVERY_WARNING, code="RECOVERY_REQUIRED")


def abandon(runner):
    """A set that ends unpublished (``TextureSetRunner.abandon``: a failure, a Stop, a document closed under it): its
    writers stop within one band of rows (``bake_maps_write.encode_one`` reads the stop) and its pools close; it waits
    up to ``guard_work.EXIT_JOIN_SECONDS`` for the writers to end. Before 2.2.0 the staging was discarded at once,
    racing a writer (ENOTEMPTY on POSIX, a PermissionError on Windows, the staging left). One still writing past the
    bound: the staging goes to a clean-up thread that owns it from then on and discards it once the writers end
    (``_discard_when_written``), so nothing races and nothing is left without an owner. Never touches Blender data."""
    runner.stop_requested = True
    pool = runner.pool
    ended = True
    if pool is not None:
        pool.shutdown(wait=False, cancel_futures=True)
        ended = pool.join(guard_work.EXIT_JOIN_SECONDS)
    if runner.atlas is not None:
        runner.atlas.close()
    if ended:
        runner.pool = None
    elif runner.staging is not None:
        cleanup = threading.Thread(target=_discard_when_written, args=(pool, runner.staging),
                                   name="angelo-bake-staging-cleanup", daemon=True)
        try:
            cleanup.start()
        except RuntimeError:   # No thread to own it: the runner keeps both, and discards nothing under the writer.
            runner.staging.cleanup_error = OSError(errno.EBUSY, "A writer was still writing; the staging was kept")
            return False
        path = getattr(runner.staging, "path", None)   # Kept on its record until gone (job_staging_sweep): a quit
        runner.handed_over = str(path) if path is not None else None   # before the clean-up ran is swept later.
        runner.pool = runner.staging = None   # The clean-up's from now on; the runner discards nothing.
    return ended


def _discard_when_written(pool, staging):
    """The clean-up thread of an abandoned set whose writers outlasted the wait: once they end, its staging goes."""
    while not pool.join(60.0):
        pass
    staging.discard()


def still_baking(runner):
    return runner.run is not None and worker_running(runner)


def restore_live(scene, notes, overrides):
    """Clean up the bake resources before the owning overrides retire the restore tag."""
    try:
        pending = steps.restore_notes(notes, scene, recover=False)
    except Exception:
        pending = notes   # A failed restorer must not consume the saved copy of its work.
    if pending and overrides is not None:
        job_settings.keep_recovery_evidence(scene, overrides.identity, {steps.NOTES_KEY: pending})


def restore_after(held_scene, notes, overrides):
    """The timer holds the scene by identity. Its original settings and resources are both safe to restore now."""
    try:
        restore_live(held_scene(), notes, overrides)
    finally:
        if overrides is not None:
            overrides.restore()


def defer_restore(runner):
    """Hand the settings, saved restore tag and scratch data to one main-thread timer before finishing the job."""
    scene, overrides = runner.scene, runner.overrides
    held, notes = live_target.scene_ref(scene), runner.notes
    restored = False
    def restore():
        waiting = False
        try:
            waiting = worker_running(runner)
            if waiting:
                return 0.05
            if not restored:
                restore_after(held, notes, overrides)
        finally:
            if not waiting:
                if not restored and overrides is not None:
                    overrides.retire()
                close_inputs(runner)
        return None
    def before_copy():
        # The native copy hook has already joined, including when the manager has dropped the runner.
        nonlocal restored
        if worker_running(runner):
            return False
        restored = restore_before_copy(held(), notes, overrides)
        return restored
    callback = edit_tool_hold.guarded(restore)
    if getattr(runner, "watching_inputs", False):
        _copy_restorers[runner.identity] = guard_work.work(before_copy)
    # A document load can retire this scene before the timer runs. The timer still releases its in-memory claim.
    bpy.app.timers.register(callback, first_interval=0.05, persistent=True)
    if overrides is not None:
        overrides.defer()
        runner.overrides = None   # Runner.finish and Runner._undo_start no longer own these settings.
    try:
        stop_inputs(runner)
    except (ReferenceError, RuntimeError, TypeError):
        pass   # The timer still owns cleanup if Blender could not stop the bake here.


def release(runner):
    if bpy.app.timers.is_registered(runner.chain):
        bpy.app.timers.unregister(runner.chain)
    for collection, handler in runner.handlers:
        if handler in collection:
            collection.remove(handler)
    runner.handlers = ()
    baking = still_baking(runner)
    if baking:
        defer_restore(runner)
    try:
        try:
            if not baking:
                check_inputs(runner)
            runner.run = None
            if runner.writer is not None:
                runner.writer.release_bake()
            for _name, pictures in runner.checks:
                pictures.close()
            runner.checks = []
            if runner.atlas is not None:
                runner.atlas.close()
        finally:
            try:
                if not baking:
                    with staging_inputs(runner):
                        restore_settings(runner)
            finally:
                if runner.pool is not None:
                    runner.pool.shutdown(wait=False, cancel_futures=True)
    except Exception:
        if not baking:
            close_inputs(runner)
        raise
    return baking


def texture_input_refusal(runner, *, verify=False):
    """Read the outcome latched by the worker or the lifetime hook, for this job only."""
    if getattr(runner, "watching_inputs", False):
        if _input_control(runner.identity, "REFUSED_INTERRUPTED"):
            return INPUTS_INTERRUPTED
        if (_input_control(runner.identity, "REFUSED_CHANGED")
                or (verify and not _input_control(runner.identity, "VERIFY"))):
            return SAMPLED_INPUTS_CHANGED
    return ""


def restore_texture_nodes(runner):
    if runner.nodes is not None:
        pending = runner.nodes.restore(runner.scene)
        job_settings.keep_recovery_evidence(
            runner.scene, runner.identity, {targets.RESTORE_KEY: pending} if pending else {})
        if pending:
            return False
        runner.nodes = None
    return True


def restore_texture_for_copy(runner):
    scene = runner.scene
    if worker_running(runner) or not restore_texture_nodes(runner):
        return False
    runner.destination_evidence = destination_evidence(runner)
    written, refused = targets.destination_results(getattr(runner, "images", ()), runner.destination_evidence)
    keep_committed = (inputs_committed(runner) and not inputs_cancelled(runner)
                      and bool(written) and all(written) and not refused)
    if not keep_committed and not runner._rollback():
        return False
    if runner.created_id is not None:
        # A scene export must not follow this recovery link.
        image = bake_maps_held.resolve("images", runner.created_id, scene)
        if image is not None and not keep_committed:
            image.use_fake_user = False
        if not bake_maps_held.release(image, runner.created_id, scene):
            return False
    created = None if keep_committed else runner.created_id
    if not restore_before_copy(scene, runner.auto_notes, runner.overrides, created=created):
        return False
    runner.auto_notes = steps.new_notes()
    runner.overrides = None
    return True


def abandon_texture(runner):
    """Drain and restore while load_pre still has the original document."""
    try:
        drain_inputs(runner)
        if runner.scene is None:
            if runner.overrides is not None:
                runner.overrides.retire()
            return
        runner.destination_evidence = destination_evidence(runner)
        try:
            with staging_inputs(runner):
                try:
                    runner._rollback()
                finally:
                    try:
                        runner._release()
                    finally:
                        runner._remove_created()
        finally:
            if runner.overrides is not None:
                runner.startup_unrestored = runner.overrides.restore()
    finally:
        close_inputs(runner)
