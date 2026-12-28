# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Multi-surface BVHTree scene raycasting & moving-platform barycentric anchor resolver."""

from __future__ import annotations

import numpy as np

from ..solve.contacts import ContactAnchor, SurfaceCallback, flat_floor_surface


def _barycentric_coords(p: np.ndarray, a: np.ndarray, b: np.ndarray, c: np.ndarray) -> tuple[float, float, float]:
    v0 = b - a
    v1 = c - a
    v2 = p - a
    d00 = float(np.dot(v0, v0))
    d01 = float(np.dot(v0, v1))
    d11 = float(np.dot(v1, v1))
    d20 = float(np.dot(v2, v0))
    d21 = float(np.dot(v2, v1))
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-12:
        return (1.0, 0.0, 0.0)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    return (float(u), float(v), float(w))


def build_scene_surface_callback(
    scene,
    *,
    surface_objects: list[str] | None = None,
    exclude_objects: set[str] | None = None,
    fallback_floor_z: float = 0.0,
) -> SurfaceCallback:
    """Build a multi-mesh ``BVHTree`` raycast callback capped by ``max_ray_up`` (<= 0.35 leg length).

    Returns ``(hit_pos_3, hit_normal_3, {'object', 'tri', 'bary'})`` for moving-platform tracking.
    """
    from mathutils import Vector
    from mathutils.bvhtree import BVHTree

    excl = set(exclude_objects or ())
    if surface_objects:
        objs = [scene.objects.get(nm) for nm in surface_objects]
        objs = [o for o in objs if o is not None and o.type == "MESH" and o.name not in excl]
    else:
        objs = [
            o for o in scene.objects
            if o.type == "MESH" and o.name not in excl and not o.hide_viewport
        ]

    if not objs:
        return flat_floor_surface(fallback_floor_z)

    trees = []
    for obj in objs:
        me = obj.data
        mw = obj.matrix_world
        verts = [mw @ v.co for v in me.vertices]
        tris = []
        for poly in me.polygons:
            v_ids = list(poly.vertices)
            for k in range(1, len(v_ids) - 1):
                tris.append((v_ids[0], v_ids[k], v_ids[k + 1]))
        if not tris:
            continue
        bvh = BVHTree.FromPolygons([tuple(v) for v in verts], tris, all_triangles=True)
        verts_np = np.array([(v.x, v.y, v.z) for v in verts], dtype=np.float64)
        trees.append((obj.name, bvh, verts_np, tris))

    if not trees:
        return flat_floor_surface(fallback_floor_z)

    def _query(point: np.ndarray, up: np.ndarray, max_ray_up: float):
        pt = np.asarray(point, dtype=np.float64)
        u = np.asarray(up, dtype=np.float64)
        un = float(np.linalg.norm(u))
        u = u / un if un > 1e-9 else np.array((0.0, 0.0, 1.0))
        origin = Vector((pt[0] + u[0] * max_ray_up, pt[1] + u[1] * max_ray_up, pt[2] + u[2] * max_ray_up))
        direction = Vector((-u[0], -u[1], -u[2]))
        max_dist = float(max_ray_up) + 0.50

        best = None
        best_dist = float("inf")
        for oname, bvh, v_np, tris in trees:
            loc, nrm, idx, dist = bvh.ray_cast(origin, direction, max_dist)
            if loc is None or dist is None:
                continue
            if float(dist) < best_dist:
                best_dist = float(dist)
                hit_p = np.array((loc.x, loc.y, loc.z), dtype=np.float64)
                hit_n = np.array((nrm.x, nrm.y, nrm.z), dtype=np.float64)
                if float(np.dot(hit_n, u)) < 0.0:
                    hit_n = -hit_n
                i0, i1, i2 = tris[int(idx)]
                bary = _barycentric_coords(hit_p, v_np[i0], v_np[i1], v_np[i2])
                best = (hit_p, hit_n, {"object": oname, "tri": int(idx), "bary": bary})
        if best is not None:
            return best
        return flat_floor_surface(fallback_floor_z)(pt, u, max_ray_up)

    return _query


def resolve_barycentric_anchor(scene, anchor: ContactAnchor, frame: int) -> np.ndarray:
    """Evaluate a moving-platform barycentric anchor ``(object, tri, bary)`` at ``frame``."""
    if not anchor.object_name or anchor.tri_index < 0:
        return anchor.world_pos
    obj = scene.objects.get(anchor.object_name)
    if obj is None or obj.type != "MESH":
        return anchor.world_pos
    orig_frame = scene.frame_current
    try:
        scene.frame_set(int(frame))
        me = obj.data
        tris = []
        for poly in me.polygons:
            v_ids = list(poly.vertices)
            for k in range(1, len(v_ids) - 1):
                tris.append((v_ids[0], v_ids[k], v_ids[k + 1]))
        if anchor.tri_index >= len(tris):
            return anchor.world_pos
        i0, i1, i2 = tris[anchor.tri_index]
        mw = obj.matrix_world
        a = mw @ me.vertices[i0].co
        b = mw @ me.vertices[i1].co
        c = mw @ me.vertices[i2].co
        u, v, w = anchor.barycentric
        return np.array((
            u * a.x + v * b.x + w * c.x,
            u * a.y + v * b.y + w * c.y,
            u * a.z + v * b.z + w * c.z,
        ), dtype=np.float64)
    finally:
        scene.frame_set(orig_frame)
