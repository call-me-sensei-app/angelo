# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic vectorized NumPy XPBD cloth physics & body BVH/SDF collision solver.

Lazy-imports ``numpy`` inside execution functions so pure-Python spec/registry imports require no NumPy.
Supports pure analytical body SDF callbacks (host tests), C++17 batched ``NativeBvh``, and Blender
``BVHTree`` collision queries with double-walled lining preservation and temporal culling.
"""

import math

from .cloth_aniso_cage import (
    PROXY_CAGE_AUTO_THRESHOLD,
    compute_anisotropic_edge_alphas,
    measure_anisotropic_grain_strain,
    solve_single_via_proxy_cage,
)
from .cloth_fit_metrics import (
    enforce_rigid_island_clearance as _enforce_rigid_island_clearance,
    measure_edge_strain,
    restore_lining_shell_offset as _restore_lining_shell_offset,
)
from .cloth_refit_align import apply_rigid_islands
from .cloth_refit_query import (  # noqa: F401
    TemporalBodyQueryCache,
    detect_double_walled_lining,
    extract_bend_pairs_np as extract_bend_pairs,
    make_bvh_body_query,
    resolve_trapped_contacts,
)


def compute_vertex_normals(verts, tris):
    """Area-weighted smooth outward vertex normals ``(N, 3)``."""
    import numpy as np

    n = len(verts)
    normals = np.zeros((n, 3), dtype=np.float64)
    if len(tris) == 0 or n == 0:
        return normals
    fn = np.cross(verts[tris[:, 1]] - verts[tris[:, 0]], verts[tris[:, 2]] - verts[tris[:, 0]])
    for col in range(3):
        np.add.at(normals, tris[:, col], fn)
    lens = np.linalg.norm(normals, axis=1, keepdims=True)
    ok = lens[:, 0] > 1e-10
    normals[ok] /= lens[ok]
    normals[~ok] = (0.0, -1.0, 0.0)
    return normals


def _apply_alterations(verts, cloth_mask, tris, body_query, ease_mm, hem_offset_mm, garment_region=None):
    """Apply hem lift/drop, collar-tapered radial ease, gated upper-hem layering ease, and loose waist drape."""
    import numpy as np

    c_idx = np.flatnonzero(cloth_mask)
    if len(c_idx) == 0:
        return
    cz = verts[c_idx, 2]
    z_lo, z_hi = float(cz.min()), float(cz.max())
    span = max(z_hi - z_lo, 1e-4)
    if abs(hem_offset_mm) > 1e-4:
        hem_m = float(hem_offset_mm) * 0.001
        cut = z_lo + 0.38 * span
        m = cz < cut
        if np.any(m):
            w = np.clip((cut - cz[m]) / (0.38 * span), 0.0, 1.0) ** 1.4
            verts[c_idx[m], 2] += hem_m * w

    # Gate upper-hem layering flare so SNUG fits (ease_mm <= 0.5) never get unsolicited hem bloom.
    is_upper = garment_region in ("SLEEVED_UPPER", "TORSO_TOP")
    want_hem_layer = is_upper and float(ease_mm) > 0.5
    if abs(ease_mm) > 1e-4 or want_hem_layer:
        ease_m = float(ease_mm) * 0.001
        _near, b_norms, _sd = body_query(verts[c_idx])
        v_norms = compute_vertex_normals(verts, tris)[c_idx]
        dots = np.sum(v_norms * b_norms, axis=1, keepdims=True)
        out_dir = np.where(dots >= 0.0, v_norms, b_norms)
        olen = np.linalg.norm(out_dir, axis=1, keepdims=True)
        out_dir = np.where(olen > 1e-8, out_dir / np.maximum(olen, 1e-8), b_norms)
        z_t = (cz - z_lo) / span
        collar_w = np.where(z_t > 0.86, 1.0 - 0.65 * np.clip((z_t - 0.86) / 0.14, 0.0, 1.0), 1.0)
        hem_scale = min(1.0, max(0.0, float(ease_mm) / 3.0)) if want_hem_layer else 0.0
        hem_layer = (0.0055 * hem_scale * np.clip((0.22 - z_t) / 0.22, 0.0, 1.0)) if want_hem_layer else 0.0
        loose_mid = (0.55 * ease_m * np.exp(-((z_t - 0.32) / 0.22) ** 2)) if ease_mm >= 6.0 else 0.0
        verts[c_idx] += out_dir * (ease_m * collar_w + hem_layer + loose_mid)[:, None]


def _project_distance_jacobi(
    x, edges, rest_lens, inv_mass, alpha_tilde,
    lam_acc=None, clamp_lo=0.86, clamp_hi=1.14, strain_boost=1.0, len_eps=1e-9,
):
    """Unconditionally stable degree-averaged vectorized Jacobi XPBD distance projection."""
    import numpy as np

    if len(edges) == 0:
        return
    i0, i1 = edges[:, 0], edges[:, 1]
    diff = x[i1] - x[i0]
    dist = np.linalg.norm(diff, axis=1)
    safe = dist > len_eps
    if not np.any(safe):
        return
    w0, w1 = inv_mass[i0], inv_mass[i1]
    w_pair = w0 + w1
    wsum = w_pair + alpha_tilde
    valid = safe & (w_pair > 1e-12) & (wsum > 1e-12)
    if not np.any(valid):
        return
    iv0, iv1, dv, lv, rv = i0[valid], i1[valid], diff[valid], dist[valid], rest_lens[valid]
    cnt = np.zeros(len(x), dtype=np.float64)
    np.add.at(cnt, iv0, 1.0)
    np.add.at(cnt, iv1, 1.0)
    c_err = lv - rv
    ratio = lv / np.maximum(rv, len_eps)
    omega = min(1.15, max(1.0, float(strain_boost)))
    eff_err = np.where((ratio > clamp_hi) | (ratio < clamp_lo), c_err * omega, c_err)
    prev_lam = lam_acc[valid] if lam_acc is not None else 0.0
    alpha_v = alpha_tilde[valid] if np.ndim(alpha_tilde) > 0 else alpha_tilde
    dlam = np.clip((eff_err - alpha_v * prev_lam) / wsum[valid], -np.abs(c_err) / np.maximum(w_pair[valid], 1e-12), np.abs(c_err) / np.maximum(w_pair[valid], 1e-12))
    corr = (dv / lv[:, None]) * dlam[:, None]
    dx = np.zeros_like(x)
    np.add.at(dx, iv0, corr * w0[valid][:, None])
    np.add.at(dx, iv1, -corr * w1[valid][:, None])
    deg = np.maximum(cnt, 1.0)
    x += dx / deg[:, None]
    if lam_acc is not None:
        lam_acc[valid] = prev_lam + dlam / (0.5 * (deg[iv0] + deg[iv1]))


def _build_cloth_adjacency(n_verts, edges, cloth_mask):
    """Edge lists restricted to ``cloth_mask`` for tangential smoothing."""
    import numpy as np

    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    m = cloth_mask[e[:, 0]] & cloth_mask[e[:, 1]]
    return e[m]


def _laplacian_step(x, cloth_edges, inv_mass, factor=0.18, mask=None):
    """Deterministic vectorized Laplacian smoothing on unpinned cloth vertices."""
    import numpy as np

    if len(cloth_edges) == 0 or factor <= 0.0:
        return
    n = len(x)
    acc = np.zeros_like(x)
    cnt = np.zeros(n, dtype=np.float64)
    i0, i1 = cloth_edges[:, 0], cloth_edges[:, 1]
    np.add.at(acc, i0, x[i1])
    np.add.at(acc, i1, x[i0])
    np.add.at(cnt, i0, 1.0)
    np.add.at(cnt, i1, 1.0)
    move = (cnt > 0.0) & (inv_mass > 0.0)
    if mask is not None:
        move &= mask
    if np.any(move):
        avg = acc[move] / cnt[move, None]
        x[move] = x[move] * (1.0 - factor) + avg * factor


def _finish_body_clearance(x, idx, edges, inv_mass, query, margin, extra=None):
    """Polish each layer before binding trim. Only smooth actual penetrations."""
    import numpy as np

    target = margin if extra is None else margin + extra[idx]
    for step in range(6):
        near, normal, sd = query(x[idx])
        if step >= 2 and np.any(sd < 0.0):
            trapped = np.zeros(len(x), dtype=bool)
            trapped[idx[sd < 0.0]] = True
            _laplacian_step(x, edges, inv_mass, factor=0.55, mask=trapped)
            near, normal, sd = query(x[idx])
        hit = sd < target - 1e-6  # Allow for float32 noise at the target clearance.
        if not np.any(hit):
            return
        gap = target if np.isscalar(target) else target[hit, None]
        x[idx[hit]] = near[hit] + normal[hit] * gap
    resolve_trapped_contacts(x, edges, idx[hit], query, margin, extra)


def _project_body_collision(
    x, cloth_idx, cloth_tris, body_query, clearance_m,
    friction=0.35, prev_x=None, pen_eps=1e-4, extra_margin=None,
    *, lining_mask=None, inv_mass=None, query_cache=None, tri_max_edge=None,
):
    """Push penetrating cloth vertices & near-body bridging centroids cleanly outside body clearance."""
    import numpy as np

    pushed = np.zeros(len(x), dtype=bool)
    if len(cloth_idx) == 0:
        return pushed, 0, 0.0

    eff_c = clearance_m if extra_margin is None else (clearance_m + extra_margin[cloth_idx])
    if query_cache is not None:
        near, norm, sd = query_cache.query_subset(x, cloth_idx, eff_c)
    else:
        near, norm, sd = body_query(x[cloth_idx])
    hit = sd < eff_c
    clipped_count = int(np.count_nonzero(sd < -pen_eps))
    max_pen_m = float(max(0.0, -float(np.min(sd)))) if len(sd) else 0.0

    if np.any(hit):
        hi = cloth_idx[hit]
        ec_h = eff_c if np.isscalar(eff_c) else eff_c[hit]
        ec_col = ec_h if np.isscalar(ec_h) else ec_h[:, None]
        target_p = near[hit] + norm[hit] * ec_col
        # Guard against wrong-side-of-arm snaps on single-sheet sleeves, NEVER inverting double-walled linings!
        if len(cloth_tris) > 0:
            gn = compute_vertex_normals(x, cloth_tris)[hi]
            wrong_side = np.sum(gn * norm[hit], axis=1) < -0.25
            if lining_mask is not None:
                wrong_side &= ~lining_mask[hi]
            if np.any(wrong_side):
                push_d = np.maximum(-sd[hit][wrong_side], 0.0) + (ec_h if np.isscalar(ec_h) else ec_h[wrong_side])
                target_p[wrong_side] = x[hi[wrong_side]] + gn[wrong_side] * push_d[:, None]
        if prev_x is not None and friction > 0.0:
            disp = target_p - prev_x[hi]
            n_comp = np.sum(disp * norm[hit], axis=1, keepdims=True) * norm[hit]
            t_comp = disp - n_comp
            x[hi] = prev_x[hi] + n_comp + t_comp * (1.0 - friction)
            re_sd = np.sum((x[hi] - near[hit]) * norm[hit], axis=1)
            short = re_sd < ec_h
            if np.any(short):
                x[hi[short]] += norm[hit][short] * ((ec_h if np.isscalar(ec_h) else ec_h[short]) - re_sd[short])[:, None]
        else:
            x[hi] = target_p
        pushed[hi] = True

    # Triangle centroid collision with broad-phase vertex-SD culling & inv_mass weighting.
    if len(cloth_tris) > 0:
        sd_full = np.full(len(x), 1e6, dtype=np.float64)
        sd_full[cloth_idx] = sd
        c_margin = clearance_m * 0.88
        min_v_sd = np.minimum(np.minimum(sd_full[cloth_tris[:, 0]], sd_full[cloth_tris[:, 1]]), sd_full[cloth_tris[:, 2]])
        if tri_max_edge is not None and len(tri_max_edge) == len(cloth_tris):
            cull_thr = tri_max_edge + c_margin + 0.005
        else:
            e01 = np.linalg.norm(x[cloth_tris[:, 1]] - x[cloth_tris[:, 0]], axis=1)
            e02 = np.linalg.norm(x[cloth_tris[:, 2]] - x[cloth_tris[:, 0]], axis=1)
            cull_thr = np.maximum(e01, e02) + c_margin + 0.005
        cand_t = np.flatnonzero(min_v_sd < cull_thr)
        if len(cand_t) > 0:
            sub_t = cloth_tris[cand_t]
            centers = (x[sub_t[:, 0]] + x[sub_t[:, 1]] + x[sub_t[:, 2]]) / 3.0
            _cn, c_norm, c_sd = body_query(centers)
            c_hit = c_sd < c_margin
            if np.any(c_hit):
                delta = c_norm[c_hit] * np.maximum(c_margin - c_sd[c_hit], clearance_m * 0.25)[:, None]
                ht = sub_t[c_hit]
                acc = np.zeros_like(x)
                cnt = np.zeros(len(x), dtype=np.float64)
                for col in range(3):
                    vi = ht[:, col]
                    w_v = inv_mass[vi] if inv_mass is not None else np.ones(len(vi), dtype=np.float64)
                    np.add.at(acc, vi, delta * w_v[:, None])
                    np.add.at(cnt, vi, w_v)
                nz = cnt > 1e-12
                x[nz] += acc[nz] / cnt[nz, None]
                pushed[nz] = True

    return pushed, clipped_count, max_pen_m


def solve_cloth_refit(
    init_verts,
    edges,
    tris,
    body_query,
    *,
    cloth_mask=None,
    rigid_islands=(),
    rigid_bindings=(),
    pin_weights=None,
    clearance_mm=3.5,
    ease_mm=0.0,
    hem_offset_mm=0.0,
    stiffness=0.82,
    bend_stiffness=0.35,
    sim_steps=18,
    garment_region=None,
    pattern_verts=None,
    drape_mode="STANDARD",
    fabric_preset="COTTON_POPLIN",
    uv_coords=None,
    anisotropic_grain=True,
    proxy_cage_threshold=PROXY_CAGE_AUTO_THRESHOLD,
):
    """Run deterministic XPBD cloth relaxation + body collision projection (with anisotropic grain & proxy cage).

    Returns ``(solved_verts, sim_receipt)``.
    """
    import numpy as np

    x = np.asarray(init_verts, dtype=np.float64).copy()
    n = len(x)
    if proxy_cage_threshold and int(proxy_cage_threshold) > 0 and n > int(proxy_cage_threshold):
        return solve_single_via_proxy_cage(
            solve_cloth_refit, x, edges, tris, body_query,
            cloth_mask=cloth_mask, rigid_islands=rigid_islands, rigid_bindings=rigid_bindings,
            pin_weights=pin_weights, clearance_mm=clearance_mm, ease_mm=ease_mm,
            hem_offset_mm=hem_offset_mm, stiffness=stiffness, bend_stiffness=bend_stiffness,
            sim_steps=sim_steps, garment_region=garment_region, pattern_verts=pattern_verts,
            drape_mode=drape_mode, fabric_preset=fabric_preset, anisotropic_grain=anisotropic_grain,
        )
    if n == 0:
        return x, {
            "pre_clipped_verts": 0, "pre_max_penetration_mm": 0.0,
            "post_clipped_verts": 0, "post_max_penetration_mm": 0.0,
            "sim_steps_run": 0, "edge_strain_mean": 0.0, "pattern_strain_mean": 0.0,
            "pattern_strain_max": 0.0, "rigid_islands_preserved": 0, "lining_verts_detected": 0,
        }
    if x.ndim != 2 or x.shape[1] != 3 or not np.all(np.isfinite(x)):
        raise ValueError("Garment mesh contains non-finite vertex coordinates")
    for p_name, p_val in (
        ("clearance_mm", clearance_mm), ("ease_mm", ease_mm), ("hem_offset_mm", hem_offset_mm),
        ("stiffness", stiffness), ("bend_stiffness", bend_stiffness),
    ):
        if not math.isfinite(float(p_val)):
            raise ValueError("Non-finite cloth solver parameter '%s'" % p_name)

    def _safe_query(pts):
        near_q, norm_q, sd_q = body_query(pts)
        near_a = np.asarray(near_q, dtype=np.float64)
        norm_a = np.asarray(norm_q, dtype=np.float64)
        sd_a = np.asarray(sd_q, dtype=np.float64)
        if not (np.all(np.isfinite(near_a)) and np.all(np.isfinite(norm_a)) and np.all(np.isfinite(sd_a))):
            raise ValueError("Body collision query returned non-finite values")
        return near_a, norm_a, sd_a
    _safe_query.backend = getattr(body_query, "backend", "CALLBACK")

    char_scale = max(float(np.linalg.norm(x.max(axis=0) - x.min(axis=0))), 1e-4)
    len_eps = max(1e-9, 1e-7 * char_scale)
    pen_eps = min(1e-4, 1e-4 * char_scale)

    cmask = np.ones(n, dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    cloth_idx = np.flatnonzero(cmask)
    e_arr = np.asarray(edges, dtype=np.int32).reshape(-1, 2) if len(edges) else np.zeros((0, 2), dtype=np.int32)
    t_arr = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if len(tris) else np.zeros((0, 3), dtype=np.int32)
    cloth_edges = _build_cloth_adjacency(n, e_arr, cmask)
    cloth_tris = t_arr[cmask[t_arr[:, 0]] & cmask[t_arr[:, 1]] & cmask[t_arr[:, 2]]] if len(t_arr) else t_arr

    # Measure initial penetration symmetrically across ALL garment vertices (matches post measurement).
    _n0, _nm0, sd0 = _safe_query(x)
    pre_clipped = int(np.count_nonzero(sd0 < -pen_eps)) if len(sd0) else 0
    pre_max_pen_mm = round(float(max(0.0, -float(np.min(sd0)))) * 1000.0, 3) if len(sd0) else 0.0

    # Detect double-walled solidified linings before pushing so inner linings never invert into the body.
    lining_mask, lining_partner, lining_thick = detect_double_walled_lining(x, t_arr, _safe_query, cloth_mask=cmask)

    _apply_alterations(x, cmask, t_arr, _safe_query, ease_mm, hem_offset_mm, garment_region=garment_region)

    rest_lens = (
        np.linalg.norm(x[cloth_edges[:, 1]] - x[cloth_edges[:, 0]], axis=1)
        if len(cloth_edges) else np.zeros(0, dtype=np.float64)
    )
    pattern_lens = rest_lens
    if pattern_verts is not None and len(pattern_verts) == n and len(cloth_edges):
        pv = np.asarray(pattern_verts, dtype=np.float64)
        pattern_lens = np.linalg.norm(pv[cloth_edges[:, 1]] - pv[cloth_edges[:, 0]], axis=1)
        if str(drape_mode or "STANDARD").upper() == "PATTERN_PRESERVING":
            rest_lens = pattern_lens.copy()
    bend_pairs = extract_bend_pairs(t_arr, cmask)
    bend_lens = (
        np.linalg.norm(x[bend_pairs[:, 1]] - x[bend_pairs[:, 0]], axis=1)
        if len(bend_pairs) else np.zeros(0, dtype=np.float64)
    )
    tri_max_edge = None
    if len(cloth_tris) > 0:
        e01 = np.linalg.norm(x[cloth_tris[:, 1]] - x[cloth_tris[:, 0]], axis=1)
        e02 = np.linalg.norm(x[cloth_tris[:, 2]] - x[cloth_tris[:, 0]], axis=1)
        e12 = np.linalg.norm(x[cloth_tris[:, 2]] - x[cloth_tris[:, 1]], axis=1)
        tri_max_edge = np.maximum(np.maximum(e01, e02), e12) * 1.25

    if pin_weights is not None:
        raw_pin = np.asarray(pin_weights, dtype=np.float64)
        if not np.all(np.isfinite(raw_pin)):
            raise ValueError("Garment pin weights contain non-finite values")
        pin_w = np.clip(raw_pin, 0.0, 1.0)
    else:
        pin_w = np.zeros(n, dtype=np.float64)
    if len(cloth_idx) and float(np.max(pin_w)) < 1e-4:
        cz = x[cloth_idx, 2]
        z_hi, span = float(cz.max()), max(float(cz.max() - cz.min()), 1e-4)
        top_w = np.clip((cz - (z_hi - 0.08 * span)) / (0.08 * span), 0.0, 1.0)
        pin_w[cloth_idx] = 0.65 * top_w
    inv_mass = np.where(cmask, np.maximum(0.05, 1.0 - 0.90 * pin_w), 0.0)

    clearance_m = max(0.0, float(clearance_mm) * 0.001)
    target_margin = clearance_m + max(0.0, float(ease_mm) * 0.00045)
    hem_extra = None
    if len(cloth_idx) and garment_region in ("SLEEVED_UPPER", "TORSO_TOP") and float(ease_mm) > 0.5:
        cz_h = x[cloth_idx, 2]
        z_lo_h, span_h = float(cz_h.min()), max(float(cz_h.max() - cz_h.min()), 1e-4)
        hem_scale = min(1.0, max(0.0, float(ease_mm) / 3.0))
        hem_extra = np.zeros(n, dtype=np.float64)
        hem_extra[cloth_idx] = 0.0045 * hem_scale * np.clip((0.20 - (cz_h - z_lo_h) / span_h) / 0.20, 0.0, 1.0)

    dt = 1.0 / 30.0
    s_clamped = max(0.0, min(1.0, float(stiffness)))
    b_clamped = max(0.0, min(1.0, float(bend_stiffness)))
    alpha_stretch_base = (((1.0 - s_clamped) ** 2) * 0.04) / (dt * dt)
    alpha_stretch_tilde = (
        compute_anisotropic_edge_alphas(x, cloth_edges, alpha_stretch_base, fabric_preset=fabric_preset, uv_coords=uv_coords)
        if (anisotropic_grain and len(cloth_edges)) else alpha_stretch_base
    )
    alpha_bend_tilde = (((1.0 - b_clamped) ** 2) * 0.05) / (dt * dt)
    stretch_boost = 1.0 + 0.35 * s_clamped
    bend_boost = 1.0 + 0.25 * b_clamped

    vel = np.zeros_like(x)
    steps = max(0, int(sim_steps))
    base_tether = 0.004 if ease_mm >= 6.0 else 0.010
    tether = base_tether + 0.28 * pin_w
    grav_step = 0.00075 * min(1.0, char_scale)
    q_cache = TemporalBodyQueryCache(_safe_query, n)

    # Initial collision push BEFORE capturing pin_targets so penetrating pinned rims never tug cloth back inside.
    _project_body_collision(
        x, cloth_idx, cloth_tris, _safe_query, target_margin, friction=0.0, pen_eps=pen_eps,
        extra_margin=hem_extra, lining_mask=lining_mask, inv_mass=inv_mass, tri_max_edge=tri_max_edge,
    )
    pin_targets = x.copy()

    for _step in range(steps):
        prev = x.copy()
        vel *= 0.65
        if len(cloth_idx):
            vel[cloth_idx, 2] -= grav_step * inv_mass[cloth_idx]
            x[cloth_idx] += vel[cloth_idx]
            tw = tether[cloth_idx][:, None]
            x[cloth_idx] = x[cloth_idx] * (1.0 - tw) + pin_targets[cloth_idx] * tw

        lam_s = np.zeros(len(cloth_edges), dtype=np.float64)
        lam_b = np.zeros(len(bend_pairs), dtype=np.float64)
        for _ in range(3):
            _project_distance_jacobi(
                x, cloth_edges, rest_lens, inv_mass, alpha_stretch_tilde,
                lam_acc=lam_s, strain_boost=stretch_boost, len_eps=len_eps,
            )
            if len(bend_pairs) and b_clamped > 0.01:
                _project_distance_jacobi(
                    x, bend_pairs, bend_lens, inv_mass, alpha_bend_tilde,
                    lam_acc=lam_b, clamp_lo=0.80, clamp_hi=1.20, strain_boost=bend_boost, len_eps=len_eps,
                )

        _project_body_collision(
            x, cloth_idx, cloth_tris, _safe_query, target_margin, friction=0.35, prev_x=prev,
            pen_eps=pen_eps, extra_margin=hem_extra, lining_mask=lining_mask,
            inv_mass=inv_mass, query_cache=q_cache, tri_max_edge=tri_max_edge,
        )
        vel = x - prev

    final_margin = max(clearance_m, min(0.0005, 0.0005 * char_scale))
    for pass_idx in range(8):
        pushed, _cc, _mp = _project_body_collision(
            x, cloth_idx, cloth_tris, _safe_query, final_margin, friction=0.0, pen_eps=pen_eps,
            extra_margin=hem_extra, lining_mask=lining_mask, inv_mass=inv_mass, tri_max_edge=tri_max_edge,
        )
        if pass_idx == 0 and np.any(pushed):
            _laplacian_step(x, cloth_edges, inv_mass, factor=0.16, mask=pushed)
            _project_distance_jacobi(
                x, cloth_edges, rest_lens, inv_mass, alpha_stretch_tilde,
                strain_boost=stretch_boost, len_eps=len_eps,
            )
        elif not np.any(pushed):
            break
    _finish_body_clearance(x, cloth_idx, cloth_edges, inv_mass, _safe_query, final_margin, hem_extra)
    if np.any(lining_mask):
        _restore_lining_shell_offset(x, lining_mask, lining_partner, lining_thick, _safe_query)

    if rigid_bindings:
        apply_rigid_islands(x, rigid_bindings)
    if rigid_islands:
        _enforce_rigid_island_clearance(x, rigid_islands, _safe_query, final_margin)

    if not np.all(np.isfinite(x)) or not np.all(np.isfinite(x.astype(np.float32))):
        raise ValueError("Cloth simulation produced non-finite coordinates")

    _nf, _nmf, sdf = _safe_query(x)
    post_clipped = int(np.count_nonzero(sdf < -pen_eps))
    post_max_pen_mm = round(float(max(0.0, -float(np.min(sdf)))) * 1000.0, 3)
    mean_strain, _max_strain = measure_edge_strain(x, cloth_edges, rest_lens, len_eps=len_eps)
    pat_mean, pat_max = measure_edge_strain(x, cloth_edges, pattern_lens, len_eps=len_eps)
    grain_rec = measure_anisotropic_grain_strain(x, cloth_edges, pattern_lens, uv_coords=uv_coords)

    return x, {
        "pre_clipped_verts": pre_clipped,
        "pre_max_penetration_mm": pre_max_pen_mm,
        "post_clipped_verts": post_clipped,
        "post_max_penetration_mm": post_max_pen_mm,
        "sim_steps_run": steps,
        "edge_strain_mean": mean_strain,
        "pattern_strain_mean": pat_mean,
        "pattern_strain_max": pat_max,
        "drape_mode": str(drape_mode or "STANDARD").upper(),
        "proxy_cage_used": False,
        **grain_rec,
        "rigid_islands_preserved": len(rigid_islands),
        "lining_verts_detected": int(np.count_nonzero(lining_mask)),
    }
