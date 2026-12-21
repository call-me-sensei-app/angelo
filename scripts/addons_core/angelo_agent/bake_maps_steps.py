# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""One bake of a texture set on Blender's bake job: scratch image, temporary nodes, and pixel read-back.

Contract: doc/angelo/long_jobs.rst, "Texture sets". Each ``bake_maps_plan.Step`` bakes into a scratch float image
(one tile per UDIM tile, ``Angelo Bake <n>``, never saved) pointed to by ``job_bake_targets.TargetNodes``, with
temporary EMIT graphs from ``bake_maps_graph.emit``. Pixels are read one tile at a time and temporary changes are
recorded in ``notes`` (``job_settings``) so a file saved mid-bake is put back by ``restore_notes``. Every bake uses
``SCENE_VALUES``, counts only when written (``wrote``), and fills uncovered texels with ``NEUTRAL``. Main thread only.
"""

import bpy
import numpy

from . import bake_maps_aov as aov, bake_maps_emit as graph, bake_maps_extra as extra
from . import bake_maps_held, bake_maps_pack as pack, bake_maps_scratch as scratch, job_bake_targets as targets, live_target
from .bake_maps_spec import DESTINATION_CHANGED, BakeMapsError  # noqa: F401  (the runner's failure)
from .ui_text import n_

SCRATCH = "Angelo Bake"
hold_scratch, SCRATCH_MARK, SCRATCH_REFS = scratch.hold_scratch, scratch.SCRATCH_MARK, scratch.SCRATCH_REFS
NOTES_KEY = "bake_maps"
# The scene settings every texture-set bake runs with (restored after the job): Cycles, and no film exposure or
# sample clamping, which Cycles applies to an Emit bake's values as to a render's emission (pass.cpp: the emission
# pass uses exposure; clamp direct clips emission seen directly).
# No sample subset either: a subset starting past the bake's samples leaves it none (review r4 M3).
SCENE_VALUES = {"render.engine": "CYCLES", "cycles.film_exposure": 1.0, "cycles.sample_clamp_direct": 0.0,
                "cycles.sample_clamp_indirect": 0.0, "cycles.use_sample_subset": False}
# Bytes one bake holds from its start until its scratch image is freed (``step_bytes``), measured as the process's
# peak footprint above the footprint before it (macOS phys_footprint; Cycles bakes of 512 to 4096 texels a side on
# CPU and Metal, one to six UDIM tiles; emit, packed, normal and from-sources bakes), with about a fifth of
# headroom: per texel of every tile, the float scratch image with Blender's bake pixel and result arrays (measured
# 62), more from sources (their hit pixels, measured 37); per texel of one tile, the Cycles session's buffers
# (measured at most 252 on CPU, 391 on Metal). Read-back runs once the session is freed, inside the same peak.
# The guarded write holds a private copy of every destination after freeing the session. Charge
# the larger of these two phases, including the coverage and projection-hit masks in the write.
# Not counted: a GPU session's path states, a fixed block per session that Cycles sizes against the GPU memory it
# finds free (3.6 to 7.5 GB on a 128 GB Mac with Metal), which lives in the memory the budget leaves
# (``job_bake_maps.MEMORY_SHARE``) as it does for Blender's own bakes.
BAKE_IMAGE_BYTES, BAKE_SOURCE_BYTES = 72, 44
# Each further image of a multi-pass bake (a pass's or the coverage's), per texel of every tile: its float RGBA scratch
# image (16) and its result array (at most 16, four floats), with the same fifth of headroom; the texels' pixel arrays
# (in BAKE_IMAGE_BYTES) are found once for all of them (object.bake's angelo_passes).
BAKE_PASS_BYTES = 38
BAKE_SESSION_BYTES = {False: 300, True: 470}   # On CPU, on a GPU.
WRITE_COPY_BYTES = 16   # The write's private float RGBA copy, per texel of every tile.
ARRAY_BYTES = 4   # A component of an array a bake keeps.
# Neutral values for texels outside every face: a flat tangent normal, no occlusion, opaque.
NEUTRAL = {"NORMAL": (0.5, 0.5, 1.0), "AO": (1.0, 1.0, 1.0), "TRANSPARENCY": (0.0, 0.0, 0.0),
           "WEIGHT": (1.0, 1.0, 1.0), "CURVATURE": (0.5, 0.5, 0.5), "THICKNESS": (1.0, 1.0, 1.0),
           "OBJECT_NORMAL": (0.5, 0.5, 0.5)}
GEOMETRY = "GEOMETRY"
# A step's bake type: a target's lighting maps in one multi-pass bake (``multi_pass``), each map a pass into its own
# image, and a coverage pass (object.bake's COVERAGE) whose image holds 1 at each texel those passes wrote: the bake's
# own texels, projection hits and margin, whatever a map's alpha holds (a lighting map's alpha is opacity).
LIGHTS = "LIGHTS"
NO_LIGHT_TEXEL = n_("The lighting bake wrote no texel: Cycles may have failed to start on this device, or the rays "
                    "reached none of the sources. See the Info log. Nothing was published")
# A high-to-low step whose target is no longer as its distances were measured (bake_cage_host.bake_cage_for): another
# scale, shape or place. A fixed sentence the card shows translated; admitting the bake again measures it again (or
# says why it can't).
TARGET_CHANGED = n_("The target changed after Angelo measured how far the bake's rays reach (its scale, shape or "
                    "place). Nothing was published. Bake again to measure it again")


def target_changed():
    """``TARGET_CHANGED`` as a request refusal with its template: a first step's is a start refusal the manager keeps
    (and the card translates); a later step's is the set's failure, said by its text."""
    from .job_spec import JobRequestError
    error = JobRequestError(TARGET_CHANGED, code="STALE_REVISION")
    error.template, error.fields = TARGET_CHANGED, {}
    return error
# Components a step's key keeps.
WIDTHS = {"METALLIC": 1, "ROUGHNESS": 1, "TRANSPARENCY": 1, "WEIGHT": 1, "HEIGHT": 1, "AO": 1, "CURVATURE": 1,
          "THICKNESS": 1, "COVERAGE": 1}


def new_notes():
    return {"graphs": [], "nodes": [], "images": [], "objects": [], "held": []}


def restore_notes(notes, scene=None, *, recover=True):
    return _restore_notes(notes, scene, recover=recover, defer_ids=False)[0]


def restore_copy_notes(notes, scene):
    """Restore copy-visible data and keep only IDs a main-loop callback must retire."""
    return _restore_notes(notes, scene, recover=False, defer_ids=True)


def _restore_notes(notes, scene, *, recover, defer_ids):
    """Restore a step and keep the entries whose ownership or cleanup remains unresolved."""
    pending = new_notes()
    if not isinstance(notes, dict) or any(key in notes and not isinstance(notes[key], (tuple, list)) for key in pending):
        return notes, False
    pending.update({key: value for key, value in notes.items() if key not in pending})
    pending["nodes"] = targets.restore(notes.get("nodes") or [], scene, recover=recover)
    clean = not pending["nodes"]
    for record in reversed(notes.get("graphs") or []):
        try:
            if defer_ids:
                remaining = graph.restore(dict(record, groups=[]), scene, recover=False)
                groups = record["groups"]
                for identity in groups:
                    group = bake_maps_held.resolve("node_groups", identity, scene)
                    clean &= bake_maps_held.release(group, identity, scene)
                clean &= remaining is None
                if groups:
                    remaining = dict(remaining or dict(record, material=None), groups=groups)
            else:
                remaining = graph.restore(record, scene, recover=recover)
        except (AttributeError, KeyError, TypeError, ReferenceError, RuntimeError):
            remaining = record
            clean = False
        if remaining is not None:
            pending["graphs"].append(remaining)
    pending["graphs"].reverse()
    pending["images"] = scratch.remove_scratch(notes, scene, recover=recover, defer_ids=defer_ids)
    if defer_ids:
        clean &= scratch.references_released(notes, scene)
    held = {token for token in notes.get("held", ()) if isinstance(token, str)}
    pending["held"] = [record[1] for record in pending["images"]
                       if isinstance(record, (tuple, list)) and len(record) > 1
                       and isinstance(record[1], str) and record[1] in held]
    for record in notes.get("objects") or []:
        try:
            if defer_ids:
                cage = bake_maps_held.resolve("objects", record["object"], scene)
                if cage is not None:
                    for collection in tuple(cage.users_collection):
                        collection.objects.unlink(cage)
                for kind, key in (("objects", "object"), ("meshes", "mesh")):
                    identity = record[key]
                    block = bake_maps_held.resolve(kind, identity, scene)
                    clean &= bake_maps_held.release(block, identity, scene)
                remaining = record
            else:
                remaining = bake_maps_held.remove_cage(record, scene, recover=recover)
        except (AttributeError, KeyError, TypeError, ReferenceError, RuntimeError):
            remaining = record
            clean = False
        if remaining is not None:
            pending["objects"].append(remaining)
    notes.update(pending)
    return (pending if any(pending.values()) else None), clean


def _width(key):
    """Components a step's key keeps: ``WIDTHS``', a lighting or node map's own, else 3."""
    return extra.width(key) if extra.is_extra(key) else WIDTHS.get(key, 3)


def _neutral(key):
    return extra.neutral(key) if extra.is_extra(key) else NEUTRAL.get(key, (0.0, 0.0, 0.0))


def _kept(step):
    """Components a step's read-back keeps per texel (a lighting step's coverage counted as one, until its read)."""
    if getattr(step, "bundle", ()):
        return aov.bundle_kept(step, _kept)
    if step.bake_type == LIGHTS:
        return sum(_width(key) for key in step.key) + 2   # And the coverage and hits masks.
    if isinstance(step.emits, tuple) and step.emits[0] == GEOMETRY:
        return 4
    return 3 if isinstance(step.key, tuple) else _width(step.key)


def passes(step):
    """Cycles passes one step samples: a multi-pass step's maps, else 1."""
    if getattr(step, "bundle", ()):
        return aov.bundle_passes(step)
    return len(step.key) if step.bake_type == LIGHTS else 1


def step_bytes(plan, step, size, gpu=False):
    """Bytes one bake holds from its start until its scratch image is freed: Blender's bake (the image, its pixel
    arrays, the Cycles session on the CPU or a ``gpu``) and the arrays read back."""
    tile = size[0] * size[1]
    texels = tile * max(1, len(getattr(plan, "dirty_tiles", None) or plan.tiles))
    # A multi-pass step holds an image and a result per pass and for its coverage beside one texel setup (the first
    # image's share) and one session.
    further = passes(step) - 1 + (2 if step.bake_type == LIGHTS else 0)   # The coverage and hits images.
    image = (BAKE_IMAGE_BYTES + BAKE_PASS_BYTES * further + (BAKE_SOURCE_BYTES if step.from_sources else 0)
             + ARRAY_BYTES * _kept(step))
    return texels * image + max(tile * BAKE_SESSION_BYTES[bool(gpu)], texels * WRITE_COPY_BYTES * (1 + further))


def on_gpu(scene):
    """Whether the scene's Cycles bakes run on a GPU (its device and a GPU backend chosen in the preferences)."""
    if getattr(getattr(scene, "cycles", None), "device", "CPU") != 'GPU':
        return False
    addon = bpy.context.preferences.addons.get("cycles")
    return addon is not None and getattr(addon.preferences, "compute_device_type", "NONE") not in ("NONE", "")


def memory_needed(plans, size, image_format="PNG", gpu=False):
    """Bytes the largest target needs at its peak when nothing else runs, as the writing queue runs it alone: each
    bake beside the arrays its target's earlier bakes kept, then those arrays while they are made into channels
    (``bake_maps_write.prepare_bytes``), then the channels while the widest file is written."""
    from . import bake_maps_write as write
    from .bake_maps_spec import files, width_of
    peak = 0
    for plan in plans:
        texels = size[0] * size[1] * max(1, len(plan.tiles))
        held = 0
        for step in plan.steps:
            peak = max(peak, held + step_bytes(plan, step, size, gpu))
            held += texels * ARRAY_BYTES * _kept(step)
        channels = texels * ARRAY_BYTES * sum(width_of(channel) for channel in plan.channels)
        peak = max(peak, max(held, channels) + texels * write.PREPARE_TEXEL_BYTES)
        widest = max([len(slots) for _name, slots, _colour in files("SEPARATE", plan.channels)] + [4])
        peak = max(peak, channels + write.band_bytes(size[0], size[1], widest, image_format))
    return peak


def fit_lights(plans, size, image_format="PNG", gpu=False, memory=None):
    """``memory_needed`` once each multi-pass or multi-AOV step fits under ``memory`` (bytes; None: unknown)."""
    return aov.fit_batches(plans, size, image_format, gpu, memory, memory_needed, LIGHTS)


def scratch_image(size, tiles, *, records=None):
    """A float, non-colour image for one bake: ``size`` pixels a side pair, with ``tiles`` (or none)."""
    width, height = size
    image = bpy.data.images.new(SCRATCH, width, height, alpha=True, float_buffer=True, is_data=True,
                                tiled=bool(tiles))
    try:
        # A texel counts as baked only where the bake wrote its alpha.
        image.generated_color = (0.0, 0.0, 0.0, 0.0)
        if tiles:
            tiles = [int(number) for number in tiles]
            # tile_add needs the buffer of tile 1001, which stays until the requested tiles exist.
            len(image.pixels)
            with bpy.context.temp_override(edit_image=image):
                for number in tiles:
                    if number != 1001:
                        bpy.ops.image.tile_add(number=number, count=1, fill=True, generated_type='BLANK', width=width,
                                               height=height, float=True, alpha=True, color=(0.0, 0.0, 0.0, 0.0))
            if 1001 not in tiles:
                image.tiles.remove(image.tiles[0])
            if [tile.number for tile in image.tiles] != list(tiles):
                raise RuntimeError("Angelo could not make the UDIM tiles of %s" % image.name)
        if records is not None:
            records.append(scratch.scratch_record(image))
    except BaseException:
        bpy.data.images.remove(image)
        raise
    return image


def multi_pass():
    """Whether this build's ``object.bake`` takes ``angelo_passes``: several passes, each into its own image, in one
    Cycles session (the scene synced and kernels loaded once, then only what a pass changes updated; long_jobs.rst,
    "Lighting maps")."""
    return "angelo_passes" in bpy.ops.object.bake.get_rna_type().properties


def quiet():
    """``object.bake``'s ``angelo_quiet`` when this build has it: the job's card and top bar item show its progress
    and outcome, so Blender's own status bar progress and "saved to internal image" report stay out (WM_JOB_QUIET)."""
    return {"angelo_quiet": True} if "angelo_quiet" in bpy.ops.object.bake.get_rna_type().properties else {}

class StepRun:
    """A step's Blender-side state from ``prepare`` to ``read`` and ``undo``."""

    window = live_target.WindowAttribute()   # Held by identity: a load or a closed window never leaves it freed.
    scene = live_target.SceneAttribute()

    def __init__(self, plan, step, size, notes, request_samples=None, window=None, *, scene=None):
        self.plan, self.step, self.size, self.notes = plan, step, size, notes
        # The job's window: a timer's context is Blender's first window, which may show another scene or view layer
        # (2.2.0 bake review, S2: the cage was linked there and the bake could not find it). None: the context's.
        self.window, self.windowed = window, window is not None
        self.scene = scene if scene is not None else (window.scene if window is not None else bpy.context.scene)
        self.request_samples = request_samples   # The request's samples: AO's ray count when given.
        self.image, self.cage, self._margin = None, None, 0
        self.images = []   # A multi-pass step's image per lighting map, the first being ``image``.
        self.cover_image = None   # A multi-pass step's coverage image (LIGHTS).
        self.hits_image = None   # Its coverage without the margin: the texels whose rays hit (LIGHTS).
        self.hits = []   # After ``read``: [(tile, bool array)] those texels (a shared set's face priority).
        self.masks = []   # After ``read``: [(tile, bool array)] the texels the bake wrote (a shared set merges by them).

    def prepare(self):
        """Make the scratch image, point the target's materials at it and add the step's graph (recorded first)."""
        images = self.notes["images"]
        active_tiles = getattr(self.plan, "dirty_tiles", None) or self.plan.tiles
        self.image = scratch_image(self.size, active_tiles, records=images)
        self.images = [self.image]
        if self.step.bake_type == LIGHTS:   # Each further map's own image, and the coverage's, of the same tiles.
            for _key in self.step.key[1:]:
                self.images.append(scratch_image(self.size, active_tiles, records=images))
            self.cover_image = scratch_image(self.size, active_tiles, records=images)
            self.hits_image = scratch_image(self.size, active_tiles, records=images)
        elif getattr(self.step, "bundle", ()):
            aov.prepare_bundle_images(self, scratch_image)
        node_set = targets.TargetNodes(self.plan.target, self.image, self.plan.destinations)
        self.notes["nodes"] = node_set.records   # The same list: apply() appends as it goes.
        scene = self.scene
        node_set.apply(scene)
        plan = self.plan
        if self.step.from_sources and plan.measured is not None:
            self._still_measured(plan)
        if getattr(self.step, "bundle", ()):
            from .bake_maps_plan import ao_settings
            aov.prepare_bundle(self, ao_settings(scene, self.request_samples, self.step.samples))
            node_set.activate()
        elif self.step.bake_type == "EMIT":
            from .bake_maps_plan import ao_settings
            ao = ao_settings(scene, self.request_samples, self.step.samples)
            for material in self.plan.step_materials(self.step):
                record = graph.new_record(material, scene)
                self.notes["graphs"].append(record)
                graph.emit(material, self.step.emits, record, ao, self.plan.mesh, scene=scene)
            node_set.activate()   # Adding graphs can move the active image node.

    def _still_measured(self, plan):
        """Target measurement check and automatic cage creation (else ``TARGET_CHANGED``)."""
        from . import bake_cage_host
        with self._context():
            depsgraph = bpy.context.evaluated_depsgraph_get()
            try:
                cage = bake_cage_host.bake_cage_for(
                    depsgraph, plan.target, plan.sources, plan.measured, plan.scale,
                    scene=self.scene, records=self.notes["objects"] if plan.cage is None else None,
                )
            except bake_cage_host.Changed:
                raise target_changed() from None
        if plan.cage is None and cage is not None:
            self.cage = cage

    def _context(self):
        """The job's window as the context (nested scene/view_layer override), or the context as it is without one."""
        import contextlib
        if not self.windowed:
            return contextlib.nullcontext()
        return live_target.scene_override(bpy.context, self._window(), self.scene, view_layer=self.plan.view_layer)

    def _window(self):
        """The job's window while it exists; once it closed (or a load replaced it), ``live_target.Gone``: never
        another window's scene in its place."""
        return live_target.require(lambda: self.window, "The bake's window closed.")

    def operator_properties(self, request, margin):
        """``object.bake`` properties: everything the job's own, nothing read from the bake panel."""
        sources = self.step.from_sources
        if self.step.key == graph.COVERAGE:   # Only the faces' own texels (bake_maps_atlas).
            margin = 0
        self._margin = int(margin)
        bake_type = extra.parse(self.step.key[0])[1] if self.step.bake_type == LIGHTS else self.step.bake_type
        properties = {"type": bake_type, "use_clear": True, "target": 'IMAGE_TEXTURES',
                      "save_mode": 'INTERNAL', "margin": margin, "margin_type": 'ADJACENT_FACES',
                      "use_selected_to_active": sources, **quiet()}
        if (getattr(self.plan, "dirty_tiles", None) and
                "angelo_tiles" in bpy.ops.object.bake.get_rna_type().properties):
            properties["angelo_tiles"] = " ".join(str(int(t)) for t in self.plan.dirty_tiles)
        if self.step.bake_type == "NORMAL":
            space = 'OBJECT' if self.step.key == "OBJECT_NORMAL" else 'TANGENT'
            properties.update(normal_space=space, normal_r='POS_X', normal_g='POS_Y', normal_b='POS_Z')
        if self.step.bake_type == LIGHTS:   # Every map with its own passes and image, in one session.
            # The map's own passes, never the bake panel's (object.bake reads the scene's when this is unset).
            properties["pass_filter"] = extra.pass_filter(self.step.key[0])
            properties["angelo_passes"] = "\n".join(
                ["%s\t%s\t%s" % (extra.parse(key)[1], "+".join(sorted(extra.pass_filter(key))), image.name)
                 for key, image in zip(self.step.key, self.images)]
                + ["COVERAGE\t\t%s" % self.cover_image.name, "COVERAGE\tHITS\t%s" % self.hits_image.name])
        elif getattr(self.step, "bundle", ()):
            properties["angelo_passes"] = aov.passes_spec(self)
        # Every step owns its destination. Emit/bundled steps use the same admitted shading materials across the set.
        properties["angelo_image"] = str(self.image.session_uid)
        if self.step.bake_type == "EMIT" or getattr(self.step, "bundle", ()):
            # Only reached slots may shade. Atlas targets without the requested material keep their zero fill.
            properties["angelo_materials"] = " ".join(str(material.session_uid)
                                                       for material in self.plan.step_materials(self.step))
        if sources:
            cage = self.plan.cage or self.cage
            properties.update(use_cage=cage is not None, cage_object=cage.name if cage else "",
                              cage_extrusion=self.plan.extrusion, max_ray_distance=self.plan.ray_distance)
        return properties

    def objects(self):
        target = self.plan.target
        return [*self.plan.sources, target] if self.step.from_sources else [target]

    def wrote(self):
        """Whether the bake wrote the scratch image. Blender reports a bake it refused inside its job (an object it
        could not bake, a device that failed) as complete too; only a written image marks itself changed. A result it
        refused because an image changed while it baked (``stale``) is never written, whatever the image's changed
        state says (the person's paint or resize set it): checked first, so no reader takes their pixels."""
        if self.stale(read=False):
            return False
        if (evidence := getattr(self, "destination_evidence", None)) is not None:
            images = [*self.images, *filter(None, (self.cover_image, self.hits_image))]
            written, _changed = targets.destination_results(images, evidence)
            return bool(written) and all(written)
        try:
            if self.step.bake_type == LIGHTS or getattr(self.step, "bundle", ()):
                # The multi-pass bake's own outcome (object.bake marks its first image complete when every pass was
                # baked and written): a partial write (a Stop or deadline while writing) changes images too.
                return self.image.get("angelo_bake_complete") == 1
            images = self.images + ([self.cover_image] if self.cover_image is not None else [])
            return bool(images) and all(image.is_dirty for image in images)
        except (AttributeError, ReferenceError):
            return False

    def stale(self, read=True):
        """Whether object.bake refused a write of this step's bake because an image changed or was removed while it
        sampled: the run's scene carries ``angelo_bake_stale`` (object_bake_api.cc, cleared at each bake's start, so
        it outlives a removed image and never stands for an earlier run); ``read``: the mark is removed."""
        if (evidence := getattr(self, "destination_evidence", None)) is not None:
            images = [*self.images, *filter(None, (self.cover_image, self.hits_image))]
            return targets.destination_results(images, evidence)[1]
        try:
            scene = self.scene
            return bool((scene.pop if read else scene.get)("angelo_bake_stale", None))   # The refused images' UIDs.
        except Exception:   # noqa: BLE001 - no scene or window left to tell: never taken as written either.
            return False

    def read(self):
        """``{key: [(tile, array)]}``: each tile's pixels per sum the bake held, ``(h, w, k)`` float32, uncovered
        texels neutral. A packed bake gives each of its keys one component; a multi-pass bake each map its image."""
        if self.step.bake_type == LIGHTS:
            cover = self._read_cover()
            return {key: self._read_image(image, key, _width(key), masks=False, cover=cover)
                    for key, image in zip(self.step.key, self.images)}
        if getattr(self.step, "bundle", ()):
            return aov.read_bundle(self, _width)
        key = self.step.key
        # A position or normal for a high-to-low height keeps its coverage (alpha) and is never filled.
        geometry = isinstance(self.step.emits, tuple) and self.step.emits[0] == "GEOMETRY"
        packed = isinstance(key, tuple)
        width = 4 if geometry else 3 if packed else _width(key)
        tiles = self._read_image(self.image, key, width, geometry=geometry, packed=packed)
        if packed:
            return {part: [(number, values[..., index:index + 1]) for number, values in tiles]
                    for index, part in enumerate(key)}
        return {key: tiles}

    def _read_cover(self):
        """The texels this lighting step's bake wrote, per tile in order (its coverage pass: 1 where written, margin
        included), recorded as the step's masks (a shared set merges by them). Never a map's alpha: a lighting map's
        alpha is the surface's opacity (a translucent emitter bakes colour under a low alpha)."""
        tiles = self._read_image(self.cover_image, "COVERAGE", 1, geometry=True, masks=False)
        # Above 0, not a half: the margin around the faces is filled from written texels only (adjacent faces,
        # then extended), so a texel derived from at least one hit holds a fraction and one derived from misses alone
        # stays exactly 0; a half would drop margin texels sampled across a tile's corner (review r3 M1).
        cover = [values[..., 0] > 0.0 for _number, values in tiles]
        self.masks.extend((number, mask) for (number, _values), mask in zip(tiles, cover))
        # The hits before any margin (exactly 0 or 1): in high to low the margin also fills texels whose rays
        # missed next to hits, so a shared set gives a target's faces priority only by these (review r4 M1).
        hit_tiles = self._read_image(self.hits_image, "COVERAGE", 1, geometry=True, masks=False)
        self.hits = [(number, values[..., 0] >= 0.5) for number, values in hit_tiles]
        if not any(mask.any() for mask in cover):
            # Blender reports some failed bakes as finished with untouched images (cycles-bake-noise, 11-26), and rays
            # that reach no source leave nothing to publish.
            # A fixed sentence: the card shows it translated (review r3 S7); the job names its targets.
            raise BakeMapsError(NO_LIGHT_TEXEL, code="INTERNAL_ERROR")
        return cover

    def _read_image(self, image, key, width, geometry=False, packed=False, masks=True, cover=None):
        """One scratch image's tiles ``[(tile, (h, w, width) array)]``; removes each tile once read."""
        if packed:
            neutral = numpy.asarray([NEUTRAL.get(part, (0.0,))[0] for part in key] + [0.0] * (3 - len(key)),
                                    dtype=numpy.float32)
        else:
            neutral = numpy.asarray(_neutral(key)[:min(width, 3)], dtype=numpy.float32)
        tiles, written = [], []
        while True:
            number = image.tiles[0].number if self.plan.tiles else None
            height, row = image.size[1], image.size[0]
            pixels = numpy.empty(len(image.pixels), dtype=numpy.float32)
            image.pixels.foreach_get(pixels)
            pixels = pixels.reshape(height, row, 4)
            values = pixels[..., :width].copy()
            wrote = cover[len(tiles)] if cover is not None else pixels[..., 3] >= 0.5
            if not geometry:
                values[~wrote] = neutral
                if cover is None and self.step.from_sources and self._margin > 0 and wrote.any():
                    pack.fill_missed_texels(values, wrote, min(self._margin, 32), backface_normal=(key == "NORMAL"), neutral=neutral)
            tiles.append((number, values))
            written.append(wrote)
            if masks:
                self.masks.append((number, wrote))
            if not self.plan.tiles or len(image.tiles) == 1:
                break
            image.tiles.remove(image.tiles[0])   # The next tile becomes the first, which Python reads.
        if not geometry and cover is None and not any(wrote.any() for wrote in written):
            # Blender reports some failed bakes as finished with an untouched image: Cycles' GPU kernels that did
            # not load (cycles-bake-noise, 11-26). Blank maps are never published as a texture set.
            raise BakeMapsError("Blender's bake of %s wrote no texel: Cycles may have failed to start on this "
                                "device, or the rays reached none of its sources; see the Info log. Nothing was "
                                "published" % self.plan.target.name, code="INTERNAL_ERROR")
        return tiles

    def undo(self):
        """Remove what ``prepare`` added: the graphs, the image nodes, the scratch image."""
        pending = restore_notes(self.notes, self.scene, recover=False)
        self.image, self.images, self.cage, self.cover_image = None, [], None, None
        self.hits_image = None
        return pending
