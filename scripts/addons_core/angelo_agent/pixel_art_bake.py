# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bake evaluated base colour and emission through the texture-set bake path."""

from contextlib import ExitStack, contextmanager

import bpy
import numpy as np

from . import bake_maps_graph, bake_maps_plan, bake_maps_steps
from . import pixel_art_colour, pixel_art_layout as layout, pixel_art_math as pam
from .ui_text import n_
from .uv_layout_refusals import Refusal

SAMPLES = 8
STALE = "angelo_bake_stale"
BAKE_FAILED = n_("The look could not be baked: {reason}")
BAKE_TARGET = n_("{name} must be enabled in renders and in the view layer to bake its look")
BAKE_OVERRIDE = n_("Clear the view layer's Material Override before baking the current look")
BAKE_UNAVAILABLE = n_("This build cannot verify where the Pixel Art bake writes")
BAKE_MATERIAL = n_("Material {name} needs a local, editable node tree before its look can be baked")
BAKE_SHADER = n_("Material {name} uses a shader that Pixel Art cannot bake ({node})")
BAKE_MODIFIER = n_("The viewport and render differ at {name}. Match the modifier settings before baking the current "
                   "look")
BAKE_INVISIBLE = n_("The look is transparent everywhere, so Pixel Art has no texel to show. Make part of it opaque "
                    "or start from a blank texture")
BAKE_UV = n_("The UV map {uv_map} is missing from the evaluated mesh. Keep it through the modifiers before baking")
BAKE_TRANSFORM = n_("Pixel Art could not reproduce {name}'s evaluated transform for the bake")
BAKE_NO_COVERAGE = n_("A Pixel Art bake pass wrote no valid texels. Check the UV layout and Cycles setup")
BAKE_RESULT = n_("The mesh's evaluated surface does not show the new Pixel Art texture. Check its modifiers "
                 "and material overrides")

# These socket values describe the renderer or the original Object, and a private bake mesh cannot reproduce them.
_UNSUPPORTED_VALUES = frozenset({"ShaderNodeShaderToRGB", "ShaderNodeLightPath", "ShaderNodeCameraData",
                                 "ShaderNodeScript"})


def _dependencies(root):
    seen, pending = set(), [root]
    while pending:
        tree = pending.pop()
        if tree is None or tree in seen:
            continue
        seen.add(tree)
        for node in tree.nodes:
            yield node
            if hasattr(node, "node_tree"):
                pending.append(node.node_tree)


def _check_material(material):
    tree = material.node_tree
    if (not material.is_editable or material.override_library or tree is None
            or not tree.is_editable or tree.override_library):
        raise Refusal(BAKE_MATERIAL, name=material.name)


def _check_shader(material):
    """The closures must be understood by Bake Maps, and their inputs must be renderable on the bake mesh."""
    _check_material(material)
    tree = material.node_tree
    output = bake_maps_graph.cycles_output(tree)
    if output is None:
        raise Refusal(BAKE_SHADER, name=material.name, node=tree.name)
    graph = bake_maps_graph.Graph(material)
    graph.surface("BASE_COLOR")
    graph.surface("EMISSION")
    graph.surface("TRANSPARENCY")
    if graph.approximated:
        raise Refusal(BAKE_SHADER, name=material.name, node=sorted(graph.approximated)[0])

    pending, seen = [output.inputs["Surface"]], set()
    while pending:
        source = bake_maps_graph._source(pending.pop())
        if source is None or source in seen:
            continue
        seen.add(source)
        node = source.node
        if (node.bl_idname in _UNSUPPORTED_VALUES
                or (node.type == "OBJECT_INFO" and source.identifier == "Random")):
            raise Refusal(BAKE_SHADER, name=material.name, node=node.name)
        if node.mute:
            pending.extend(link.from_socket for link in node.internal_links if link.to_socket == source)
            continue
        if node.type == "GROUP" and node.node_tree is not None:
            group_output = bake_maps_graph._group_output(node.node_tree)
            if group_output is not None:
                pending.extend(socket for socket in group_output.inputs if socket.identifier == source.identifier)
        pending.extend(socket for socket in node.inputs if socket.enabled and socket.is_linked)


def may_be_transparent(material):
    """Whether Cycles can see through ``material``: a Transparent or Holdout closure, or a Principled BSDF whose Alpha
    is linked or below one, reachable from its output (groups included). Decided by what is reachable rather than by a
    folded value, which cannot prove opacity (a colour into a factor converts by luminance in Cycles)."""
    tree = material.node_tree if material is not None else None
    output = bake_maps_graph.cycles_output(tree) if tree is not None else None
    pending, seen = ([output.inputs["Surface"]] if output is not None else []), set()
    while pending:
        source = bake_maps_graph._source(pending.pop())
        if source is None or source in seen:
            continue
        seen.add(source)
        node = source.node
        if node.bl_idname in {"ShaderNodeBsdfTransparent", "ShaderNodeHoldout"}:
            return True
        if node.bl_idname == "ShaderNodeBsdfPrincipled" and not node.mute:
            alpha = node.inputs["Alpha"]
            if alpha.is_linked or alpha.default_value < 1.0:
                return True
        if node.mute:
            pending.extend(link.from_socket for link in node.internal_links if link.to_socket == source)
            continue
        if node.type == "GROUP" and node.node_tree is not None:
            group_output = bake_maps_graph._group_output(node.node_tree)
            if group_output is not None:
                pending.extend(socket for socket in group_output.inputs if socket.identifier == source.identifier)
        pending.extend(socket for socket in node.inputs if socket.enabled and socket.is_linked)
    return False


def _render_materials(obj):
    """The original material IDs Cycles' render evaluation uses (or None for its default surface)."""
    found = bake_maps_plan._rendered_materials(obj, bpy.context.view_layer)
    if found is None:
        raise Refusal(BAKE_UNAVAILABLE)
    return found


def preflight(obj):
    """Read real render dependencies before setting up any UVs or changing the scene."""
    bake_maps_plan.check_writers()
    layer = bpy.context.view_layer
    if obj.hide_render or layer.objects.get(obj.name) != obj:
        raise Refusal(BAKE_TARGET, name=obj.name)
    if layer.material_override is not None:
        raise Refusal(BAKE_OVERRIDE)
    props = bpy.ops.object.bake.get_rna_type().properties
    if not {"angelo_materials", "angelo_image"}.issubset(props.keys()):
        raise Refusal(BAKE_UNAVAILABLE)
    for mod in obj.modifiers:
        if (mod.show_render != mod.show_viewport or
                (mod.type == "NODES" and mod.show_render
                 and any(node.bl_idname == "GeometryNodeIsViewport" for node in _dependencies(mod.node_group)))):
            raise Refusal(BAKE_MODIFIER, name=mod.name)
    shaded, destinations = _render_materials(obj) if obj.modifiers else (used_materials(obj)[0], [])
    for material in dict.fromkeys(destinations):
        if material is not None:
            _check_material(material)
    for material in dict.fromkeys(shaded):
        if material is not None:
            _check_shader(material)


def used_materials(obj):
    """Material per used slot and a dense face-to-slot array. Match the Cycles object's material lookup."""
    mesh = obj.data
    indices = np.empty(len(mesh.polygons), dtype=np.int32)
    mesh.polygons.foreach_get("material_index", indices)
    slots = obj.material_slots
    if not len(mesh.materials):
        return [None], np.zeros_like(indices)
    used, dense = np.unique(np.clip(indices, 0, len(mesh.materials) - 1), return_inverse=True)
    materials = []
    for index in used.tolist():
        base = mesh.materials[index]
        slot = slots[index] if index < len(slots) else None
        material = slot.angelo_object_material if slot is not None and slot.link == "OBJECT" else base
        materials.append(material.original if material is not None and material.is_evaluated else material)
    return materials, dense.astype(np.int32)


@contextmanager
def _scene_settings(scene):
    marker = scene.get(STALE)
    if hasattr(marker, "to_dict"):
        marker = marker.to_dict()
    elif hasattr(marker, "to_list"):
        marker = marker.to_list()
    with ExitStack() as restore:
        if STALE in scene.keys():
            restore.callback(scene.__setitem__, STALE, marker)
        else:
            restore.callback(scene.pop, STALE, None)
        values = dict(bake_maps_steps.SCENE_VALUES, **{
            "cycles.samples": SAMPLES, "cycles.device": "CPU", "cycles.use_denoising": False,
            "cycles.use_adaptive_sampling": False, "cycles.seed": 0, "cycles.use_animated_seed": False,
            "cycles.use_layer_samples": "IGNORE",
        })
        for path, value in values.items():
            part, name = path.split(".")
            owner = getattr(scene, part)
            restore.callback(setattr, owner, name, getattr(owner, name))
            setattr(owner, name, value)
        yield


@contextmanager
def _bake_mesh(obj, uv_map, side):
    """Freeze the evaluated mesh so the bake's own render graph cannot lose the named UV or substitute materials."""
    depsgraph = bpy.context.evaluated_depsgraph_get()
    evaluated = obj.evaluated_get(depsgraph)
    if evaluated.type != "MESH" or evaluated.data.uv_layers.get(uv_map) is None:
        raise Refusal(BAKE_UV, uv_map=uv_map)
    if not evaluated.data.polygons:
        raise Refusal(BAKE_NO_COVERAGE)
    transform = evaluated.matrix_world.copy()
    source_colour, pass_index = tuple(evaluated.color), evaluated.pass_index
    materials, indices = used_materials(evaluated)
    if obj.modifiers and set(materials) != set(_render_materials(obj)[0]):
        raise Refusal(BAKE_MODIFIER, name=obj.name)
    with ExitStack() as cleanup:
        mesh = bpy.data.meshes.new_from_object(evaluated, preserve_all_data_layers=True, depsgraph=depsgraph)
        cleanup.callback(bpy.data.meshes.remove, mesh)
        if mesh.uv_layers.get(uv_map) is None:
            raise Refusal(BAKE_UV, uv_map=uv_map)
        copies = {}
        for material in dict.fromkeys(materials):
            if material is not None:
                _check_shader(material)
                copy = material.copy()
            else:
                copy = bpy.data.materials.new("Pixel Art default bake surface")
            cleanup.callback(bpy.data.materials.remove, copy)
            copies[material] = copy
        mesh.materials.clear()
        for material in materials:
            mesh.materials.append(copies[material])
        mesh.polygons.foreach_set("material_index", indices)
        work = bpy.data.objects.new("Pixel Art Bake", mesh)
        cleanup.callback(bpy.data.objects.remove, work)
        work.matrix_world, work.color, work.pass_index = transform, source_colour, pass_index
        bpy.context.scene.collection.objects.link(work)
        bpy.context.view_layer.update()
        # Assigning a matrix to an unparented Object can lose shear. Don't bake a different surface.
        tolerance = 16 * np.finfo(np.float32).eps
        if not np.allclose(work.matrix_world, transform, rtol=tolerance, atol=tolerance):
            raise Refusal(BAKE_TRANSFORM, name=obj.name)
        if any(mod.show_viewport for mod in obj.modifiers):
            coords = layout.uv_coords(mesh.uv_layers[uv_map])
            surface = layout.Surface(mesh)
            metrics = surface.measurements(coords, surface.world_areas(mesh, transform), (side, side))
            overlaps, stacks = layout.inspect(work, uv_map, side)
            if metrics["faces_outside"] or metrics["collapsed_faces"] or overlaps or stacks:
                raise Refusal(layout.BAD_UVS)
        yield work, list(copies.values())


def _pass(plan, channel, side, uv_map):
    step = bake_maps_plan.Step(channel, "EMIT", False, SAMPLES, emits=channel)
    run = bake_maps_steps.StepRun(plan, step, (side, side), bake_maps_steps.new_notes())
    try:
        run.prepare()
        properties = run.operator_properties({}, margin=0)
        properties.update(uv_layer=uv_map, use_clear=False, margin_type="EXTEND")
        obj = plan.target
        if obj.modifiers or obj.data.uv_layers.get(uv_map) is None:
            raise Refusal(BAKE_UV, uv_map=uv_map)
        with bpy.context.temp_override(active_object=obj, object=obj, selected_objects=[obj],
                                       selected_editable_objects=[obj]):
            status = bpy.ops.object.bake("EXEC_DEFAULT", False, **properties)
        if status != {"FINISHED"} or not run.wrote():
            raise Refusal(BAKE_NO_COVERAGE)
        pixels = np.empty(side * side * 4, dtype=np.float32)
        run.image.pixels.foreach_get(pixels)
        return pixels.reshape(-1, 4)
    finally:
        run.undo()


def _cutout_masks(plan, side, uv_map):
    """Keep only coverage and the half-opacity decision from Blender's full RGBA read."""
    clear = _pass(plan, "TRANSPARENCY", side, uv_map)
    transparency = clear[:, 0]
    if not np.isfinite(transparency).all():
        raise Refusal(BAKE_NO_COVERAGE)
    return clear[:, 3] > 0.5, transparency <= 0.5


def bake_colour(obj, uv_map, side):
    """Require matching, nonempty coverage across the passes. Combine colour in linear light.
    Return the texels (alpha is coverage) and a mask for at least half opacity when a cutout is possible."""
    try:
        with _scene_settings(bpy.context.scene), _bake_mesh(obj, uv_map, side) as (work, materials):
            # The frozen mesh has no modifiers. The native bake still checks this table in its own render graph.
            plan = bake_maps_plan.TargetPlan(work, [], None, [], [], {}, [],
                                            rendered={work.name_full: (materials, materials)})
            cutout_coverage, opaque = None, None
            # Read and release the transparency RGBA buffer before either colour pass allocates one.
            if any(may_be_transparent(material) for material in materials):
                cutout_coverage, opaque = _cutout_masks(plan, side, uv_map)
            base = _pass(plan, "BASE_COLOR", side, uv_map)
            emission = _pass(plan, "EMISSION", side, uv_map)
        if not (base[:, 3] > 0.5).any():
            raise Refusal(BAKE_NO_COVERAGE)
        matrix = pixel_art_colour.scene_to_rec709_matrix()
        for start in range(0, len(base), pam.TEXEL_BATCH):
            end = start + pam.TEXEL_BATCH
            color, extra = base[start:end], emission[start:end]
            covered = color[:, 3] > 0.5
            if (not np.array_equal(covered, extra[:, 3] > 0.5)
                    or (cutout_coverage is not None and not np.array_equal(covered, cutout_coverage[start:end]))
                    or not np.isfinite(color).all() or not np.isfinite(extra).all()):
                raise Refusal(BAKE_NO_COVERAGE)
            display = pixel_art_colour.srgb_array(color[:, :3] + extra[:, :3], matrix)
            color[:, :3] = np.minimum(display, 1.0)
        return base, opaque
    except RuntimeError as error:
        raise Refusal(BAKE_FAILED, reason=" ".join(str(error).split()).removeprefix("Error: ")[:300]) from None


def verify_render(obj, material):
    """The new assignment must be what the modifiers actually render."""
    if obj.modifiers and set(_render_materials(obj)[0]) != {material}:
        raise Refusal(BAKE_RESULT)
