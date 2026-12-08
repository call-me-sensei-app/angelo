# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail (doc/angelo/bevel_edit.rst, "Inserting a detail"): a detail mesh (a vent, a bolt, a panel, a
button) put into a surface so it follows the surface's curve, becomes part of it, and shades as if it had always
been there.

Follow Surface places the part on a connected sheet. Seal closes eligible base rims. A private Exact union
records point and face origins. Target corners at the seam sample the source face identified by Exact, and
the weight fades over the Blend distance. Existing authored normals and independent sharp fans travel with them.

The result's facts are written on the target as ``_angelo_insert_detail``. Nothing here runs at import; everything
Blender is imported where it is used, so the arithmetic is host-tested.
"""

from contextlib import ExitStack
import math

from .bevel_edit_revision import BindingState, hooks_at_rest, identity, mesh_revision, modifiers_keep_geometry
from .detail_insert_blend import blend_normals, explicit_normals, falloff, shading_snapshot, world_positions
from .detail_insert_mesh import Bindings, FLOAT_EPSILON, LooseGeometry
from .detail_insert_seal import base_rims, seal
from .detail_insert_stage import (excluded_collections, plan_slots, private_mesh, read_operands, remap_detail_slots,
                                  scratch_name, union)
from .detail_insert_surface import FacingAway, follow_patch, seam_on_patch
from .detail_insert_users import has_source_dependents
from .detail_insert_validation import attached, preserves_boundaries, preserves_remote_faces, topology
from .live_target import scene_ref, view_layer_ref
from .ui_text import n_

SEAL_DEPTH = 0.05          # Of the detail's size: how far an open base is pushed into the surface before closing.
DEFAULT_BLEND = 0.25       # Of the detail's size, when the blend distance is 0.
NO_SURFACE = n_("Make the surface the active object: a mesh")
NO_DETAIL = n_("Select the detail too: a second mesh, besides the active surface")
LINKED = n_("A linked mesh cannot be changed")
SHAPE_KEYS = n_("The surface has shape keys; Insert Detail would lose them")
EMPTY = n_("The detail has no faces")
DISJOINT = n_("The detail did not join the surface. Move it so the meshes overlap.")
UNION_FAILED = n_("The Boolean union could not produce a valid joined mesh")
OFF_SURFACE = n_("Part of the detail is off the surface. Move it onto the surface or turn off Follow Surface.")
FACING_AWAY = n_("The detail's local Z points into the surface. Rotate it so Z points out, or turn off Follow Surface.")
LOST_BINDING = n_("Insert Detail would lose a vertex used by a Hook or vertex parent")
DETAIL_NOT_VISIBLE = n_("Keep Detail requires the detail to be in the active view layer")
NOT_EVALUATED = n_("Both meshes must be evaluated in the active view layer.")
EXCLUDED = n_("Include {collections} in the view layer, or move the detail into an included collection")
RIGID_BODY_HIDDEN = n_("Show the detail in viewports to insert it in a scene with a rigid-body world.")
SIMULATION_HIDDEN = n_("Show the detail in viewports to insert it while it depends on a physics simulation.")
SIMULATED = n_("Apply or remove the physics simulation on the detail or the surface before inserting it.")
CHANGED = n_("The meshes or their placements changed during Insert Detail. Try again.")
MODIFIED = n_("Insert Detail needs an undeformed surface. Apply or disable its modifiers and try again.")
GRIDS = n_("Insert Detail cannot preserve multiresolution displacement or mask grids.")
STRINGS = n_("Insert Detail cannot preserve string attributes.")
ATTRIBUTE_CONFLICT = n_("Insert Detail needs matching types and domains for shared attribute names.")
ATTRIBUTE_LOSS = n_("The Boolean could not preserve the surface's attribute schema.")
MIXED_GEOMETRY = n_("The evaluated detail must contain only mesh geometry. Realize instances and remove other components.")
SHARED_SOURCE = n_("Make the detail's mesh single-user before using Keep Detail.")
OPEN_RIM = n_("Insert Detail can seal only closed loops along the detail's flat base.")
TOPOLOGY_CHANGED = n_("The union would pinch a surface vertex or change geometry outside the detail.")
DETAIL_NOT_REMOVABLE = n_("The detail object cannot be removed")
KEEP_REQUIRED = n_("Enable Keep Detail to preserve objects or scenes that depend on the detail.")
DISPOSITION_FAILED = n_("Could not hide or remove the detail. The target was restored.")
SLOT_RESTORE_FAILED = n_("Insert Detail could not restore all target material slot counts.")


class Refusal(ValueError):
    """A detail Insert Detail will not put in; its message is one of the constants above (English, translated where
    the operator reports it) filled with ``fields``: ``template`` is the catalogue key."""

    def __init__(self, template, **fields):
        super().__init__(template.format(**fields) if fields else template)
        self.template, self.fields = template, fields


class JoinRefusal(Refusal):
    """A Boolean result that could not be accepted, with the scene still intact."""


def check(target, detail):
    if target is None or target.type != 'MESH':
        raise Refusal(NO_SURFACE)
    if detail is None or detail.type != 'MESH' or detail == target:
        raise Refusal(NO_DETAIL)
    if not target.is_editable or not target.data.is_editable or target.data.override_library:
        raise Refusal(LINKED)
    if target.data.shape_keys is not None:
        raise Refusal(SHAPE_KEYS)


def _check_disposition(context, target, detail, keep):
    import bpy

    if keep:
        _require_in_layer(context, detail, DETAIL_NOT_VISIBLE)
        if target.data == detail.data:
            raise JoinRefusal(SHARED_SOURCE)
    elif detail.library or detail.override_library:
        raise JoinRefusal(KEEP_REQUIRED)
    elif not detail.is_editable or detail.mode != 'OBJECT' or bpy.data.objects.get(detail.name) != detail:
        raise JoinRefusal(DETAIL_NOT_REMOVABLE)
    elif has_source_dependents(bpy.data, context.scene, detail):
        raise JoinRefusal(KEEP_REQUIRED)


def _dispose_detail(context, detail, keep):
    import bpy

    if keep:
        # Hidden in this layer already (eye, monitor or a collection): its own visibility settings stay as they are.
        # Layer visibility, not one viewport's: without an editor in context Local View plays no part.
        with context.temp_override(area=None, region=None):
            shown = detail.visible_get(view_layer=context.view_layer)
        if shown:
            detail.hide_set(True, view_layer=context.view_layer)
    else:
        bpy.data.objects.remove(detail, do_unlink=True)


def _prepare_part(data, target, operand, detail_world, target_world, original, temp, conform):
    """Conform and seal the evaluated operand (read by read_operands) on a private BMesh, then make the operand mesh."""
    import bmesh
    import numpy as np
    from mathutils import Vector

    part = bmesh.new()
    temp.callback(part.free)
    evaluated, materials = operand.mesh, operand.materials
    normal_layer = normal_name = None
    if not evaluated.polygons:
        raise JoinRefusal(EMPTY)
    _check_attributes(target.data, evaluated)
    part.from_mesh(evaluated)
    explicit = explicit_normals(evaluated)
    if explicit is not None or "custom_normal" in target.data.attributes:
        normal_name = scratch_name("_angelo_detail_normals", target.data, evaluated)
    if explicit is not None:
        normal_layer = part.loops.layers.float_vector.new(normal_name)
        to_world = detail_world.to_3x3().inverted_safe().transposed()
        for index, loop in enumerate(loop for face in part.faces for loop in face.loops):
            loop[normal_layer] = (to_world @ Vector(explicit[index])).normalized()

    for edge in [edge for edge in part.edges if edge.is_wire]:
        part.edges.remove(edge)
    for vert in [vert for vert in part.verts if not vert.link_faces]:
        part.verts.remove(vert)
    # Geometry from the detail must never acquire the target's vertex-group indices by accident.
    if layer := part.verts.layers.deform.active:
        part.verts.layers.deform.remove(layer)
    groups = base_rims(part)
    if groups is None:
        raise JoinRefusal(OPEN_RIM)
    up = (detail_world.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    positions = np.array([tuple(vert.co) for vert in part.verts]) @ np.array(detail_world.to_3x3()).T
    size = float(np.linalg.norm(np.ptp(positions, axis=0)))
    if not 0.0 < size < math.inf or not np.isfinite(positions).all():
        raise JoinRefusal(UNION_FAILED)
    vertices, patch = len(part.verts), None
    if conform:
        try:
            patch = follow_patch(original, part, detail_world, target_world, size, normal_layer)
        except FacingAway:
            raise JoinRefusal(FACING_AWAY) from None
        if patch is None:
            raise JoinRefusal(OFF_SURFACE)
    else:
        part.transform(detail_world)
    if detail_world.to_3x3().determinant() < 0:
        bmesh.ops.reverse_faces(part, faces=list(part.faces), flip_multires=False)
    sealed = seal(part, groups, up, SEAL_DEPTH * size)
    if sealed is None:
        raise JoinRefusal(OPEN_RIM)
    part.normal_update()
    world_to_target = target_world.inverted()
    part.transform(world_to_target)
    if world_to_target.to_3x3().determinant() < 0:
        bmesh.ops.reverse_faces(part, faces=list(part.faces), flip_multires=False)
    if normal_layer is not None:
        to_target = world_to_target.to_3x3().inverted().transposed()
        for face in part.faces:
            for loop in face.loops:
                loop[normal_layer] = (to_target @ loop[normal_layer]).normalized()
    mesh = private_mesh(data, part)
    if custom := mesh.attributes.get("custom_normal"):
        mesh.attributes.remove(custom)
    return mesh, materials, normal_name, size, vertices, patch, sealed


def _evaluate_union(holder, scene):
    return holder.angelo_insert_detail_stage_result(scene)


def _schema(mesh):
    return {attr.name: (attr.domain, attr.data_type) for attr in mesh.attributes}


def _check_attributes(target, part):
    opening, incoming = _schema(target), _schema(part)
    if any(kind == 'STRING' for _, kind in (*opening.values(), *incoming.values())):
        raise JoinRefusal(STRINGS)
    if any(opening[name] != incoming[name] for name in opening.keys() & incoming.keys()):
        raise JoinRefusal(ATTRIBUTE_CONFLICT)


def _mesh_users(mesh):
    import bpy

    return [obj for obj in bpy.data.objects if obj.data == mesh]


def _validate_union(joined, origin, before, result, part, original):
    """Reject unchanged results, unjoined detail shells and results with invalid topology."""
    import numpy as np

    layer = joined.attributes.get(origin)
    if not joined.polygons or layer is None:
        raise JoinRefusal(UNION_FAILED)
    origins = np.empty(len(joined.polygons), dtype=np.int32)
    layer.data.foreach_get("value", origins)
    if (np.any((origins == 0) | (origins < -len(part.polygons)) | (origins > before.faces)) or
            not np.any(origins < 0) or not np.any(origins > 0)):
        raise JoinRefusal(UNION_FAILED)
    after = topology(result, origins)
    if after.pinched or not preserves_remote_faces(original, result, origins, part):
        raise JoinRefusal(TOPOLOGY_CHANGED)
    if not attached(before, after):
        raise JoinRefusal(DISJOINT)
    if (not preserves_boundaries(before, after, origins) or not math.isfinite(after.volume) or
            (not before.defects and not after.volume > before.volume)):
        raise JoinRefusal(UNION_FAILED)
    return after, origins


def _inside_placement(joined, matrix, detail_faces, bounds, size):
    import numpy as np

    totals = np.empty(len(joined.polygons), dtype=np.int32)
    joined.polygons.foreach_get("loop_total", totals)
    vertices = np.empty(len(joined.loops), dtype=np.int32)
    joined.loops.foreach_get("vertex_index", vertices)
    positions = world_positions(joined, matrix)[vertices[np.repeat(detail_faces, totals)]]
    low, high = bounds
    epsilon = FLOAT_EPSILON * np.maximum(size, np.maximum(np.abs(low), np.abs(high)))
    return np.all(positions >= low - epsilon) and np.all(positions <= high + epsilon)


def _commit(context, mesh, detail, original, result, additions, bindings, mapping, keep_detail):
    """Write the existing mesh and consume the source as one operation."""
    import bpy

    slot_count = len(mesh.materials)
    detail_mesh = detail.data
    reason = UNION_FAILED
    try:
        for material in additions:
            mesh.materials.append(material)
        result.to_mesh(mesh)
        bindings.write(mapping)
        mesh.update()
        expected_slots = slot_count + len(additions)
        if not _slots_synced(mesh, expected_slots):
            raise RuntimeError(UNION_FAILED)
        reason = DISPOSITION_FAILED
        _dispose_detail(context, detail, keep_detail)
    except (ValueError, RuntimeError, ReferenceError) as error:
        if slot_count == 0:
            mesh.materials.clear()  # Popping the final mesh slot does not sync Object.totcol.
        else:
            while len(mesh.materials) > slot_count:
                mesh.materials.pop(index=len(mesh.materials) - 1)
        original.to_mesh(mesh)
        bindings.write()
        mesh.update()
        if not _slots_synced(mesh, slot_count):
            raise JoinRefusal(SLOT_RESTORE_FAILED) from error
        raise JoinRefusal(reason) from error

    if not keep_detail and detail_mesh.users == 0 and detail_mesh.is_editable and not detail_mesh.asset_data:
        # The source object was already removed. Its unused mesh can be purged later if removal is unavailable.
        try:
            bpy.data.meshes.remove(detail_mesh)
        except RuntimeError:
            pass


def _slots_synced(mesh, count):
    return len(mesh.materials) == count and all(len(obj.material_slots) == count for obj in _mesh_users(mesh))


def _check_surface(target):
    if target.angelo_bevel_edit_has_displacement():
        raise JoinRefusal(GRIDS)
    if any(attribute.data_type == 'STRING' for attribute in target.data.attributes):
        raise JoinRefusal(STRINGS)
    custom = target.data.attributes.get("custom_normal")
    if custom is not None and (custom.domain != 'CORNER' or custom.data_type not in {'INT16_2D', 'FLOAT_VECTOR'}):
        raise JoinRefusal(ATTRIBUTE_LOSS)
    for user in _mesh_users(target.data):
        if not user.is_editable:
            raise JoinRefusal(LINKED)
        # Hooks at rest, or modifiers whose evaluated geometry is the base mesh itself (Smooth by Angle).
        if not (hooks_at_rest(user) or modifiers_keep_geometry(user)):
            raise JoinRefusal(MODIFIED)


def _require_in_layer(context, obj, refusal):
    """Eye-hidden and viewport-disabled objects have a base; only exclusion (or another scene) takes it away."""
    layer = context.view_layer
    if not any(member == obj for member in layer.objects):   # By ID: linked namesakes share a name.
        names = excluded_collections(layer, obj)
        if names:
            from .ui_text import list_join

            raise JoinRefusal(EXCLUDED, collections=list_join([f"'{name}'" for name in names]))
        raise JoinRefusal(refusal)


def _read(context, data, target, detail):
    """Both operands as they evaluate when shown (detail_insert_stage.read_operands), or a refusal."""
    for obj in (target, detail):
        _require_in_layer(context, obj, NOT_EVALUATED)
    try:
        operand = read_operands(target, detail, data)
    except ReferenceError as error:
        raise JoinRefusal(CHANGED) from error
    if operand.refusal is not None:
        raise JoinRefusal({"rigid_body": RIGID_BODY_HIDDEN, "simulation": SIMULATION_HIDDEN, "simulated": SIMULATED,
                           "mixed": MIXED_GEOMETRY}.get(operand.refusal, NOT_EVALUATED))
    return operand


def _operand_ids(target, detail):
    try:
        return identity(target), identity(target.data), identity(detail), identity(detail.data)
    except ReferenceError:
        return None


def insert(context, target, detail, blend=0.0, conform=True, keep_detail=False):
    """Join a detail after validating a staged result. Only a successful insert writes facts."""
    import bpy

    # Owns every private mesh and scene of this insertion (the read operand, the staged union), freed on any exit.
    with bpy.data.temp_data() as data:
        return _insert(context, data, target, detail, blend, conform, keep_detail)


def _insert(context, data, target, detail, blend, conform, keep_detail):
    import time

    import bmesh
    import bpy

    check(target, detail)
    context.evaluated_depsgraph_get()   # Placements and Hook checks read evaluated objects (after F9, a script).
    if keep_detail:
        _require_in_layer(context, detail, DETAIL_NOT_VISIBLE)
    mesh = target.data
    if mesh.is_editmode:
        raise JoinRefusal(UNION_FAILED)
    _check_surface(target)
    started = time.perf_counter()
    operands = _operand_ids(target, detail)
    scene, layer = scene_ref(context.scene), view_layer_ref(context.view_layer)
    operand = _read(context, data, target, detail)
    if _operand_ids(target, detail) != operands or context.scene != scene() or context.view_layer != layer():
        raise JoinRefusal(CHANGED)
    _check_disposition(context, target, detail, keep_detail)
    revision, users = mesh_revision(mesh), BindingState(mesh).revision()
    source_revision = mesh_revision(detail.data)
    # Fresh placement is required after Adjust Last Operation or a script that has just made or moved objects.
    target_world, detail_world = operand.target_world, operand.detail_world
    target_size = max(operand.target_size, 1e-9)
    if not all(math.isfinite(value) for matrix in (target_world, detail_world) for row in matrix for value in row):
        raise JoinRefusal(UNION_FAILED)
    try:
        target_world.inverted()
        detail_world.inverted()
    except ValueError as error:
        raise JoinRefusal(UNION_FAILED) from error

    opening_schema = _schema(mesh)
    old_normals = shading_snapshot(target, target_world)
    bindings = Bindings(mesh)
    with ExitStack() as temp:
        original = bmesh.new()
        temp.callback(original.free)
        original.from_mesh(mesh)
        before = topology(original)
        if before.faces == 0 or not math.isfinite(before.volume):
            raise JoinRefusal(UNION_FAILED)
        loose = LooseGeometry(original)

        result = bmesh.new()
        temp.callback(result.free)
        with context.temp_override(blend_data=data):
            part, materials, normal_name, size, vertices, patch, sealed = _prepare_part(
                data, target, operand, detail_world, target_world, original, temp, conform)
            planned = plan_slots(mesh, _mesh_users(mesh), materials)
            if planned is None:
                raise JoinRefusal(UNION_FAILED)
            additions, slot_map = planned
            bound = bindings.indices()
            if loose.has_ambiguous_binding(bound, part):
                raise JoinRefusal(LOST_BINDING)
            world = world_positions(part, target_world)
            bounds = world.min(axis=0), world.max(axis=0)
            try:
                joined, origin, source_slot, point_origin = union(data, mesh, part, normal_name, loose, _evaluate_union)
            except (RuntimeError, ValueError) as error:
                raise JoinRefusal(UNION_FAILED) from error
            if joined is None or point_origin not in joined.attributes:
                raise JoinRefusal(UNION_FAILED)
            if normal_name is not None and normal_name not in joined.attributes:
                raise JoinRefusal(UNION_FAILED)
            result.from_mesh(joined)
            after, origins = _validate_union(joined, origin, before, result, part, original)
            detail_faces = origins < 0
            if patch is not None:
                if not seam_on_patch(result, origins, patch):
                    raise JoinRefusal(OFF_SURFACE)
                if not _inside_placement(joined, target_world, detail_faces, bounds, size):
                    raise JoinRefusal(UNION_FAILED)
            if not remap_detail_slots(joined, detail_faces, source_slot, slot_map):
                raise JoinRefusal(UNION_FAILED)
            joined.attributes.remove(joined.attributes[origin])

            if blend <= 0.0:
                blend = DEFAULT_BLEND * size
            blended = blend_normals(joined, target_world, origins, bounds, blend, old_normals, normal_name,
                                    free_normals=opening_schema.get("custom_normal") == ('CORNER', 'FLOAT_VECTOR'))
            result.clear()
            result.from_mesh(joined)
            loose.restore_weights(result, point_origin)
            mapping = loose.append_and_map(result, bound, point_origin, temp, origins=origins,
                                           mesh_from_bmesh=lambda bm: private_mesh(data, bm))
            if mapping is None:
                raise JoinRefusal(LOST_BINDING)
            _verify_schema(opening_schema, private_mesh(data, result))

        try:
            if (_operand_ids(target, detail) != operands or context.scene != scene() or
                    context.view_layer != layer()):
                raise JoinRefusal(CHANGED)
            # The detail exactly as staged: its evaluated mesh, materials and placement (a handler or a driver can
            # change generated geometry without touching the object's matrix or its base mesh).
            final = _read(context, data, target, detail)
            if (_operand_ids(target, detail) != operands or context.scene != scene() or
                    context.view_layer != layer() or final.target_world != target_world or
                    final.detail_world != detail_world or final.digest != operand.digest or
                    final.materials != operand.materials or mesh.is_editmode or mesh.shape_keys or
                    mesh_revision(mesh) != revision or mesh_revision(detail.data) != source_revision or
                    BindingState(mesh).revision() != users):
                raise JoinRefusal(CHANGED)
            _check_surface(target)
            _check_disposition(context, target, detail, keep_detail)
        except ReferenceError as error:
            raise JoinRefusal(CHANGED) from error
        _commit(context, mesh, detail, original, result, additions, bindings, mapping, keep_detail)
        after.non_manifold += len(loose.edges)

    facts = {
        "faces_before": before.faces, "faces_after": after.faces,
        "volume_before": before.volume, "volume_after": after.volume,
        "non_manifold_before": before.non_manifold, "non_manifold_after": after.non_manifold,
        "shells_before": len(before.shells), "shells_after": len(after.shells),
        "solid_shells_before": before.solid_shells, "solid_shells_after": after.solid_shells,
        "boundaries_preserved": True,
        "detail_vertices": vertices, "conformed_vertices": vertices if conform else 0, "sealed_loops": sealed,
        "seam_on_surface": patch is not None,
        "blended_corners": blended,
        "blend": blend, "size": target_size, "milliseconds": (time.perf_counter() - started) * 1000.0,
    }
    target["_angelo_insert_detail"] = facts
    return facts


def _verify_schema(opening, mesh):
    result = _schema(mesh)
    if any(result.get(name) != schema for name, schema in opening.items()):
        raise JoinRefusal(ATTRIBUTE_LOSS)
