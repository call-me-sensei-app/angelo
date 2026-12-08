# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tidy Mesh's datablock eligibility, distance metric and BMesh write-back."""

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


def mesh_targets(context, objects):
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
        if mesh.has_custom_normals:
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


def write_mesh(mesh, planned):
    planned.to_mesh(mesh)
    mesh.update()
