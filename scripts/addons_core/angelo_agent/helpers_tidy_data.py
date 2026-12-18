# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tidy Mesh's datablock eligibility, custom-normal lifecycle, distance metric and BMesh write-back."""

from fractions import Fraction

import bmesh
import bpy
import numpy as np

from . import helpers_scene as scene
from .helpers_spec import HelperError
from .helpers_weld_metric import WeldMetric

# These modifiers store topology-indexed grids, caches, or simulation state, with
# no general way for a topology operator to remap them through RNA.
INDEXED_MODIFIERS = frozenset({"MULTIRES", "MESH_CACHE", "MESH_SEQUENCE_CACHE", "CLOTH", "SOFT_BODY", "FLUID",
                               "DYNAMIC_PAINT", "PARTICLE_SYSTEM", "EXPLODE"})
# ~1.1 degrees: corner custom normals differing by more than this across a shared edge are marked Sharp
# before clearing custom normals so imported hard-surface props keep their creases.
_SHARP_DOT_LIMIT = 0.9998


def _indexed_users(objects):
    wanted = set(objects)
    users = bpy.data.user_map(subset=wanted, value_types={"OBJECT"})
    borrowers = wanted.union(*(users.values()))
    for owner in sorted(borrowers, key=lambda obj: obj.name):
        if owner.parent in wanted and owner.parent_type in {"VERTEX", "VERTEX_3"}:
            raise HelperError("tidy_index_binding", name=owner.parent.name, dependent=owner.name)
        for mod in owner.modifiers:
            if mod.type in {"SURFACE_DEFORM", "MESH_DEFORM"} and mod.is_bound:
                target = mod.target if mod.type == "SURFACE_DEFORM" else mod.object
                for obj in (owner, target):
                    if obj in wanted:
                        raise HelperError("tidy_index_binding", name=obj.name, dependent=mod.name)
            if owner not in wanted:
                continue
            if (mod.type in INDEXED_MODIFIERS or (mod.type == "HOOK" and len(mod.vertex_indices)) or
                    (mod.type in {"CORRECTIVE_SMOOTH", "LAPLACIANDEFORM"} and mod.is_bind)):
                raise HelperError("tidy_index_binding", name=owner.name, dependent=mod.name)


def has_custom_normals(mesh, bm=None):
    """Detect legacy INT16_2D split normals and Blender 5.3 free FLOAT_VECTOR custom_normal layers."""
    if mesh.has_custom_normals:
        return True
    if not mesh.is_editmode and mesh.attributes.get("custom_normal") is not None:
        return True
    if bm is not None:
        for domain in (bm.verts, bm.faces, bm.loops):
            if domain.layers.float_vector.get("custom_normal") is not None:
                return True
    return False


def strip_bmesh_custom_normals(bm):
    """Remove any BMesh custom_normal float-vector layers so planning does not block cleanup."""
    for domain in (bm.verts, bm.faces, bm.loops):
        layer = domain.layers.float_vector.get("custom_normal")
        if layer is not None:
            domain.layers.float_vector.remove(layer)


def mesh_targets(context, objects, *, clear_custom_normals=True):
    """Refuse the whole batch before planning if any mesh is ineligible."""
    objects = list(objects)
    scene.require_scene_objects(context, objects)
    meshes = [obj for obj in dict.fromkeys(objects) if obj.type == "MESH"]
    if not meshes:
        raise HelperError("tidy_no_meshes")
    editing = context.mode == "EDIT_MESH"
    edit_objects = scene.edit_set(context) if editing else set()
    for obj in meshes:
        mesh = obj.data
        if (editing and (obj not in edit_objects or obj.mode != "EDIT")) or editing != mesh.is_editmode:
            raise HelperError("tidy_edit_set", name=obj.name)
        scene.require_local(obj)
        scene.require_local(mesh)
        if mesh.users - int(mesh.use_fake_user) > 1:
            raise HelperError("tidy_shared_mesh", name=obj.name)
        if mesh.shape_keys is not None:
            scene.require_local(mesh.shape_keys)
        if has_custom_normals(mesh) and not clear_custom_normals:
            raise HelperError("tidy_custom_normals", name=mesh.name)
    _indexed_users(meshes)
    return meshes


def distance_frame(context, obj, distance):
    units = context.scene.unit_settings
    metres_per_unit = units.scale_length if units.system != "NONE" else 1.0
    linear = np.asarray(obj.matrix_world, dtype=np.float64)[:3, :3]
    if not np.isfinite(linear).all():
        raise HelperError("singular_transform", name=obj.name)
    return Fraction(distance) / Fraction(metres_per_unit), linear


def cleanup_distance(distance, linear, obj):
    """Return Blender's distance argument and the exact metric for a nonuniform frame."""
    try:
        stretch = np.linalg.svd(linear, compute_uv=False)
    except np.linalg.LinAlgError:
        stretch = None
    # SVD only selects the native shortcut. Its smallest stretch can round to
    # zero for an invertible frame, so WeldMetric's determinant decides rank.
    if stretch is not None and stretch[0] > 0 and stretch[0] - stretch[-1] <= np.finfo(np.float32).eps * stretch[0]:
        return float(distance) / float(stretch[0]), None
    try:
        return float(distance), WeldMetric(linear, distance)
    except ValueError:
        raise HelperError("singular_transform", name=obj.name) from None


def read_mesh(mesh):
    if mesh.is_editmode:
        live = bmesh.from_edit_mesh(mesh)
        copy = live.copy()
        copy.uv_select_sync_valid = live.uv_select_sync_valid
        return copy
    bm = bmesh.new()
    try:
        bm.from_mesh(mesh)
    except Exception:
        bm.free()
        raise
    return bm


def preserve_hard_edges_from_custom_normals(mesh, bm):
    """Mark sharp edges on `bm` wherever adjacent corner custom normals disagree so creases survive clearing."""
    if not has_custom_normals(mesh, bm):
        return 0
    if not mesh.is_editmode:
        n_loops = len(mesh.loops)
        n_edges = len(mesh.edges)
        if n_loops == 0 or n_edges == 0 or len(bm.edges) != n_edges:
            return 0
        normals = np.empty(n_loops * 3, dtype=np.float32)
        mesh.corner_normals.foreach_get("vector", normals)
        normals = normals.reshape(n_loops, 3)
        loop_edges = np.empty(n_loops, dtype=np.int32)
        loop_verts = np.empty(n_loops, dtype=np.int32)
        mesh.loops.foreach_get("edge_index", loop_edges)
        mesh.loops.foreach_get("vertex_index", loop_verts)
        poly_starts = np.empty(len(mesh.polygons), dtype=np.int32)
        poly_totals = np.empty(len(mesh.polygons), dtype=np.int32)
        mesh.polygons.foreach_get("loop_start", poly_starts)
        mesh.polygons.foreach_get("loop_total", poly_totals)
        next_loops = np.arange(n_loops, dtype=np.int32) + 1
        next_loops[poly_starts + poly_totals - 1] = poly_starts

        order = np.argsort(loop_edges, kind="mergesort")
        sorted_edges = loop_edges[order]
        same = np.flatnonzero(sorted_edges[:-1] == sorted_edges[1:])
        if same.size == 0:
            return 0
        l0 = order[same]
        l1 = order[same + 1]
        e_idx = sorted_edges[same]
        same_dir = loop_verts[l0] == loop_verts[l1]
        n0a = normals[l0]
        n0b = normals[next_loops[l0]]
        n1a = np.where(same_dir[:, None], normals[l1], normals[next_loops[l1]])
        n1b = np.where(same_dir[:, None], normals[next_loops[l1]], normals[l1])
        disagree = (np.sum(n0a * n1a, axis=1) < _SHARP_DOT_LIMIT) | (np.sum(n0b * n1b, axis=1) < _SHARP_DOT_LIMIT)
        sharp_edges = np.unique(e_idx[disagree])
        if sharp_edges.size == 0:
            return 0
        bm.edges.ensure_lookup_table()
        marked = 0
        for idx in sharp_edges:
            edge = bm.edges[int(idx)]
            if edge.smooth:
                edge.smooth = False
                marked += 1
        return marked

    # Edit Mode with Blender 5.3 free CORNER FLOAT_VECTOR custom normals: inspect BMesh layer directly.
    layer = bm.loops.layers.float_vector.get("custom_normal")
    if layer is None:
        return 0
    marked = 0
    for edge in bm.edges:
        if not edge.smooth or len(edge.link_loops) < 2:
            continue
        first = edge.link_loops[0]
        v0 = first.vert
        n0a = first[layer].normalized()
        n0b = first.link_loop_next[layer].normalized()
        for other in edge.link_loops[1:]:
            if other.vert == v0:
                n1a = other[layer].normalized()
                n1b = other.link_loop_next[layer].normalized()
            else:
                n1a = other.link_loop_next[layer].normalized()
                n1b = other[layer].normalized()
            if ((n0a.length > 0 and n1a.length > 0 and n0a.dot(n1a) < _SHARP_DOT_LIMIT) or
                    (n0b.length > 0 and n1b.length > 0 and n0b.dot(n1b) < _SHARP_DOT_LIMIT)):
                edge.smooth = False
                marked += 1
                break
    return marked


def snapshot_custom_normals(mesh):
    """Capture exact custom_normal attribute domain/type/values and sharp_edge flags for rollback."""
    if mesh.is_editmode:
        return None
    attr = mesh.attributes.get("custom_normal")
    if attr is None and not mesh.has_custom_normals:
        return None
    sharp_attr = mesh.attributes.get("sharp_edge")
    sharp_saved = None
    if sharp_attr is not None:
        buf = np.empty(len(sharp_attr.data), dtype=bool)
        sharp_attr.data.foreach_get("value", buf)
        sharp_saved = buf
    if attr is not None and attr.data_type == "FLOAT_VECTOR":
        vals = np.empty(len(attr.data) * 3, dtype=np.float32)
        attr.data.foreach_get("vector", vals)
        return {"kind": "FLOAT_VECTOR", "domain": attr.domain, "values": vals, "sharp": sharp_saved}
    n_loops = len(mesh.loops)
    vals = np.empty(n_loops * 3, dtype=np.float32)
    mesh.corner_normals.foreach_get("vector", vals)
    return {"kind": "INT16_2D", "domain": "CORNER", "values": vals.reshape(n_loops, 3).tolist(), "sharp": sharp_saved}


def clear_split_normals(mesh):
    """Remove stored custom_normal attribute of any domain/type on an Object Mode mesh."""
    attr = mesh.attributes.get("custom_normal")
    if attr is not None:
        mesh.attributes.remove(attr)


def restore_custom_normals(mesh, snapshot):
    """Restore previously snapshotted custom_normal attribute and sharp_edge flags on rollback."""
    if snapshot is None:
        return
    clear_split_normals(mesh)
    sharp_saved = snapshot.get("sharp")
    if sharp_saved is not None and len(sharp_saved) == len(mesh.edges):
        sharp_attr = mesh.attributes.get("sharp_edge") or mesh.attributes.new("sharp_edge", "BOOLEAN", "EDGE")
        sharp_attr.data.foreach_set("value", sharp_saved)
    elif sharp_saved is None and mesh.attributes.get("sharp_edge") is not None:
        mesh.attributes.remove(mesh.attributes["sharp_edge"])
    kind = snapshot["kind"]
    if kind == "FLOAT_VECTOR":
        vals = snapshot["values"]
        attr = mesh.attributes.new("custom_normal", "FLOAT_VECTOR", snapshot["domain"])
        if len(attr.data) * 3 != len(vals):
            raise RuntimeError("custom_normal domain length mismatch during rollback")
        attr.data.foreach_set("vector", vals)
        mesh.update()
        return
    normals = snapshot["values"]
    if len(normals) != len(mesh.loops):
        raise RuntimeError("custom_normal corner count mismatch during rollback")
    mesh.normals_split_custom_set(normals)
    mesh.update()


def write_mesh(mesh, planned):
    planned.to_mesh(mesh)
    mesh.update()
