# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scene-scoped collision surfaces shared by Live Drape and timeline bakes."""

import bpy
import numpy as np

from . import card_scene, mesh_buffers
from .ui_text import rpt_, n_
from .display_text import Text


def _resolve_sim_target_and_colliders(context, target_name="", collider_names="", body_name=""):
    scope = card_scene.resolve(context)
    scene, layer = scope.scene, scope.view_layer()
    obj = scene.objects.get(target_name) if target_name else scope.active()
    if obj is None or obj.type != "MESH":
        raise ValueError(Text(n_("Select a cloth or soft-body mesh first")))
    explicit = [s.strip() for s in str(collider_names or "").split(",") if s.strip()]
    colliders = []
    for name in ([body_name] if body_name else []) + explicit:
        other = scene.objects.get(name)
        if other is None or other.type != "MESH" or other == obj:
            raise ValueError(Text(n_("Collider '{name}' must be a separate mesh in this scene"), name=name))
        if other not in colliders:
            colliders.append(other)
    if not explicit:
        from .studios.yarn_tailoring.spec import SWEEP_OWNER_ID_PROP, YARN_OWNER_ID_PROP
        colliders.extend(
            o for o in scope.selected()
            if o.type == "MESH" and o != obj and o not in colliders
            and SWEEP_OWNER_ID_PROP not in o and YARN_OWNER_ID_PROP not in o
        )
    scope.take([obj] + colliders)
    return scope, scene, layer, obj, colliders


def _extract_evaluated_colliders(colliders, depsgraph=None):
    """Extract evaluated world-space collider vertices and triangles for the current frame."""
    if not colliders:
        return None, None
    dg = depsgraph
    if dg is None:
        try:
            dg = bpy.context.evaluated_depsgraph_get()
        except (AttributeError, RuntimeError):
            dg = None
    all_v, all_t, v_off = [], [], 0
    for c in colliders:
        if c is None or c.type != "MESH":
            continue
        c_eval = c.evaluated_get(dg) if dg is not None else c
        mesh = c_eval.to_mesh()
        try:
            if mesh is None or not mesh.polygons:
                raise ValueError(Text(n_("Collider '{name}' has no evaluated faces"), name=c.name))
            mw = np.asarray(c_eval.matrix_world, dtype=np.float64)
            raw = np.empty(len(mesh.vertices) * 3, dtype=np.float32)
            mesh_buffers.read_positions(mesh, raw)
            pts = (raw.reshape(-1, 3) @ mw[:3, :3].T + mw[:3, 3]).astype(np.float32)
            # Blender tessellates concave polygons. A reflection reverses winding.
            mesh.calc_loop_triangles()
            tris = np.empty(len(mesh.loop_triangles) * 3, dtype=np.int32)
            mesh.loop_triangles.foreach_get("vertices", tris)
            tris = tris.reshape(-1, 3)
            if np.linalg.det(mw[:3, :3]) < 0:
                tris = tris[:, ::-1]
            all_v.append(pts)
            all_t.append(tris + v_off)
            v_off += len(pts)
        finally:
            c_eval.to_mesh_clear()
    return (np.concatenate(all_v), np.concatenate(all_t)) if all_v else (None, None)


def _make_evaluated_collider_query(col_v, col_t):
    """Build a NumPy BVH nearest-surface query directly from evaluated world-space collider arrays."""
    if col_v is None or col_t is None or not len(col_v) or not len(col_t):
        return None
    from mathutils.bvhtree import BVHTree
    from .cloth_refit_sim import make_bvh_body_query

    return make_bvh_body_query(
        BVHTree.FromPolygons(col_v.tolist(), col_t.tolist(), all_triangles=True),
        tuple(col_v[:, :2].mean(axis=0)),
    )
