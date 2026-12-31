# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Exact float32 quantization & IPC vertex-face / edge-edge clearance certifier for Adaptive IPC Refinement."""

import numpy as np


def _point_tri_dist_sq(p, a, b, c):
    """Exact squared distance from point ``p`` to triangle ``(a, b, c)``."""
    ab, ac, ap = b - a, c - a, p - a
    d1, d2 = float(np.dot(ab, ap)), float(np.dot(ac, ap))
    if d1 <= 0.0 and d2 <= 0.0:
        d = p - a
        return float(np.dot(d, d))
    bp = p - b
    d3, d4 = float(np.dot(ab, bp)), float(np.dot(ac, bp))
    if d3 >= 0.0 and d4 <= d3:
        d = p - b
        return float(np.dot(d, d))
    vc = d1 * d4 - d3 * d2
    if vc <= 0.0 and d1 >= 0.0 and d3 <= 0.0:
        v = d1 / max(1e-18, d1 - d3)
        q = a + v * ab
        d = p - q
        return float(np.dot(d, d))
    cp = p - c
    d5, d6 = float(np.dot(ab, cp)), float(np.dot(ac, cp))
    if d6 >= 0.0 and d5 <= d6:
        d = p - c
        return float(np.dot(d, d))
    vb = d5 * d2 - d1 * d6
    if vb <= 0.0 and d2 >= 0.0 and d6 <= 0.0:
        w = d2 / max(1e-18, d2 - d6)
        q = a + w * ac
        d = p - q
        return float(np.dot(d, d))
    va = d3 * d6 - d5 * d4
    if va <= 0.0 and (d4 - d3) >= 0.0 and (d5 - d6) >= 0.0:
        w = (d4 - d3) / max(1e-18, (d4 - d3) + (d5 - d6))
        q = b + w * (c - b)
        d = p - q
        return float(np.dot(d, d))
    denom = 1.0 / max(1e-18, va + vb + vc)
    v, w = vb * denom, vc * denom
    q = a + ab * v + ac * w
    d = p - q
    return float(np.dot(d, d))


def _seg_seg_dist_sq(p1, q1, p2, q2):
    """Exact squared distance between 3D segments ``(p1, q1)`` and ``(p2, q2)``."""
    d1, d2, r = q1 - p1, q2 - p2, p1 - p2
    a, e, f = float(np.dot(d1, d1)), float(np.dot(d2, d2)), float(np.dot(d2, r))
    if a <= 1e-18 and e <= 1e-18:
        return float(np.dot(r, r))
    if a <= 1e-18:
        s, t = 0.0, max(0.0, min(1.0, f / e))
    else:
        c = float(np.dot(d1, r))
        if e <= 1e-18:
            t, s = 0.0, max(0.0, min(1.0, -c / a))
        else:
            b = float(np.dot(d1, d2))
            denom = a * e - b * b
            s = max(0.0, min(1.0, (b * f - c * e) / denom)) if denom > 1e-18 else 0.0
            t = (b * s + f) / e
            if t < 0.0:
                t, s = 0.0, max(0.0, min(1.0, -c / a))
            elif t > 1.0:
                t, s = 1.0, max(0.0, min(1.0, (b - c) / a))
    diff = (p1 + d1 * s) - (p2 + d2 * t)
    return float(np.dot(diff, diff))


def invert_affine_3x3(local_from_world):
    """Invert ``(r_inv_t, t_inv)`` so local float32 coords map back into exact world space."""
    if local_from_world is None:
        return None
    r_inv_t, t_inv = local_from_world
    r_fwd_t = np.linalg.inv(r_inv_t)
    return r_fwd_t, -(t_inv @ r_fwd_t)


def quantize_world_points_f32(pts_world, *, local_from_world=None, world_from_local=None):
    """Round-trip world points through Blender's exact local float32 vertex storage precision."""
    pts = np.asarray(pts_world, dtype=np.float64)
    if local_from_world is not None:
        r_inv_t, t_inv = local_from_world
        loc_f32 = (pts @ r_inv_t + t_inv).astype(np.float32).astype(np.float64)
        r_fwd_t, t_fwd = world_from_local if world_from_local is not None else invert_affine_3x3(local_from_world)
        return loc_f32 @ r_fwd_t + t_fwd
    return pts.astype(np.float32).astype(np.float64)


def quantize_child_tris_f32_valid(child_tris, coords_world, *, parent_normal=None, local_from_world=None, min_area=1e-12):
    """Quantize candidate child vertices to Blender float32 and certify non-degenerate area & consistent winding."""
    pts = np.asarray(coords_world, dtype=np.float64)
    used = sorted({int(i) for t in child_tris for i in t})
    if not used or not np.all(np.isfinite(pts[used])):
        return False
    if local_from_world is not None:
        r_inv_t, t_inv = local_from_world
        loc_f32 = (pts @ r_inv_t + t_inv).astype(np.float32).astype(np.float64)
        # Check in local float32 space directly (exact Blender mesh buffer storage precision!).
        q_pts = loc_f32
        # Scale parent normal approximately if needed — check consistency between f64-local and f32-local directly.
        ref_pts = pts @ r_inv_t + t_inv
    else:
        q_pts = pts.astype(np.float32).astype(np.float64)
        ref_pts = pts

    min_a2 = 2.0 * float(min_area)
    for i0, i1, i2 in child_tris:
        a, b, c = q_pts[i0], q_pts[i1], q_pts[i2]
        n_q = np.cross(b - a, c - a)
        a2_q = float(np.linalg.norm(n_q))
        if not np.isfinite(a2_q) or a2_q < min_a2:
            return False
        ra, rb, rc = ref_pts[i0], ref_pts[i1], ref_pts[i2]
        n_r = np.cross(rb - ra, rc - ra)
        a2_r = float(np.linalg.norm(n_r))
        if a2_r < min_a2:
            return False
        if float(np.dot(n_q, n_r)) <= 0.25 * a2_q * a2_r:
            return False
        if parent_normal is not None and local_from_world is None:
            pn_l = float(np.linalg.norm(parent_normal))
            if pn_l > 1e-12 and float(np.dot(n_q, parent_normal)) <= 0.25 * a2_q * pn_l:
                return False
    return True


def build_tri_aabb_cache(verts, tris):
    """Precompute float64 per-triangle AABBs for fast spatial clearance queries."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3)
    if len(t) == 0:
        return v, t, np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.float64)
    tv = v[t]
    return v, t, np.min(tv, axis=1), np.max(tv, axis=1)


def check_candidate_clearance(
    new_pts,
    new_segs,
    *,
    incident_verts=(),
    incident_tris=(),
    cloth_cache,
    min_clearance_m,
    collider_cache=None,
):
    """Verify every candidate midpoint and new child edge maintains >= ``min_clearance_m`` against non-incident cloth & colliders."""
    c_m = float(min_clearance_m)
    if c_m <= 1e-9:
        return True
    c_sq = (c_m - 1e-12) ** 2
    inc_v = set(int(x) for x in incident_verts)
    inc_t = set(int(x) for x in incident_tris)

    def _check_against_mesh(cache, *, is_collider=False):
        if cache is None:
            return True
        mv, mt, t_min, t_max = cache
        if len(mt) == 0:
            return True
        # 1. Vertex-face clearance for every newly inserted midpoint.
        for pt_item in new_pts:
            if isinstance(pt_item, tuple):
                pt, pt_skip_t = pt_item[0], pt_item[1]
                pt_skip_v = ()
            else:
                pt, pt_skip_t, pt_skip_v = pt_item, inc_t, inc_v
            eff_skip_t = () if is_collider else pt_skip_t
            eff_skip_v = () if is_collider else pt_skip_v
            lo, hi = pt - c_m, pt + c_m
            cand = np.nonzero(np.all(t_max >= lo, axis=1) & np.all(t_min <= hi, axis=1))[0]
            for ti in cand:
                iti = int(ti)
                if eff_skip_t and iti in eff_skip_t:
                    continue
                i0, i1, i2 = int(mt[iti, 0]), int(mt[iti, 1]), int(mt[iti, 2])
                if eff_skip_v and (i0 in eff_skip_v or i1 in eff_skip_v or i2 in eff_skip_v):
                    continue
                if _point_tri_dist_sq(pt, mv[i0], mv[i1], mv[i2]) < c_sq:
                    return False
        # 2. Edge-edge clearance for every newly introduced child edge/diagonal against non-incident edges.
        for seg_item in new_segs:
            if len(seg_item) >= 5:
                sa, sb, seg_skip_v, seg_skip_t, seg_skip_e = seg_item[:5]
            else:
                sa, sb, seg_skip_v = seg_item[:3]
                seg_skip_t, seg_skip_e = inc_t, ()
            # Collider vertex indices belong to a distinct mesh: NEVER skip collider vertices or edges using cloth indices!
            eff_skip_t = () if is_collider else seg_skip_t
            eff_skip_v = () if is_collider else seg_skip_v
            eff_skip_e = () if is_collider else seg_skip_e
            lo = np.minimum(sa, sb) - c_m
            hi = np.maximum(sa, sb) + c_m
            cand = np.nonzero(np.all(t_max >= lo, axis=1) & np.all(t_min <= hi, axis=1))[0]
            for ti in cand:
                iti = int(ti)
                if eff_skip_t and iti in eff_skip_t:
                    continue
                i0, i1, i2 = int(mt[iti, 0]), int(mt[iti, 1]), int(mt[iti, 2])
                for u, w in ((i0, i1), (i1, i2), (i2, i0)):
                    if eff_skip_v and (u in eff_skip_v or w in eff_skip_v):
                        continue
                    if eff_skip_e and ((u, w) if u < w else (w, u)) in eff_skip_e:
                        continue
                    if _seg_seg_dist_sq(sa, sb, mv[u], mv[w]) < c_sq:
                        return False
        return True

    if not _check_against_mesh(cloth_cache, is_collider=False):
        return False
    if collider_cache is not None and not _check_against_mesh(collider_cache, is_collider=True):
        return False
    return True


def check_intra_tri_children_clearance(sub_ts, loc_pts, min_clearance_m):
    """Verify newly non-incident child vertices, edges & triangles inside a subdivided parent tri meet clearance."""
    c_m = float(min_clearance_m)
    if c_m <= 1e-9 or len(sub_ts) < 2:
        return True
    c_sq = (c_m - 1e-12) ** 2
    child_edges, used_v = [], set()
    seen_e = set()
    for c0, c1, c2 in sub_ts:
        used_v.update((c0, c1, c2))
        for u, w in ((c0, c1), (c1, c2), (c2, c0)):
            ek = (u, w) if u < w else (w, u)
            if ek not in seen_e:
                seen_e.add(ek)
                child_edges.append(ek)
    # 1. Non-incident vertex vs child triangle / child edge (involving at least one newly inserted vertex >= 3).
    for v in used_v:
        pv = loc_pts[v]
        for c0, c1, c2 in sub_ts:
            if v not in (c0, c1, c2) and (v >= 3 or c0 >= 3 or c1 >= 3 or c2 >= 3):
                if _point_tri_dist_sq(pv, loc_pts[c0], loc_pts[c1], loc_pts[c2]) < c_sq:
                    return False
        for u, w in child_edges:
            if v != u and v != w and (v >= 3 or u >= 3 or w >= 3):
                if _seg_seg_dist_sq(pv, pv, loc_pts[u], loc_pts[w]) < c_sq:
                    return False
    # 2. Disjoint child edges (at least one vertex >= 3).
    n_e = len(child_edges)
    for i in range(n_e):
        u1, w1 = child_edges[i]
        for j in range(i + 1, n_e):
            u2, w2 = child_edges[j]
            if u1 != u2 and u1 != w2 and w1 != u2 and w1 != w2 and (u1 >= 3 or w1 >= 3 or u2 >= 3 or w2 >= 3):
                if _seg_seg_dist_sq(loc_pts[u1], loc_pts[w1], loc_pts[u2], loc_pts[w2]) < c_sq:
                    return False
    return True
