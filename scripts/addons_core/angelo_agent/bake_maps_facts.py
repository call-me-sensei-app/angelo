# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture-set job's admission limits, high-to-low reach, and approval and receipt facts.

Contract: doc/angelo/long_jobs.rst, "Texture sets" and "Measured distances".
``reach`` decides, for each target baked from sources, where its rays start and
how far they go: the request's distances, else the scene's bake settings, measured
from the meshes while those are Blender's defaults (``bake_cage``), each target
from its own sources. ``describe`` is the job's admission facts (``Runner.describe``).
Main thread only.
"""

from typing import NamedTuple

from . import bake_cage, bake_maps_nodes
from .bake_maps_spec import FORMATS, MATERIAL_CHANNELS, BakeMapsError, set_files, width_of
from .job_spec import JobRequestError, check_work
from .ui_text import n_

FILES_CHANGED = n_("The texture set's filenames changed since approval. Review the outputs and start the bake again.")
NON_UNIFORM_SCALE = n_("Angelo can't measure how far the bake's rays reach for {target}: its scale differs between "
                       "axes, so no single extrusion fits it. Apply its scale, or set the bake's extrusion and ray "
                       "distance, or a cage, then bake again.")

TOO_MANY_SURFACES = n_("Angelo can't measure how far the bake's rays reach for {target}: too many surfaces lie along "
                       "its rays. Set the bake's extrusion and ray distance, or a cage, then bake again.")
TOO_FINE = n_("Angelo can't measure how far the bake's rays reach for {target}: the distances it needs are too small "
              "for Angelo to tell apart this far from the scene's origin. Move it and its sources nearer the origin, "
              "or set the bake's extrusion and ray distance, or a cage, then bake again.")
REFUSALS = {bake_cage.NON_UNIFORM: NON_UNIFORM_SCALE, bake_cage.UNMEASURABLE: TOO_MANY_SURFACES,
            bake_cage.BELOW_RESOLUTION: TOO_FINE}


def refuse_unmeasured(measured, target):
    """Refuse a high-to-low bake whose distances can't be measured (``bake_cage.uniform_scale``: an unapplied
    non-uniform scale or shear on ``target`` or its parents; or a ray crossing more surfaces than the walk counts),
    never baking with Blender's defaults, which reach no
    source outside it. Its English text is the agent's; the card translates the template (``template``, ``fields``)."""
    template = REFUSALS.get(measured.get("refused")) if measured else None
    if template is not None:
        error = JobRequestError(template.format(target=target.name), code="VALIDATION")
        error.template, error.fields = template, {"target": target.name}
        raise error


def measure(window, target, sources):
    """``(measured distances, the target's uniform scale they were measured at)`` for baking ``sources`` onto
    ``target`` as ``window``'s view layer evaluates them (None: the current context's, a script without a window);
    refused (``refuse_unmeasured``) when they can't be measured."""
    import bpy
    if window is None:
        depsgraph = bpy.context.evaluated_depsgraph_get()
    else:
        with bpy.context.temp_override(window=window):
            depsgraph = bpy.context.evaluated_depsgraph_get()
    from . import bake_cage_host   # mathutils: Blender only.
    measured = bake_cage_host.measure(depsgraph, target, sources)
    refuse_unmeasured(measured, target)
    return measured, bake_cage_host.target_scale(depsgraph, target)


def reach(window, scene, pairs, asked):
    """``[(extrusion, ray distance, measured distances or None, the target's scale they were measured at or None)]``,
    one per ``(target, sources, cage)`` pair."""
    bake = scene.render.bake
    out = []
    for target, found, cage in pairs:
        measured = scale = None
        if found and bake_cage.wanted(asked, cage, bake.cage_extrusion, bake.max_ray_distance):
            # Blender's defaults (0, 0) never reach a source outside the target: measure them (bake_cage).
            measured, scale = measure(window, target, found)
        out.append((*distances(asked, measured, bake), measured, scale))
    return out


def distances(asked, measured, bake):
    """``(extrusion, ray distance)``: the request's (``asked``), else the measured ones (the automatic cage's ray
    distance when it has one), else the scene's bake settings (``bake``)."""
    found = measured if measured and "extrusion" in measured else {}
    if measured and "cage" in measured:   # The automatic cage: its rays reach as far as it measured.
        found = dict(found, ray_distance=measured["cage"]["ray_distance"])
    return (float(asked.get("extrusion", found.get("extrusion", bake.cage_extrusion))),
            float(asked.get("ray_distance", found.get("ray_distance", bake.max_ray_distance))))


def set_reach(plans, distances):
    for plan, (extrusion, ray_distance, measured, scale) in zip(plans, distances):
        plan.extrusion, plan.ray_distance, plan.measured, plan.scale = extrusion, ray_distance, measured, scale


def replan(plan, request, node_bindings):
    """``plan``'s target planned again for ``request`` (a shared set's channels), keeping its reach and stem."""
    from . import bake_maps_plan
    again = bake_maps_plan.plan(plan.target, plan.sources, plan.cage, request, plan.scene_samples,
                                plan.view_layer, node_bindings=node_bindings)
    again.extrusion, again.ray_distance, again.measured, again.scale = (plan.extrusion, plan.ray_distance,
                                                                        plan.measured, plan.scale)
    again.stem = plan.stem
    return again


def check_files(plans, atlas, request, approved):
    """The filenames in target order, checked against the ones planned at first admission."""
    written = [(plan.stem, plan.channels, plan.tiles) for plan in ([atlas] if atlas is not None else plans)]
    try:
        planned = set_files(request["packing"], FORMATS[request.get("format", "PNG")], written,
                            request.get("pack_files", ()))
    except BakeMapsError as error:
        if approved is not None:
            raise JobRequestError(FILES_CHANGED, code="STALE_REVISION") from None
        raise JobRequestError(str(error), code="VALIDATION") from None
    names = tuple(path for _stem, _map, _tile, path in planned)
    if approved is not None and names != approved:
        raise JobRequestError(FILES_CHANGED, code="STALE_REVISION")
    return names


def check_storage(plans, atlas, request, gpu):
    """Check the work limit and return the fitted pipeline's bytes and the host's memory."""
    from . import bake_maps_steps as steps
    from .job_fluid import physical_memory

    width, height = request["resolution"]
    # Blender's selected-to-active bake casts against each source object.
    bakes = sum(steps.passes(step) * max(1, len(plan.tiles)) * max(1, len(plan.sources))
                for plan in plans for step in plan.steps)
    samples = max((step.samples for plan in plans for step in plan.steps), default=1)
    check_work(request, width, height, samples, max(1, bakes))

    memory = physical_memory()
    image_format = request.get("format", "PNG")
    size = width, height
    if atlas is None:
        needed = steps.fit_lights(plans, size, image_format, gpu, memory)
    else:
        atlas.storage = storage = _atlas_storage(atlas, request)
        reserved = storage.resident + storage.merge
        available = max(1, memory - reserved) if memory else None
        bake = max(_fit_atlas_target(plan, size, image_format, gpu, available) for plan in plans)
        needed = max(reserved + bake, storage.resident + storage.growth, storage.writing)
    if memory and needed > memory:
        raise JobRequestError("This texture set needs about %.1f GiB of memory at %dx%d%s (an estimate); this "
                              "computer has %.1f GiB. Ask the person whether to use a smaller resolution or fewer "
                              "UDIM tiles" % (needed / 2 ** 30, width, height,
                                              " per tile" if any(plan.tiles for plan in plans) else "",
                                              memory / 2 ** 30), code="LIMIT_EXCEEDED")
    return needed, memory


class AtlasStorage(NamedTuple):
    resident: int
    merge: int
    growth: int
    writing: int


def _atlas_storage(atlas, request):
    """Resident atlas buffers and the workspace for each phase that uses them."""
    import numpy

    from . import bake_maps_atlas as atlas_module
    from . import bake_maps_write as write

    width, height = atlas.set.size
    tile = width * height
    texels = tile * max(1, len(atlas.tiles))
    mask = tile * numpy.dtype(numpy.bool_).itemsize
    component = numpy.dtype(numpy.float32).itemsize
    index = numpy.dtype(numpy.int64).itemsize
    intp = numpy.dtype(numpy.intp).itemsize
    widths = [atlas.set.widths.get(key, 3) for key in atlas.array_keys]
    selected = tile * component * max(widths, default=0)
    # Atlas.merge keeps core and reached for one target. Its per-tile scratch is a lighting faces mask plus up to
    # three boolean intermediates building take, or faces and take alongside the selected float32 copy and the
    # two intp coordinate arrays from indexing a 3D array with a 2D mask.
    target_tiles = max(max(1, len(plan.tiles)) for plan in atlas.plans)
    put = mask + max(3 * mask, mask + selected + 2 * tile * intp) if widths else mask
    merge = 2 * mask * target_tiles + put

    growth = 0
    if widths:
        # Atlas.result hashes each tile's filled mask through a bytes copy. With a margin, every array key's tiles
        # are grown in turn: each distinct mask's result (two int64 arrays per grown texel, at most a tile) stays
        # cached until the last, beside one grow call's workspace or the copy applying a result (measured:
        # bake_maps_atlas.GROW_TEXEL_BYTES, GROW_APPLY_COMPONENT_BYTES). Counted once, in this phase only.
        growth = mask
        if atlas.set.margin:
            cache = texels * len(widths) * 2 * index
            apply = tile * max(widths) * atlas_module.GROW_APPLY_COMPONENT_BYTES
            growth = cache + max(atlas_module.grow_workspace_bytes(height, width), apply, mask)

    # Match WriteQueue: preparation holds the larger of the float32 sums or finished channels, plus the existing
    # stack and conversion workspace per texel across the union. Encoding holds those channels and one file band.
    sums = texels * component * sum(widths)
    channels = texels * component * sum(width_of(channel) for channel in atlas.channels)
    prepare = max(sums, channels) + texels * write.PREPARE_TEXEL_BYTES
    widest = write.widest_file_bytes({"size": atlas.set.size, "channels": atlas.channels, "request": request})
    return AtlasStorage(atlas.set.bytes_needed(atlas.array_keys), merge, growth, max(prepare, channels + widest))


def _fit_atlas_target(plan, size, image_format, gpu, memory):
    """Fit a target beside its retained masks so its own next step always has room to finish it."""
    from . import bake_maps_steps as steps

    mask_bytes = size[0] * size[1] * max(1, len(plan.tiles))  # One NumPy boolean per texel per step.
    while True:
        count = len(plan.steps)
        available = max(1, memory - mask_bytes * count) if memory else None
        needed = steps.fit_lights([plan], size, image_format, gpu, available) + mask_bytes * len(plan.steps)
        if len(plan.steps) == count or memory is None or needed <= memory:
            return needed


def reached(plan, facts):
    """A high-to-low target's distances (and measured ones) into ``facts``; ``facts`` returned."""
    facts.update(extrusion=float("%.6g" % plan.extrusion), ray_distance=float("%.6g" % plan.ray_distance))
    if plan.cage is not None:
        facts["cage"] = plan.cage.name
    elif plan.measured is not None and "cage" in plan.measured:
        facts["cage"] = "automatic"
    if plan.measured is not None:
        facts["measured_distances"] = bake_cage.shown(plan.measured)
    if "NORMAL" in plan.channels:
        # Blender fills a tangent normal map's missed texels with the opaque neutral normal, so its alpha can't tell
        # a projection miss from a baked texel: nothing here measures that map's coverage (long_jobs.rst, limits).
        facts["normal_coverage"] = NORMAL_COVERAGE
    return facts


NORMAL_COVERAGE = {"measured": False, "reason": "tangent normal misses are filled with the opaque neutral normal"}


def describe(runner):
    """The admission facts of a texture-set job (its approval and its chat card read them)."""
    plans, request = runner.plans, runner.request
    facts = {"engine": "CYCLES", "targets": [plan.target.name for plan in plans],
             "channels": {plan.target.name: list(plan.channels) for plan in plans},
             "bakes": sum(len(plan.steps) for plan in plans), "resolution": list(request["resolution"]),
             "packing": request["packing"], "format": request.get("format", "PNG"),
             "files": len(runner.output_files)}
    if runner.atlas is not None:
        facts.update(runner.atlas.describe())
    tiles = {plan.target.name: plan.tiles for plan in plans if plan.tiles}
    if tiles:
        facts["tiles"] = tiles
    approximated = sorted({name for plan in plans for name in plan.facts.get("approximated", ())})
    if approximated:
        facts["approximated"] = approximated[:8]
    if "pairs" in request:
        facts["pairs"] = [reached(plan, {"target": plan.target.name, "sources": [source.name for source in plan.sources]})
                          for plan in plans]
    elif plans and plans[0].sources:
        plan = plans[0]
        facts.update(target=plan.target.name, sources=[source.name for source in plan.sources])
        reached(plan, facts)
    if runner.material_ids:
        facts["material_ids"] = runner.material_ids
    light = [plan.facts["light_samples"] for plan in plans if "light_samples" in plan.facts]
    if light:   # A lighting map's noise is its samples': the approval shows them (the scene's, unless asked).
        facts["light_samples"] = max(light)
    if runner.node_bindings:
        facts["node_maps"] = bake_maps_nodes.describe(runner.node_bindings)
    if request.get("material") and any(set(plan.channels).intersection(MATERIAL_CHANNELS) for plan in plans):
        facts["material"] = True
    return facts


def receipt_details(runner):
    details = {}
    if runner.atlas is not None:
        details["atlas"] = dict(runner.atlas.facts, file_stem=runner.atlas.stem)
    if runner.material_ids:
        from .bake_maps_names import palette_labels
        details["material_ids"] = palette_labels(runner.material_ids)
    if runner.node_bindings:
        details["node_maps"] = bake_maps_nodes.describe(runner.node_bindings, receipt=True)
    return details
