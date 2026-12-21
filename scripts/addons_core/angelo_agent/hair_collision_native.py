# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native C++ multi-threaded BVH & clearance accelerator for Stylized Hair Sculpting.

Caches ``NativeBvh`` collider handles keyed by object identity + geometry/transform digest so
interactive 50ms live-wall edits never rebuild collider trees from scratch, and routes ring-rigid
clearance and point projection through ``bf_intern_angelo_deformable``.
"""

from collections import OrderedDict

import numpy as np

from .deformable_bvh_bridge import resolve_hair_clearance_native, try_create_native_bvh

_MAX_CACHED_COLLIDERS = 32
_NATIVE_BVH_CACHE = OrderedDict()


def clear_hair_bvh_cache():
    """Release all cached NativeBvh collider handles cleanly (called on load_pre / reclaim)."""
    for entry in _NATIVE_BVH_CACHE.values():
        bvh = entry.get("bvh")
        if bvh is not None:
            bvh.close()
    _NATIVE_BVH_CACHE.clear()


def _mesh_world_tris(obj, depsgraph=None):
    eval_obj = obj.evaluated_get(depsgraph) if depsgraph is not None else obj
    mesh = eval_obj.to_mesh() if depsgraph is not None else obj.data
    try:
        nv = len(mesh.vertices)
        mesh.calc_loop_triangles()
        nt = len(mesh.loop_triangles)
        if nv == 0 or nt == 0:
            return None, None
        verts = np.empty(nv * 3, dtype=np.float32)
        mesh.vertices.foreach_get("co", verts)
        verts = verts.reshape(nv, 3)
        mw = np.array(eval_obj.matrix_world, dtype=np.float32)
        verts = (verts @ mw[:3, :3].T) + mw[:3, 3]
        tris = np.empty(nt * 3, dtype=np.int32)
        mesh.loop_triangles.foreach_get("vertices", tris)
        tris = np.ascontiguousarray(tris.reshape(nt, 3), dtype=np.int32)
        # Ensure outward triangle winding (matching orient_bmesh_outward + mesh_transform.bake):
        # area-weighted signed flux relative to centroid catches both inverted-normal colliders
        # (det > 0) and mirrored transforms (det < 0); fall back to det < 0 for open/planar meshes.
        centroid = verts.mean(axis=0, dtype=np.float64)
        p0 = verts[tris[:, 0]].astype(np.float64)
        p1 = verts[tris[:, 1]].astype(np.float64)
        p2 = verts[tris[:, 2]].astype(np.float64)
        tri_centers = (p0 + p1 + p2) * (1.0 / 3.0) - centroid
        cross = np.cross(p1 - p0, p2 - p0)
        flux = 0.5 * float(np.einsum("ij,ij->", tri_centers, cross))
        if flux < -1e-9 or (abs(flux) <= 1e-9 and float(np.linalg.det(mw[:3, :3])) < 0.0):
            tris = np.ascontiguousarray(tris[:, [0, 2, 1]], dtype=np.int32)
        return np.ascontiguousarray(verts, dtype=np.float32), tris
    finally:
        if depsgraph is not None:
            eval_obj.to_mesh_clear()


def _get_cached_single_native_bvh(obj, depsgraph=None):
    """Return a cached world-space ``NativeBvh`` for one outward-oriented MESH object."""
    import hashlib
    v, t = _mesh_world_tris(obj, depsgraph=depsgraph)
    if v is None or t is None:
        return None
    h = hashlib.blake2b(digest_size=8)
    h.update(memoryview(v))
    h.update(memoryview(t))
    key = (obj.as_pointer(), len(v), len(t), h.digest())
    hit = _NATIVE_BVH_CACHE.get(key)
    if hit is not None:
        _NATIVE_BVH_CACHE.move_to_end(key)
        return hit["bvh"]
    bvh = try_create_native_bvh(v, t)
    if bvh is None:
        return None
    while len(_NATIVE_BVH_CACHE) >= _MAX_CACHED_COLLIDERS:
        _, old = _NATIVE_BVH_CACHE.popitem(last=False)
        if old.get("bvh") is not None:
            old["bvh"].close()
    _NATIVE_BVH_CACHE[key] = {"bvh": bvh}
    return bvh


def get_cached_native_collider(objects, depsgraph=None):
    """Return a tuple of cached per-object ``NativeBvh`` handles in world space, or ``None``.

    Keeping each collider in its own BVH ensures overlapping meshes (e.g. Head + Ear + InnerShell)
    never mask interior penetration of a smaller collider behind an adjacent surface.
    """
    valid = [o for o in objects if o is not None and o.type == "MESH" and o.data is not None]
    if not valid:
        return None
    bvhs = []
    for o in valid:
        bvh = _get_cached_single_native_bvh(o, depsgraph=depsgraph)
        if bvh is None:
            return None
        bvhs.append(bvh)
    return tuple(bvhs) if bvhs else None


def try_native_bmesh_clearance(bm, native_bvh, clearance_m, *, root_exempt_v=0.0, ring_groups=None):
    """Run native C++ clearance on ``bm`` in place using ``native_bvh``; return True if handled."""
    if native_bvh is None or clearance_m <= 0.0 or not bm.verts:
        return False
    bvhs = native_bvh if isinstance(native_bvh, (tuple, list)) else (native_bvh,)
    if not bvhs:
        return False
    bm.verts.ensure_lookup_table()
    nv = len(bm.verts)
    pos = np.array([[v.co.x, v.co.y, v.co.z] for v in bm.verts], dtype=np.float32)
    exempt = max(0.0, float(root_exempt_v))
    weights = np.ones(nv, dtype=np.float32)
    ring_offsets = None
    reordered = None

    if ring_groups:
        # Pack ring vertices contiguously if disjoint, else fall back to per-vertex weights.
        seen, flat, offs = set(), [], [0]
        disjoint = True
        for vf, idxs in ring_groups:
            w = 1.0 if exempt <= 1e-5 else _smoothstep(0.0, exempt, vf)
            for vi in idxs:
                if 0 <= vi < nv:
                    weights[vi] = w
                    if vi in seen:
                        disjoint = False
                    else:
                        seen.add(vi)
                        flat.append(vi)
            offs.append(len(flat))
        if disjoint and len(flat) == nv and len(offs) >= 2:
            reordered = np.array(flat, dtype=np.int32)
            pos_in = pos[reordered]
            weights_in = weights[reordered]
            ring_offsets = np.array(offs, dtype=np.int32)
        else:
            pos_in, weights_in = pos, weights
    else:
        if exempt > 1e-5:
            uv_layer = bm.loops.layers.uv.active
            if uv_layer is not None:
                for f in bm.faces:
                    for lp in f.loops:
                        weights[lp.vert.index] = _smoothstep(0.0, exempt, float(lp[uv_layer].uv.y))
        pos_in, weights_in = pos, weights

    cur_pos = pos_in
    total_moved = 0
    outer_passes = 2 if len(bvhs) > 1 else 1
    inner_iters = 4 if ring_offsets is not None else 6
    for _pass in range(outer_passes):
        pass_moved = 0
        for bvh in bvhs:
            res = resolve_hair_clearance_native(
                bvh, cur_pos, ring_offsets=ring_offsets, root_exempt_weights=weights_in,
                body_clearance=float(clearance_m) + 0.0004, max_iters=inner_iters,
                smooth_iters=0,
            )
            if res is None:
                return False
            cur_pos, moved = res
            pass_moved += moved
        total_moved += pass_moved
        if pass_moved == 0:
            break
    if total_moved > 0:
        if reordered is not None:
            pos[reordered] = cur_pos
        else:
            pos = cur_pos
        for i, v in enumerate(bm.verts):
            v.co = (float(pos[i, 0]), float(pos[i, 1]), float(pos[i, 2]))
    return True


def _smoothstep(edge0, edge1, x):
    span = edge1 - edge0
    if abs(span) < 1e-9:
        return 1.0 if x >= edge1 else 0.0
    t = max(0.0, min(1.0, (x - edge0) / span))
    return t * t * (3.0 - 2.0 * t)
