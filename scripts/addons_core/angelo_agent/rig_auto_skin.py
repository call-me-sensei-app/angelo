# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' skinning, and what a build may change and puts back (doc/angelo/rigging.rst, "Rig from Markers").

* **What is refused first** (``refusal_code``): not a mesh; linked or a library override (nothing can be written to
  it); mesh data other objects share (applying weights would change them too); an Armature modifier, with or without
  a rig; a parent that is an armature (the mesh already follows a rig). Each is a translated reason naming the fix.
* **The mesh never moves**: skinning parents it to the new rig keeping its place, and a mesh that had a parent (an
  empty, a glTF or FBX root) gets that parent back, with the rig and its metarig parented under it too, so moving the
  parent still moves the character. ``build`` checks the mesh's world placement after skinning; a change is an error,
  never a rig that looks fine and is wrong.
* **The person's vertex groups stay**: heat weighting writes only groups named for the rig's deform bones, and the
  stand-in path removes only those. A group of the person's with a deform bone's name has its weights kept by the
  snapshot and put back when the build fails.
* **The stand-in** is the mesh as evaluated (its modifiers applied, no shape keys, its own single-user data), voxel
  remeshed at the character's height over ``PROXY_VOXELS`` in world units, so an unapplied object scale changes
  nothing; no axis ever gets more than ``PROXY_CAP`` voxels.
* **Built-in operators** run through ``op``: a failure is a ``RigError`` naming the step, translated, never a Python
  error.
"""

import bpy
import numpy as np

from . import rig_auto_weights as _weights, mesh_buffers
from .rig_auto_body import bone_pieces
from .rig_edit import RigError
from .ui_text import n_

PROXY_VOXELS = 560      # the stand-in's voxel: fine enough (~2.8 mm at 1.58 m) to preserve separated 5-finger hands
PROXY_CAP = 4 * PROXY_VOXELS   # the most voxels along any of the stand-in's own axes (a squashed or stretched object)
PROXY_FACES = 30000     # decimate bulky 560-voxel proxies after remesh (keeps separated fingers, keeps heat solve fast)
MOVED = 1e-5            # of the character's height: the most the mesh's world placement may differ after skinning
UNEVEN = 1e-4           # a parent whose world scale differs between axes by more than this ratio shears a rig under it
STEPS = {"metarig": n_("adding the metarig"), "mode": n_("changing mode"), "heat": n_("automatic weights"),
         "remesh": n_("remeshing the stand-in"), "stand_in": n_("weights from the stand-in"),
         "parent": n_("parenting to the rig"), "build": n_("building the rig")}


def op(step, function, **keywords):
    """A built-in operator; its failure (a RuntimeError, or not FINISHED) becomes ``RigError("step_failed", ...)``."""
    try:
        result = function(**keywords)
    except RuntimeError as error:
        lines = str(error).strip().splitlines()
        raise RigError("step_failed", step, (lines[-1] if lines else "")[:200]) from None
    if 'FINISHED' not in result:
        raise RigError("step_failed", step, "")
    return result


def refusal_code(obj):
    """Why ``obj`` cannot be rigged, as a ``RigError``, or None."""
    if obj is None or obj.type != 'MESH':
        return RigError("no_mesh")
    data = obj.data
    if obj.library or obj.override_library or data.library or data.override_library:
        return RigError("not_editable", obj.name)
    if data.users - (1 if data.use_fake_user else 0) > 1:
        return RigError("shared_mesh", data.name)
    if any(m.type == 'ARMATURE' for m in obj.modifiers):
        return RigError("already_rigged")
    if obj.parent is not None and obj.parent.type == 'ARMATURE':
        return RigError("parented_to_armature", obj.parent.name)
    if obj.parent is not None and uneven(obj.parent.matrix_world):   # The rig goes under it too (keep_parent).
        return RigError("parent_scaled", obj.parent.name)
    return None


def uneven(matrix):
    """Whether a world matrix scales its axes differently (or shears, or flattens): a bone under it turns sheared."""
    stretch = np.linalg.svd(np.array(matrix, dtype=np.float64)[:3, :3], compute_uv=False)
    return stretch.min() <= 0.0 or stretch.max() / stretch.min() - 1.0 > UNEVEN


def select_only(context, *objects, active=None):
    for obj in context.view_layer.objects:
        obj.select_set(False)
    for obj in objects:
        obj.select_set(True)
    context.view_layer.objects.active = active or objects[0]


_WEIGHT_DTYPE = np.dtype([("v", "=i4"), ("g", "=i4"), ("w", "=f4")])


def _weight_records(mesh):
    """Structured ``(v, g, w)`` view of ``mesh.angelo_vertex_group_weights``, or None if unavailable."""
    raw = getattr(mesh, "angelo_vertex_group_weights", None)
    if not isinstance(raw, (bytes, bytearray, memoryview)) or len(raw) % _WEIGHT_DTYPE.itemsize != 0:
        return None
    return np.frombuffer(raw, dtype=_WEIGHT_DTYPE)


def deform_names(rig):
    return {b.name for b in rig.data.bones if b.use_deform}


def unweighted(obj, rig):
    """How many of ``obj``'s vertices no deform bone weights."""
    deform = deform_names(rig)
    groups = {g.index for g in obj.vertex_groups if g.name in deform}
    n_verts = len(obj.data.vertices)
    if not groups or not n_verts:
        return n_verts
    records = _weight_records(obj.data)
    if records is None:
        return sum(1 for v in obj.data.vertices if not any(g.group in groups and g.weight > 0.0 for g in v.groups))
    if not len(records):
        return n_verts
    max_g = max(groups)
    lut = np.zeros(max_g + 1, dtype=bool)
    lut[list(groups)] = True
    g = records["g"]
    cand = np.flatnonzero((g >= 0) & (g <= max_g) & (records["w"] > 0.0))
    if not len(cand):
        return n_verts
    hits = cand[lut[g[cand]]]
    if not len(hits):
        return n_verts
    weighted = np.zeros(n_verts, dtype=bool)
    v = records["v"][hits]
    weighted[v[(v >= 0) & (v < n_verts)]] = True
    return int(n_verts - np.count_nonzero(weighted))


def _keep_bone_pieces(proxy, rig):
    """Remove the stand-in's loose parts no deform bone passes through (``rig_auto_body.bone_pieces``): the rest of
    the character's mesh takes its weights from the nearest face of the parts kept."""
    import bmesh
    mesh = proxy.data
    co = np.empty(len(mesh.vertices) * 3)
    mesh_buffers.read_positions(mesh, co)
    mesh.calc_loop_triangles()
    tri = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int64)
    mesh.loop_triangles.foreach_get("vertices", tri)
    into = np.array(proxy.matrix_world.inverted() @ rig.matrix_world)
    bones = [tuple((into @ np.append(np.array(point), 1.0))[:3] for point in (bone.head_local, bone.tail_local))
             for bone in rig.data.bones if bone.use_deform]
    keep = bone_pieces(co.reshape(-1, 3), tri.reshape(-1, 3), bones)
    if keep.all():
        return
    bm = bmesh.new()
    bm.from_mesh(mesh)
    bm.verts.ensure_lookup_table()
    bmesh.ops.delete(bm, geom=[v for v in bm.verts if not keep[v.index]], context='VERTS')
    bm.to_mesh(mesh)
    bm.free()


def voxel_size(height, matrix, low, high):
    """The stand-in's voxel in its own (the mesh's) space: ``height / PROXY_VOXELS`` in world units over the object's
    largest scale, never finer than ``PROXY_CAP`` voxels along its largest local extent."""
    scale = float(max(np.linalg.norm(np.asarray(matrix)[:3, :3], axis=0).max(), 1e-12))
    extent = float(max(np.asarray(high, float) - np.asarray(low, float)))
    return max(height / PROXY_VOXELS / scale, extent / PROXY_CAP, 1e-9)


def _stand_in(context, obj, height):
    """A voxel-remeshed copy of ``obj`` as evaluated (its own object and single-user mesh, no shape keys, no groups),
    at ``obj``'s place; the caller removes it."""
    depsgraph = context.evaluated_depsgraph_get()
    mesh = bpy.data.meshes.new_from_object(obj.evaluated_get(depsgraph), depsgraph=depsgraph)
    proxy = bpy.data.objects.new(obj.name + "_stand_in", mesh)
    proxy.matrix_world = obj.matrix_world
    for collection in obj.users_collection:
        collection.objects.link(proxy)
    proxy.vertex_groups.clear()
    co = np.empty(len(mesh.vertices) * 3)
    mesh_buffers.read_positions(mesh, co)
    co = co.reshape(-1, 3) if len(co) else np.zeros((1, 3))
    remesh = proxy.modifiers.new("Remesh", 'REMESH')
    remesh.mode = 'VOXEL'
    remesh.voxel_size = voxel_size(height, proxy.matrix_world, co.min(axis=0), co.max(axis=0))
    select_only(context, proxy)
    op("remesh", bpy.ops.object.modifier_apply, modifier=remesh.name)
    # Collapse flat torso/limb quads while preserving topologically separated high-curvature fingers so heat stays fast.
    if len(proxy.data.polygons) > int(PROXY_FACES * 1.2):
        dec = proxy.modifiers.new("Decimate", 'DECIMATE')
        dec.ratio = PROXY_FACES / len(proxy.data.polygons)
        op("remesh", bpy.ops.object.modifier_apply, modifier=dec.name)
    return proxy


def _proxy_weights(context, obj, rig, height):
    """Weights from a voxel-remeshed stand-in of ``obj`` (closed by construction), moved over by Data Transfer onto
    the deform bones' groups only, with automatic capsule fallback if heat weighting leaves any vertices unweighted."""
    proxy = _stand_in(context, obj, height)
    try:
        _keep_bone_pieces(proxy, rig)
        select_only(context, proxy, rig, active=rig)
        try:
            op("heat", bpy.ops.object.parent_set, type='ARMATURE_AUTO', keep_transform=True)
        except RigError:
            pass
        missing = _weights.unweighted_indices(proxy, rig)
        if len(missing):
            _weights.capsule_weights(proxy, rig, only_verts=missing)
        deform = deform_names(rig)
        for group in [g for g in obj.vertex_groups if g.name in deform]:
            obj.vertex_groups.remove(group)
        for modifier in [m for m in obj.modifiers if m.type == 'ARMATURE' and m.object == rig]:
            obj.modifiers.remove(modifier)
        transfer = obj.modifiers.new("Weights", 'DATA_TRANSFER')
        transfer.object = proxy
        transfer.use_vert_data = True
        transfer.data_types_verts = {'VGROUP_WEIGHTS'}
        transfer.vert_mapping = 'POLYINTERP_NEAREST'
        select_only(context, obj)
        op("stand_in", bpy.ops.object.modifier_move_to_index, modifier=transfer.name, index=0)
        op("stand_in", bpy.ops.object.datalayout_transfer, modifier=transfer.name)
        op("stand_in", bpy.ops.object.modifier_apply, modifier=transfer.name)
    finally:
        mesh = proxy.data
        bpy.data.objects.remove(proxy)
        bpy.data.meshes.remove(mesh)
    select_only(context, obj, rig, active=rig)
    op("parent", bpy.ops.object.parent_set, type='ARMATURE', keep_transform=True)


def skin(context, obj, rig, mode, height):
    """Skin ``obj`` to ``rig``: "heat" or "proxy" (see the module's text), with DQS volume preservation and weight hygiene."""
    how = "proxy"
    if mode != 'PROXY':
        select_only(context, obj, rig, active=rig)
        try:
            op("heat", bpy.ops.object.parent_set, type='ARMATURE_AUTO', keep_transform=True)
            how = "heat" if not unweighted(obj, rig) else "proxy"
        except RigError:
            how = "proxy"
    if how == "proxy":
        _proxy_weights(context, obj, rig, height)
    missing = _weights.unweighted_indices(obj, rig)
    if len(missing):
        _weights.capsule_weights(obj, rig, only_verts=missing)
    _weights.clean_weights(obj, rig, height)
    for mod in obj.modifiers:
        if mod.type == 'ARMATURE' and mod.object == rig:
            mod.use_deform_preserve_volume = True
    _armature_before_smoothing(context, obj, rig)
    return how


SMOOTHING = ('SUBSURF', 'MULTIRES')   # Deformed before they smooth (Blender's convention: Armature above them).


def _armature_before_smoothing(context, obj, rig):
    """The new Armature modifier goes just above the first Subdivision or Multires modifier (Blender appends it
    last); a Mirror or other modifier above those stays above it, so a mirrored half's groups still apply."""
    names = [m.name for m in obj.modifiers]
    armature = next((m.name for m in obj.modifiers if m.type == 'ARMATURE' and m.object == rig), None)
    smooth = next((i for i, m in enumerate(obj.modifiers) if m.type in SMOOTHING), None)
    if armature is None or smooth is None or names.index(armature) < smooth:
        return
    select_only(context, obj)
    op("parent", bpy.ops.object.modifier_move_to_index, modifier=armature, index=smooth)


def keep_parent(context, snapshot, rig, metarig):
    """The mesh gets its own parent back (if it had one), the rig and metarig go under it too, keeping their places;
    then the mesh must be where it was (``MOVED``)."""
    obj, parent = snapshot.obj, snapshot.parent
    if parent is not None:
        snapshot.put_parent_back()
        for made in (rig, metarig):
            world = made.matrix_world.copy()
            made.parent = parent
            made.matrix_parent_inverse = parent.matrix_world.inverted()
            made.matrix_world = world
    context.view_layer.update()
    moved = float(np.abs(np.array(obj.matrix_world) - np.array(snapshot.matrix)).max())
    if moved > MOVED * max(snapshot.size, 1e-9):
        raise RigError("moved", obj.name)


class Snapshot:
    """What a build may change: the objects, collections and texts that exist, and the mesh's parent, placement,
    modifiers and groups (with the weights of any group a deform bone's name would overwrite: ``keep_groups``)."""

    def __init__(self, obj, size=1.0):
        self.obj, self.size, self.objects = obj, size, set(bpy.data.objects)
        self.collections, self.texts = set(bpy.data.collections), set(bpy.data.texts)   # Rigify's widgets, its UI
        self.parent, self.parent_type, self.parent_bone = obj.parent, obj.parent_type, obj.parent_bone
        self.inverse, self.basis = obj.matrix_parent_inverse.copy(), obj.matrix_basis.copy()
        self.matrix = obj.matrix_world.copy()
        self.groups = [g.name for g in obj.vertex_groups]
        self.modifiers = {m.name for m in obj.modifiers}
        self.weights = {}   # group name -> (indices, weights): only the groups a build may overwrite
        self.children = []

    def watch_child(self, child):
        self.children.append((child, child.parent, child.parent_type, child.parent_bone,
                              child.matrix_parent_inverse.copy(), child.matrix_basis.copy(),
                              {g.name for g in child.vertex_groups}, {m.name for m in child.modifiers}))

    def keep_groups(self, names):
        """Keep the weights of the person's groups named in ``names`` (the deform bones'), before skinning."""
        index = {g.index: g.name for g in self.obj.vertex_groups if g.name in names}
        if not index:
            return
        rows = {name: ([], []) for name in index.values()}
        records = _weight_records(self.obj.data)
        if records is None:
            for vertex in self.obj.data.vertices:
                for element in vertex.groups:
                    name = index.get(element.group)
                    if name is not None:
                        rows[name][0].append(vertex.index)
                        rows[name][1].append(element.weight)
            self.weights.update(rows)
            return
        if len(records):
            max_g = max(index)
            lut = np.zeros(max_g + 1, dtype=bool)
            lut[list(index)] = True
            g = records["g"]
            cand = np.flatnonzero((g >= 0) & (g <= max_g))
            if len(cand):
                keep = cand[lut[g[cand]]]
                if len(keep):
                    kg = g[keep]
                    order = np.argsort(kg, kind="stable")
                    sg = kg[order]
                    sv = records["v"][keep][order].tolist()
                    sw = records["w"][keep][order].tolist()
                    cuts = np.flatnonzero(np.diff(sg)) + 1
                    starts = np.concatenate(([0], cuts)).tolist()
                    ends = np.concatenate((cuts, [len(sg)])).tolist()
                    for start, end in zip(starts, ends):
                        rows[index[int(sg[start])]] = (sv[start:end], sw[start:end])
        self.weights.update(rows)

    def _order_groups(self):
        """The person's groups back in their own order: one removed and made again by a failed build is last."""
        obj = self.obj
        if [g.name for g in obj.vertex_groups] == self.groups:
            return
        active = obj.vertex_groups.active_index
        try:
            with bpy.context.temp_override(object=obj, active_object=obj):
                for place, name in enumerate(self.groups):
                    group = obj.vertex_groups.get(name)
                    if group is None:
                        continue
                    obj.vertex_groups.active_index = group.index
                    for _ in range(group.index - place):
                        bpy.ops.object.vertex_group_move(direction='UP')
        except RuntimeError:   # Restoring after a failure: the weights are back; an order left is never a new error.
            pass
        obj.vertex_groups.active_index = min(active, len(obj.vertex_groups) - 1)

    def put_parent_back(self):
        obj = self.obj
        obj.parent = self.parent
        obj.parent_type, obj.parent_bone = self.parent_type, self.parent_bone
        obj.matrix_parent_inverse = self.inverse
        obj.matrix_basis = self.basis

    def restore(self):
        for made in [o for o in bpy.data.objects if o not in self.objects]:
            data = made.data
            bpy.data.objects.remove(made)
            if data is not None and data.users == 0:
                (bpy.data.armatures if isinstance(data, bpy.types.Armature) else bpy.data.meshes).remove(data)
        for collection in [c for c in bpy.data.collections if c not in self.collections]:
            bpy.data.collections.remove(collection)
        for text in [t for t in bpy.data.texts if t not in self.texts]:
            bpy.data.texts.remove(text)
        obj = self.obj
        for group in [g for g in obj.vertex_groups if g.name not in self.groups]:
            obj.vertex_groups.remove(group)
        for name, (indices, weights) in self.weights.items():
            group = obj.vertex_groups.get(name) or obj.vertex_groups.new(name=name)
            group.remove(range(len(obj.data.vertices)))
            by_weight = {}
            for vertex, weight in zip(indices, weights):   # One call per weight value, not per vertex.
                by_weight.setdefault(weight, []).append(vertex)
            for weight, vertices in by_weight.items():
                group.add(vertices, weight, 'REPLACE')
        self._order_groups()
        for modifier in [m for m in obj.modifiers if m.name not in self.modifiers]:
            obj.modifiers.remove(modifier)
        self.put_parent_back()
        for child, par, ptype, pbone, inv, bas, groups, mods in self.children:
            for g in [g for g in child.vertex_groups if g.name not in groups]:
                child.vertex_groups.remove(g)
            for m in [m for m in child.modifiers if m.name not in mods]:
                child.modifiers.remove(m)
            child.parent, child.parent_type, child.parent_bone = par, ptype, pbone
            child.matrix_parent_inverse, child.matrix_basis = inv, bas
