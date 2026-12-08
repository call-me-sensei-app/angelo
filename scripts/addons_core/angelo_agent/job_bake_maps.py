# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``BAKE_MAPS``: every PBR map of one or more objects as a texture set, on Blender's own bake jobs.

Contract: doc/angelo/long_jobs.rst, "Texture sets". Same contract as
``job_runners.Runner``: admitted before approval and again at start, Blender's
progress and Cancel, the job's settings restored, its files staged and published
all at once. Each target's ``bake_maps_plan.TargetPlan`` lists the bakes it needs;
the runner starts them one after another as Cycles' object bake (INVOKE, so
Angelo stays usable, on the GPU like any Cycles job), reads each result on the
main thread when its job ends (``bake_maps_steps``) and, once a target's bakes
are done, finishes and writes its files on a worker thread (``bake_maps_write``)
while the next target bakes. The person's images are never written: every bake
goes into a scratch image that is removed again. With ``material`` a baked
material is made from the published files (``bake_maps_material``) and each
target is bound to it with the digest of what its bake read, taken before the
first bake changes anything (``export_baked``: Angelo's glTF exports use it
while the target is unchanged).

A cancel stops the running bake, removes every temporary node, group and image
and publishes nothing; a failure does the same and says which bake failed.
Main thread only, except ``write_set``.
"""

import time

import bpy

from . import guard_work
from . import bake_maps_plan, bake_maps_steps as steps, bake_maps_write, job_bake_targets as targets
from . import bake_maps_facts, bake_maps_lifecycle as lifecycle, bake_maps_nodes, export_baked, edit_tool_hold
from . import live_target
from .bake_maps_queue import WriteQueue
from .bake_maps_spec import DEFAULT_MARGIN, stems
from .job_manager import NOT_PUBLISHED
from .job_runners import Runner, native
from .job_settings import scene_value
from .job_spec import JobRequestError, check_resolution, check_samples
from .ui_text import n_

MEMORY_SHARE = 0.5   # Of this computer's memory a set may hold at once while bakes and writing overlap.
STEP_FAILED = n_("Angelo ended a bake of the texture set without writing it; see its Info log")
WRITE_FAILED = n_("Angelo could not write the texture set's files")
WRITE_SHARE = 0.1   # The progress bar's share for finishing and writing the files.
UNKNOWN_MEMORY = 8 * 2 ** 30   # The budget's base where this computer's memory cannot be read.


class TextureSetRunner(Runner):
    """Bake ``targets`` (from ``sources`` when given) into one folder of maps; ``pairs`` ``[(target, sources, cage)]``
    bakes each target from its own sources."""
    job_type = "OBJECT_BAKE"
    layer = live_target.ViewLayerAttribute()

    def __init__(self, window, request, workspace, targets_, sources=(), cage=None, pairs=None, *, approved_outputs=None):
        super().__init__(window, request, workspace)
        self.layer = window.view_layer
        if pairs:
            self.pairs = [(target, list(found), pair_cage) for target, found, pair_cage in pairs]
        else:   # One target from sources, or each target from its own surface.
            self.pairs = [(target, list(sources), cage) for target in targets_]
        self.objects = [target for target, _found, _cage in self.pairs]
        self.atlas = None
        self.node_bindings, self.output_files = approved_outputs if approved_outputs is not None else (None, None)
        self.plans, self.queue, self.run, self.outcome, self.handlers = [], [], None, None, ()
        self.notes, self.sums, self.writer, self.pool = steps.new_notes(), {}, None, None
        self.digests = {}   # Target index -> export_baked.digest at the start (``material`` only).
        self.done = self.total = 0
        self.failure, self.stop_requested, self.deadline_at, self.stopped_bake = None, False, None, False
        # With a baked material: the materials (and their session ids: card_identity), made once every file is
        # written, then the bake check's pictures (bake_check_host), one per poll, and each target's facts.
        self.made, self.material_uids, self.checks, self.check_facts, self.receipt = None, [], [], {}, None
        # What the request itself asked: admission runs again at start and writes the measured distances into the
        # request, which must not then read as the person's own (bake_cage.wanted).
        self.asked = {key: request[key] for key in ("extrusion", "ray_distance") if key in request}
        # One callable, so the timer can be found and removed again; through the one choke point: each next bake
        # waits for the person's operation and its modal is Angelo's own (edit_tool_hold, break-it F2).
        self.chain = edit_tool_hold.guarded(self._chain, waiting=True)   # Its next bake waits.
        self.admit()

    # -- admission ------------------------------------------------------------------------------------------
    def admit(self):
        # First: nothing below (the view layer's checks, the cage's reach) may evaluate while another job's thread
        # syncs the file's scenes; queued starts admit again here (review r23).
        bake_maps_plan.check_writers()
        window = lifecycle.admitted_window(self)
        request, scene = self.request, self.scene
        width, height = request["resolution"]
        check_resolution(width, height)
        for target, found, cage in self.pairs:
            targets.check_target(window, target)
            targets.check_sources(window, target, found, cage)
        reach = bake_maps_facts.reach(window, scene, self.pairs, self.asked)
        if "pairs" not in request and self.pairs[0][1]:   # One target from sources: its distances in the request.
            request["extrusion"], request["ray_distance"] = reach[0][0], reach[0][1]
        self.cage_auto = reach[0][2] if "pairs" not in request else None
        if "samples" in request:
            check_samples(request["samples"])
        try:
            bindings = bake_maps_nodes.check_bindings(request, self.node_bindings)
            plans = bake_maps_plan.plan_all(self.pairs, request, scene_value(scene, "cycles.samples"), self.layer,
                                            node_bindings=bindings, rechecking=self.node_bindings is not None)
        except ReferenceError:
            raise JobRequestError("An object of this bake was removed", code="STALE_REVISION") from None
        bake_maps_facts.set_reach(plans, reach)
        targets.check_planned_transforms(plans, bool(request.get("atlas")))   # Only the bakes the plans run.
        # File-name stems, unique however the file system folds case, and the whole set's files checked at once.
        for plan, stem in zip(plans, stems([plan.target.name for plan in plans])):
            plan.stem = stem
        atlas = None
        if request.get("atlas"):   # Every target planned with the set's channels, plus its coverage bake.
            from .bake_maps_atlas_job import AtlasJob
            atlas = AtlasJob(plans, request, lambda plan, asked: bake_maps_facts.replan(plan, asked, bindings))
        output_files = bake_maps_facts.check_files(plans, atlas, request, self.output_files)
        gpu = steps.on_gpu(scene)
        working = [plan for plan in plans if atlas is not None or self._has_outputs(plan)]
        needed, memory = bake_maps_facts.check_storage(working, atlas, request, gpu)
        self.material_ids = bake_maps_plan.material_ids(plans) if "MATERIAL_ID" in {
            channel for plan in plans for channel in plan.channels} else {}
        # What the set may hold at once (bakes and writing overlap within it); a set whose own smallest pipeline
        # needs more runs it without overlap, as Blender's bakes one by one would, and only one beyond this
        # computer's memory is refused.
        self.plans, self.atlas, self.gpu = plans, atlas, gpu
        self.budget = max(MEMORY_SHARE * (memory or UNKNOWN_MEMORY), needed)
        if self.output_files is None:
            self.node_bindings, self.output_files = bindings, output_files

    def describe(self):
        return bake_maps_facts.describe(self)

    def _has_outputs(self, plan):
        return bool(plan.channels or self.request.get("pack_files"))

    # -- running --------------------------------------------------------------------------------------------
    def _handler(self, outcome):
        def handler(*_args):
            self.outcome = self.outcome or outcome
            if outcome == "complete" and self.run is not None and not bpy.app.timers.is_registered(self.chain):
                # The next bake starts as soon as Blender's job has ended, not at the manager's next poll (0.25 s).
                bpy.app.timers.register(self.chain, first_interval=0.0)
        handler.angelo_job = self.identity
        return handler

    def _chain(self):
        """Read a finished bake and start the next once Blender's job is gone; ``poll`` does the same if this runs
        late, and handles every other end (a stop, a refusal)."""
        if self.run is None or self.failure is not None or self.stop_requested or self.outcome != "complete":
            return None
        try:
            if lifecycle.worker_running(self):
                return 0.005
            lifecycle.check_inputs(self)
            if self.failure is not None:
                return None
            if self.run.wrote():
                self._complete_step()
        except Exception as error:   # Said by finish, as a start refusal is.
            self.failure = error
        return None

    def _start(self):
        if self.request.get("material"):   # Before any bake adds its nodes to the materials.
            with bpy.context.temp_override(window=self.window):
                depsgraph = bpy.context.evaluated_depsgraph_get()
            reader = export_baked.Reader(depsgraph)
            for index, plan in enumerate(self.plans):
                try:
                    self.digests[index] = export_baked.digests(plan.target, depsgraph, plan.sources, plan.cage,
                                                               "AO" in plan.channels, reader)
                except (RuntimeError, TypeError, ValueError, AttributeError, ReferenceError):
                    self.digests[index] = ("", "")   # Never current: exports keep the target's own materials.
        self.overrides.apply(dict(steps.SCENE_VALUES))
        lifecycle.open_inputs(self)
        self.handlers = ((bpy.app.handlers.object_bake_complete, self._handler("complete")),
                         (bpy.app.handlers.object_bake_cancel, self._handler("cancel")))
        for collection, handler in self.handlers:
            collection.append(handler)
        self.queue = [(index, step) for index, plan in enumerate(self.plans) for step in plan.steps]
        self.total = len(self.queue)
        self.deadline_at = time.monotonic() + float(self.request["minutes"]) * 60
        self.pool = guard_work.Pool(bake_maps_write.WORKERS, "angelo-bake-maps", join_at_exit=True)   # WorkItems only.
        self.writer = WriteQueue(self.pool, self.budget, lambda: self.stop_requested)
        self.sums = {index: {} for index in range(len(self.plans))}
        if self.atlas is not None:
            self.atlas.start()
        for index, plan in enumerate(self.plans):
            if not plan.steps and (self.atlas is not None or self._has_outputs(plan)):
                self._write(index)   # Every channel folded to a constant: nothing to bake.
        self._next()

    def _next(self):
        """Start the next bake when the memory budget has room for it (else ``poll`` tries again once files are
        written), or nothing when every bake has run."""
        if not self.queue or self._halted():   # A failure since (a merge, a write): no bake starts after it.
            self.run = None
            return
        window = lifecycle.admitted_window(self)
        lifecycle.check_inputs(self)
        if self.failure is not None:
            return
        index, step = self.queue[0]
        plan = self.plans[index]
        cost = steps.step_bytes(plan, step, tuple(self.request["resolution"]), self.gpu)
        if not self.writer.room(cost):
            self.run = None
            return
        self.queue.pop(0)
        self.writer.reserve_bake(cost)   # Until its scratch image is freed (``_complete_step``, ``_undone``).
        self.run = steps.StepRun(plan, step, tuple(self.request["resolution"]), self.notes, self.request.get("samples"),
                                 window=window, scene=self.scene)
        self.run.index = index
        self.outcome = None
        lifecycle.prepare_step(self)
        self._rearm()
        lifecycle.invoke_step(self, self.request.get("margin", DEFAULT_MARGIN))

    def _note(self):
        """Say how far the set is, replacing Blender's report about the removed scratch image (bake_maps_card)."""
        operator = getattr(bpy.ops.angelo, "bake_maps_note", None)
        if operator is None or self.window is None or steps.quiet():   # A quiet bake reports nothing to replace.
            return
        try:
            with bpy.context.temp_override(window=self.window):
                operator('INVOKE_DEFAULT', done=self.done, total=self.total)
        except RuntimeError:
            pass   # Only words in the top bar: the job goes on.

    def pause_budget(self, seconds):
        """Held by the person's operation between two bakes (``JobManager._pause_budget``): the set's budget waits too.
        True when it moved; a bake running on its thread meanwhile spends real time."""
        if self.deadline_at is None or self.run is None or lifecycle.worker_running(self):
            return False
        self.deadline_at += seconds
        return True

    def _rearm(self):
        """The rest of the time budget as the next bake's own deadline (Blender clears one when its job ends)."""
        from . import job_deadline
        job_deadline.rearm(self.scene, self.job_type, max(0.1, self.deadline_at - time.monotonic()))

    def _write(self, index):
        """Hand a target whose bakes are all read to the writing queue."""
        plan = self.plans[index]
        sums = dict(self.sums.pop(index, {}))
        if self.atlas is not None:   # Merged into the shared set, which is handed over once every target is in.
            self.atlas.merge(index, sums, self.writer)
            return
        sums.update(plan.constants)
        self.writer.hand_over(index, self._work(plan.target.name, plan.stem, plan.tiles, sums, plan.channels))

    def _work(self, name, stem, tiles, sums, channels):
        return {"target": name, "stem": stem, "tiles": list(tiles), "size": tuple(self.request["resolution"]),
                "sums": sums, "channels": list(channels), "request": dict(self.request),
                "folder": str(self.staging.path)}

    def _halted(self):
        """Whether the set can no longer be published: a step, a merge or a write failed, or it was stopped."""
        return bool(self.failure is not None or self.stop_requested or self.stopped_bake or self.writer.error is not None
                    or (self.atlas is not None and self.atlas.error is not None))

    def _pump_atlas(self):
        """A shared set's merges: True while one still runs (``bake_maps_atlas_job``)."""
        if self.atlas is None:
            return False
        atlas = self.atlas
        busy = atlas.pump(self.writer, lambda sums: self._work(atlas.stem, atlas.stem, atlas.tiles, sums,
                                                               atlas.channels))
        if atlas.error is not None:
            self.failure = self.failure or atlas.error
        return busy

    def poll(self):
        state = self._poll_bakes()
        return state if state is not None else self._check_step()

    def _succeeded(self):
        return not (self.stop_requested or self.stopped_bake or self.failure is not None or self.queue
                    or self.done < self.total or self.writer.error is not None
                    or (self.atlas is not None and not self.atlas.handed)) and self._writes_complete()

    def _writes_complete(self):
        return lifecycle.writes_complete(self)

    def _check_step(self):
        """After the files: the baked materials, then one bake-check picture; None once there is nothing left."""
        if not self.request.get("material") or (self.made is None and not self._succeeded()):
            return None
        from . import bake_check_host, card_identity
        if self.made is None:
            self.receipt = self._publish_set()   # The materials read the published files.
            self.made = self._materials(self.writer.results)
            for plan, uid in zip(self._made_for(self.writer.results), self.material_uids):   # By identity.
                if (material := card_identity.find("materials", uid)) is not None:
                    self.checks.append((plan.target.name, bake_check_host.Pictures(
                        plan.target, material, plan.sources)))
        while self.checks:
            name, pictures = self.checks[0]

            def run_step(pictures=pictures):
                # The checks copy and render the set's own objects: the bake's own work, not an edit of its inputs.
                with lifecycle.staging_inputs(self), \
                        bpy.context.temp_override(window=self._check_window()):   # A timer's context has none.
                    return pictures.step()
            facts = bake_check_host.advance(pictures, self.stop_requested, run_step)
            if facts is None:
                return {"progress": 1.0 if self.stop_requested else 1.0 - 0.01 / (1 + len(pictures.bakeds))}
            self.check_facts[name] = facts
            pictures.close()
            self.checks.pop(0)
        return None

    def _check_window(self):
        """The job's window, or the document's first live one once that closed: a render job starts from a window
        (Blender's invoke needs one), and a closed secondary window must not fail the check's remaining pictures."""
        from . import live_windows
        manager = bpy.context.window_manager
        try:
            pointer = self.window.session_uid if self.window is not None else 0
        except ReferenceError:
            pointer = 0
        return live_windows.find(manager, live_windows.session(pointer)) or live_windows.first(manager, temporary=False)

    def _poll_bakes(self):
        if self.receipt is not None:   # Published (the bake check's phase): nothing more is written to the output.
            return None
        self._check_output_path()
        units = self.total + WRITE_SHARE * self.total + 1e-9
        self._pump_atlas()
        self.writer.pump()
        if self.run is None and self.queue and not (self.stop_requested or self.stopped_bake or self.failure):
            try:
                self._next()   # Waited for memory: files written since may have made room.
            except Exception as error:
                self.failure = error
        if self.run is not None:
            if lifecycle.worker_running(self):
                # Only read the scene's progress once the main thread confirmed which worker is there.
                progress = native().progress(self.scene, self.job_type) or 0.0
                if self._halted() and not self.stop_requested:   # Failed meanwhile: its bake would be wasted.
                    lifecycle.stop_inputs(self)
                return {"progress": (self.done + progress) / units}
            lifecycle.check_inputs(self)
            if self._halted() or self.outcome != "complete" or not self.run.wrote():
                # Stopped (a cancel, the budget) or refused inside Blender's job: finish says which, once the
                # files being written meanwhile are (a worker checks the stop between files).
                self.stopped_bake, self.run = True, self._undone(self.run)
                return self._writing(units)
            try:
                self._complete_step()
            except Exception as error:   # A refusal at start: reported by finish, nothing published.
                self.failure = error
            if self.failure is not None:
                return self._writing(units)
            return {"progress": self.done / units}
        return self._writing(units)

    def _complete_step(self):
        """Read the bake that ended and put back what it added; write its target once its last bake is in; start the
        next bake."""
        run, self.run = self.run, None
        with lifecycle.staging_inputs(self):
            try:
                arrays = run.read()
                self.sums[run.index].update(arrays)
                if self.atlas is not None:
                    self.atlas.read(run.index, run, arrays, self.writer)
                else:
                    self.writer.hold_baked(run.index, bake_maps_write.array_bytes(arrays))
            finally:
                lifecycle.undo_step(self, run)
        if self._halted():
            return
        self.done += 1
        self._note()
        if not any(index == run.index for index, _step in self.queue):
            self._write(run.index)
        self._next()

    def _writing(self, units):
        """Progress while files are still being written, a bake waits for memory or Blender's bake still runs, else
        None (the job has ended): never while a bake runs, whose scratch image and nodes finish puts back."""
        merging = self._pump_atlas()
        self.writer.pump()
        waiting = self.queue and not self._halted()
        baking = lifecycle.still_baking(self)
        if self.writer.busy() or waiting or merging or baking:
            return {"progress": (self.done + WRITE_SHARE * self.total * self.writer.progress()) / units}
        return None

    def _undone(self, run):
        """Put back what a bake that will not be read added (``lifecycle.undone``); None for the runner's ``run``."""
        return lifecycle.undone(self, run)

    def stop(self):
        self.stop_requested = True
        lifecycle.stop_inputs(self)
        for _name, pictures in self.checks:   # A bake check's render job in flight ends too.
            pictures.cancel()

    def _release(self):
        if not hasattr(self, "deferred_restore"):
            self.deferred_restore = lifecycle.release(self)

    def abandon(self):
        if getattr(self, "watching_inputs", False):
            self._release()
            if not self.deferred_restore:
                lifecycle.close_inputs(self)
        if lifecycle.abandon(self) or self.staging is None:   # Writers ended, or the staging is the clean-up's.
            super().abandon()

    def _undo_start(self):
        self._release()
        super()._undo_start()

    def finish(self, stopped):
        self._release()
        try:
            return super().finish(stopped)
        finally:
            if not self.deferred_restore:
                lifecycle.close_inputs(self)

    def _publish_set(self):
        """Publish the written set; its receipt's outputs and each target's facts."""
        lifecycle.check_inputs(self)
        if self.failure is not None:
            raise self.failure
        outputs, facts = [], {}
        for plans, entries, target_facts in self._written(self.writer.results):
            names = [plan.target.name for plan in plans]
            shared = {"targets": names} if self.atlas is not None else {"target": names[0]}
            outputs += [dict(entry, **shared) for entry in entries]
            for name in names:
                if target_facts:
                    facts[name] = dict(target_facts)
        extra = bake_maps_facts.receipt_details(self)
        receipt = lifecycle.publish(self, {"outputs": outputs, "maps": len(outputs), **extra})   # Fails kept.
        return receipt, facts

    def _written(self, results):
        """``[(plans, entries, facts)]``: each written set with the targets it holds (a shared set holds them all)."""
        if self.atlas is not None:
            return [(self.plans, entries, facts) for _key, (entries, facts) in results.items()]
        # Empty plans have no writer result, but still take their place in the material receipt used by the card.
        return [([plan], *results.get(index, ([], {}))) for index, plan in enumerate(self.plans)
                if index in results or not self._has_outputs(plan)]

    def _made_for(self, results):
        """The plans in the order ``_materials`` makes their materials."""
        return [plan for plans, _entries, _facts in self._written(results) for plan in plans]

    def _finish(self, stopped):
        if self.receipt is None:   # Published by the bake check's phase: then the set is complete and kept.
            if stopped or self.stop_requested:
                return self._discard("cancelled", "", NOT_PUBLISHED)
            if self.failure is not None:   # Its own publication's (lifecycle.failed): kept and named, never lost.
                return lifecycle.failed(self)
            if self.writer.error is not None:   # First: a write that failed also stops the bake in flight (_halted).
                return self._discard("failed", "%s (%s)" % (WRITE_FAILED, type(self.writer.error).__name__),
                                     NOT_PUBLISHED)
            if self.stopped_bake or self.done < self.total or self.queue or (
                    self.atlas is not None and not self.atlas.handed) or not self._writes_complete():
                return self._discard("failed", STEP_FAILED, NOT_PUBLISHED)
            try:
                self.receipt = self._publish_set()
            except JobRequestError:
                if self.failure is None:
                    raise
                return lifecycle.failed(self)
        receipt, facts = self.receipt
        results = self.writer.results
        for plan in self.plans:   # How a high-to-low bake reached its sources, for a job that chains it (STEP_RECEIPT).
            if plan.sources:
                bake_maps_facts.reached(plan, facts.setdefault(plan.target.name, {}))
        for name, check in self.check_facts.items():
            facts.setdefault(name, {})["bake_check"] = check
        receipt.update({"facts": facts} if facts else {})
        if self.request.get("material"):
            receipt["materials"] = self.made if self.made is not None else self._materials(results)
            receipt["material_uids"] = list(self.material_uids)   # Runtime only: never in the agent's entry.
        return "done", "", receipt

    def _materials(self, results):
        from .bake_maps_job_materials import made
        return made(self, results)


def scene_samples(scene):
    """The person's own Cycles samples (the approval shows what the bake replaces only for its own settings)."""
    return scene_value(scene, "cycles.samples")
