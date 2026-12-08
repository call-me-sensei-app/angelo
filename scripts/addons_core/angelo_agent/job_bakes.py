# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cycles texture, physics and Geometry Nodes simulation bakes through ``job_runners.Runner``.

* Texture bakes write without Undo and restore their own writes from bounded backups or UDIM tiles.
* Physics bakes skip baked caches and clear caches this job made on cancellation.
* Simulation bakes clear partial bakes on cancellation and stage disk outputs before publication.
"""

from types import MappingProxyType
import bpy
from . import bake_cage, bake_maps_held, job_bake_caches as caches, job_bake_targets as targets, live_target, owned_paths
from .job_manager import JobStartError, NOT_PUBLISHED
from .job_runners import Runner, native
from .job_settings import keep_recovery_evidence, scene_value
from .job_spec import JobRequestError, check_frames, check_resolution, check_samples, check_work
from .bake_maps_spec import DESTINATION_CHANGED
from .ui_text import n_

PUT_BACK = n_("The images were put back as they were.")
PARTIAL = n_("The images may keep a partial bake; Undo can't restore them.")
NOT_BAKED = n_("Angelo ended the bake without baking; see its Info log")
NOT_ALL_BAKED = n_("Angelo ended the bake without writing every target image; see its Info log")
NEW_REMOVED = n_("The new image was removed again.")
CACHE_REMOVED = n_("The partial cache was removed; the simulation's bake settings are as they were.")
# Cycles stores a position bake as the sum of its samples, not their mean (Blender 5.2: one sample stores a
# surface point 0.52, four store 2.06). A position needs no second sample, so the job bakes it with one,
# whatever the request or the scene asks, and its approval shows that.
ONE_SAMPLE = frozenset({"POSITION"})


class TextureBakeRunner(Runner):
    """A Cycles bake onto ``target`` (optionally from sources/cage) through a context override so the person's
    selection and mode stay as they were; restores temporary image nodes and removes an unfinished new image."""
    job_type = "OBJECT_BAKE"
    # End paths can run before admission or startup has initialized these fields.
    created = created_id = created_revisions = identity = None
    staging = output = overrides = moved = nodes = auto_notes = rollback_note = None
    images = snapshots = reload = ()
    destination_evidence = MappingProxyType({})
    watching_inputs = False
    input_refusal = ""

    def __init__(self, window, request, workspace, target, sources=(), cage=None, image=None):
        super().__init__(window, request, workspace)
        self.target, self.sources, self.cage, self.image = target, list(sources), cage, image
        self.new_size = request.get("resolution")
        self.passes, self.last_progress = 0, 0.0
        self.admit()

    def admit(self):
        target, request = self.target, self.request
        self.tiles = {}  # UDIM images: {name: {"baked": the tiles the target's faces lie in, "count": all tiles}}.
        targets.check_target(self.window, target)
        targets.check_sources(self.window, target, self.sources, self.cage)
        object_space = request["bake_type"] == "NORMAL" and self.scene.render.bake.normal_space == 'OBJECT'
        targets.check_transforms(target, self.sources, self.cage, bool(self.sources), object_space)   # Scene's space.
        try:
            if self.new_size is not None:
                targets.TargetNodes(target, None).materials()  # Refuses a material a job can't point at an image.
                self.images, self.names = [], [targets.new_image_name(target, request["bake_type"])]
                sizes = [tuple(self.new_size)]
            else:
                if self.image is not None:
                    targets.check_image(self.image)
                    targets.TargetNodes(target, self.image).materials()
                    self.images = [self.image]
                else:
                    self.images = targets.active_images(target)
                self.names, sizes = [image.name for image in self.images], []
                for image in self.images:
                    if targets.is_tiled(image):
                        sizes += targets.admit_tiles(self.target, image, explicit=self.image is not None, tiles=self.tiles)
                    else:
                        check_resolution(image.size[0], image.size[1], "the image " + image.name)
                        sizes.append(tuple(image.size))
        except ReferenceError:
            raise JobRequestError("The image to bake into was removed", code="STALE_REVISION") from None
        if self.new_size is not None:
            check_resolution(self.new_size[0], self.new_size[1], "the image " + self.names[0])
        self.samples = request.get("samples", scene_value(self.scene, "cycles.samples"))
        check_samples(self.samples, "the request" if "samples" in request else "the scene")
        if request["bake_type"] in ONE_SAMPLE:
            self.samples = 1
        side = max(max(size) for size in sizes)
        check_work(request, side, side, self.samples, max(1, len(self.sources)) * len(sizes))
        plain = [image for image in self.images if not targets.is_tiled(image)]
        self.unsaved = [image.name for image in self.images
                        if targets.is_tiled(image) and not targets.restorable_tiles(image)]
        self.restorable = self.new_size is not None or (
            not self.unsaved and sum(image.size[0] * image.size[1] for image in plain) <= targets.MAX_RESTORE_PIXELS)
        bake = self.scene.render.bake
        from .bake_maps_facts import distances, measure
        self.cage_auto = self.cage_scale = None
        if self.sources and bake_cage.wanted(request, self.cage, bake.cage_extrusion, bake.max_ray_distance):
            self.cage_auto, self.cage_scale = measure(self.window, self.target, self.sources)
        self.extrusion, self.ray_distance = distances(request, self.cage_auto, bake)   # long_jobs.rst, "Automatic cage"

    def describe(self):
        facts = {"images": list(self.names), "samples": self.samples, "engine": "CYCLES", "restorable": self.restorable}
        if self.tiles:
            facts["tiles"] = dict(self.tiles)
        if self.unsaved:
            facts["unsaved"] = list(self.unsaved)
        if self.new_size is not None:
            facts["new_image"] = list(self.new_size)
        if self.sources:
            facts.update(target=self.target.name, sources=[source.name for source in self.sources],
                         extrusion=float("%.6g" % self.extrusion), ray_distance=float("%.6g" % self.ray_distance))
        if self.cage is not None:
            facts["cage"] = self.cage.name
        elif self.cage_auto and "cage" in self.cage_auto:
            facts["cage"] = "automatic"
        if self.cage_auto is not None:
            facts["measured_distances"] = bake_cage.shown(self.cage_auto)
        return facts

    def _start(self):
        from . import bake_maps_lifecycle as lifecycle
        self.auto_notes = lifecycle.steps.new_notes()
        lifecycle.open_inputs(self, layer=self.window.view_layer,
                              restore=lambda: lifecycle.restore_texture_for_copy(self), single=True)
        with lifecycle.staging_inputs(self):
            values = {"render.engine": "CYCLES"}
            if "samples" in self.request or self.request["bake_type"] in ONE_SAMPLE:
                values["cycles.samples"] = self.samples
            self.overrides.apply(values)
            if self.new_size is not None:
                self.created = targets.create_image(self.names[0], self.new_size, self.request["bake_type"])
                self.image, self.images, self.names = self.created, [self.created], [self.created.name]
                self.created_id = bake_maps_held.hold(self.created, self.scene)
                self.created_revisions = targets.destination_revisions(self.created)
                self.overrides.note(targets.CREATED_KEY, self.created_id)
            if self.restorable and self.created is None:
                self.snapshots = targets.snapshot([image for image in self.images if not targets.is_tiled(image)])
                self.reload = [image for image in self.images if targets.is_tiled(image)]
            if self.image is not None:
                self.nodes = targets.TargetNodes(self.target, self.image)
                try:
                    self.nodes.apply(self.scene)
                finally:
                    self.overrides.note(targets.RESTORE_KEY, self.nodes.records)
            target, objects, cage = self.target, [*self.sources, self.target], self.cage
            if self.sources and cage is None and self.cage_auto is not None:
                from . import bake_cage_host
                try:
                    with bpy.context.temp_override(window=self.window):
                        depsgraph = bpy.context.evaluated_depsgraph_get()
                        try:
                            cage = bake_cage_host.bake_cage_for(
                                depsgraph, self.target, self.sources, self.cage_auto, self.cage_scale,
                                scene=self.scene, records=self.auto_notes["objects"])
                        except bake_cage_host.Changed:
                            raise lifecycle.steps.target_changed() from None
                finally:
                    self.overrides.note(lifecycle.steps.NOTES_KEY, self.auto_notes)
        properties = {"type": self.request["bake_type"], "use_clear": self.created is not None,
                      "angelo_input_job": self.identity,
                      "angelo_destinations": " ".join(str(targets.destination_uid(image)) for image in self.images),
                      "target": 'IMAGE_TEXTURES', "save_mode": 'INTERNAL', "use_selected_to_active": bool(self.sources)}
        if self.sources:
            properties.update(use_cage=cage is not None, cage_object=cage.name if cage else "",
                              cage_extrusion=self.extrusion, max_ray_distance=self.ray_distance)
        self._invoke(bpy.ops.object.bake, {"active_object": target, "object": target, "selected_objects": objects,
                                           "selected_editable_objects": objects}, **properties)

    def poll(self):
        from . import bake_maps_lifecycle as lifecycle
        self._check_output_path()
        if not lifecycle.worker_running(self):
            return None
        state = {"progress": native().progress(self.scene, self.job_type) or 0.0}
        if len(self.sources) > 1:
            progress = state["progress"]
            if progress + 0.2 < self.last_progress:  # The next source began.
                self.passes = min(self.passes + 1, len(self.sources) - 1)
            self.last_progress = progress
            state["progress"] = (self.passes + progress) / len(self.sources)
        return state

    def stop(self):
        from . import bake_maps_lifecycle as lifecycle
        lifecycle.stop_inputs(self)

    def _release(self):
        from . import bake_maps_lifecycle as lifecycle
        if self.auto_notes:
            lifecycle.restore_live(self.scene, self.auto_notes, self.overrides)
            self.auto_notes = None
        lifecycle.restore_texture_nodes(self)
        if self.created_id is not None and not bake_maps_held.take("images", self.created_id, self.scene):
            keep_recovery_evidence(self.scene, self.identity, {targets.CREATED_KEY: self.created_id})

    def _remove_created(self):
        if self.created_id is not None:
            pending = targets.remove_created(self.created_id, self.scene)
            keep_recovery_evidence(self.scene, self.identity, {targets.CREATED_KEY: pending} if pending else {})
            self.created_id, self.created, self.image, self.images = None, None, None, []

    def _undo_start(self):
        if self.watching_inputs:
            self.abandon()
        else:
            super()._undo_start()

    def abandon(self):
        try:
            if self.watching_inputs:
                from . import bake_maps_lifecycle as lifecycle
                lifecycle.abandon_texture(self)
        finally:
            super().abandon()

    def finish(self, stopped):
        from . import bake_maps_lifecycle as lifecycle
        try:
            if lifecycle.worker_running(self):
                lifecycle.drain_inputs(self)
            self.destination_evidence = lifecycle.destination_evidence(self)
            # A native bake that published every destination verified its inputs under the main-thread lock as it
            # committed; an edit after that commit changes nothing it baked, so only an unpublished bake verifies again.
            written, refused = targets.destination_results(self.images, self.destination_evidence)
            committed = bool(written) and all(written) and not refused
            self.input_refusal = lifecycle.texture_input_refusal(self, verify=not committed)
            with lifecycle.staging_inputs(self):
                self._release()
            result = super().finish(stopped or lifecycle.inputs_cancelled(self))
            if result[0] != "done" and self.rollback_note is None:
                self._rollback()
                self._remove_created()
                result[2]["note"] = self.rollback_note
            return result
        except Exception:
            self.abandon()
            raise
        finally:
            lifecycle.close_inputs(self)

    def _rollback(self):
        """Shared by finish, the copy hook and document close. Consume each backup once."""
        if self.rollback_note is not None:
            return self.rollback_note != PARTIAL
        evidence = self.destination_evidence
        if self.created_id is not None:
            record = (evidence or {}).get(self.created_id["uid"])
            record = record or targets.DestinationWrite(self.created_revisions, False, False)
            if targets.destination_changed(self.created, record):
                bake_maps_held.release(self.created, self.created_id, self.scene)
                self.created_id = None
            self.rollback_note = NEW_REMOVED if self.created_id is not None else NOT_PUBLISHED
        elif self.images and not targets.put_back_written(self.images, self.snapshots, self.reload, evidence):
            self.rollback_note = PARTIAL
        else:
            wrote = evidence and any(record.written for record in evidence.values())
            self.rollback_note = PUT_BACK if wrote else NOT_PUBLISHED
        self.snapshots, self.reload = [], []
        return self.rollback_note != PARTIAL

    def _finish(self, stopped):
        input_refusal = self.input_refusal
        written, refused = targets.destination_results(self.images, self.destination_evidence)
        if stopped or input_refusal or refused or not written or not all(written):
            self._rollback()
            note = self.rollback_note
            self._remove_created()
            if stopped:
                return self._discard("cancelled", "", note)
            if input_refusal or refused:
                status, reason, receipt = self._discard("failed", input_refusal or DESTINATION_CHANGED, note)
                receipt["error_code"] = "STALE_REVISION"
                return status, reason, receipt
            return self._discard("failed", NOT_ALL_BAKED if any(written) else NOT_BAKED, note)
        receipt = {"images": [image.name for image in self.images], "outputs": self._outputs()}
        if self.output is not None:
            receipt = self._publish_folder(receipt)
        self.snapshots, self.reload = [], []
        return "done", "", receipt

    def _outputs(self):
        """What the bake produced, one entry per image or UDIM tile, saving a copy of each into the job's output.

        Every tile of a UDIM image is copied, so the published set loads as one
        image; the tiles the bake wrote carry its ``map``, the others hold what
        they held. Without an output only the written tiles are listed.
        """
        from .action_world import image_id
        if self.output is not None:   # Only a bake with an output saves files, so only it has a folder to check.
            owned_paths.require_writable(self.staging.path)
            self.staging.verify()  # Blender saves by path: it must still reach the folder held.
        entries, taken, bake_type = [], set(), self.request["bake_type"]
        for image in self.images:
            entry = {"image": image_id(image), "name": image.name}
            if not targets.is_tiled(image):
                entry["map"] = bake_type
                if self.output is not None:
                    entry["file"] = targets.copy_name(image, taken)
                    with owned_paths.angelo_writes(self.staging.path):   # A copy into this job's staging.
                        image.save(filepath=str(self.staging.path / entry["file"]), save_copy=True)
                entries.append(entry)
                continue
            baked, files = set(self.tiles[image.name]["baked"]), {}
            if self.output is not None:
                marked, files = targets.tile_copy_names(image, taken)
                with owned_paths.angelo_writes(self.staging.path):
                    image.save(filepath=str(self.staging.path / marked), save_copy=True)
            for tile in image.tiles:
                if tile.number in baked or files:
                    item = dict(entry, tile=tile.number)
                    if tile.number in baked:
                        item["map"] = bake_type
                    if files:
                        item["file"] = files[tile.number]
                    entries.append(item)
        return entries


def _point_caches(scene):
    """The physics caches Bake All Dynamics bakes (hair and keyed particles have none to bake)."""
    caches = []
    for obj in scene.objects:
        for modifier in obj.modifiers:
            system = getattr(modifier, "particle_system", None)
            if system is not None and (system.settings.type == 'HAIR' or system.settings.physics_type == 'KEYED'):
                continue
            cache = getattr(modifier, "point_cache", None) or getattr(system, "point_cache", None)
            if cache is not None:
                caches.append(cache)
    world = scene.rigidbody_world
    if world is not None and world.point_cache is not None:
        caches.append(world.point_cache)
    return caches


class PhysicsBakeRunner(Runner):
    """Bake All Dynamics. Caches already baked are skipped by Blender and kept as they are."""
    job_type = "POINTCACHE"
    staging = None

    def __init__(self, window, request, workspace):
        super().__init__(window, request, workspace)
        self.admit()

    def admit(self):
        caches = _point_caches(self.scene)
        if not caches:
            from .job_fluid import is_domain
            domains = [obj.name for obj in self.scene.objects if is_domain(obj)]
            raise JobRequestError("The scene has no physics or particle caches to bake" + (
                "; a fluid domain (%s) bakes with BAKE_SIMULATION, its target the domain and output a new folder"
                % ", ".join(domains[:4]) if domains else ""), code="VALIDATION")
        self.caches = [cache for cache in caches if not cache.is_baked]
        self.kept = len(caches) - len(self.caches)
        if not self.caches:
            raise JobRequestError("Every physics cache is already baked; delete a bake to bake it again",
                                  code="VALIDATION")
        if not bpy.data.filepath and any(cache.use_disk_cache for cache in self.caches):
            raise JobRequestError("A disk cache needs a saved file; save it first or turn off Disk Cache",
                                  code="VALIDATION")
        # Bake All steps every frame from the earliest cache start to the latest end.
        frames = check_frames(min(cache.frame_start for cache in self.caches),
                              max(cache.frame_end for cache in self.caches), "the physics caches")
        check_work(self.request, 1, 1, 1, frames)

    @property
    def locks_interface(self):
        return True

    def describe(self):
        return {"caches": len(self.caches), "kept": self.kept}

    def _start(self):
        self._invoke(bpy.ops.ptcache.bake_all, bake=True)

    def _free_own(self):
        """Delete the bakes this job made (a stopped bake keeps its partial frames); others are untouched."""
        caches.free_point_caches(self.window, self.caches, self.staging, scene=self.scene, view_layer=self.layer)

    def _finish(self, stopped):
        if stopped:
            self._free_own()
            return "cancelled", "", {"note": n_("Cancelled; the partial bake was removed, so the simulation runs live.")}
        baked = sum(cache.is_baked for cache in self.caches)
        if baked < len(self.caches):
            self._free_own()
            return "failed", n_("Angelo ended the bake before every cache was baked; see its Info log"), {}
        return "done", "", {"caches": baked}


def _simulations(obj):
    """The object's simulation-zone bakes (``(modifier, bake)``) in modifiers shown in the viewport."""
    return [(modifier, bake) for modifier in obj.modifiers if modifier.type == 'NODES' and modifier.show_viewport
            for bake in modifier.bakes
            if bake.node is not None and bake.node.bl_idname == "GeometryNodeSimulationOutput"]


class SimulationBakeRunner(Runner):
    """Bake the target's geometry-nodes simulations: packed into the file, or with an ``output`` to disk there.

    Blender replaces an earlier packed bake when a bake starts. A disk bake goes
    into the job's own folder (``job_bake_caches``), never to a directory stored
    in the scene; the scene is pointed at the published cache only once it is whole.
    """
    job_type = "BAKE_GEOMETRY_NODES"

    def __init__(self, window, request, workspace, target):
        super().__init__(window, request, workspace)
        self.target, self.disk, self.caches = target, self.output is not None, []
        self.admit()

    def admit(self):
        target, scene = self.target, self.scene
        try:
            simulations = _simulations(target)
            if target.library is not None or target.override_library is not None:
                raise JobRequestError("%s is linked from another file; a bake needs an object of this file" % target.name,
                                      code="UNSUPPORTED")
        except ReferenceError:
            raise JobRequestError("The object to bake was removed", code="STALE_REVISION") from None
        if not simulations:
            raise JobRequestError("%s has no geometry-nodes simulation to bake" % target.name, code="VALIDATION")
        ranges = {}
        for modifier, bake in simulations:
            where = bake.bake_target if bake.bake_target != 'INHERIT' else modifier.bake_target
            if where != 'PACKED' and not self.disk:
                raise JobRequestError("%s bakes to disk. Pass output (a workspace folder) to bake its cache there "
                                      "as a job, or set its bake to Pack" % target.name, code="VALIDATION")
            custom = bake.use_custom_simulation_frame_range
            start, end = (bake.frame_start, bake.frame_end) if custom else (scene.frame_start, scene.frame_end)
            frames = check_frames(start, end, "the simulation bake" if custom else "the scene")
            check_work(self.request, 1, 1, 1, frames)
            ranges[bake.bake_id] = (start, end)
        self.count = len(simulations)
        if self.disk:
            caches.blend_relative(self.output.parent)  # A saved file whose folder holds the output, or a refusal.
            self.caches = caches.plan(target, simulations, lambda bake: ranges[bake.bake_id])

    @property
    def locks_interface(self):
        return True

    def describe(self):
        facts = {"objects": [self.target.name], "simulations": self.count}
        if self.disk:
            facts["disk"] = True
        return facts

    def _selection(self):
        return {"selected_objects": [self.target], "active_object": self.target, "object": self.target}

    def _start(self):
        if self.disk:
            self.overrides.apply(caches.settings(self.target, self.caches, self.staging.path))
        self._invoke(bpy.ops.object.simulation_nodes_cache_bake, self._selection(), selected=True)
        if native().progress(self.scene, self.job_type) is None:
            # Blender asks before it replaces bake data it finds on disk. A job's folder is new, so this
            # is not expected; a bake that did not start is never reported as one that ran.
            raise JobStartError("Angelo did not start the bake; see the Info log for its reason")

    def finish(self, stopped):
        if not self.disk:
            return super().finish(stopped)
        self.incomplete, failure = True, None
        try:
            if self.moved is None:
                self.incomplete = bool(caches.missing_frames(self.caches, self.staging.tree()))
            if stopped or self.incomplete:
                caches.forget_partial(self.window, self.target, self.caches, self.staging.path,  # Before the settings.
                                      scene=self.scene, view_layer=self.layer)
        except Exception as error:  # The settings go back whatever happened here; the failure is then reported.
            failure = error
        result = super().finish(stopped)
        if failure is not None:
            raise failure
        return result

    def _finish(self, stopped):
        if not self.disk:
            if stopped:
                if self.scene is not None:
                    with live_target.scene_override(bpy.context, self.window, self.scene, view_layer=self.layer,
                                                    **self._selection()):
                        bpy.ops.object.simulation_nodes_cache_delete(selected=True)
                return "cancelled", "", {"note": n_("Cancelled; the partial bake was deleted, so the simulation runs live.")}
            return "done", "", {"objects": 1}
        if stopped:
            return self._discard("cancelled", "", CACHE_REMOVED)
        if self.incomplete:
            return self._discard("failed", n_("Angelo ended the bake before every frame was cached; see its Info log"),
                                 CACHE_REMOVED)
        self.staging.publish_folder()
        # Before the staging is released: a failure here unpublishes (job_manager), so nothing stays half done.
        caches.point_at(self.target, self.caches, self.staging.published)
        return "done", "", self._published({"objects": 1, "outputs": caches.outputs(self.target, self.caches)})
