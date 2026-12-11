# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Synchronous headless and scriptable execution for ``bpy.ops.angelo.bake_maps``.

In interactive GUI mode with no script arguments, ``ANGELO_OT_bake_maps`` opens the interactive
``BakeMapsCard``. In ``--background`` mode, or whenever script parameters (``output``, ``run_now``,
``resolution``, ``packing``, ``maps``, etc.) are passed, this module executes the full ``BAKE_MAPS``
pipeline synchronously on ``bpy.ops.object.bake('EXEC_DEFAULT', ...)``, restores all scene and
material state unconditionally, writes the texture set (or packs baked images into the file when
``output`` is empty in headless mode), and returns ``{'CANCELLED'}`` with an explicit error report
if anything fails or no mesh is selected.
"""

from pathlib import Path

import bpy
from bpy.props import BoolProperty, EnumProperty, FloatProperty, IntProperty, StringProperty

from . import (
    bake_maps_atlas,
    bake_maps_facts,
    bake_maps_material,
    bake_maps_plan,
    bake_maps_steps as steps,
    bake_maps_write,
    job_bake_targets as targets,
    owned_paths,
    private_roots,
)
from .bake_maps_extra import LIGHT_MAPS
from .ui_text import plural_, rpt_
from .bake_maps_spec import CHANNELS, DEFAULT_MARGIN, FORMATS, BakeMapsError, stems
from .job_spec import JobRequestError, check_resolution, check_samples

_PACKING_ITEMS = (
    ("GLTF", "glTF (ORM)", "BaseColor, OcclusionRoughnessMetallic, and Normal"),
    ("UNITY", "Unity (MaskMap)", "BaseMap, MaskMap, and Normal"),
    ("UNREAL", "Unreal (ORM, DirectX)", "BaseColor, ORM, and DirectX Normal"),
    ("SEPARATE", "Separate Maps", "One image file per baked PBR channel"),
)
_FORMAT_ITEMS = (
    ("PNG", "PNG", "PNG image files"),
    ("OPEN_EXR", "OpenEXR", "OpenEXR floating-point image files"),
)
_DEPTH_ITEMS = (
    ("AUTO", "Auto", "Automatic bit depth per map"),
    ("8", "8-bit", "8-bit integer"),
    ("16", "16-bit", "16-bit integer / half-float"),
    ("32", "32-bit", "32-bit float (OpenEXR)"),
)
_SCRIPT_TRIGGER_PROPS = (
    "output", "resolution", "resolution_y", "packing", "maps", "format", "depth", "samples", "margin",
    "use_selected_to_active", "cage_object", "extrusion", "ray_distance", "create_material",
    "assign_material", "atlas", "run_now",
)


class BakeMapsProps:
    """RNA properties shared by ``ANGELO_OT_bake_maps`` for headless and scripted runs."""

    output: StringProperty(
        name="Output Folder", default="", subtype='DIR_PATH', options={'SKIP_SAVE'},
        description="Folder to write baked map files (empty in headless mode packs baked images internally)",
    )
    resolution: IntProperty(
        name="Resolution", default=1024, min=16, max=16384, options={'SKIP_SAVE'},
        description="Texture width in pixels (and height when Resolution Y is 0)",
    )
    resolution_y: IntProperty(
        name="Resolution Y", default=0, min=0, max=16384, options={'SKIP_SAVE'},
        description="Optional texture height in pixels (0 uses Resolution)",
    )
    packing: EnumProperty(
        name="Packing", items=_PACKING_ITEMS, default="GLTF", options={'SKIP_SAVE'},
        description="Channel packing preset for the exported texture set",
    )
    maps: StringProperty(
        name="Maps", default="", options={'SKIP_SAVE'},
        description="Comma-separated map names (empty auto-detects every map used by the materials)",
    )
    format: EnumProperty(
        name="Format", items=_FORMAT_ITEMS, default="PNG", options={'SKIP_SAVE'},
        description="Image file format for baked maps",
    )
    depth: EnumProperty(
        name="Depth", items=_DEPTH_ITEMS, default="AUTO", options={'SKIP_SAVE'},
        description="Bit depth per channel (AUTO selects per map)",
    )
    samples: IntProperty(
        name="Samples", default=0, min=0, max=4096, options={'SKIP_SAVE'},
        description="Cycles bake sample count (0 uses automatic defaults)",
    )
    margin: IntProperty(
        name="Margin", default=DEFAULT_MARGIN, min=0, max=512, options={'SKIP_SAVE'},
        description="UV island margin dilation in pixels",
    )
    use_selected_to_active: BoolProperty(
        name="Selected to Active", default=False, options={'SKIP_SAVE'},
        description="Bake other selected meshes onto the active mesh (high-to-low)",
    )
    cage_object: StringProperty(
        name="Cage Object", default="", options={'SKIP_SAVE'},
        description="Optional cage mesh object name for Selected to Active",
    )
    extrusion: FloatProperty(
        name="Extrusion", default=-1.0, min=-1.0, options={'SKIP_SAVE'},
        description="Ray cage extrusion (-1 measures automatically)",
    )
    ray_distance: FloatProperty(
        name="Max Ray Distance", default=-1.0, min=-1.0, options={'SKIP_SAVE'},
        description="Maximum ray distance (-1 measures automatically)",
    )
    create_material: BoolProperty(
        name="Create Material", default=True, options={'SKIP_SAVE'},
        description="Create a Principled baked material wired to the baked maps",
    )
    assign_material: BoolProperty(
        name="Assign Material", default=False, options={'SKIP_SAVE'},
        description="Replace each target mesh's materials with the newly created baked material",
    )
    atlas: BoolProperty(
        name="Shared Atlas", default=False, options={'SKIP_SAVE'},
        description="Bake all selected targets into one shared texture set",
    )
    run_now: BoolProperty(
        name="Run Synchronously", default=False, options={'SKIP_SAVE'},
        description="Run synchronously without opening the interactive Bake Maps card",
    )


def attach_props(cls):
    """Copy RNA property annotations from ``BakeMapsProps`` onto ``cls`` without multiple inheritance
    (avoids metaclass conflicts when host tests import ``bake_maps_card`` with a mocked ``Operator``)."""
    annotations = dict(getattr(cls, "__annotations__", {}))
    annotations.update(BakeMapsProps.__annotations__)
    cls.__annotations__ = annotations
    return cls


def wants_headless(operator, *, background=None) -> bool:
    """Return True when ``angelo.bake_maps`` should execute synchronously rather than opening the GUI card."""
    is_bg = bpy.app.background if background is None else bool(background)
    if is_bg or getattr(operator, "run_now", False):
        return True
    if getattr(operator, "output", "").strip():
        return True
    props = getattr(operator, "properties", None)
    return props is not None and any(props.is_property_set(name) for name in _SCRIPT_TRIGGER_PROPS)


def _parse_maps(maps_text: str):
    if not maps_text or not maps_text.strip():
        return None
    allowed = set(CHANNELS) | set(LIGHT_MAPS)
    parsed = []
    for raw in maps_text.split(","):
        token = raw.strip().upper()
        if not token:
            continue
        if token not in allowed:
            raise JobRequestError(
                "Unknown bake map '%s'; expected one of: %s" % (token, ", ".join(sorted(allowed))),
                code="VALIDATION",
            )
        if token not in parsed:
            parsed.append(token)
    if not parsed:
        raise JobRequestError("Maps list is empty", code="VALIDATION")
    return parsed


def _resolve_pairs(context, use_selected_to_active: bool, cage_object_name: str):
    selected = [obj for obj in context.selected_objects if obj.type == 'MESH']
    active = context.active_object if context.active_object and context.active_object.type == 'MESH' else None
    if not selected:
        if active is not None:
            selected = [active]
        else:
            raise JobRequestError("Select at least one mesh object to bake", code="VALIDATION")

    if use_selected_to_active:
        target = active if active in selected else selected[-1]
        sources = [obj for obj in selected if obj != target]
        if not sources:
            raise JobRequestError(
                "Selected to Active requires at least one source mesh besides the active target",
                code="VALIDATION",
            )
        cage = None
        if cage_object_name:
            cage = bpy.data.objects.get(cage_object_name)
            if cage is None or cage.type != 'MESH':
                raise JobRequestError(
                    "Cage object '%s' was not found or is not a mesh" % cage_object_name,
                    code="VALIDATION",
                )
        return [(target, sources, cage)]
    return [(obj, [], None) for obj in selected]


def _save_scene_state(scene):
    return {
        "engine": scene.render.engine,
        "film_exposure": scene.cycles.film_exposure,
        "sample_clamp_direct": scene.cycles.sample_clamp_direct,
        "sample_clamp_indirect": scene.cycles.sample_clamp_indirect,
        "use_sample_subset": scene.cycles.use_sample_subset,
        "samples": scene.cycles.samples,
    }


def _restore_scene_state(scene, saved):
    scene.render.engine = saved["engine"]
    scene.cycles.film_exposure = saved["film_exposure"]
    scene.cycles.sample_clamp_direct = saved["sample_clamp_direct"]
    scene.cycles.sample_clamp_indirect = saved["sample_clamp_indirect"]
    scene.cycles.use_sample_subset = saved["use_sample_subset"]
    scene.cycles.samples = saved["samples"]


def _apply_bake_scene_values(scene):
    scene.render.engine = steps.SCENE_VALUES["render.engine"]
    scene.cycles.film_exposure = steps.SCENE_VALUES["cycles.film_exposure"]
    scene.cycles.sample_clamp_direct = steps.SCENE_VALUES["cycles.sample_clamp_direct"]
    scene.cycles.sample_clamp_indirect = steps.SCENE_VALUES["cycles.sample_clamp_indirect"]
    scene.cycles.use_sample_subset = steps.SCENE_VALUES["cycles.use_sample_subset"]


def _pack_material_images(material):
    if material is None or material.node_tree is None:
        return
    packed_ids = set()
    for node in material.node_tree.nodes:
        if node.type != 'TEX_IMAGE' or node.image is None:
            continue
        img = node.image
        if img.as_pointer() not in packed_ids:
            packed_ids.add(img.as_pointer())
            if img.packed_file is None:
                img.pack()


def _assign_material(target, material):
    target.data.materials.clear()
    target.data.materials.append(material)


def _active_uv_name(target):
    uv_layers = getattr(target.data, "uv_layers", None)
    if not uv_layers:
        return None
    active = next((layer for layer in uv_layers if layer.active_render), None) or uv_layers.active
    return active.name if active is not None else None


def _run_plan_steps(context, scene, view_layer, plan, request, margin, *, collect_masks=False):
    sums, masks = {}, {}
    notes = steps.new_notes()
    size = tuple(request["resolution"])
    request_samples = request.get("samples")
    try:
        for step in plan.steps:
            scene.cycles.samples = step.samples
            run = steps.StepRun(plan, step, size, notes, request_samples, window=None, scene=scene)
            try:
                run.prepare()
                props = run.operator_properties(request, margin)
                objects = run.objects()
                target = plan.target
                with context.temp_override(
                    scene=scene, view_layer=view_layer, active_object=target, object=target,
                    selected_objects=objects, selected_editable_objects=objects,
                ):
                    result = bpy.ops.object.bake('EXEC_DEFAULT', **props)
                if 'FINISHED' not in result or not run.wrote():
                    raise BakeMapsError(
                        "Bake step %s for '%s' did not finish cleanly (result=%s)"
                        % (step.key, target.name, result),
                        code="INTERNAL_ERROR",
                    )
                arrays = run.read()
                sums.update(arrays)
                if collect_masks and arrays:
                    masks.update(dict.fromkeys(arrays, run.masks))
                    if getattr(run, "hits", None):
                        masks.update(dict.fromkeys(((bake_maps_atlas.HITS, k) for k in arrays), run.hits))
            finally:
                run.undo()
    finally:
        steps.restore_notes(notes, scene, recover=False)
    if not collect_masks:
        sums.update(plan.constants)
    return sums, masks


def bake_headless(
    context, *, output: str = "", resolution: int = 1024, resolution_y: int = 0,
    packing: str = "GLTF", maps: str = "", image_format: str = "PNG", depth: str = "AUTO",
    samples: int = 0, margin: int = DEFAULT_MARGIN, use_selected_to_active: bool = False,
    cage_object: str = "", extrusion: float = -1.0, ray_distance: float = -1.0,
    create_material: bool = True, assign_material: bool = False, atlas: bool = False,
):
    """Run ``BAKE_MAPS`` synchronously and return a summary dict of written maps and materials."""
    scene, view_layer = context.scene, context.view_layer
    width = int(resolution)
    height = int(resolution_y) if int(resolution_y) > 0 else width
    check_resolution(width, height)
    if samples > 0:
        check_samples(int(samples))
    if image_format not in FORMATS:
        raise JobRequestError("Unsupported format '%s'" % image_format, code="VALIDATION")

    parsed_maps = _parse_maps(maps)
    pairs = _resolve_pairs(context, use_selected_to_active, cage_object)
    request = {
        "resolution": [width, height], "packing": packing, "format": image_format,
        "margin": int(margin), "atlas": bool(atlas),
    }
    if depth != "AUTO":
        request["depth"] = int(depth)
    if samples > 0:
        request["samples"] = int(samples)
    if parsed_maps is not None:
        light_req = [m for m in parsed_maps if m in LIGHT_MAPS]
        std_req = [m for m in parsed_maps if m not in LIGHT_MAPS]
        if std_req:
            request["maps"] = std_req
        if light_req:
            request["light_maps"] = light_req
            if not std_req:
                request["maps"] = []

    asked = {}
    if extrusion >= 0.0:
        asked["extrusion"] = float(extrusion)
    if ray_distance >= 0.0:
        asked["ray_distance"] = float(ray_distance)

    for target, sources, cage in pairs:
        targets.check_target(context, target)
        targets.check_sources(context, target, sources, cage)

    reach = bake_maps_facts.reach(None, scene, pairs, asked)
    plans = bake_maps_plan.plan_all(pairs, request, scene.cycles.samples, view_layer)
    bake_maps_facts.set_reach(plans, reach)
    targets.check_planned_transforms(plans, bool(atlas))
    for plan, stem in zip(plans, stems([p.target.name for p in plans])):
        plan.stem = stem

    in_memory = not output.strip()
    temp_dir = private_roots.TemporaryDirectory("angelo-bake-headless-") if in_memory else None
    if in_memory:
        out_dir = Path(temp_dir.name)
    else:
        out_dir = Path(bpy.path.abspath(output.strip()))
        owned_paths.require_writable(out_dir)
        out_dir.mkdir(parents=True, exist_ok=True)

    saved_scene = _save_scene_state(scene)
    all_entries, created_materials = [], []
    try:
        _apply_bake_scene_values(scene)
        if atlas and len(plans) > 1:
            from . import bake_maps_atlas_job
            atlas_job = bake_maps_atlas_job.AtlasJob(
                plans, request, lambda plan, req: bake_maps_facts.replan(plan, req, None),
            )
            for plan in atlas_job.plans:
                sums, masks = _run_plan_steps(
                    context, scene, view_layer, plan, request, int(margin), collect_masks=True,
                )
                atlas_job.set.merge(plan.target.name, sums, masks, dict(plan.constants))
            merged_sums, _atlas_facts = atlas_job.set.result()
            work = {
                "target": atlas_job.stem, "stem": atlas_job.stem, "tiles": atlas_job.tiles,
                "size": (width, height), "sums": merged_sums, "channels": atlas_job.channels,
                "request": request, "folder": str(out_dir),
            }
            entries, facts = bake_maps_write.write_set(work)
            all_entries.extend(entries)
            if create_material or in_memory or assign_material:
                mat = bake_maps_material.create(
                    atlas_job.stem, entries, out_dir, request, atlas_job.channels, facts,
                    uv_map=_active_uv_name(plans[0].target),
                )
                if in_memory:
                    _pack_material_images(mat)
                created_materials.append(mat)
                if assign_material:
                    for plan in plans:
                        _assign_material(plan.target, mat)
        else:
            for plan in plans:
                sums, _ = _run_plan_steps(context, scene, view_layer, plan, request, int(margin))
                work = {
                    "target": plan.target.name, "stem": plan.stem, "tiles": plan.tiles,
                    "size": (width, height), "sums": sums, "channels": plan.channels,
                    "request": request, "folder": str(out_dir),
                }
                entries, facts = bake_maps_write.write_set(work)
                all_entries.extend(entries)
                if create_material or in_memory or assign_material:
                    mat = bake_maps_material.create(
                        plan.target.name, entries, out_dir, request, plan.channels, facts,
                        uv_map=_active_uv_name(plan.target),
                    )
                    if in_memory:
                        _pack_material_images(mat)
                    created_materials.append(mat)
                    if assign_material:
                        _assign_material(plan.target, mat)
    finally:
        _restore_scene_state(scene, saved_scene)
        if temp_dir is not None:
            temp_dir.cleanup()

    return {
        "entries": all_entries,
        "materials": [m.name for m in created_materials],
        "targets": [p.target.name for p in plans],
        "output": "" if in_memory else str(out_dir),
        "in_memory": in_memory,
    }


def execute_operator(operator, context):
    """Execute ``ANGELO_OT_bake_maps`` synchronously and report outcome."""
    try:
        summary = bake_headless(
            context, output=operator.output, resolution=operator.resolution,
            resolution_y=operator.resolution_y, packing=operator.packing, maps=operator.maps,
            image_format=operator.format, depth=operator.depth, samples=operator.samples,
            margin=operator.margin, use_selected_to_active=operator.use_selected_to_active,
            cage_object=operator.cage_object, extrusion=operator.extrusion,
            ray_distance=operator.ray_distance, create_material=operator.create_material,
            assign_material=operator.assign_material, atlas=operator.atlas,
        )
    except (JobRequestError, BakeMapsError, PermissionError, RuntimeError, ValueError) as err:
        operator.report({'ERROR'}, str(err))
        return {'CANCELLED'}

    if not summary["entries"]:
        operator.report({'ERROR'}, rpt_("Bake Maps finished with no output maps"))
        return {'CANCELLED'}

    dest = rpt_("packed internal images") if summary["in_memory"] else summary["output"]
    operator.report(
        {'INFO'},
        rpt_(
            "Baked {maps} for {targets} to {dest}",
            maps=plural_(len(summary["entries"]), "{count} map", "{count} maps"),
            targets=plural_(len(summary["targets"]), "{count} target", "{count} targets"),
            dest=dest,
        ),
    )
    return {'FINISHED'}
