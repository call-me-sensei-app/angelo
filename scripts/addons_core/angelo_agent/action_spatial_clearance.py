# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure NumPy 3D clearance, strict crossing, and per-component containment kernel (no bpy)."""

import math
import numpy as np

from . import character_geometry, triangle_distance
from .refusal_codes import RefusalError

MAX_CROSSING_PAIRS = 4_000_000
MAX_WINDING_WORK = 4_000_000
MAX_COMPONENTS = 128


def winding_numbers(points, triangles, *, spend=None):
    """Exact generalized winding number of each 3D point wrt triangles (Van Oosterom-Strackee)."""
    pts = np.asarray(points, dtype=np.float64).reshape(-1, 3)
    tris = np.asarray(triangles, dtype=np.float64).reshape(-1, 3, 3)
    if len(pts) == 0 or len(tris) == 0:
        return np.zeros(len(pts), dtype=np.float64)
    if spend is not None:
        spend(min(len(pts) * len(tris), MAX_WINDING_WORK))
    out = np.zeros(len(pts), dtype=np.float64)
    chunk = max(1, min(len(pts), 200_000 // max(1, len(tris))))
    for start in range(0, len(pts), chunk):
        p = pts[start:start + chunk, None, :]
        a = tris[None, :, 0, :] - p
        b = tris[None, :, 1, :] - p
        c = tris[None, :, 2, :] - p
        la = np.linalg.norm(a, axis=2)
        lb = np.linalg.norm(b, axis=2)
        lc = np.linalg.norm(c, axis=2)
        num = np.einsum('ijk,ijk->ij', a, np.cross(b, c))
        den = (la * lb * lc + np.einsum('ijk,ijk->ij', a, b) * lc
               + np.einsum('ijk,ijk->ij', b, c) * la + np.einsum('ijk,ijk->ij', c, a) * lb)
        omega = 2.0 * np.arctan2(num, den)
        out[start:start + chunk] = omega.sum(axis=1) / (4.0 * math.pi)
    return out


def _strictly_crosses(p, q, a, b, c, plane_eps=1e-7):
    """Whether open segment (p, q) strictly crosses the open interior of triangle (a, b, c)."""
    n, usable = triangle_distance._normal(a, b, c)
    n_sq = triangle_distance._dot(n, n)
    n_len = np.sqrt(np.maximum(n_sq, 1e-300))
    unit_n = n / n_len[:, None]
    dp = triangle_distance._dot(p - a, unit_n)
    dq = triangle_distance._dot(q - a, unit_n)
    straddles = usable & (((dp > plane_eps) & (dq < -plane_eps)) | ((dp < -plane_eps) & (dq > plane_eps)))
    if not straddles.any():
        return False
    p_s, q_s, a_s, b_s, c_s = p[straddles], q[straddles], a[straddles], b[straddles], c[straddles]
    n_s, n_sq_s = n[straddles], n_sq[straddles]
    dp_s, dq_s = dp[straddles], dq[straddles]
    hit = p_s + (q_s - p_s) * (dp_s / (dp_s - dq_s))[:, None]
    # Strictly positive barycentric margin excludes shared edges/vertices on offset flush contact.
    c1 = triangle_distance._dot(np.cross(b_s - a_s, hit - a_s), n_s)
    c2 = triangle_distance._dot(np.cross(c_s - b_s, hit - b_s), n_s)
    c3 = triangle_distance._dot(np.cross(a_s - c_s, hit - c_s), n_s)
    tol = 1e-7 * n_sq_s
    return bool(((c1 > tol) & (c2 > tol) & (c3 > tol)).any())


def _has_strict_triangle_crossing(tree_a, tree_b, plane_eps, *, spend=None):
    """Walk Morton BVH pair with bounded leaf-pair expansion looking for any strictly crossing triangle pair."""
    hit, tested = [False], [0]

    def keep(_a, _b):
        return np.full(len(_a), not hit[0], dtype=bool)

    def leaves(leaf_a, leaf_b):
        if hit[0]:
            return
        for l_start in range(0, len(leaf_a), 256):
            if hit[0]:
                return
            ta, tb = triangle_distance._leaf_pairs(
                tree_a, tree_b, leaf_a[l_start:l_start + 256], leaf_b[l_start:l_start + 256], same=False
            )
            if not len(ta):
                continue
            tested[0] += len(ta)
            if tested[0] > MAX_CROSSING_PAIRS:
                raise RefusalError('Spatial crossing check exceeded bounded triangle-pair budget',
                                  code='LIMIT_EXCEEDED')
            if spend is not None:
                spend(len(ta))
            near = triangle_distance._box_gap(
                tree_a.tri_low[ta], tree_a.tri_high[ta], tree_b.tri_low[tb], tree_b.tri_high[tb]
            ) <= plane_eps
            ta, tb = ta[near], tb[near]
            for start in range(0, len(ta), triangle_distance.CHUNK):
                a_tris = tree_a.triangles[ta[start:start + triangle_distance.CHUNK]]
                b_tris = tree_b.triangles[tb[start:start + triangle_distance.CHUNK]]
                for one, other in ((a_tris, b_tris), (b_tris, a_tris)):
                    oa, ob, oc = other[:, 0], other[:, 1], other[:, 2]
                    for i in range(3):
                        if _strictly_crosses(one[:, i], one[:, (i + 1) % 3], oa, ob, oc, plane_eps=plane_eps):
                            hit[0] = True
                            return

    triangle_distance._walk(tree_a, tree_b, False, lambda: plane_eps, keep, leaves, None)
    return hit[0]


def _decompose_components(tris):
    """Partition triangles into connected welded components with closed-shell & outward-winding facts."""
    n_tris = len(tris)
    if n_tris == 0:
        return []
    flat = tris.reshape(-1, 3)
    lo, hi = flat.min(axis=0), flat.max(axis=0)
    scale = max(float(np.max(hi - lo)), 1e-12)
    weld_tol = max(1e-12, 1e-6 * scale)
    tri_idx = np.arange(n_tris * 3, dtype=np.int64).reshape(n_tris, 3)
    welded = character_geometry.weld(flat, tri_idx, weld_tol)
    n_v = int(welded.max()) + 1
    shell_of = character_geometry.shells(welded, n_v)
    n_shells = int(shell_of.max()) + 1
    order = np.argsort(shell_of, kind='stable')
    counts = np.bincount(shell_of, minlength=n_shells)
    groups = np.split(order, np.cumsum(counts[:-1])) if n_shells > 1 else [order]
    components = []
    stride = np.int64(n_v + 1)
    for idxs in groups:
        w = welded[idxs]
        ea = np.concatenate((w[:, 0], w[:, 1], w[:, 2]))
        eb = np.concatenate((w[:, 1], w[:, 2], w[:, 0]))
        if (ea == eb).any():
            closed = False
        else:
            ekeys = np.minimum(ea, eb) * stride + np.maximum(ea, eb)
            _, ecnts = np.unique(ekeys, return_counts=True)
            closed = bool((ecnts == 2).all())
        c_tris = tris[idxs]
        if closed:
            vol = float(np.einsum('ij,ij->i', c_tris[:, 0], np.cross(c_tris[:, 1], c_tris[:, 2])).sum() / 6.0)
            if vol < 0.0:
                c_tris = c_tris[:, ::-1]
        components.append({'tris': c_tris, 'closed': closed,
                           'lo': c_tris.min(axis=(0, 1)), 'hi': c_tris.max(axis=(0, 1))})
    return components


def _component_sample_points(comp, target_lo, target_hi, *, surface_touching, max_samples=32):
    """Scale-aware representative points for component ``comp`` inside ``(target_lo, target_hi)``."""
    tris = comp['tris']
    margin = max(1e-12, 1e-5 * float(np.max(target_hi - target_lo)))
    if not surface_touching:
        verts = tris.reshape(-1, 3)
        pts = verts[((verts >= target_lo - margin) & (verts <= target_hi + margin)).all(axis=1)]
    else:
        min_dim = float(np.min(comp['hi'] - comp['lo']))
        if min_dim <= 1e-12:
            return np.zeros((0, 3), dtype=np.float64)
        nudge = min(1e-4, 0.05 * min_dim)
        centers = tris.mean(axis=1)
        n, usable = triangle_distance._normal(tris[:, 0], tris[:, 1], tris[:, 2])
        n_len = np.sqrt(np.maximum(triangle_distance._dot(n, n), 1e-300))
        pts = centers[usable] - nudge * (n / n_len[:, None])[usable]
        pts = pts[((pts >= target_lo - margin) & (pts <= target_hi + margin)).all(axis=1)]
    if len(pts) > max_samples:
        pts = pts[::max(1, len(pts) // max_samples)][:max_samples]
    return pts


def _box_overlaps(lo_a, hi_a, lo_b, hi_b, eps):
    return bool((lo_a <= hi_b + eps).all() and (lo_b <= hi_a + eps).all())


def classify_clearance_state(dist_m, intersecting, *, contact_mm=0.5, near_gap_mm=5.0):
    """Classify exact clearance into Baku-parity states: INTERSECTING / CONTACT / NEAR_GAP / DISJOINT."""
    if intersecting:
        return 'INTERSECTING'
    if not math.isfinite(dist_m):
        return 'DISJOINT'
    gap_mm = float(dist_m) * 1000.0
    if gap_mm <= float(contact_mm):
        return 'CONTACT'
    if gap_mm <= float(near_gap_mm):
        return 'NEAR_GAP'
    return 'DISJOINT'


def mesh_clearance_triangles(triangles_a, triangles_b, *, spend=None, contact_mm=0.5, near_gap_mm=5.0):
    """Exact 3D surface distance, AABB gap, intersection and per-component solid containment."""
    a = np.asarray(triangles_a, dtype=np.float64).reshape(-1, 3, 3)
    b = np.asarray(triangles_b, dtype=np.float64).reshape(-1, 3, 3)
    if len(a) == 0 or len(b) == 0:
        return {
            'min_distance': math.inf, 'surface_distance': math.inf,
            '_raw_min_distance': math.inf, '_raw_surface_distance': math.inf,
            'intersecting': False, 'touching': False, 'contained': None,
            'aabb_gap': math.inf, 'empty': True,
            'state': 'DISJOINT', 'gap_mm': math.inf, 'penetration_mm': 0.0,
        }
    if not np.isfinite(a).all() or not np.isfinite(b).all():
        raise RefusalError('mesh_clearance encountered non-finite triangle coordinates', code='VALIDATION')

    lo_a, hi_a = a.min(axis=(0, 1)), a.max(axis=(0, 1))
    lo_b, hi_b = b.min(axis=(0, 1)), b.max(axis=(0, 1))
    aabb_gap = float(np.linalg.norm(np.maximum(0.0, np.maximum(lo_a - hi_b, lo_b - hi_a))))
    min_scale = min(max(float(np.max(hi_a - lo_a)), 1e-12), max(float(np.max(hi_b - lo_b)), 1e-12))
    surf_eps = min(1e-6, max(1e-12, 1e-4 * min_scale))

    tree_a = triangle_distance.Tree(a, np.zeros(len(a), dtype=np.int64))
    tree_b = triangle_distance.Tree(b, np.ones(len(b), dtype=np.int64))
    work = {'node_pairs': 0, 'triangle_pairs': 0}
    with np.errstate(over='ignore', invalid='ignore'):
        surf_dist = float(triangle_distance.gap(tree_a, tree_b, label=0, work=work))
    if not math.isfinite(surf_dist):
        raise RefusalError('mesh_clearance produced non-finite surface distance', code='VALIDATION')
    if spend is not None:
        spend(work['triangle_pairs'])

    touching = surf_dist <= surf_eps
    contained = None
    intersecting = False

    if aabb_gap <= surf_eps:
        if touching and _has_strict_triangle_crossing(tree_a, tree_b, surf_eps, spend=spend):
            intersecting = True
        comps_a, comps_b = _decompose_components(a), _decompose_components(b)
        if len(comps_a) > MAX_COMPONENTS or len(comps_b) > MAX_COMPONENTS:
            raise RefusalError('Spatial containment check exceeded component count budget', code='LIMIT_EXCEEDED')
        closed_a = [c for c in comps_a if c['closed']]
        closed_b = [c for c in comps_b if c['closed']]

        a_in_b_flags = []
        for ca in comps_a:
            in_any = False
            for cb in closed_b:
                if not _box_overlaps(ca['lo'], ca['hi'], cb['lo'], cb['hi'], surf_eps):
                    continue
                pts = _component_sample_points(ca, cb['lo'], cb['hi'], surface_touching=touching)
                if len(pts) and (np.abs(winding_numbers(pts, cb['tris'], spend=spend)) > 0.5).any():
                    intersecting = in_any = True
                    break
            a_in_b_flags.append(in_any)

        b_in_a_flags = []
        for cb in comps_b:
            in_any = False
            for ca in closed_a:
                if not _box_overlaps(cb['lo'], cb['hi'], ca['lo'], ca['hi'], surf_eps):
                    continue
                pts = _component_sample_points(cb, ca['lo'], ca['hi'], surface_touching=touching)
                if len(pts) and (np.abs(winding_numbers(pts, ca['tris'], spend=spend)) > 0.5).any():
                    intersecting = in_any = True
                    break
            b_in_a_flags.append(in_any)

        if not touching:
            if comps_a and closed_b and all(a_in_b_flags):
                contained = 'A_IN_B'
            elif comps_b and closed_a and all(b_in_a_flags):
                contained = 'B_IN_A'

    raw_min = 0.0 if intersecting else surf_dist
    state = classify_clearance_state(raw_min, bool(intersecting), contact_mm=contact_mm, near_gap_mm=near_gap_mm)
    return {
        'min_distance': round(float(raw_min), 7),
        'surface_distance': round(float(surf_dist), 7),
        '_raw_min_distance': float(raw_min),
        '_raw_surface_distance': float(surf_dist),
        'intersecting': bool(intersecting),
        'touching': bool(touching),
        'contained': contained,
        'aabb_gap': round(float(aabb_gap), 7),
        'state': state,
        'gap_mm': round(float(raw_min) * 1000.0, 4),
        'penetration_mm': 0.0,
    }


def mesh_clearance_indexed(
    verts_a,
    tris_a,
    verts_b,
    tris_b,
    *,
    contact_mm=0.5,
    near_gap_mm=5.0,
    bvh_a=None,
    bvh_b=None,
    spend=None,
):
    """Exact pairwise clearance preferring native C++ BVH4 when available, else pure-NumPy fallback."""
    if spend is None:
        try:
            from .deformable_bvh_bridge import bvh4_native_available, try_create_native_bvh4
            if bvh4_native_available():
                own_a = bvh_a is None
                own_b = bvh_b is None
                ha = bvh_a if not own_a else try_create_native_bvh4(verts_a, tris_a)
                hb = bvh_b if not own_b else try_create_native_bvh4(verts_b, tris_b)
                if ha is not None and hb is not None:
                    try:
                        return ha.clearance(hb, contact_mm=contact_mm, near_gap_mm=near_gap_mm)
                    finally:
                        if own_a:
                            ha.close()
                        if own_b:
                            hb.close()
                if own_a and ha is not None:
                    ha.close()
                if own_b and hb is not None:
                    hb.close()
        except Exception:
            pass
    va = np.asarray(verts_a, dtype=np.float64).reshape(-1, 3)
    ta = np.asarray(tris_a, dtype=np.int64).reshape(-1, 3)
    vb = np.asarray(verts_b, dtype=np.float64).reshape(-1, 3)
    tb = np.asarray(tris_b, dtype=np.int64).reshape(-1, 3)
    if len(va) == 0 or len(ta) == 0 or len(vb) == 0 or len(tb) == 0:
        return mesh_clearance_triangles(np.zeros((0, 3, 3)), np.zeros((0, 3, 3)), contact_mm=contact_mm, near_gap_mm=near_gap_mm)
    return mesh_clearance_triangles(va[ta], vb[tb], spend=spend, contact_mm=contact_mm, near_gap_mm=near_gap_mm)


_STATE_SEVERITY = {
    'DISJOINT': 0,
    'NEAR_GAP': 1,
    'CONTACT': 2,
    'INTERSECTING': 3,
}


def measure_clearance_frames(
    frame_provider,
    frames,
    *,
    contact_mm=0.5,
    near_gap_mm=5.0,
    static_names=(),
    fail_on_states=('INTERSECTING',),
):
    """Evaluate pairwise clearance across sampled frames with static BVH4 caching.

    ``frame_provider(frame)`` must return an iterable of
    ``(name_a, verts_a, tris_a, name_b, verts_b, tris_b)`` tuples for that frame.
    Static objects listed in ``static_names`` build their native BVH4 once and reuse it
    across all sampled frames.
    """
    from .deformable_bvh_bridge import try_create_native_bvh4

    frame_list = [int(f) for f in frames]
    static_set = set(static_names or ())
    fail_states = set(fail_on_states or ('INTERSECTING',))
    static_bvhs = {}
    per_frame = []
    failing_frames = []
    worst_frame = None
    worst_state = 'DISJOINT'
    worst_gap_mm = math.inf
    worst_pen_mm = 0.0
    worst_pair = None
    try:
        for fr in frame_list:
            pairs = list(frame_provider(fr) or ())
            frame_records = []
            frame_failed = False
            frame_bvhs = {}
            try:
                for name_a, va, ta, name_b, vb, tb in pairs:
                    if name_a in static_set:
                        ba = static_bvhs.get(name_a)
                        if ba is None and len(va) and len(ta):
                            ba = try_create_native_bvh4(va, ta)
                            if ba is not None:
                                static_bvhs[name_a] = ba
                    else:
                        ba = frame_bvhs.get(name_a)
                        if ba is None and len(va) and len(ta):
                            ba = try_create_native_bvh4(va, ta)
                            if ba is not None:
                                frame_bvhs[name_a] = ba
                    if name_b in static_set:
                        bb = static_bvhs.get(name_b)
                        if bb is None and len(vb) and len(tb):
                            bb = try_create_native_bvh4(vb, tb)
                            if bb is not None:
                                static_bvhs[name_b] = bb
                    else:
                        bb = frame_bvhs.get(name_b)
                        if bb is None and len(vb) and len(tb):
                            bb = try_create_native_bvh4(vb, tb)
                            if bb is not None:
                                frame_bvhs[name_b] = bb
                    res = mesh_clearance_indexed(
                        va, ta, vb, tb,
                        contact_mm=contact_mm, near_gap_mm=near_gap_mm,
                        bvh_a=ba, bvh_b=bb,
                    )
                    state = res.get('state', 'DISJOINT')
                    gap_mm = float(res.get('gap_mm', math.inf))
                    pen_mm = float(res.get('penetration_mm', 0.0))
                    rec = {
                        'pair': [name_a, name_b],
                        'state': state,
                        'gap_mm': gap_mm,
                        'penetration_mm': pen_mm,
                        'intersecting': bool(res.get('intersecting')),
                        'contained': res.get('contained'),
                    }
                    frame_records.append(rec)
                    if state in fail_states:
                        frame_failed = True
                    worse = (
                        _STATE_SEVERITY.get(state, 0) > _STATE_SEVERITY.get(worst_state, 0)
                        or (
                            _STATE_SEVERITY.get(state, 0) == _STATE_SEVERITY.get(worst_state, 0)
                            and (pen_mm > worst_pen_mm or (pen_mm == worst_pen_mm and gap_mm < worst_gap_mm))
                        )
                    )
                    if worst_frame is None or worse:
                        worst_frame = fr
                        worst_state = state
                        worst_gap_mm = gap_mm
                        worst_pen_mm = pen_mm
                        worst_pair = [name_a, name_b]
            finally:
                for handle in frame_bvhs.values():
                    try:
                        handle.close()
                    except Exception:
                        pass
            if frame_failed:
                failing_frames.append(fr)
            per_frame.append({'frame': fr, 'failed': frame_failed, 'pairs': frame_records})
    finally:
        for handle in static_bvhs.values():
            try:
                handle.close()
            except Exception:
                pass
    return {
        'ok': len(failing_frames) == 0,
        'frames_evaluated': len(frame_list),
        'failing_frames': failing_frames,
        'worst_frame': worst_frame,
        'worst_state': worst_state,
        'worst_gap_mm': round(worst_gap_mm, 4) if math.isfinite(worst_gap_mm) else None,
        'worst_penetration_mm': round(worst_pen_mm, 4),
        'worst_pair': worst_pair,
        'static_cached_objects': sorted(static_bvhs.keys()),
        'per_frame': per_frame,
    }
