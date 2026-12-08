# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Private Insert Detail meshes, operand provenance and detached Boolean evaluation."""

from contextlib import ExitStack
from dataclasses import dataclass, field
from itertools import count

from .bevel_edit_preview import detach_document_ids
from .detail_insert_blend import explicit_normals


def private_mesh(data, bm):
    """BMesh.to_mesh supports a no-Main destination. Copy that result into the active private Main."""
    empty = data.meshes.new("Insert Detail staging")  # i18n: a private datablock name, data
    owner = data.objects.new("Insert Detail staging", empty)  # i18n: a private datablock name, data
    try:
        mesh = owner.to_mesh()
        bm.to_mesh(mesh)
        return mesh.copy()
    finally:
        owner.to_mesh_clear()
        data.objects.remove(owner, do_unlink=False)
        data.meshes.remove(empty, do_unlink=False)


def scratch_name(base, *meshes):
    if all(base not in mesh.attributes for mesh in meshes):
        return base
    for suffix in count(1):
        name = f"{base}.{suffix}"
        if all(name not in mesh.attributes for mesh in meshes):
            return name


def union(data, target_mesh, part, normal_name, loose, evaluate):
    """Evaluate in a private scene with point and face provenance. Material IDs stay in the document."""
    import numpy as np

    with ExitStack() as cleanup:
        holder_mesh = target_mesh.copy()
        cleanup.callback(data.meshes.remove, holder_mesh, do_unlink=False)
        detach_document_ids(holder_mesh)
        holder = data.objects.new("_angelo_detail_holder", holder_mesh)
        cleanup.callback(data.objects.remove, holder)
        surface = holder.to_mesh()
        cleanup.callback(holder.to_mesh_clear)
        target_indices = loose.strip(surface)
        if normal_name is not None:
            explicit = explicit_normals(surface)
            if custom := surface.attributes.get("custom_normal"):
                surface.attributes.remove(custom)
            payload = surface.attributes.new(normal_name, 'FLOAT_VECTOR', 'CORNER')
            if explicit is not None:
                payload.data.foreach_set("vector", explicit.reshape(-1))
            if normal_name not in part.attributes:
                part.attributes.new(normal_name, 'FLOAT_VECTOR', 'CORNER')
        origin = scratch_name("_angelo_detail_origin", surface, part)
        source_slot = scratch_name("_angelo_detail_slot", surface, part)
        point_origin = scratch_name("_angelo_detail_point", target_mesh, surface, part)
        # Encode target index i as i + 1. Exact gives newly constructed points the default zero.
        payload = surface.attributes.new(point_origin, 'INT', 'POINT')
        payload.data.foreach_set("value", np.asarray(target_indices, dtype=np.int32) + 1)
        payload = part.attributes.new(point_origin, 'INT', 'POINT')
        payload.data.foreach_set("value", np.full(len(part.vertices), -1, dtype=np.int32))
        for mesh, sign in ((surface, 1), (part, -1)):
            # One-based face IDs distinguish both operands and remain unambiguous when Exact splits a face.
            attribute = mesh.attributes.new(origin, 'INT', 'FACE')
            attribute.data.foreach_set("value", sign * np.arange(1, len(mesh.polygons) + 1, dtype=np.int32))
            indices = np.empty(len(mesh.polygons), dtype=np.int32)
            mesh.polygons.foreach_get("material_index", indices)
            mesh.attributes.new(source_slot, 'INT', 'FACE').data.foreach_set("value", indices)

        staged_surface = surface.copy()
        cleanup.callback(data.meshes.remove, staged_surface, do_unlink=False)
        # RNA refuses removal of a Main's last scene. The enclosing temp_data owns this scene.
        scene = data.scenes.new("_angelo_detail_stage")
        target_operand = data.objects.new("_angelo_detail_target", staged_surface)
        cleanup.callback(data.objects.remove, target_operand)
        part_object = data.objects.new("_angelo_detail_part", part)
        cleanup.callback(data.objects.remove, part_object)
        for obj in (part_object, target_operand):
            scene.collection.objects.link(obj)
        # An Exact Boolean with an empty collection resolves overlaps within its own mesh. Kit parts
        # can be overlapping shells. The final union has self-intersection disabled for both operands
        # so it never resolves overlaps between unrelated shells of the document surface.
        resolve_part = part_object.modifiers.new("Insert Detail shells", 'BOOLEAN')  # i18n: private modifier name, data
        resolve_part.operation, resolve_part.solver = 'UNION', 'EXACT'
        resolve_part.operand_type, resolve_part.use_self = 'COLLECTION', True
        boolean = target_operand.modifiers.new("Insert Detail", 'BOOLEAN')   # i18n: a temporary modifier's name, data
        boolean.operation = 'UNION'
        boolean.solver = 'EXACT'
        boolean.material_mode = 'INDEX'
        boolean.use_self = False
        boolean.object = part_object
        joined = evaluate(target_operand, scene)
    return joined, origin, source_slot, point_origin


def excluded_collections(layer, obj):
    """The excluded layer collection to include first so ``obj`` can get a base in ``layer``: the outermost one on
    the membership path with the fewest exclusions. Empty when no collection in this layer's tree holds ``obj``.
    Membership is by ID, not name."""
    best = None
    pending = [(layer.layer_collection, ())]
    while pending:
        node, blocked = pending.pop()
        if node.exclude:
            blocked = (*blocked, node.collection.name)
        if any(member == obj for member in node.collection.objects) and (best is None or len(blocked) < len(best)):
            best = blocked
        pending.extend((child, blocked) for child in reversed(node.children))
    # Excluding a parent also marks its children excluded; including it restores the children that were included
    # before. So the first step is the outermost excluded collection; a child excluded on its own is named next.
    return list(best[:1]) if best else []


# Native read flags (rna_object_api.cc, ANGELO_DETAIL_READ_*).
READ_INSTANCES, READ_OTHER, READ_DETACHED, READ_RIGID_BODY, READ_UNEVALUATED, READ_SIMULATION, READ_SIMULATED = (
    1, 2, 4, 8, 16, 32, 64)


@dataclass
class Operand:
    """Both operands as read once: the detail's evaluated mesh in a private Main (document IDs detached), the
    materials its slots showed, world placements, the target's evaluated size and a digest of the mesh."""
    mesh: object = None
    materials: list = field(default_factory=list)
    target_world: object = None
    detail_world: object = None
    target_size: float = 0.0
    digest: bytes = b""
    detached: bool = False
    refusal: str = None


STATEFUL = frozenset({'CLOTH', 'SOFT_BODY', 'PARTICLE_SYSTEM', 'DYNAMIC_PAINT', 'FLUID'})


def _tree_simulates(tree, seen):
    if tree is None or tree in seen:
        return False
    seen.add(tree)
    return any(node.bl_idname == 'GeometryNodeSimulationOutput' or
               (getattr(node, "node_tree", None) is not None and _tree_simulates(node.node_tree, seen))
               for node in tree.nodes)


def runs_simulation(obj):
    """Whether evaluating ``obj`` steps a simulation: an enabled cloth, soft body, particle, dynamic paint or fluid
    modifier, or a Geometry Nodes simulation zone (nested groups too). Re-reading it would advance or reset that
    state, so Insert Detail refuses before reading; a disabled one never runs."""
    return any(mod.show_viewport and ((mod.type in STATEFUL and not _brush_only(mod)) or
                                      (mod.type == 'NODES' and _tree_simulates(mod.node_group, set())))
               for mod in obj.modifiers)


def _brush_only(mod):
    """A Dynamic Paint brush only supplies its mesh to a canvas; the canvas steps the simulation."""
    return mod.type == 'DYNAMIC_PAINT' and mod.canvas_settings is None   # A configured canvas steps, whatever the panel shows.


def read_operands(target, detail, data):
    """Read the operands as they evaluate when shown, eye-hidden or disabled in viewports alike, without changing
    visibility (Object.angelo_insert_detail_read: no depsgraph outlives the call). ``refusal`` names why not."""
    from mathutils import Matrix, Vector

    from .bevel_edit_revision import mesh_revision

    import bpy

    if runs_simulation(target) or runs_simulation(detail):
        return Operand(refusal="simulated")
    bpy.context.evaluated_depsgraph_get()   # The live graph up to date first, with the document's own Main.
    with bpy.context.temp_override(blend_data=data):
        mesh, target_matrix, detail_matrix, dimensions, flags = target.angelo_insert_detail_read(detail)
    if mesh is None:
        refusal = ("rigid_body" if flags & READ_RIGID_BODY else "simulation" if flags & READ_SIMULATION else
                   "simulated" if flags & READ_SIMULATED else "unevaluated")
        return Operand(refusal=refusal)
    try:
        if flags & (READ_INSTANCES | READ_OTHER):
            return Operand(refusal="mixed")
        materials = list(mesh.materials)
        for i, slot in enumerate(detail.material_slots):
            if i < len(materials) and slot.link == 'OBJECT':
                materials[i] = slot.material
        materials = [material.original if material is not None else None for material in materials]
        detach_document_ids(mesh)   # Material users stay balanced: the private Main frees the mesh without them.
        operand = Operand(mesh, materials, Matrix(target_matrix), Matrix(detail_matrix), Vector(dimensions).length,
                          mesh_revision(mesh), bool(flags & READ_DETACHED))
        mesh = None
        return operand
    finally:
        if mesh is not None:
            data.meshes.remove(mesh)


def plan_slots(mesh, users, operand_materials):
    """A reused index must resolve to the same material on every user of the target mesh. ``(additions,
    slot_map)``, or None when a user's slot count differs from the mesh's."""
    slots = list(mesh.materials)
    if any(len(user.material_slots) != len(slots) for user in users):
        return None
    reusable = {}
    for i, material in enumerate(slots):
        if all(user.material_slots[i].material == material for user in users):
            reusable.setdefault(material, i)
    additions = []
    if not slots and any(material is not None for material in operand_materials):
        additions.append(None)   # The slotless surface's default material stays at index zero.
        reusable[None] = 0
    slot_map = []
    for material in operand_materials or ([None] if slots else []):
        if material not in reusable:
            reusable[material] = len(slots) + len(additions)
            additions.append(material)
        slot_map.append(reusable[material])
    return additions, slot_map


def remap_detail_slots(joined, detail_faces, source_slot, slot_map):
    """Map the original operand slot, independently of the Boolean's own material mode. False when the
    provenance attribute is missing."""
    import numpy as np

    attribute = joined.attributes.get(source_slot)
    if attribute is None:
        return False
    indices = np.empty(len(joined.polygons), dtype=np.int32)
    attribute.data.foreach_get("value", indices)
    if slot_map:
        detail_indices = indices[detail_faces]
        valid = (0 <= detail_indices) & (detail_indices < len(slot_map))
        indices[detail_faces] = np.asarray(slot_map, dtype=np.int32)[np.where(valid, detail_indices, 0)]
    else:
        indices[detail_faces] = 0
    joined.polygons.foreach_set("material_index", indices)
    joined.attributes.remove(attribute)
    return True
