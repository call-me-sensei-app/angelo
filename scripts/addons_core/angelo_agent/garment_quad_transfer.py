# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""2D-to-3D Pattern Quad Transfer, clean-fold micro-noise filter, metric UVs, and proxy-blended normals.

Core stylized garment topology & surface-quality algorithms (pure NumPy, host-testable):
1. ``transfer_quad_grid_2d_to_3d``: wraps clean regular 2D pattern quad vertices onto a 3D draped
   simulation mesh via exact 2D barycentric interpolation (eliminating raw triangle-soup cloth output).
2. ``filter_clean_folds``: curvature-preserving Taubin (lambda/mu) bilateral smoothing stripping sub-cm
   high-frequency micro-wrinkles while retaining bold physical drape folds, pinned seams, and sharp pleats.
3. ``compute_packed_pattern_uvs``: packs real-world 1:1 metric pattern UVs cleanly into ``[0, 1]^2``
   with uniform texel density and padding margins.
4. ``compute_proxy_blended_normals``: blends mesh vertex normals with smooth body/cylindrical proxy
   normals so cel/stylized lighting renders unbroken graphic shadow terminators.
5. ``compute_seam_ao_and_fold_masks``: computes geodesic Seam AO darkening near seam/pleat edges and
   normalized fold-depth masks for stylized shaders and texture baking.
"""

import math

from .cloth_geodesic_weights import _build_weighted_graph, multi_source_geodesic
from .cloth_refit_sim import compute_vertex_normals


def transfer_quad_grid_2d_to_3d(query_uvs, sim_uvs, sim_tris, sim_verts_3d):
    """Barycentrically transfer clean 2D pattern quad vertices ``query_uvs`` onto draped ``sim_verts_3d``.

    Returns ``(transferred_3d, matched_mask, mean_uv_err_mm)``.
    """
    import numpy as np

    q = np.asarray(query_uvs, dtype=np.float64)
    su = np.asarray(sim_uvs, dtype=np.float64)
    st = np.asarray(sim_tris, dtype=np.int32).reshape(-1, 3)
    sv = np.asarray(sim_verts_3d, dtype=np.float64)
    n_q = len(q)
    out = np.zeros((n_q, 3), dtype=np.float64)
    matched = np.zeros(n_q, dtype=bool)
    if n_q == 0 or len(st) == 0 or len(sv) == 0:
        return out, matched, 0.0

    a = su[st[:, 0]]
    b = su[st[:, 1]]
    c = su[st[:, 2]]
    v0 = b - a
    v1 = c - a
    d00 = np.einsum("ij,ij->i", v0, v0)
    d01 = np.einsum("ij,ij->i", v0, v1)
    d11 = np.einsum("ij,ij->i", v1, v1)
    denom = d00 * d11 - d01 * d01
    valid_t = np.abs(denom) > 1e-14
    t_min = np.minimum(np.minimum(a, b), c) - 1e-5
    t_max = np.maximum(np.maximum(a, b), c) + 1e-5
    t_cent = (a + b + c) / 3.0

    uv_errs = np.zeros(n_q, dtype=np.float64)
    for i in range(n_q):
        p = q[i]
        in_box = valid_t & (p[0] >= t_min[:, 0]) & (p[0] <= t_max[:, 0]) & (p[1] >= t_min[:, 1]) & (p[1] <= t_max[:, 1])
        cand = np.flatnonzero(in_box)
        best_tri = -1
        best_uvw = (1.0 / 3.0, 1.0 / 3.0, 1.0 / 3.0)
        best_err = math.inf

        for ti in cand:
            v2 = p - a[ti]
            d20 = float(np.dot(v2, v0[ti]))
            d21 = float(np.dot(v2, v1[ti]))
            inv_d = 1.0 / float(denom[ti])
            bv = (d11[ti] * d20 - d01[ti] * d21) * inv_d
            bw = (d00[ti] * d21 - d01[ti] * d20) * inv_d
            bu = 1.0 - bv - bw
            if bu >= -1e-4 and bv >= -1e-4 and bw >= -1e-4:
                bu_c, bv_c, bw_c = max(0.0, bu), max(0.0, bv), max(0.0, bw)
                s = bu_c + bv_c + bw_c
                best_tri = int(ti)
                best_uvw = (bu_c / s, bv_c / s, bw_c / s)
                best_err = 0.0
                break
            bu_c, bv_c, bw_c = max(0.0, bu), max(0.0, bv), max(0.0, bw)
            s = max(bu_c + bv_c + bw_c, 1e-12)
            bu_c, bv_c, bw_c = bu_c / s, bv_c / s, bw_c / s
            proj = bu_c * a[ti] + bv_c * b[ti] + bw_c * c[ti]
            err = float(np.linalg.norm(p - proj))
            if err < best_err:
                best_err = err
                best_tri = int(ti)
                best_uvw = (bu_c, bv_c, bw_c)

        if best_tri < 0:
            # Boundary fallback: nearest valid triangle centroid in 2D pattern space.
            v_idx = np.flatnonzero(valid_t)
            if len(v_idx):
                d2 = np.sum((t_cent[v_idx] - p[None, :]) ** 2, axis=1)
                ti = int(v_idx[int(np.argmin(d2))])
                v2 = p - a[ti]
                d20 = float(np.dot(v2, v0[ti]))
                d21 = float(np.dot(v2, v1[ti]))
                inv_d = 1.0 / float(denom[ti])
                bv = max(0.0, (d11[ti] * d20 - d01[ti] * d21) * inv_d)
                bw = max(0.0, (d00[ti] * d21 - d01[ti] * d20) * inv_d)
                bu = max(0.0, 1.0 - bv - bw)
                s = max(bu + bv + bw, 1e-12)
                best_tri = ti
                best_uvw = (bu / s, bv / s, bw / s)
                proj = best_uvw[0] * a[ti] + best_uvw[1] * b[ti] + best_uvw[2] * c[ti]
                best_err = float(np.linalg.norm(p - proj))

        if best_tri >= 0:
            t0, t1, t2 = st[best_tri]
            out[i] = best_uvw[0] * sv[t0] + best_uvw[1] * sv[t1] + best_uvw[2] * sv[t2]
            matched[i] = True
            uv_errs[i] = best_err

    mean_err_mm = round(float(np.mean(uv_errs)) * 1000.0, 4) if n_q else 0.0
    return out, matched, mean_err_mm


def filter_clean_folds(
    verts,
    edges,
    *,
    strength=0.45,
    iterations=4,
    locked_indices=(),
    crease_indices=(),
    body_query=None,
    clearance_m=0.0025,
):
    """Curvature-preserving Taubin clean-fold filter removing sub-cm micro-wrinkles without shrinking silhouette.

    Preserves ``locked_indices`` (seams/hems/cuffs/collars) and dampens smoothing on ``crease_indices``
    (pleat crests/troughs) so tailored folds read cleanly and crisply.
    """
    import numpy as np

    x = np.asarray(verts, dtype=np.float64).copy()
    n = len(x)
    iters = max(0, int(iterations))
    s = max(0.0, min(1.0, float(strength)))
    if n == 0 or len(edges) == 0 or iters == 0 or s <= 1e-4:
        return x, {"iterations_run": 0, "mean_disp_mm": 0.0}

    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    e = e[(e[:, 0] >= 0) & (e[:, 0] < n) & (e[:, 1] >= 0) & (e[:, 1] < n) & (e[:, 0] != e[:, 1])]
    if len(e) == 0:
        return x, {"iterations_run": 0, "mean_disp_mm": 0.0}

    weight_v = np.full(n, s, dtype=np.float64)
    if crease_indices:
        c_idx = [int(i) for i in crease_indices if 0 <= int(i) < n]
        if c_idx:
            weight_v[c_idx] *= 0.25
    if locked_indices:
        l_idx = [int(i) for i in locked_indices if 0 <= int(i) < n]
        if l_idx:
            weight_v[l_idx] = 0.0

    i0, i1 = e[:, 0], e[:, 1]
    deg = np.zeros(n, dtype=np.float64)
    np.add.at(deg, i0, 1.0)
    np.add.at(deg, i1, 1.0)
    movable = (deg > 0.0) & (weight_v > 1e-5)
    if not np.any(movable):
        return x, {"iterations_run": 0, "mean_disp_mm": 0.0}

    x0 = x.copy()
    lam = 0.56 * s
    mu = -0.575 * s  # Standard Taubin passband (k_PB ~ 0.05): strips micro-noise with zero silhouette shrinkage.
    for _ in range(iters):
        # Compute bilateral fold-preservation weight ONCE per (lam, mu) pair so mu never over-inflates shrunk noise.
        acc0 = np.zeros_like(x)
        np.add.at(acc0, i0, x[i1])
        np.add.at(acc0, i1, x[i0])
        delta0 = acc0[movable] / deg[movable, None] - x[movable]
        mags0 = np.linalg.norm(delta0, axis=1)
        bilat = np.exp(-((mags0 / 0.016) ** 2))
        base_w = (weight_v[movable] / max(s, 1e-6)) * bilat
        x[movable] += delta0 * (base_w * lam)[:, None]

        acc1 = np.zeros_like(x)
        np.add.at(acc1, i0, x[i1])
        np.add.at(acc1, i1, x[i0])
        delta1 = acc1[movable] / deg[movable, None] - x[movable]
        x[movable] += delta1 * (base_w * mu)[:, None]

    if body_query is not None:
        for _ in range(10):
            near, norm, sd = body_query(x)
            hit = sd < clearance_m
            if not np.any(hit):
                break
            # Accumulate outward normal push (preserving tangent escape out of concave armpit/crotch wedges).
            push = (clearance_m - sd[hit]) + 0.0002
            x[hit] += norm[hit] * push[:, None]

    mean_disp_mm = round(float(np.mean(np.linalg.norm(x - x0, axis=1))) * 1000.0, 3)
    return x, {"iterations_run": iters, "mean_disp_mm": mean_disp_mm}


def compute_packed_pattern_uvs(metric_uvs, padding=0.02):
    """Uniformly scale real-world 1:1 metric pattern UVs into ``[padding, 1 - padding]`` preserving aspect ratio."""
    import numpy as np

    uv = np.asarray(metric_uvs, dtype=np.float64)
    if len(uv) == 0:
        return uv.copy(), 1.0
    lo = uv.min(axis=0)
    hi = uv.max(axis=0)
    span = max(float(hi[0] - lo[0]), float(hi[1] - lo[1]), 1e-6)
    avail = max(0.1, 1.0 - 2.0 * float(padding))
    scale = avail / span
    packed = (uv - lo[None, :]) * scale + float(padding)
    return packed, round(scale, 6)


def compute_proxy_blended_normals(verts, tris, body_frame=None, *, blend=0.45):
    """Blend geometry normals with smooth low-frequency proxy normals for unbroken cel shadow curves."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    t = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if len(tris) else np.zeros((0, 3), dtype=np.int32)
    n = len(v)
    if n == 0:
        return np.zeros((0, 3), dtype=np.float64)
    geom_n = compute_vertex_normals(v, t)
    b = max(0.0, min(0.85, float(blend)))
    if b <= 1e-4:
        return geom_n

    if body_frame is not None:
        cx_arr, cy_arr, _rx, _ry = body_frame.sample_slice(v[:, 2])
        proxy = np.column_stack([v[:, 0] - cx_arr, v[:, 1] - cy_arr, (v[:, 2] - body_frame.z_chest) * 0.12])
    else:
        cent = np.median(v, axis=0)
        proxy = np.column_stack([v[:, 0] - cent[0], v[:, 1] - cent[1], (v[:, 2] - cent[2]) * 0.15])
    plen = np.linalg.norm(proxy, axis=1, keepdims=True)
    ok = plen > 1e-6
    proxy = np.where(ok, proxy / np.maximum(plen, 1e-6), geom_n)
    # Never flip a back-facing or under-sleeve normal against its true geometry normal.
    opp = np.einsum("ij,ij->i", proxy, geom_n) < -0.1
    proxy[opp] = geom_n[opp]

    blended = (1.0 - b) * geom_n + b * proxy
    blen = np.linalg.norm(blended, axis=1, keepdims=True)
    return np.where(blen > 1e-8, blended / np.maximum(blen, 1e-8), geom_n)


def compute_seam_ao_and_fold_masks(verts, edges, tris, seam_verts=(), pleat_verts=(), ao_radius_m=0.028):
    """Compute vertex Seam AO (``0.45..1.0``) and Fold Curvature Mask (``0.0..1.0``) for shading & bakes."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    n = len(v)
    if n == 0:
        return np.ones(0, dtype=np.float64), np.zeros(0, dtype=np.float64)

    seeds = sorted({int(i) for i in (*seam_verts, *pleat_verts) if 0 <= int(i) < n})
    seam_ao = np.ones(n, dtype=np.float64)
    if seeds and len(edges):
        adj = _build_weighted_graph(v, edges)
        gdist = multi_source_geodesic(adj, seeds)
        r = max(0.005, float(ao_radius_m))
        t = np.clip(np.where(np.isfinite(gdist), gdist, r) / r, 0.0, 1.0)
        # Smoothstep darkening inside seam/pleat crevices (0.58 at seam center -> 1.00 beyond ao_radius_m).
        seam_ao = 0.58 + 0.42 * (t * t * (3.0 - 2.0 * t))

    # Discrete mean curvature fold mask: high where vertices dip into concave drape folds.
    fold_mask = np.zeros(n, dtype=np.float64)
    if len(edges) and len(tris):
        e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
        e = e[(e[:, 0] >= 0) & (e[:, 0] < n) & (e[:, 1] >= 0) & (e[:, 1] < n)]
        if len(e):
            acc = np.zeros_like(v)
            deg = np.zeros(n, dtype=np.float64)
            np.add.at(acc, e[:, 0], v[e[:, 1]])
            np.add.at(acc, e[:, 1], v[e[:, 0]])
            np.add.at(deg, e[:, 0], 1.0)
            np.add.at(deg, e[:, 1], 1.0)
            ok = deg > 0.0
            lap = np.zeros_like(v)
            lap[ok] = acc[ok] / deg[ok, None] - v[ok]
            vn = compute_vertex_normals(v, np.asarray(tris, dtype=np.int32).reshape(-1, 3))
            # Positive dot(lap, vn) => concave valley fold.
            concavity = np.einsum("ij,ij->i", lap, vn)
            fold_mask = np.clip(concavity / 0.008, 0.0, 1.0)
    return seam_ao, fold_mask
