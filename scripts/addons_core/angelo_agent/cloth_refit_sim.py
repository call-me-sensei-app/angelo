# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic vectorized NumPy XPBD cloth physics & body BVH/SDF collision solver.

Lazy-imports ``numpy`` inside execution functions so pure-Python spec/registry imports require no NumPy.
Supports pure analytical body SDF callbacks (host tests) and Blender ``BVHTree`` collision queries.
"""

import math

from .cloth_refit_align import apply_rigid_islands


def extract_bend_pairs(tris, cloth_mask=None):
    """Extract interior opposite-vertex pairs ``(B, 2)`` across shared triangle edges for bending constraints."""
    import numpy as np

    if len(tris) == 0:
        return np.zeros((0, 2), dtype=np.int32)
    edge_opp = {}
    pairs = []
    for tri in tris:
        a, b, c = int(tri[0]), int(tri[1]), int(tri[2])
        if cloth_mask is not None and not (cloth_mask[a] and cloth_mask[b] and cloth_mask[c]):
            continue
        for u, v, opp in ((a, b, c), (b, c, a), (c, a, b)):
            key = (u, v) if u < v else (v, u)
            prev = edge_opp.get(key)
            if prev is None:
                edge_opp[key] = opp
            elif prev != opp:
                pairs.append((prev, opp))
    if not pairs:
        return np.zeros((0, 2), dtype=np.int32)
    return np.asarray(pairs, dtype=np.int32)


def compute_vertex_normals(verts, tris):
    """Area-weighted smooth outward vertex normals ``(N, 3)``."""
    import numpy as np

    n = len(verts)
    normals = np.zeros((n, 3), dtype=np.float64)
    if len(tris) == 0 or n == 0:
        return normals
    v0, v1, v2 = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
    fn = np.cross(v1 - v0, v2 - v0)
    for col in range(3):
        np.add.at(normals, tris[:, col], fn)
    lens = np.linalg.norm(normals, axis=1, keepdims=True)
    ok = lens[:, 0] > 1e-10
    normals[ok] /= lens[ok]
    normals[~ok] = np.array([0.0, -1.0, 0.0])
    return normals


def make_bvh_body_query(body_bvh, center_xy=(0.0, 0.0)):
    """Wrap a Blender ``BVHTree`` into a vectorized ``query(points_Nx3) -> (nearest, normals, signed_dist)``."""
    cx, cy = float(center_xy[0]), float(center_xy[1])

    def _query(points):
        import numpy as np
        from mathutils import Vector

        pts = np.asarray(points, dtype=np.float64)
        n = len(pts)
        if n == 0:
            return np.zeros((0, 3), dtype=np.float64), np.zeros((0, 3), dtype=np.float64), np.zeros(0, dtype=np.float64)
        if not np.all(np.isfinite(pts)):
            raise ValueError("Cloth query received non-finite vertex coordinates")
        if body_bvh is None:
            raise ValueError("Target body collision surface has no valid faces")
        nearest = np.empty((n, 3), dtype=np.float64)
        normals = np.empty((n, 3), dtype=np.float64)
        signed = np.empty(n, dtype=np.float64)
        find = body_bvh.find_nearest
        for i in range(n):
            px, py, pz = float(pts[i, 0]), float(pts[i, 1]), float(pts[i, 2])
            loc, norm, _idx, _dist = find(Vector((px, py, pz)))
            if loc is None:
                raise ValueError("Target body collision surface returned no nearest face")
            lx, ly, lz = float(loc.x), float(loc.y), float(loc.z)
            nx, ny, nz = float(norm.x), float(norm.y), float(norm.z)
            if not all(math.isfinite(val) for val in (lx, ly, lz, nx, ny, nz)):
                raise ValueError("Target body collision query returned non-finite geometry")
            nlen = (nx * nx + ny * ny + nz * nz) ** 0.5
            if nlen < 1e-6:
                dx, dy, dz = px - lx, py - ly, pz - lz
                dlen = (dx * dx + dy * dy + dz * dz) ** 0.5
                if dlen > 1e-9:
                    nx, ny, nz = dx / dlen, dy / dlen, dz / dlen
                else:
                    rlen = math.hypot(px - cx, py - cy)
                    nx, ny, nz = ((px - cx) / rlen, (py - cy) / rlen, 0.0) if rlen > 1e-6 else (0.0, -1.0, 0.0)
            else:
                nx, ny, nz = nx / nlen, ny / nlen, nz / nlen
            nearest[i], normals[i] = (lx, ly, lz), (nx, ny, nz)
            signed[i] = (px - lx) * nx + (py - ly) * ny + (pz - lz) * nz
        return nearest, normals, signed

    return _query


def _apply_alterations(verts, cloth_mask, tris, body_query, ease_mm, hem_offset_mm, garment_region=None):
    """Apply hem lift/drop, collar-tapered radial ease, upper-hem layering ease, and loose waist drape."""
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

    is_upper = garment_region in ("SLEEVED_UPPER", "TORSO_TOP")
    if abs(ease_mm) > 1e-4 or is_upper:
        ease_m = float(ease_mm) * 0.001
        _near, b_norms, _sd = body_query(verts[c_idx])
        v_norms = compute_vertex_normals(verts, tris)[c_idx]
        dots = np.sum(v_norms * b_norms, axis=1, keepdims=True)
        out_dir = np.where(dots >= 0.0, v_norms, b_norms)
        olen = np.linalg.norm(out_dir, axis=1, keepdims=True)
        out_dir = np.where(olen > 1e-8, out_dir / np.maximum(olen, 1e-8), b_norms)
        z_t = (cz - z_lo) / span
        collar_w = np.where(z_t > 0.86, 1.0 - 0.65 * np.clip((z_t - 0.86) / 0.14, 0.0, 1.0), 1.0)
        hem_layer = (0.0055 * np.clip((0.22 - z_t) / 0.22, 0.0, 1.0)) if is_upper else 0.0
        loose_mid = (0.55 * ease_m * np.exp(-((z_t - 0.32) / 0.22) ** 2)) if ease_mm >= 6.0 else 0.0
        verts[c_idx] += out_dir * (ease_m * collar_w + hem_layer + loose_mid)[:, None]


def _project_distance_jacobi(
    x, edges, rest_lens, inv_mass, alpha_tilde,
    lam_acc=None, clamp_lo=0.86, clamp_hi=1.14, strain_boost=1.0, len_eps=1e-9,
):
    """One deterministic vectorized Jacobi XPBD distance projection pass with per-constraint lambda."""
    import numpy as np

    if len(edges) == 0:
        return
    i0 = edges[:, 0]
    i1 = edges[:, 1]
    diff = x[i1] - x[i0]
    dist = np.linalg.norm(diff, axis=1)
    safe = dist > len_eps
    if not np.any(safe):
        return
    w0 = inv_mass[i0]
    w1 = inv_mass[i1]
    w_pair = w0 + w1
    wsum = w_pair + alpha_tilde
    valid = safe & (w_pair > 1e-12) & (wsum > 1e-12)
    if not np.any(valid):
        return

    iv0, iv1, dv, lv, rv = i0[valid], i1[valid], diff[valid], dist[valid], rest_lens[valid]
    c_err = lv - rv
    ratio = lv / np.maximum(rv, len_eps)
    boost = np.where((ratio > clamp_hi) | (ratio < clamp_lo), strain_boost, 1.0)
    prev_lam = lam_acc[valid] if lam_acc is not None else 0.0
    dlam = (c_err * boost - alpha_tilde * prev_lam) / wsum[valid]
    max_dlam = np.abs(c_err) / np.maximum(w_pair[valid], 1e-12)
    dlam = np.clip(dlam, -max_dlam, max_dlam)
    if lam_acc is not None:
        lam_acc[valid] = prev_lam + dlam
    corr = (dv / lv[:, None]) * dlam[:, None]

    acc = np.zeros_like(x)
    cnt = np.zeros(len(x), dtype=np.float64)
    np.add.at(acc, iv0, corr * w0[valid][:, None])
    np.add.at(acc, iv1, -corr * w1[valid][:, None])
    np.add.at(cnt, iv0, 1.0)
    np.add.at(cnt, iv1, 1.0)
    nz = cnt > 0.0
    x[nz] += acc[nz] / cnt[nz, None]


def _build_cloth_adjacency(n_verts, edges, cloth_mask):
    """Edge lists restricted to ``cloth_mask`` for tangential smoothing."""
    import numpy as np

    if len(edges) == 0:
        return np.zeros((0, 2), dtype=np.int32)
    e = np.asarray(edges, dtype=np.int32)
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


def _project_body_collision(x, cloth_idx, cloth_tris, body_query, clearance_m, friction=0.35, prev_x=None, pen_eps=1e-4, extra_margin=None):
    """Push penetrating cloth vertices & bridging triangle centroids cleanly outside body clearance."""
    import numpy as np

    pushed = np.zeros(len(x), dtype=bool)
    if len(cloth_idx) == 0:
        return pushed, 0, 0.0

    near, norm, sd = body_query(x[cloth_idx])
    eff_c = clearance_m if extra_margin is None else (clearance_m + extra_margin[cloth_idx])
    hit = sd < eff_c
    clipped_count = int(np.count_nonzero(sd < -pen_eps))
    max_pen_m = float(max(0.0, -float(np.min(sd)))) if len(sd) else 0.0

    if np.any(hit):
        hi = cloth_idx[hit]
        ec_h = eff_c if np.isscalar(eff_c) else eff_c[hit]
        ec_col = ec_h if np.isscalar(ec_h) else ec_h[:, None]
        target_p = near[hit] + norm[hit] * ec_col
        # Guard against wrong-side-of-arm snaps: if cloth normal opposes body normal, push along cloth normal
        if len(cloth_tris) > 0:
            gn = compute_vertex_normals(x, cloth_tris)[hi]
            wrong_side = np.sum(gn * norm[hit], axis=1) < -0.25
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

    # Triangle centroid collision: prevent coarse faces bridging across convex bust/knee/shoulder from clipping
    if len(cloth_tris) > 0:
        centers = (x[cloth_tris[:, 0]] + x[cloth_tris[:, 1]] + x[cloth_tris[:, 2]]) / 3.0
        _cn, c_norm, c_sd = body_query(centers)
        c_margin = clearance_m * 0.88
        c_hit = c_sd < c_margin
        if np.any(c_hit):
            delta = c_norm[c_hit] * np.maximum(c_margin - c_sd[c_hit], clearance_m * 0.25)[:, None]
            ht = cloth_tris[c_hit]
            acc = np.zeros_like(x)
            cnt = np.zeros(len(x), dtype=np.float64)
            for col in range(3):
                np.add.at(acc, ht[:, col], delta)
                np.add.at(cnt, ht[:, col], 1.0)
            nz = cnt > 0.0
            x[nz] += acc[nz] / cnt[nz, None]
            pushed[nz] = True

    return pushed, clipped_count, max_pen_m


def _enforce_rigid_island_clearance(x, rigid_islands, body_query, clearance_m):
    """Translate any penetrating rigid island as a rigid body along its outward body normal."""
    import numpy as np

    for comp in rigid_islands:
        if not comp:
            continue
        idx = np.asarray(comp, dtype=np.int32)
        _near, norm, sd = body_query(x[idx])
        min_sd = float(np.min(sd))
        if min_sd < clearance_m:
            deep = int(np.argmin(sd))
            push_dir = norm[deep]
            plen = float(np.linalg.norm(push_dir))
            if plen < 1e-6:
                push_dir = np.array([0.0, -1.0, 0.0])
            else:
                push_dir = push_dir / plen
            x[idx] += push_dir * (clearance_m - min_sd + 0.0005)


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
):
    """Run deterministic XPBD cloth relaxation + body collision projection.

    Returns ``(solved_verts, sim_receipt)``.
    """
    import numpy as np

    x = np.asarray(init_verts, dtype=np.float64).copy()
    n = len(x)
    if n == 0:
        return x, {
            "pre_clipped_verts": 0, "pre_max_penetration_mm": 0.0,
            "post_clipped_verts": 0, "post_max_penetration_mm": 0.0,
            "sim_steps_run": 0, "edge_strain_mean": 0.0, "rigid_islands_preserved": 0,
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

    char_scale = max(float(np.linalg.norm(x.max(axis=0) - x.min(axis=0))), 1e-4)
    len_eps = max(1e-9, 1e-7 * char_scale)
    pen_eps = min(1e-4, 1e-4 * char_scale)

    cmask = np.ones(n, dtype=bool) if cloth_mask is None else np.asarray(cloth_mask, dtype=bool)
    cloth_idx = np.flatnonzero(cmask)
    e_arr = np.asarray(edges, dtype=np.int32).reshape(-1, 2) if len(edges) else np.zeros((0, 2), dtype=np.int32)
    t_arr = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if len(tris) else np.zeros((0, 3), dtype=np.int32)
    cloth_edges = _build_cloth_adjacency(n, e_arr, cmask)
    cloth_tris = t_arr[cmask[t_arr[:, 0]] & cmask[t_arr[:, 1]] & cmask[t_arr[:, 2]]] if len(t_arr) else t_arr

    # Measure initial penetration before alterations/solve
    _n0, _nm0, sd0 = _safe_query(x[cloth_idx]) if len(cloth_idx) else (None, None, np.zeros(0))
    pre_clipped = int(np.count_nonzero(sd0 < -pen_eps)) if len(sd0) else 0
    pre_max_pen_mm = round(float(max(0.0, -float(np.min(sd0)))) * 1000.0, 3) if len(sd0) else 0.0

    _apply_alterations(x, cmask, t_arr, _safe_query, ease_mm, hem_offset_mm, garment_region=garment_region)

    rest_lens = (
        np.linalg.norm(x[cloth_edges[:, 1]] - x[cloth_edges[:, 0]], axis=1)
        if len(cloth_edges) else np.zeros(0, dtype=np.float64)
    )
    bend_pairs = extract_bend_pairs(t_arr, cmask)
    bend_lens = (
        np.linalg.norm(x[bend_pairs[:, 1]] - x[bend_pairs[:, 0]], axis=1)
        if len(bend_pairs) else np.zeros(0, dtype=np.float64)
    )

    if pin_weights is not None:
        raw_pin = np.asarray(pin_weights, dtype=np.float64)
        if not np.all(np.isfinite(raw_pin)):
            raise ValueError("Garment pin weights contain non-finite values")
        pin_w = np.clip(raw_pin, 0.0, 1.0)
    else:
        pin_w = np.zeros(n, dtype=np.float64)
    # Soft top-rim anchor when caller supplies no explicit pins so gravity drapes hems without sliding garments down
    if len(cloth_idx) and float(np.max(pin_w)) < 1e-4:
        cz = x[cloth_idx, 2]
        z_hi, span = float(cz.max()), max(float(cz.max() - cz.min()), 1e-4)
        top_w = np.clip((cz - (z_hi - 0.08 * span)) / (0.08 * span), 0.0, 1.0)
        pin_w[cloth_idx] = 0.65 * top_w
    inv_mass = np.where(cmask, np.maximum(0.05, 1.0 - 0.90 * pin_w), 0.0)
    pin_targets = x.copy()

    clearance_m = max(0.0, float(clearance_mm) * 0.001)
    target_margin = clearance_m + max(0.0, float(ease_mm) * 0.00045)
    hem_extra = None
    if len(cloth_idx) and garment_region in ("SLEEVED_UPPER", "TORSO_TOP"):
        cz_h = x[cloth_idx, 2]
        z_lo_h, span_h = float(cz_h.min()), max(float(cz_h.max() - cz_h.min()), 1e-4)
        hem_extra = np.zeros(n, dtype=np.float64)
        hem_extra[cloth_idx] = 0.0045 * np.clip((0.20 - (cz_h - z_lo_h) / span_h) / 0.20, 0.0, 1.0)
    dt = 1.0 / 30.0
    s_clamped = max(0.0, min(1.0, float(stiffness)))
    b_clamped = max(0.0, min(1.0, float(bend_stiffness)))
    alpha_stretch_tilde = (((1.0 - s_clamped) ** 2) * 0.04) / (dt * dt)
    alpha_bend_tilde = (((1.0 - b_clamped) ** 2) * 0.05) / (dt * dt)
    stretch_boost = 1.0 + 0.35 * s_clamped
    bend_boost = 1.0 + 0.25 * b_clamped

    vel = np.zeros_like(x)
    steps = max(0, int(sim_steps))
    base_tether = 0.004 if ease_mm >= 6.0 else 0.010
    tether = base_tether + 0.28 * pin_w
    grav_step = 0.00075 * min(1.0, char_scale)

    _project_body_collision(x, cloth_idx, cloth_tris, _safe_query, target_margin, friction=0.0, pen_eps=pen_eps, extra_margin=hem_extra)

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
        for _ in range(2):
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
            x, cloth_idx, cloth_tris, _safe_query, target_margin, friction=0.35, prev_x=prev, pen_eps=pen_eps, extra_margin=hem_extra,
        )
        vel = x - prev

    final_margin = max(clearance_m, min(0.0005, 0.0005 * char_scale))
    for pass_idx in range(8):
        pushed, _cc, _mp = _project_body_collision(
            x, cloth_idx, cloth_tris, _safe_query, final_margin, friction=0.0, pen_eps=pen_eps, extra_margin=hem_extra,
        )
        if pass_idx == 0 and np.any(pushed):
            _laplacian_step(x, cloth_edges, inv_mass, factor=0.16, mask=pushed)
            _project_distance_jacobi(
                x, cloth_edges, rest_lens, inv_mass, alpha_stretch_tilde,
                strain_boost=stretch_boost, len_eps=len_eps,
            )
        elif not np.any(pushed):
            break
    for _ in range(4):
        v_near, v_norm, v_sd = _safe_query(x[cloth_idx])
        v_ec = final_margin if hem_extra is None else (final_margin + hem_extra[cloth_idx])
        v_hit = v_sd < v_ec
        if not np.any(v_hit):
            break
        v_ec_h = v_ec if np.isscalar(v_ec) else v_ec[v_hit][:, None]
        x[cloth_idx[v_hit]] = v_near[v_hit] + v_norm[v_hit] * v_ec_h

    # Rigid islands follow solved cloth frames rigidly, then enforce rigid clearance
    if rigid_bindings:
        apply_rigid_islands(x, rigid_bindings)
    if rigid_islands:
        _enforce_rigid_island_clearance(x, rigid_islands, _safe_query, final_margin)

    if not np.all(np.isfinite(x)) or not np.all(np.isfinite(x.astype(np.float32))):
        raise ValueError("Cloth simulation produced non-finite coordinates")

    # Final exact measurement across ALL garment vertices (cloth + rigid islands)
    _nf, _nmf, sdf = _safe_query(x)
    post_clipped = int(np.count_nonzero(sdf < -pen_eps))
    post_max_pen_mm = round(float(max(0.0, -float(np.min(sdf)))) * 1000.0, 3)

    if len(cloth_edges):
        cur_lens = np.linalg.norm(x[cloth_edges[:, 1]] - x[cloth_edges[:, 0]], axis=1)
        strain = np.abs(cur_lens - rest_lens) / np.maximum(rest_lens, len_eps)
        mean_strain = round(float(np.mean(strain)), 4)
    else:
        mean_strain = 0.0

    return x, {
        "pre_clipped_verts": pre_clipped,
        "pre_max_penetration_mm": pre_max_pen_mm,
        "post_clipped_verts": post_clipped,
        "post_max_penetration_mm": post_max_pen_mm,
        "sim_steps_run": steps,
        "edge_strain_mean": mean_strain,
        "rigid_islands_preserved": len(rigid_islands),
    }
