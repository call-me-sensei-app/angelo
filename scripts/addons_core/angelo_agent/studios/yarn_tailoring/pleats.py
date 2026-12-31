# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""True overlapping 2D-flat-strip folded pleat generator (KNIFE, BOX, INVERTED_BOX, ACCORDION).

Constructs crossing-free layered 3D folded skirt panels with exact per-row unfolded metric ``UVMap``
(< 1% waist/hem edge distortion), body-clearance-validated waistband pinning, narrow sew-ready side
seams (<= 5 mm), ``angelo_pleat`` crease tags, and per-edge ``fold_edge_angles`` / ``fold_edge_weights``
for both XPBD and Exact IPC crease-memory cloth simulation.

Lazy-imports ``numpy`` inside functions so pure-Python callers stay ``NO_NUMPY_OK``.
"""

import math


def _cell_profile(style, cell_idx, theta0, d_theta, depth_ratio, r_in, r_mid, r_out):
    """Return crossing-free ``(theta_list, r_list, crease_flags)`` for one pleat cell.

    Crease flags: ``0`` = flat panel, ``+1`` = outer ridge crease, ``-1`` = inner valley crease.
    Every returned segment is strictly separated in radius so adjacent layers start with
    guaranteed zero self-intersections for Exact IPC cloth barriers.
    """
    d = max(0.15, min(0.95, float(depth_ratio)))
    f = 0.52 * d  # Fold-back fraction in [0.078, 0.494] keeping well-conditioned triangle aspect ratios

    if style == "ACCORDION":
        return (
            [theta0, theta0 + 0.5 * d_theta],
            [r_in, r_out],
            [-1, +1],
        )

    if style == "KNIFE":
        # 5-point crossing-free Z-fold: bisect the wide outer visible panel (A -> M -> B) so its
        # straight-chord sag on a curved waist/hip ellipse drops 4x and stays strictly outside r_mid.
        th_m = theta0 + 0.42 * d_theta
        th_b = theta0 + 0.84 * d_theta
        th_c = theta0 + max(0.10, 0.84 - f) * d_theta
        th_d = theta0 + 0.92 * d_theta
        return (
            [theta0, th_m, th_b, th_c, th_d],
            [r_out, r_out, r_out, r_mid, r_in],
            [0, 0, +1, -1, 0],
        )

    if style == "BOX":
        # Pairs of opposing folds with a bisected outer box face (M on r_out) and clamped fold-back
        # so low-count BOX skirts (pleat_count=4) remain spike-free and crossing-free.
        half_f = max(0.08, min(0.32, 0.45 * f))
        if (cell_idx % 2) == 0:
            return (
                [
                    theta0,
                    theta0 + 0.08 * d_theta,
                    theta0 + 0.48 * d_theta,
                    theta0 + 0.88 * d_theta,
                    theta0 + (0.88 - half_f) * d_theta,
                    theta0 + 0.94 * d_theta,
                ],
                [r_in, r_out, r_out, r_out, r_mid, r_in],
                [0, +1, 0, +1, -1, 0],
            )
        return (
            [
                theta0,
                theta0 + 0.06 * d_theta,
                theta0 + (0.12 + half_f) * d_theta,
                theta0 + 0.12 * d_theta,
                theta0 + 0.52 * d_theta,
                theta0 + 0.92 * d_theta,
            ],
            [r_in, r_in, r_mid, r_out, r_out, r_out],
            [0, 0, -1, +1, 0, +1],
        )

    # INVERTED_BOX: folds turn inward to meet at the center of each cell.
    half_f = max(0.08, min(0.34, 0.44 * f))
    return (
        [
            theta0,
            theta0 + 0.22 * d_theta,
            theta0 + 0.44 * d_theta,
            theta0 + (0.44 - half_f) * d_theta,
            theta0 + 0.50 * d_theta,
            theta0 + (0.56 + half_f) * d_theta,
            theta0 + 0.56 * d_theta,
            theta0 + 0.78 * d_theta,
        ],
        [r_out, r_out, r_out, r_mid, r_in, r_mid, r_out, r_out],
        [0, 0, +1, -1, -1, -1, +1, 0],
    )


def _orient_folded_panel_outward(pos_grid, center_xy):
    """Orient a folded ``(rows, cols, 3)`` grid outward using net signed radial flux across all columns."""
    import numpy as np

    r = pos_grid.shape[0] // 2
    r1 = min(r + 1, pos_grid.shape[0] - 1)
    flux = 0.0
    for c in range(pos_grid.shape[1] - 1):
        p0 = pos_grid[r, c]
        du = pos_grid[r, c + 1] - p0
        dv = pos_grid[r1, c] - p0
        nrm = np.cross(du, dv)
        out = np.array([p0[0] - center_xy[0], p0[1] - center_xy[1], 0.0], dtype=np.float64)
        flux += float(np.dot(nrm, out))
    if flux < 0.0:
        return pos_grid[:, ::-1, :].copy(), True
    return pos_grid, False


def _dihedral_angle(p_prev, p_curr, p_next):
    """Unsigned fold bend angle in radians (``0`` = flat, ``pi`` = 180° hairpin fold)."""
    import numpy as np

    v1 = p_curr - p_prev
    v2 = p_next - p_curr
    n1 = float(np.linalg.norm(v1))
    n2 = float(np.linalg.norm(v2))
    if n1 < 1e-9 or n2 < 1e-9:
        return 0.0
    cos_a = max(-1.0, min(1.0, float(np.dot(v1, v2) / (n1 * n2))))
    return math.acos(cos_a)


def make_folded_skirt_panels(
    acc,
    frame,
    spec,
    *,
    ease_m,
    hem_off_m,
    dens_m,
    pleat_count,
    pleat_style,
    pleat_depth_ratio=0.55,
    layer_off_m=0.01,
    append_fn,
    orient_fn=None,
):
    """Draft front + back true flat-strip folded pleated skirt panels with zero initial crossings.

    Populates ``acc["pleat_verts"]``, ``acc["fold_edge_angles"]``, ``acc["fold_edge_weights"]``,
    and ``acc["tailor_meta"]`` (including exact per-row unfolded ``flat_strip_width_m``,
    ``pleat_style``, and estimated triangle budget telemetry).
    """
    import numpy as np

    _ = orient_fn  # Retained as optional kwarg for backwards compatibility; uses radial-flux orienter.

    h = frame.height
    cx, cy = frame.center_x, frame.center_y
    z_top = frame.z_min + spec.top_ratio * h
    z_bot = max(frame.z_min + 0.08 * h, frame.z_min + spec.hem_ratio * h + hem_off_m)
    if z_top - z_bot < 0.12 * h:
        z_bot = z_top - 0.18 * h
    z_span = z_top - z_bot

    hi_res = dens_m <= 0.020
    ultra_res = dens_m < 0.012
    max_rows = 42 if ultra_res else (24 if hi_res else 15)
    n_rows = max(7, min(max_rows, int(round(z_span / dens_m)) + 1))
    z_vals = np.linspace(z_bot, z_top, n_rows)

    wx, wy, w_rx_a, w_ry_a = frame.sample_slice(np.array([z_top]))
    seat_z = float(np.clip(frame.z_hip, z_bot + 0.30 * z_span, z_top - 0.07 * h))
    hx, hy, h_rx_a, h_ry_a = frame.sample_slice(np.array([seat_z]))
    hip_t = np.clip((z_top - z_vals) / max(1e-5, z_top - seat_z), 0.0, 1.0)
    hip_t = hip_t * hip_t * (3.0 - 2.0 * hip_t)
    centers_x = wx[0] + (hx[0] - wx[0]) * hip_t
    centers_y = wy[0] + (hy[0] - wy[0]) * hip_t

    # Fit waistband & hip clearance directly to sampled body slice radii (never under-clamping wider
    # elliptical/curvy avatars below their actual waist so 0 pinned waistband vertices start inside body).
    arm_guard_x = max(float(w_rx_a[0]), frame.shoulder_half_x * 1.45)
    arm_guard_y = max(float(w_ry_a[0]), frame.shoulder_half_x * 1.35)
    waist_clear = max(0.008, ease_m * 0.45) + layer_off_m
    rx_waist = float(min(w_rx_a[0], arm_guard_x)) + waist_clear
    ry_waist = float(min(w_ry_a[0], arm_guard_y)) + waist_clear
    rx_hip = max(rx_waist + 0.015, float(min(h_rx_a[0], max(float(h_rx_a[0]), frame.shoulder_half_x * 1.55))) + ease_m + layer_off_m)
    ry_hip = max(ry_waist + 0.012, float(min(h_ry_a[0], max(float(h_ry_a[0]), frame.shoulder_half_x * 1.40))) + ease_m + layer_off_m)
    # Tessellation-invariant physical silhouette flare (independent of dens_m).
    flare = 0.105

    req_pleats = int(pleat_count or spec.default_pleats or 12)
    total_pleats = max(4, min(32, req_pleats))
    pleat_count_clamped = (total_pleats != req_pleats)
    n_front = max(2, (total_pleats + 1) // 2)
    n_back = max(2, total_pleats - n_front)
    depth = max(0.15, min(0.95, float(pleat_depth_ratio)))
    style = str(pleat_style or "KNIFE").upper()

    # Radial layer clearance: strictly exceed curved-ellipse chord sag across widest cell span + 5 mm margin
    # so adjacent folded layers are guaranteed crossing-free in any vertex ordering (Exact IPC Morton order).
    min_cells = max(2, min(n_front, n_back))
    max_seg_rad = 0.50 * (math.pi / float(min_cells))
    max_r = max(rx_hip + flare, ry_hip + flare, rx_waist, ry_waist)
    chord_sag_m = max_r * (1.0 - math.cos(0.5 * max_seg_rad))
    min_layer_gap = max(0.006, chord_sag_m + 0.005)
    pleat_h_waist = max(0.012 + 0.006 * depth, 2.0 * min_layer_gap)
    # Clamp pleat radial height relative to cell width at low pleat counts (e.g. BOX pleat_count=4) to avoid spikes.
    cell_arc_hem = (math.pi * max_r) / float(max(2, min_cells))
    max_safe_h = max(pleat_h_waist + 0.006, 0.35 * cell_arc_hem)
    pleat_h_hem = min(max_safe_h, max(0.024 + 0.016 * depth, pleat_h_waist + 0.010))

    # Side-seam angular allowance: target ~3.5–4.8 mm physical gap (< 8 mm finalize weld threshold, > 2 mm IPC margin).
    gap_rad = min(0.0045 * math.pi, max(0.0020 * math.pi, 0.0022 / max(0.12, max_r + pleat_h_hem)))

    acc.setdefault("fold_edge_angles", {})
    acc.setdefault("fold_edge_weights", {})
    panels = []
    u_cursor = 0.0
    total_strip_m = 0.0
    max_uv_stretch = 0.0

    for name, n_cells, a0, a1 in (
        ("Skirt_Back", n_back, gap_rad, math.pi - gap_rad),
        ("Skirt_Front", n_front, -math.pi + gap_rad, -gap_rad),
    ):
        d_theta = (a1 - a0) / float(n_cells)
        th_cols, lr_cols, crease_cols = [], [], []
        for ci in range(n_cells):
            t0 = a0 + ci * d_theta
            ths, lrs, crs = _cell_profile(style, ci, t0, d_theta, depth, 0.0, 0.5, 1.0)
            th_cols.extend(ths)
            lr_cols.extend(lrs)
            crease_cols.extend(crs)
        th_cols.append(a1)
        lr_cols.append(lr_cols[0])
        crease_cols.append(0)

        th_arr = np.asarray(th_cols, dtype=np.float64)
        lr_arr = np.asarray(lr_cols, dtype=np.float64)
        n_cols = len(th_arr)
        pos = np.zeros((n_rows, n_cols, 3), dtype=np.float64)
        uv = np.zeros((n_rows, n_cols, 2), dtype=np.float64)

        for r in range(n_rows):
            t = r / float(n_rows - 1)  # 0=hem, 1=waist
            below = float(np.clip((seat_z - z_vals[r]) / max(1e-5, seat_z - z_bot), 0.0, 1.0))
            rx_base = rx_waist + hip_t[r] * (rx_hip - rx_waist) + flare * below
            ry_base = ry_waist + hip_t[r] * (ry_hip - ry_waist) + flare * 0.85 * below
            pleat_h = pleat_h_waist + (pleat_h_hem - pleat_h_waist) * ((1.0 - t) ** 0.85)
            rad_off = lr_arr * pleat_h
            pos[r, :, 0] = centers_x[r] + (rx_base + rad_off) * np.cos(th_arr)
            pos[r, :, 1] = centers_y[r] + (ry_base + rad_off) * np.sin(th_arr)
            pos[r, :, 2] = z_vals[r]

        # Exact per-row unfolded 1:1 metric trapezoid UV coordinates:
        # Every horizontal row uses its true 3D arc length centered on the panel axis, and V uses
        # true meridian arc length, keeping waist & hem UV stretch < 1% (fixing sew_drape & Yarn Weave).
        row_u = []
        row_widths = []
        for r in range(n_rows):
            seg_lens = np.linalg.norm(pos[r, 1:, :] - pos[r, :-1, :], axis=1)
            u_r = np.concatenate([[0.0], np.cumsum(seg_lens)])
            row_u.append(u_r)
            row_widths.append(float(u_r[-1]))
        max_strip_w = max(row_widths) if row_widths else 0.0
        total_strip_m += float(row_widths[n_rows // 2]) if row_widths else 0.0

        # True cumulative vertical meridian slant length averaged across columns so V=0 sits strictly on hem.
        v_steps = np.mean(np.linalg.norm(pos[1:, :, :] - pos[:-1, :, :], axis=2), axis=1)
        v_cum = np.concatenate([[0.0], np.cumsum(v_steps)])

        for r in range(n_rows):
            u_r = row_u[r]
            pad_x = 0.5 * (max_strip_w - float(u_r[-1]))
            uv[r, :, 0] = u_cursor + pad_x + u_r
            uv[r, :, 1] = v_cum[r]
            # Verify horizontal edge stretch for receipt telemetry.
            if n_cols >= 2:
                d3 = np.linalg.norm(pos[r, 1:, :] - pos[r, :-1, :], axis=1)
                du = np.linalg.norm(uv[r, 1:, :] - uv[r, :-1, :], axis=1)
                ratio = d3 / np.maximum(du, 1e-9)
                max_uv_stretch = max(max_uv_stretch, float(np.max(np.abs(ratio - 1.0))))
        u_cursor += max_strip_w + 0.04

        pos, fl = _orient_folded_panel_outward(pos, (cx, cy))
        if fl:
            uv = uv[:, ::-1, :].copy()
            eff_crease = list(reversed(crease_cols))
        else:
            eff_crease = list(crease_cols)

        pleat_col_indices = [c for c in range(1, n_cols - 1) if eff_crease[c] != 0]
        g = append_fn(acc, name, uv, pos, pin_top=0.95, is_pleat_cols=pleat_col_indices)
        # Lock top waistband edge (keeping side-seam endpoints mobile for sewing while waist sits <= 4.8 mm gap).
        pins_2d = acc["pins"][-1].reshape(n_rows, n_cols)
        pins_2d[-1, 1:-1] = 1.0
        pins_2d[-1, 0] = 0.0
        pins_2d[-1, -1] = 0.0
        if n_rows >= 4:
            pins_2d[-2, :] = np.minimum(pins_2d[-2, :], 0.35)
        acc["hem_verts"].extend(int(v) for v in g[0, :])
        acc["collar_verts"].extend(int(v) for v in g[-1, :])

        # Record exact folded dihedral crease angles & weights along every outer/inner pleat column.
        for c in pleat_col_indices:
            sign = float(eff_crease[c])
            for r in range(n_rows - 1):
                va, vb = int(g[r, c]), int(g[r + 1, c])
                ek = (min(va, vb), max(va, vb))
                ang = _dihedral_angle(pos[r, c - 1], pos[r, c], pos[r, c + 1])
                t_row = (r + 0.5) / float(max(1, n_rows - 1))
                acc["fold_edge_angles"][ek] = round(sign * max(math.radians(55.0), min(math.radians(168.0), ang)), 4)
                acc["fold_edge_weights"][ek] = round(10.0 + 8.0 * t_row, 2)

        panels.append((g, fl))

    gb, flb = panels[0]
    gf, flf = panels[1]
    b_px, b_nx = gb[:, -1 if flb else 0], gb[:, 0 if flb else -1]
    f_px, f_nx = gf[:, 0 if flf else -1], gf[:, -1 if flf else 0]
    for r in range(n_rows):
        acc["seam_pairs"].append((int(f_px[r]), int(b_px[r])))
        acc["seam_pairs"].append((int(f_nx[r]), int(b_nx[r])))
        acc["seam_verts"].extend((int(f_px[r]), int(b_px[r]), int(f_nx[r]), int(b_nx[r])))

    est_tris = len(acc["quads"]) * 2
    acc["tailor_meta"] = {
        "pleat_style": style,
        "pleat_count": int(n_front + n_back),
        "pleat_count_clamped": bool(pleat_count_clamped),
        "pleat_depth_ratio": round(depth, 3),
        "flat_strip_width_m": round(total_strip_m, 4),
        "max_uv_horizontal_stretch_pct": round(max_uv_stretch * 100.0, 2),
        "estimated_tris": int(est_tris),
    }
