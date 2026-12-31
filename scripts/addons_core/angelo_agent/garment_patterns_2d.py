# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Parametric 2D tailored garment pattern drafting and 3D avatar-frame wrap placement.

Drafts clean all-quad 2D sewing panels in real-world meters (front, back, sleeves, pleated/A-line
skirts, divided tailored trousers, shift dress, and draped scarf/ribbon) with exact paired seam
indices, pleat crease tags, boundary loops (hem, cuff, collar, seam), and initial outward placement
around ``BodyFrame`` so seam sewing drapes smoothly without twisting.

Lazy-imports ``numpy`` inside execution functions so pure-Python callers stay dependency-free.
"""

from dataclasses import dataclass
import math

from .cloth_fabric_library import FABRIC_LIBRARY
from .garment_patterns_2d_extra import (
    append_hood_panels,
    make_cape_panels,
    make_cargo_trouser_panels,
    make_harness_panels,
)
from .garment_sleeves import append_sleeves, armhole_start, measure_sleeves, shape_armholes
from .garment_studio_spec import get_block_spec


@dataclass
class DraftedPattern:
    """Complete 2D+3D parametric pattern assembly ready for mesh creation and seam-sewn drape."""

    block: str
    fabric_preset: str
    layer_order: int
    verts_3d: object           # (N, 3) float64 world positions wrapped around body frame
    uv_2d_metric: object       # (N, 2) float64 real-world meter 2D pattern coordinates
    quads: object              # (Q, 4) int32 all-quad face indices (strictly outward winding)
    panel_ids: object          # (Q,) int32 panel ID per quad
    panel_names: tuple         # tuple[str, ...]
    seam_pairs: object         # (S, 2) int32 paired seam vertex indices to sew together
    seam_verts: list           # vertex indices lying along authored seams
    hem_verts: list            # bottom hem boundary vertex indices
    cuff_verts: list           # sleeve/leg cuff boundary vertex indices
    collar_verts: list         # neckline/waist top boundary vertex indices
    pleat_verts: list          # sharp pleat crest/trough crease vertex indices
    pin_weights: object        # (N,) float64 initial anatomical hang pins (shoulder/waistband)
    button_pairs: object = None
    fold_edge_angles: object = None
    fold_edge_weights: object = None
    stiff_scale: object = None
    bend_scale: object = None
    tailor_meta: object = None


def _append_panel_grid(acc, name, uv_grid, pos_grid, *, pin_top=0.0, pin_bottom=0.0, is_pleat_cols=None):
    """Append a structured ``(rows, cols)`` quad panel with outward CCW winding and 2D metric UVs."""
    import numpy as np

    rows, cols = pos_grid.shape[:2]
    base = acc["n_verts"]
    pid = len(acc["panel_names"])
    acc["panel_names"].append(name)
    acc["verts"].append(pos_grid.reshape(-1, 3))
    acc["uvs"].append(uv_grid.reshape(-1, 2))
    pins = np.zeros((rows, cols), dtype=np.float64)
    if pin_top > 0.0 and rows >= 2:
        pins[-1, :], pins[-2, :] = pin_top, pin_top * 0.45
    if pin_bottom > 0.0 and rows >= 2:
        pins[0, :], pins[1, :] = np.maximum(pins[0, :], pin_bottom), np.maximum(pins[1, :], pin_bottom * 0.45)
    acc["pins"].append(pins.reshape(-1))
    grid_idx = np.arange(base, base + rows * cols, dtype=np.int32).reshape(rows, cols)
    quads = [(int(grid_idx[r, c]), int(grid_idx[r, c + 1]), int(grid_idx[r + 1, c + 1]), int(grid_idx[r + 1, c])) for r in range(rows - 1) for c in range(cols - 1)]
    acc["quads"].extend(quads)
    acc["panel_ids"].extend([pid] * len(quads))
    acc["n_verts"] += rows * cols
    if is_pleat_cols is not None:
        for c in is_pleat_cols:
            acc["pleat_verts"].extend(int(v) for v in grid_idx[:, c])
    return grid_idx


def _orient_panel_outward(pos_grid, center_xy):
    """Ensure structured ``(rows, cols, 3)`` quad winding faces outward away from ``center_xy``."""
    import numpy as np

    r, c = pos_grid.shape[0] // 2, pos_grid.shape[1] // 2
    r1 = min(r + 1, pos_grid.shape[0] - 1)
    c1 = min(c + 1, pos_grid.shape[1] - 1)
    p0 = pos_grid[r, c]
    du = pos_grid[r, c1] - p0
    dv = pos_grid[r1, c] - p0
    nrm = np.cross(du, dv)
    out = np.array([p0[0] - center_xy[0], p0[1] - center_xy[1], 0.0], dtype=np.float64)
    if float(np.dot(nrm, out)) < 0.0:
        return pos_grid[:, ::-1, :].copy(), True
    return pos_grid, False


def _make_torso_panels(acc, frame, spec, *, ease_m, hem_off_m, dens_m, open_front, layer_off_m):
    """Draft front + back tailored bodice panels (split L/R front when open_front) plus optional sleeves."""
    import numpy as np

    h = frame.height
    cx, cy = frame.center_x, frame.center_y
    z_bot = max(frame.z_min + 0.05 * h, frame.z_min + spec.hem_ratio * h + hem_off_m)
    z_top = min(frame.z_neck + 0.01 * h, frame.z_min + spec.top_ratio * h)
    if z_top - z_bot < 0.12 * h:
        z_bot = z_top - 0.16 * h
    z_span = z_top - z_bot

    hi_res, ultra_res = dens_m <= 0.020, dens_m < 0.012
    n_rows = max(7, min(72 if ultra_res else (38 if hi_res else 26), int(round(z_span / dens_m)) + 1))
    z_vals = np.linspace(z_bot, z_top, n_rows)
    _scx, _scy, srx, sry = frame.sample_slice(z_vals)
    # Clamp chest/shoulder rx to anatomical torso envelope above waist, fading cap out below waist for wide hips.
    hip_rel = np.clip((frame.z_waist - z_vals) / max(0.04 * h, 1e-4), 0.0, 1.0)
    rx = np.minimum(srx, frame.shoulder_half_x * (1.02 + 0.60 * hip_rel)) + ease_m + layer_off_m
    ry = np.minimum(sry, frame.shoulder_half_x * (0.85 + 0.50 * hip_rel)) + ease_m * 0.92 + layer_off_m
    if spec.key == "TAILORED_BLAZER" and hem_off_m < -0.05:
        z_w = frame.z_waist
        waist_nip = 0.045 * np.exp(-(((z_vals - z_w) / max(0.07 * h, 1e-4)) ** 2))
        below_w = np.clip((z_w - z_vals) / max(z_w - z_bot, 1e-4), 0.0, 1.0)
        coat_flare = 0.22 * (below_w ** 1.35)
        rx, ry = rx * (1.0 - waist_nip + coat_flare), ry * (1.0 - waist_nip * 0.6 + coat_flare * 0.85)
    elif spec.key == "COLLARED_SHIRT":
        z_w = frame.z_waist
        waist_nip = 0.032 * np.exp(-(((z_vals - z_w) / max(0.08 * h, 1e-4)) ** 2))
        below_w = np.clip((z_w - z_vals) / max(z_w - z_bot, 1e-4), 0.0, 1.0)
        rx, ry = rx * (1.0 - waist_nip + 0.055 * below_w), ry * (1.0 + 0.045 * below_w)

    row_half_arcs = np.pi * 0.5 * (rx + ry)
    half_arc = float(np.median(row_half_arcs))
    max_half_arc = float(np.max(row_half_arcs))
    n_cols = max(8, min(60 if ultra_res else (32 if hi_res else 22), int(round(half_arc / dens_m)) + 1))

    short = spec.key in ("OVERSIZED_TEE", "FITTED_TEE")
    sleeves = measure_sleeves(frame, short, ease_m, layer_off_m) if spec.has_sleeves else ()
    armhole_r = armhole_start(z_vals, sleeves)

    def _fill_bodice_grid(th_arr, u_start, u_width):
        nc = len(th_arr)
        pos, uv = np.zeros((n_rows, nc, 3), dtype=np.float64), np.zeros((n_rows, nc, 2), dtype=np.float64)
        su = np.clip((np.abs(np.cos(th_arr)) - 0.34) / 0.30, 0.0, 1.0)
        su = su * su * (3.0 - 2.0 * su)
        cth, sth = np.cos(th_arr), np.sin(th_arr)
        u_center = u_start + 0.5 * u_width
        for r in range(n_rows):
            t = r / float(n_rows - 1)
            top_u = max(0.0, (r - (n_rows - 3)) / 2.0)
            tu = top_u ** 1.35 if top_u > 0.0 else 0.0
            y_tap = 1.0 - 0.88 * tu * su
            pos[r, :, 0] = cx + rx[r] * cth
            pos[r, :, 1] = cy + ry[r] * y_tap * sth
            pos[r, :, 2] = z_vals[r] + 0.008 * tu * su
            # Per-row flat width W(r) = 1.11 * placed_arc(r) centered on vertical grain line (prevents hip crumple).
            placed_arc = float(np.sum(np.hypot(np.diff(rx[r] * cth), np.diff(ry[r] * sth))))
            w_row = 1.11 * placed_arc
            uv[r, :, 0] = u_center + np.linspace(-0.5 * w_row, 0.5 * w_row, nc)
            uv[r, :, 1] = t * z_span
        if sleeves:
            shape_armholes(pos, cth, sth, su, armhole_r, sleeves, frame)
        pos, fl = _orient_panel_outward(pos, (cx, cy))
        if fl:
            uv = uv[:, ::-1, :].copy()
        return pos, uv, fl

    # Back panel: angles from +0.05*pi to +0.95*pi (+Y is avatar back in Angelo's -Y front frame).
    th_back = np.linspace(0.05 * math.pi, 0.95 * math.pi, n_cols)
    pos_b, uv_b, flipped_b = _fill_bodice_grid(th_back, 0.0, max_half_arc)
    g_back = _append_panel_grid(acc, "Back_Panel", uv_b, pos_b, pin_top=0.88)
    acc["hem_verts"].extend(int(v) for v in g_back[0, :])
    acc["collar_verts"].extend(int(v) for v in g_back[-1, :])

    # Front panel (single continuous front OR split left/right front lapels for open blazer/shirt).
    u_off = max_half_arc + 0.06
    if open_front:
        n_half = max(5, n_cols // 2 + 1)
        w_half = 0.48 * max_half_arc
        front_grids = []
        for side_i, (name, a0, a1) in enumerate((
            ("Front_Left_Panel", -0.46 * math.pi, -0.05 * math.pi),
            ("Front_Right_Panel", -0.95 * math.pi, -0.54 * math.pi),
        )):
            th_f = np.linspace(a0, a1, n_half)
            pos_f, uv_f, fl = _fill_bodice_grid(th_f, u_off + side_i * (w_half + 0.04), w_half)
            gf = _append_panel_grid(acc, name, uv_f, pos_f, pin_top=0.88)
            acc["hem_verts"].extend(int(v) for v in gf[0, :])
            acc["collar_verts"].extend(int(v) for v in gf[-1, :])
            front_grids.append((gf, fl))

        # Side seams: pair outer edge of Front_Left with +X edge of Back, Front_Right with -X edge of Back.
        # Back col corresponding to +X (th=0.05pi) is col 0 before flip, col -1 after flip.
        b_pos_x = g_back[:, -1 if flipped_b else 0]
        b_neg_x = g_back[:, 0 if flipped_b else -1]
        fl_grid, fl_flip = front_grids[0]
        fr_grid, fr_flip = front_grids[1]
        fl_side = fl_grid[:, 0 if fl_flip else -1]
        fr_side = fr_grid[:, -1 if fr_flip else 0]
        for r in range(armhole_r):
            acc["seam_pairs"].append((int(fl_side[r]), int(b_pos_x[r])))
            acc["seam_pairs"].append((int(fr_side[r]), int(b_neg_x[r])))
            acc["seam_verts"].extend((int(fl_side[r]), int(b_pos_x[r]), int(fr_side[r]), int(b_neg_x[r])))
        arm_l = np.concatenate([[fl_side[armhole_r - 1]], fl_side[armhole_r:-1], [fl_side[-1]], b_pos_x[armhole_r:-1][::-1]])
        arm_r = np.concatenate([[fr_side[armhole_r - 1]], fr_side[armhole_r:-1], [fr_side[-1]], b_neg_x[armhole_r:-1][::-1]])
        # Shoulder seams (outer 35% of top row).
        sh_n = max(2, n_half // 2)
        for k in range(sh_n):
            acc["seam_pairs"].append((int(fl_grid[-1, (-1 - k) if not fl_flip else k]), int(g_back[-1, (-1 - k) if flipped_b else k])))
            acc["seam_pairs"].append((int(fr_grid[-1, k if not fr_flip else (-1 - k)]), int(g_back[-1, k if flipped_b else (-1 - k)])))
    else:
        th_f = np.linspace(-0.95 * math.pi, -0.05 * math.pi, n_cols)
        pos_f, uv_f, fl_f = _fill_bodice_grid(th_f, u_off, max_half_arc)
        gf = _append_panel_grid(acc, "Front_Panel", uv_f, pos_f, pin_top=0.88)
        acc["hem_verts"].extend(int(v) for v in gf[0, :])
        acc["collar_verts"].extend(int(v) for v in gf[-1, :])

        b_pos_x = g_back[:, -1 if flipped_b else 0]
        b_neg_x = g_back[:, 0 if flipped_b else -1]
        f_pos_x = gf[:, 0 if fl_f else -1]
        f_neg_x = gf[:, -1 if fl_f else 0]
        for r in range(armhole_r):
            acc["seam_pairs"].append((int(f_pos_x[r]), int(b_pos_x[r])))
            acc["seam_pairs"].append((int(f_neg_x[r]), int(b_neg_x[r])))
            acc["seam_verts"].extend((int(f_pos_x[r]), int(b_pos_x[r]), int(f_neg_x[r]), int(b_neg_x[r])))
        arm_l = np.concatenate([[f_pos_x[armhole_r - 1]], f_pos_x[armhole_r:-1], [f_pos_x[-1]], b_pos_x[armhole_r:-1][::-1]])
        arm_r = np.concatenate([[f_neg_x[armhole_r - 1]], f_neg_x[armhole_r:-1], [f_neg_x[-1]], b_neg_x[armhole_r:-1][::-1]])
        sh_n = max(2, n_cols // 4)
        for k in range(sh_n):
            acc["seam_pairs"].append((int(gf[-1, k if not fl_f else (-1 - k)]), int(g_back[-1, k if flipped_b else (-1 - k)])))
            acc["seam_pairs"].append((int(gf[-1, (-1 - k) if not fl_f else k]), int(g_back[-1, (-1 - k) if flipped_b else k])))

    if sleeves:
        append_sleeves(acc, sleeves, (arm_l, arm_r), dens_m, u_off + half_arc + 0.12, _append_panel_grid)

    if spec.key == "HOODIE":
        append_hood_panels(
            acc, frame, spec, ease_m=ease_m, dens_m=dens_m, layer_off_m=layer_off_m,
            z_top=z_top, z_span=z_span, append_fn=_append_panel_grid, orient_fn=_orient_panel_outward,
        )


def _make_skirt_panels(acc, frame, spec, *, ease_m, hem_off_m, dens_m, pleat_count, layer_off_m):
    """Draft front + back pleated or A-line skirt panels with knife-pleat crest/trough creases."""
    import numpy as np

    h, cx, cy = frame.height, frame.center_x, frame.center_y
    z_top = frame.z_min + spec.top_ratio * h
    z_bot = max(frame.z_min + 0.08 * h, frame.z_min + spec.hem_ratio * h + hem_off_m)
    if z_top - z_bot < 0.12 * h: z_bot = z_top - 0.18 * h
    z_span = z_top - z_bot

    hi_res, ultra_res = dens_m <= 0.020, dens_m < 0.012
    n_rows = max(7, min(56 if ultra_res else (30 if hi_res else 22), int(round(z_span / dens_m)) + 1))
    z_vals = np.linspace(z_bot, z_top, n_rows)
    wx, wy, w_rx_a, w_ry_a = frame.sample_slice(np.array([z_top]))
    # Unrigged avatars can have a detected hip at or above this particular cut.
    seat_z = float(np.clip(frame.z_hip, z_bot + .3 * z_span, z_top - .07 * h))
    hx, hy, h_rx_a, h_ry_a = frame.sample_slice(np.array([seat_z]))
    # Match the actual waist and seat before pinning the garment. A single
    # whole-body center can put one side of the waistband well inside the torso.
    hip_t = np.clip((z_top - z_vals) / (z_top - seat_z), 0., 1.)
    hip_t = hip_t * hip_t * (3. - 2. * hip_t)
    centers_x = wx[0] + (hx[0] - wx[0]) * hip_t
    centers_y = wy[0] + (hy[0] - wy[0]) * hip_t
    rx_waist = float(min(w_rx_a[0], frame.shoulder_half_x * 0.92)) + ease_m * 0.4 + layer_off_m
    ry_waist = float(min(w_ry_a[0], frame.shoulder_half_x * 0.78)) + ease_m * 0.4 + layer_off_m
    rx_hip = max(rx_waist + 0.015, float(min(h_rx_a[0], frame.shoulder_half_x * 1.12)) + ease_m + layer_off_m)
    ry_hip = max(ry_waist + 0.012, float(min(h_ry_a[0], frame.shoulder_half_x * 0.92)) + ease_m + layer_off_m)
    flare = (0.135 if hi_res else 0.095) if spec.key == "PLEATED_SKIRT" else 0.080

    pleats = max(0, int(pleat_count))
    knife_4 = hi_res and pleats > 0
    if knife_4:
        n_half_pleats = max(8, min(14, pleats))
        half_cols = n_half_pleats * 4 + 1
    else:
        half_cols = max(12, min(32, (pleats * 2 + 1) if pleats > 0 else int(round(math.pi * rx_hip / dens_m)) + 1))
    half_arc = math.pi * 0.5 * (rx_hip + ry_hip + flare) * (1.28 if knife_4 else 1.0)
    # 4-col asymmetric knife-pleat radial wave (-1 trough -> +1 sharp outer ridge).
    knife_prof = np.array([-1.0, -0.35, 1.0, 0.55], dtype=np.float64)
    knife_wave = np.array([knife_prof[c % 4] for c in range(half_cols)], dtype=np.float64)
    panels = []
    for side_i, (name, a0, a1) in enumerate((
        ("Skirt_Back", 0.04 * math.pi, 0.96 * math.pi),
        ("Skirt_Front", -0.96 * math.pi, -0.04 * math.pi),
    )):
        th = np.linspace(a0, a1, half_cols)
        pos = np.zeros((n_rows, half_cols, 3), dtype=np.float64)
        uv = np.zeros((n_rows, half_cols, 2), dtype=np.float64)
        for r in range(n_rows):
            t = r / float(n_rows - 1)  # 0=hem, 1=waist
            below = np.clip((seat_z - z_vals[r]) / (seat_z - z_bot), 0., 1.)
            rx_r = rx_waist + hip_t[r] * (rx_hip - rx_waist) + flare * below
            ry_r = ry_waist + hip_t[r] * (ry_hip - ry_waist) + flare * 0.85 * below
            if knife_4:
                amp = 0.018 + 0.105 * ((1.0 - t) ** 0.85)
                pleat_wave = 1.0 + amp * knife_wave
                th_shift = th + (0.018 * (1.0 - t) * (knife_wave > 0.0).astype(np.float64))
            else:
                pleat_wave = (1.0 + 0.065 * (1.0 - t) * np.sin(pleats * th)) if pleats > 0 else 1.0
                th_shift = th
            pos[r, :, 0] = centers_x[r] + rx_r * pleat_wave * np.cos(th_shift)
            pos[r, :, 1] = centers_y[r] + ry_r * pleat_wave * np.sin(th_shift)
            pos[r, :, 2] = z_vals[r]
            uv[r, :, 0] = side_i * (half_arc + 0.05) + np.linspace(0.0, half_arc, half_cols)
            uv[r, :, 1] = t * z_span
        pos, fl = _orient_panel_outward(pos, (cx, cy))
        if fl:
            uv = uv[:, ::-1, :].copy()
        pleat_cols = (
            [c for c in range(1, half_cols - 1) if (c % 4) in (0, 2)] if knife_4
            else (list(range(1, half_cols - 1, 2)) if pleats > 0 else None)
        )
        g = _append_panel_grid(acc, name, uv, pos, pin_top=0.95, is_pleat_cols=pleat_cols)
        # Keep the two side-seam allowances mobile while sewing the waist (matching solver > 0.5 pin threshold).
        pins_2d = acc["pins"][-1].reshape(n_rows, half_cols)
        pins_2d[-1, 1:-1] = 1.0
        pins_2d[-1, 0] = 0.0
        pins_2d[-1, -1] = 0.0
        acc["hem_verts"].extend(int(v) for v in g[0, :])
        acc["collar_verts"].extend(int(v) for v in g[-1, :])
        panels.append((g, fl))

    gb, flb = panels[0]
    gf, flf = panels[1]
    b_px, b_nx = gb[:, -1 if flb else 0], gb[:, 0 if flb else -1]
    f_px, f_nx = gf[:, 0 if flf else -1], gf[:, -1 if flf else 0]
    for r in range(n_rows):
        acc["seam_pairs"].append((int(f_px[r]), int(b_px[r])))
        acc["seam_pairs"].append((int(f_nx[r]), int(b_nx[r])))
        acc["seam_verts"].extend((int(f_px[r]), int(b_px[r]), int(f_nx[r]), int(b_nx[r])))


def _make_trouser_panels(acc, frame, spec, *, ease_m, hem_off_m, dens_m, layer_off_m):
    """Draft divided left/right tailored trouser legs + waist yoke (zero inner-thigh mesh bridge!)."""
    import numpy as np

    h = frame.height
    cx, cy = frame.center_x, frame.center_y
    z_top = frame.z_min + spec.top_ratio * h
    z_bot = max(frame.z_min + 0.03 * h, frame.z_min + spec.hem_ratio * h + hem_off_m)
    z_span = max(0.20 * h, z_top - z_bot)
    _, _, hip_rx_a, _ = frame.sample_slice(np.array([frame.z_hip]))
    hip_rx = float(min(hip_rx_a[0], frame.shoulder_half_x * 1.08))
    leg_cx_off = hip_rx * 0.46
    leg_r_top = hip_rx * 0.42 + ease_m + layer_off_m
    leg_r_hem = hip_rx * 0.30 + ease_m * 0.75 + layer_off_m

    hi_res, ultra_res = dens_m <= 0.020, dens_m < 0.012
    n_rows = max(10, min(60 if ultra_res else (34 if hi_res else 26), int(round(z_span / dens_m)) + 1))
    n_cols = max(10, min(42 if ultra_res else (24 if hi_res else 18), int(round(2.0 * math.pi * leg_r_top / dens_m)) + 1))
    z_vals = np.linspace(z_bot, z_top, n_rows)
    circ = 2.0 * math.pi * leg_r_top

    for side_i, (name, sign) in enumerate((("Trouser_Leg_Left", 1.0), ("Trouser_Leg_Right", -1.0))):
        pos = np.zeros((n_rows, n_cols, 3), dtype=np.float64)
        uv = np.zeros((n_rows, n_cols, 2), dtype=np.float64)
        lcx = cx + sign * leg_cx_off
        th = np.linspace(0.04 * math.pi, 1.96 * math.pi, n_cols) if sign > 0 else np.linspace(-0.96 * math.pi, 0.96 * math.pi, n_cols)
        cth, sth = np.cos(th), np.sin(th)
        for r in range(n_rows):
            t = r / float(n_rows - 1)
            rad = leg_r_hem * (1.0 - t) + leg_r_top * t
            # Pull upper hip section smoothly inward toward torso midline above crotch.
            hip_t = max(0.0, (z_vals[r] - frame.z_crotch) / max(z_top - frame.z_crotch, 1e-4))
            rcx = lcx * (1.0 - 0.28 * hip_t) + cx * (0.28 * hip_t)
            px = rcx + rad * cth
            px = np.maximum(cx - 0.012, px) if sign > 0 else np.minimum(cx + 0.012, px)
            pos[r, :, 0] = px
            pos[r, :, 1] = cy + rad * 0.94 * sth
            pos[r, :, 2] = z_vals[r]
            uv[r, :, 0] = side_i * (circ + 0.05) + np.linspace(0.0, circ, n_cols)
            uv[r, :, 1] = t * z_span
        pos, fl = _orient_panel_outward(pos, (lcx, cy))
        if fl:
            uv = uv[:, ::-1, :].copy()
        g = _append_panel_grid(acc, name, uv, pos, pin_top=0.95)
        acc["cuff_verts"].extend(int(v) for v in g[0, :])
        acc["collar_verts"].extend(int(v) for v in g[-1, :])
        for r in range(n_rows):
            acc["seam_pairs"].append((int(g[r, 0]), int(g[r, -1])))
            acc["seam_verts"].extend((int(g[r, 0]), int(g[r, -1])))


def _make_scarf_panel(acc, frame, spec, *, ease_m, hem_off_m, dens_m, layer_off_m):
    """Draft draped neck wrap + hanging front scarf tail."""
    import numpy as np

    h = frame.height
    cx, cy = frame.center_x, frame.center_y
    z_top = frame.z_neck + 0.015 * h
    z_bot = max(frame.z_waist, frame.z_min + spec.hem_ratio * h + hem_off_m)
    z_span = max(0.14 * h, z_top - z_bot)
    _, _, n_rx_a, n_ry_a = frame.sample_slice(np.array([frame.z_neck]))
    rx = float(max(0.055, min(n_rx_a[0], frame.shoulder_half_x * 0.65))) + ease_m + layer_off_m
    ry = float(max(0.055, min(n_ry_a[0], frame.shoulder_half_x * 0.65))) + ease_m + layer_off_m

    n_rows = max(6, min(14, int(round(z_span / dens_m)) + 1))
    n_cols = max(12, min(22, int(round(2.0 * math.pi * rx / dens_m)) + 1))
    pos = np.zeros((n_rows, n_cols, 3), dtype=np.float64)
    uv = np.zeros((n_rows, n_cols, 2), dtype=np.float64)
    th = np.linspace(-0.92 * math.pi, 0.92 * math.pi, n_cols)
    arc = 2.0 * math.pi * rx
    for r in range(n_rows):
        t = r / float(n_rows - 1)
        z = z_bot + t * z_span
        flare = 1.0 + 0.35 * (1.0 - t)
        pos[r, :, 0] = cx + rx * flare * np.cos(th)
        pos[r, :, 1] = cy + ry * flare * np.sin(th)
        pos[r, :, 2] = z
        uv[r, :, 0] = np.linspace(0.0, arc, n_cols)
        uv[r, :, 1] = t * z_span
    pos, fl = _orient_panel_outward(pos, (cx, cy))
    if fl:
        uv = uv[:, ::-1, :].copy()
    g = _append_panel_grid(acc, "Scarf_Drape", uv, pos, pin_top=0.90)
    acc["hem_verts"].extend(int(v) for v in g[0, :])
    acc["collar_verts"].extend(int(v) for v in g[-1, :])


def draft_parametric_garment(
    body_frame,
    block_key,
    *,
    fabric_preset=None,
    layer_order=None,
    ease_mm=None,
    hem_offset_mm=0.0,
    pleat_count=None,
    pleat_style="AUTO",
    pleat_depth_ratio=0.55,
    quad_density_cm=2.8,
    open_front=None,
):
    """Draft a clean all-quad 2D+3D tailored garment assembly matched to ``body_frame``."""
    import numpy as np

    from .studios.yarn_tailoring.pleats import make_folded_skirt_panels
    from .studios.yarn_tailoring.spec import resolve_pleat_style

    spec = get_block_spec(block_key)
    eff_fabric = fabric_preset if (fabric_preset and fabric_preset in FABRIC_LIBRARY) else spec.default_fabric
    eff_layer = spec.default_layer if layer_order is None else int(layer_order)
    eff_ease_m = (spec.default_ease_mm if ease_mm is None else float(ease_mm)) * 0.001
    eff_hem_m = float(hem_offset_mm) * 0.001
    eff_pleats = spec.default_pleats if pleat_count is None else int(pleat_count)
    eff_pleat_style = resolve_pleat_style(spec.key, pleat_style=pleat_style, pleat_count=eff_pleats)
    eff_open = spec.is_open_front if open_front is None else bool(open_front)
    dens_m = max(0.005, float(quad_density_cm) * 0.01)
    # Offset initial panel wrap gently by layer order so stacked blocks start outside inner layers.
    layer_off_m = 0.004 + max(0, eff_layer - 1) * 0.0065

    acc = {
        "n_verts": 0, "verts": [], "uvs": [], "pins": [], "quads": [], "panel_ids": [],
        "panel_names": [], "seam_pairs": [], "seam_verts": [], "hem_verts": [],
        "cuff_verts": [], "collar_verts": [], "pleat_verts": [],
    }

    if spec.key in ("PLEATED_SKIRT", "ALINE_SKIRT"):
        if eff_pleats > 0 and eff_pleat_style != "WAVE":
            make_folded_skirt_panels(
                acc, body_frame, spec,
                ease_m=eff_ease_m, hem_off_m=eff_hem_m, dens_m=dens_m,
                pleat_count=eff_pleats, pleat_style=eff_pleat_style,
                pleat_depth_ratio=pleat_depth_ratio, layer_off_m=layer_off_m,
                append_fn=_append_panel_grid,
            )
        else:
            _make_skirt_panels(acc, body_frame, spec, ease_m=eff_ease_m, hem_off_m=eff_hem_m, dens_m=dens_m, pleat_count=eff_pleats, layer_off_m=layer_off_m)
            if str(pleat_style or "AUTO").strip().upper() not in ("AUTO", "WAVE"):
                acc["tailor_meta"] = {
                    "pleat_style": "WAVE",
                    "requested_pleat_style": str(pleat_style).strip().upper(),
                    "pleat_style_note": "Fell back to WAVE because pleat_count == 0.",
                }
    elif spec.key == "TAILORED_TROUSERS":
        _make_trouser_panels(acc, body_frame, spec, ease_m=eff_ease_m, hem_off_m=eff_hem_m, dens_m=dens_m, layer_off_m=layer_off_m)
    elif spec.key == "CARGO_TROUSERS":
        make_cargo_trouser_panels(
            acc, body_frame, spec, ease_m=eff_ease_m, hem_off_m=eff_hem_m, dens_m=dens_m, layer_off_m=layer_off_m,
            make_trousers_fn=_make_trouser_panels, append_fn=_append_panel_grid, orient_fn=_orient_panel_outward,
        )
    elif spec.key == "CAPE":
        make_cape_panels(
            acc, body_frame, spec, ease_m=eff_ease_m, hem_off_m=eff_hem_m, dens_m=dens_m, layer_off_m=layer_off_m,
            append_fn=_append_panel_grid, orient_fn=_orient_panel_outward,
        )
    elif spec.key == "HARNESS_STRAPS":
        make_harness_panels(
            acc, body_frame, spec, ease_m=eff_ease_m, hem_off_m=eff_hem_m, dens_m=dens_m, layer_off_m=layer_off_m,
            append_fn=_append_panel_grid, orient_fn=_orient_panel_outward,
        )
    elif spec.key == "SCARF_RIBBON":
        _make_scarf_panel(acc, body_frame, spec, ease_m=eff_ease_m, hem_off_m=eff_hem_m, dens_m=dens_m, layer_off_m=layer_off_m)
    else:
        _make_torso_panels(acc, body_frame, spec, ease_m=eff_ease_m, hem_off_m=eff_hem_m, dens_m=dens_m, open_front=eff_open, layer_off_m=layer_off_m)
        if str(pleat_style or "AUTO").strip().upper() not in ("AUTO", "WAVE"):
            acc["tailor_meta"] = {
                "pleat_style": "WAVE",
                "requested_pleat_style": str(pleat_style).strip().upper(),
                "pleat_style_note": f"Block {spec.key!r} does not use skirt pleats; pleat_style overridden to WAVE.",
            }

    verts_3d = np.vstack(acc["verts"]).astype(np.float64)
    uv_2d = np.vstack(acc["uvs"]).astype(np.float64)
    pins = np.concatenate(acc["pins"]).astype(np.float64)
    quads = np.asarray(acc["quads"], dtype=np.int32).reshape(-1, 4)
    panel_ids = np.asarray(acc["panel_ids"], dtype=np.int32)
    seams = (
        np.asarray(acc["seam_pairs"], dtype=np.int32).reshape(-1, 2)
        if acc["seam_pairs"] else np.zeros((0, 2), dtype=np.int32)
    )
    fold_ang = {f"{a},{b}": float(v) for (a, b), v in (acc.get("fold_edge_angles") or {}).items()} or None
    fold_wt = {f"{a},{b}": float(v) for (a, b), v in (acc.get("fold_edge_weights") or {}).items()} or None
    draft = DraftedPattern(
        block=spec.key, fabric_preset=eff_fabric, layer_order=eff_layer,
        verts_3d=verts_3d, uv_2d_metric=uv_2d, quads=quads,
        panel_ids=panel_ids, panel_names=tuple(acc["panel_names"]),
        seam_pairs=seams, seam_verts=sorted(set(acc["seam_verts"])),
        hem_verts=sorted(set(acc["hem_verts"])), cuff_verts=sorted(set(acc["cuff_verts"])),
        collar_verts=sorted(set(acc["collar_verts"])), pleat_verts=sorted(set(acc["pleat_verts"])),
        pin_weights=pins,
        fold_edge_angles=fold_ang,
        fold_edge_weights=fold_wt,
        tailor_meta=acc.get("tailor_meta"),
    )
    if spec.key in ("TAILORED_BLAZER", "COLLARED_SHIRT"):
        from .garment_tailoring import enhance_tailored_studio_draft
        draft, _ = enhance_tailored_studio_draft(draft, body_frame, spec, _already_canonical=True)
    else:
        orient = getattr(body_frame, "orient", None)
        if orient is not None and not orient.is_canonical:
            draft.verts_3d = orient.from_canonical(draft.verts_3d)
    return draft
