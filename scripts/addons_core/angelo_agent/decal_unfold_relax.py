# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vectorized 2D rigid Procrustes chart relaxation for doubly-curved Conform decals (pure NumPy, Blender-free).

Exact zero-op fixed point on developable surfaces (planes, cylinders, cones, corrugated sheets, box folds:
exits immediately when ``max_stretch <= 1.005``). On doubly-curved meshes (spheres, domes, saddles, organic
limbs), distributes Gaussian curvature smoothly across the unfolded chart using ``np.bincount`` over-relaxed
Jacobi Procrustes iterations:

* Branch-safe vertex welding preserves cut-locus seams behind 180-360 deg wraps.
* Exact ``seed_point`` barycentric anchoring prevents click-point drift.
* Per-triangle orientation/stretch fallback guarantees zero interior holes and monotonic distortion reduction.
"""

from __future__ import annotations

import math

import numpy as np

_RELAX_SKIP_STRETCH = 1.005
_MAX_STRETCH = 2.0


def chart_stretches(tris, tri_uv):
    """Vectorized ``(area2, s_max, s_min)`` for every triangle in ``tris`` ((K, 3, 3)) -> ``tri_uv`` ((K, 3, 2))."""
    k = len(tris)
    if k == 0:
        z = np.empty(0, dtype=np.float64)
        return z, z, z
    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    l1 = np.linalg.norm(e1, axis=1)
    ok1 = np.isfinite(l1) & (l1 > 1e-18)
    u1 = e1 / np.where(ok1, l1, 1.0)[:, None]
    x2 = np.einsum("ij,ij->i", e2, u1)
    perp = e2 - x2[:, None] * u1
    y2 = np.linalg.norm(perp, axis=1)
    ok = ok1 & np.isfinite(y2) & (y2 > 1e-18)
    safe_l1 = np.where(ok, l1, 1.0)
    safe_y2 = np.where(ok, y2, 1.0)

    du1 = tri_uv[:, 1] - tri_uv[:, 0]
    du2 = tri_uv[:, 2] - tri_uv[:, 0]
    area2 = 0.5 * (du1[:, 0] * du2[:, 1] - du1[:, 1] * du2[:, 0])

    j00 = du1[:, 0] / safe_l1
    j10 = du1[:, 1] / safe_l1
    j01 = (du2[:, 0] - j00 * x2) / safe_y2
    j11 = (du2[:, 1] - j10 * x2) / safe_y2

    frob = j00 * j00 + j01 * j01 + j10 * j10 + j11 * j11
    det = np.abs(j00 * j11 - j01 * j10)
    disc = np.sqrt(np.maximum(frob * frob - 4.0 * det * det, 0.0))
    s_max = np.where(ok, np.sqrt(np.maximum(0.5 * (frob + disc), 0.0)), 1e9)
    s_min = np.where(ok, np.sqrt(np.maximum(0.5 * (frob - disc), 0.0)), 0.0)
    area2 = np.where(ok, area2, 0.0)
    return area2, s_max, s_min


def _branch_vertex_ids(tri_uv, welded_sub, branch_tol):
    """Assign compact vertex IDs splitting welded vertices whose raw UVs disagree across a cut-locus seam."""
    k = len(tri_uv)
    flat_w = welded_sub.reshape(-1)
    flat_uv = tri_uv.reshape(-1, 2)
    order = np.argsort(flat_w, kind="stable")
    sw = flat_w[order]
    suv = flat_uv[order]

    # Walk welded-vertex runs (typically 2-6 corners per vertex; fast even for 10k corners).
    diff = np.empty(len(sw) + 1, dtype=bool)
    diff[0] = True
    diff[-1] = True
    if len(sw) > 1:
        diff[1:-1] = sw[1:] != sw[:-1]
    starts = np.nonzero(diff)[0]
    ends = starts[1:]
    starts = starts[:-1]

    # Fast check: if every run's UV span is within branch_tol (99%+ of charts without a cut-locus seam),
    # use direct welded vertex indices with zero Python loop!
    tol2 = float(branch_tol) * float(branch_tol)
    _, inv = np.unique(flat_w, return_inverse=True)
    n_v = int(inv.max()) + 1 if len(inv) else 0
    first_idx = np.zeros(n_v, dtype=np.int64)
    first_idx[inv] = np.arange(len(inv), dtype=np.int64)
    d2 = np.sum((flat_uv - flat_uv[first_idx[inv]]) ** 2, axis=1)
    if len(d2) == 0 or float(d2.max()) <= tol2:
        return inv.reshape(k, 3).astype(np.int64), n_v

    # Cut-locus seam present: cluster only vertices whose corners exceed branch_tol.
    out = np.empty(len(sw), dtype=np.int64)
    next_id = 0
    for s, e in zip(starts, ends):
        if e - s == 1:
            out[s] = next_id
            next_id += 1
            continue
        pts = suv[s:e]
        dmax = float(np.sum((pts - pts[0]) ** 2, axis=1).max())
        if dmax <= tol2:
            out[s:e] = next_id
            next_id += 1
            continue
        # Greedy single-linkage cluster per welded vertex (degree <= 12).
        reps = []
        rep_ids = []
        for pos in range(s, e):
            p = suv[pos]
            assigned = -1
            for r_idx, rep in enumerate(reps):
                if float((p[0] - rep[0]) ** 2 + (p[1] - rep[1]) ** 2) <= tol2:
                    assigned = rep_ids[r_idx]
                    break
            if assigned < 0:
                assigned = next_id
                next_id += 1
                reps.append(p)
                rep_ids.append(assigned)
            out[pos] = assigned
    final = np.empty(len(sw), dtype=np.int64)
    final[order] = out
    return final.reshape(k, 3), next_id


def _barycentric_3d(tri, point):
    a, b, c = tri[0], tri[1], tri[2]
    v0, v1, v2 = b - a, c - a, point - a
    d00, d01, d11 = float(v0 @ v0), float(v0 @ v1), float(v1 @ v1)
    d20, d21 = float(v2 @ v0), float(v2 @ v1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-24:
        return np.array([1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0], dtype=np.float64)
    v = (d11 * d20 - d01 * d21) / denom
    w = (d00 * d21 - d01 * d20) / denom
    u = 1.0 - v - w
    bary = np.clip(np.array([u, v, w], dtype=np.float64), 0.0, 1.0)
    s = float(bary.sum())
    return bary / s if s > 1e-12 else np.array([1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0], dtype=np.float64)


def relax_chart(triangles, tri_indices, tri_uv, welded_vertices, seed_tri, seed_point, expected_sign,
                foldover=False):
    """Refine ``tri_uv`` ((K, 3, 2)) via vectorized ``np.bincount`` 2D Procrustes relaxation.

    Returns ``(relaxed_uv, max_stretch, mean_stretch, did_relax)``.
    Developables (``max_stretch <= 1.005``) exit immediately with ``did_relax=False``.
    """
    k = len(tri_indices)
    if k <= 1:
        return tri_uv, 1.0, 1.0, False
    tris = triangles[tri_indices]
    _raw_a, raw_smax, raw_smin = chart_stretches(tris, tri_uv)
    raw_ratio = raw_smax / np.maximum(raw_smin, 1e-9)
    raw_max = float(raw_ratio.max())
    raw_mean = float(raw_ratio.mean())
    if raw_max <= _RELAX_SKIP_STRETCH:
        return tri_uv, raw_max, raw_mean, False

    # Build local 2D isometric reference triangles `q` with `expected_sign` handedness.
    e1 = tris[:, 1] - tris[:, 0]
    e2 = tris[:, 2] - tris[:, 0]
    l1 = np.linalg.norm(e1, axis=1)
    valid_e = np.isfinite(l1) & (l1 > 1e-18)
    u1 = e1 / np.where(valid_e, l1, 1.0)[:, None]
    x2 = np.einsum("ij,ij->i", e2, u1)
    perp = e2 - x2[:, None] * u1
    y2 = np.linalg.norm(perp, axis=1)
    valid_t = valid_e & np.isfinite(y2) & (y2 > 1e-18)
    if not np.all(valid_t):
        return tri_uv, raw_max, raw_mean, False

    sign = 1.0 if int(expected_sign) >= 0 else -1.0
    q = np.zeros((k, 3, 2), dtype=np.float64)
    q[:, 1, 0] = l1
    q[:, 2, 0] = x2
    q[:, 2, 1] = sign * y2
    q -= q.mean(axis=1, keepdims=True)
    tri_w = np.maximum(0.5 * l1 * y2, 1e-18)

    # Branch-safe vertex IDs: when foldover=False the entire chart is one continuous branch; when
    # foldover=True (cut-locus seam behind a pipe/bottle), keep opposing fronts split.
    edge_scale = float(np.median(l1)) if k else 1.0
    if not foldover:
        _, inv = np.unique(welded_vertices[tri_indices].reshape(-1), return_inverse=True)
        vids = inv.reshape(k, 3).astype(np.int64)
        n_v = int(inv.max()) + 1 if len(inv) else 0
    else:
        chart_r = max(float(np.max(np.hypot(tri_uv[..., 0], tri_uv[..., 1]))), edge_scale, 1e-6)
        branch_tol = max(0.35 * max(chart_r * 0.5, edge_scale), 1e-4)
        vids, n_v = _branch_vertex_ids(tri_uv, welded_vertices[tri_indices], branch_tol)
    if n_v < 3:
        return tri_uv, raw_max, raw_mean, False

    flat_v = vids.ravel()
    w3 = np.repeat(tri_w, 3)
    denom = np.bincount(flat_v, weights=w3, minlength=n_v)
    denom = np.maximum(denom, 1e-30)

    # Initialize vertex UVs from area-weighted average of current chart corners.
    flat_uv = tri_uv.reshape(-1, 2)
    u = np.column_stack((
        np.bincount(flat_v, weights=flat_uv[:, 0] * w3, minlength=n_v) / denom,
        np.bincount(flat_v, weights=flat_uv[:, 1] * w3, minlength=n_v) / denom,
    ))

    # Relative tolerance & iteration cap scaled to patch ring count.
    chart_span = max(float(np.ptp(u[:, 0])), float(np.ptp(u[:, 1])), edge_scale, 1e-6)
    exit_tol = 1e-9 * chart_span
    max_iters = min(120, max(36, int(2.5 * math.sqrt(k))))
    omega = 1.25

    q0, q1 = q[:, :, 0], q[:, :, 1]
    for _ in range(max_iters):
        p = u[vids]
        p_mean = p.mean(axis=1, keepdims=True)
        pc = p - p_mean
        # Closed-form 2D Kabsch rotation R (det=+1) maximizing sum_c <R q_c, pc_c>.
        cov_c = np.sum(q0 * pc[:, :, 0] + q1 * pc[:, :, 1], axis=1)
        cov_s = np.sum(q0 * pc[:, :, 1] - q1 * pc[:, :, 0], axis=1)
        r_len = np.hypot(cov_c, cov_s)
        ok_r = r_len > 1e-24
        cs = np.where(ok_r, cov_c / np.where(ok_r, r_len, 1.0), 1.0)[:, None]
        sn = np.where(ok_r, cov_s / np.where(ok_r, r_len, 1.0), 0.0)[:, None]
        # Target positions for each triangle's 3 corners: p_mean + R * q.
        tx = p_mean[:, :, 0] + cs * q0 - sn * q1
        ty = p_mean[:, :, 1] + sn * q0 + cs * q1
        u_new_x = np.bincount(flat_v, weights=(tx * tri_w[:, None]).ravel(), minlength=n_v) / denom
        u_new_y = np.bincount(flat_v, weights=(ty * tri_w[:, None]).ravel(), minlength=n_v) / denom
        dx = u_new_x - u[:, 0]
        dy = u_new_y - u[:, 1]
        step = float(np.max(np.hypot(dx, dy)))
        u[:, 0] += omega * dx
        u[:, 1] += omega * dy
        if step < exit_tol:
            break

    # Rigidly re-anchor relaxed chart onto exact seed_point barycentric UV & seed triangle orientation.
    seed_pos = np.nonzero(tri_indices == int(seed_tri))[0]
    if len(seed_pos):
        s_idx = int(seed_pos[0])
        bary = _barycentric_3d(triangles[int(seed_tri)], np.asarray(seed_point, dtype=np.float64))
        raw_s = tri_uv[s_idx]
        rel_s = u[vids[s_idx]]
        raw_anchor = bary @ raw_s
        rel_anchor = bary @ rel_s
        raw_c = raw_s - raw_anchor
        rel_c = rel_s - rel_anchor
        cc = float(np.sum(rel_c[:, 0] * raw_c[:, 0] + rel_c[:, 1] * raw_c[:, 1]))
        ss = float(np.sum(rel_c[:, 0] * raw_c[:, 1] - rel_c[:, 1] * raw_c[:, 0]))
        rn = math.hypot(cc, ss)
        if rn > 1e-20:
            ca, sa = cc / rn, ss / rn
            shifted = u - rel_anchor
            u = np.column_stack((
                shifted[:, 0] * ca - shifted[:, 1] * sa + raw_anchor[0],
                shifted[:, 0] * sa + shifted[:, 1] * ca + raw_anchor[1],
            ))
        else:
            u = u - rel_anchor + raw_anchor

    cand_uv = u[vids]
    rel_a, rel_smax, rel_smin = chart_stretches(tris, cand_uv)
    # Per-triangle fallback to raw UV if any triangle flipped or exceeded stretch cap (zero interior holes!).
    bad = (
        ~np.isfinite(rel_a)
        | ((rel_a * sign) <= 1e-20)
        | ~np.isfinite(rel_smax)
        | ~np.isfinite(rel_smin)
        | (rel_smax > _MAX_STRETCH)
        | (rel_smin < 1.0 / _MAX_STRETCH)
    )
    if np.any(bad):
        cand_uv = np.where(bad[:, None, None], tri_uv, cand_uv)
        rel_smax = np.where(bad, raw_smax, rel_smax)
        rel_smin = np.where(bad, raw_smin, rel_smin)

    rel_ratio = rel_smax / np.maximum(rel_smin, 1e-9)
    rel_max = float(rel_ratio.max())
    rel_mean = float(rel_ratio.mean())

    raw_energy = float(np.sum(tri_w * ((raw_smax - 1.0) ** 2 + (raw_smin - 1.0) ** 2)))
    rel_energy = float(np.sum(tri_w * ((rel_smax - 1.0) ** 2 + (rel_smin - 1.0) ** 2)))

    # Accept ONLY if ARAP distortion energy decreased without worsening worst-case stretch.
    if rel_energy < raw_energy * (1.0 - 1e-4) and rel_max <= raw_max + 1e-3:
        return cand_uv, rel_max, rel_mean, True
    return tri_uv, raw_max, raw_mean, False


def reframe_chart(chart, triangles, box_to_world):
    """Attempt a fast 2D rigid reframe of a cached ``UnfoldChart`` for live drag/rotate/scale.

    Returns ``(tri_indices, tri_uv_reframed)`` if the new box origin/extent stays well inside
    the cached chart's margin and the chart is low-distortion (developable), else ``None``.
    """
    from .decal_unfold_adj import _closest_on_triangle, _seed_frame

    if chart is None or len(chart.tri_indices) == 0:
        return None
    if chart.report.get("foldover") or chart.report.get("region_capped") or chart.report.get("relaxed"):
        return None
    if chart.report.get("max_stretch", 9.0) > 1.06:
        return None
    width = float(np.linalg.norm(box_to_world[:3, 0]))
    height = float(np.linalg.norm(box_to_world[:3, 1]))
    need_r = 0.5 * math.hypot(width, height)

    origin = np.asarray(box_to_world[:3, 3], dtype=np.float64)
    chart_tris = triangles[chart.tri_indices]
    c_min = chart_tris.min(axis=1)
    c_max = chart_tris.max(axis=1)
    dx = np.maximum(0.0, np.maximum(c_min - origin, origin - c_max))
    adists2 = np.einsum("ij,ij->i", dx, dx)
    k = min(16, len(adists2))
    cand_locals = np.argpartition(adists2, k - 1)[:k] if k < len(adists2) else np.arange(len(adists2))
    best_local = int(cand_locals[0])
    best_tri = int(chart.tri_indices[best_local])
    pt = _closest_on_triangle(triangles[best_tri], origin)
    best_d = float(np.linalg.norm(pt - origin))
    for loc_i in cand_locals[1:]:
        ti = int(chart.tri_indices[int(loc_i)])
        cpt = _closest_on_triangle(triangles[ti], origin)
        cd = float(np.linalg.norm(cpt - origin))
        if cd < best_d:
            best_d, best_local, best_tri, pt = cd, int(loc_i), ti, cpt
    if best_d > max(width, height) * 0.5:
        return None

    p0, p1, p2 = triangles[best_tri]
    v0, v1, v2 = p1 - p0, p2 - p0, pt - p0
    d00, d01, d11 = float(v0 @ v0), float(v0 @ v1), float(v1 @ v1)
    d20, d21 = float(v2 @ v0), float(v2 @ v1)
    denom = d00 * d11 - d01 * d01
    if abs(denom) < 1e-20:
        return None
    b1 = (d11 * d20 - d01 * d21) / denom
    b2 = (d00 * d21 - d01 * d20) / denom
    b0 = 1.0 - b1 - b2
    if min(b0, b1, b2) < -1e-3:
        return None
    q0, q1, q2 = chart.tri_uv[best_local]
    new_origin_uv = b0 * q0 + b1 * q1 + b2 * q2
    shift_r = float(math.hypot(float(new_origin_uv[0]), float(new_origin_uv[1])))
    stop_dist = float(chart.report.get("stop_dist", chart.radius))
    if shift_r + need_r > min(chart.radius * 0.96, stop_dist):
        return None

    n_t = np.cross(p1 - p0, p2 - p0)
    n_len = float(np.linalg.norm(n_t))
    if n_len < 1e-20:
        return None
    n_t /= n_len
    new_u, _new_w, new_sign = _seed_frame(box_to_world, n_t)
    if new_sign != chart.expected_sign:
        return None

    e1_len = float(np.linalg.norm(v0))
    if e1_len < 1e-18:
        return None
    e1_3d = v0 / e1_len
    e2_3d = np.cross(n_t, e1_3d)
    dq1 = q1 - q0
    dq1_len = float(np.linalg.norm(dq1))
    if dq1_len < 1e-18:
        return None
    e1_2d = dq1 / dq1_len
    e2_2d = np.array([-e1_2d[1], e1_2d[0]], dtype=np.float64) * float(chart.expected_sign)

    u_in_chart = float(new_u @ e1_3d) * e1_2d + float(new_u @ e2_3d) * e2_2d
    u_norm = float(np.linalg.norm(u_in_chart))
    if u_norm < 1e-12:
        return None
    u_in_chart /= u_norm
    w_in_chart = np.array([-u_in_chart[1], u_in_chart[0]], dtype=np.float64)

    shifted = chart.tri_uv - new_origin_uv
    reframed = np.empty_like(shifted)
    reframed[..., 0] = shifted[..., 0] * u_in_chart[0] + shifted[..., 1] * u_in_chart[1]
    reframed[..., 1] = shifted[..., 0] * w_in_chart[0] + shifted[..., 1] * w_in_chart[1]
    return chart.tri_indices, reframed
