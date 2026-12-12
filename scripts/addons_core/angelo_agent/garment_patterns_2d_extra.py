# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Additional parametric 2D tailored garment blocks: 2-piece Hoodie Hood, Cargo Trousers,
Shoulder Cape, and Tactical Harness Straps.

Lazy-imports ``numpy`` inside execution functions so pure-Python callers stay dependency-free.
"""

import math


def _nearest_vert_idx(pts_arr, target_pt):
    import numpy as np

    d2 = np.sum((pts_arr - target_pt[None, :]) ** 2, axis=1)
    return int(np.argmin(d2))


def append_hood_panels(acc, frame, _spec, *, ease_m, dens_m, layer_off_m, z_top, z_span, append_fn, orient_fn):
    """Append a 2-piece tailored hood (Hood_Left + Hood_Right) joined along a center-back seam."""
    import numpy as np

    h = frame.height
    cx, cy = frame.center_x, frame.center_y
    z_base = z_top - 0.006 * h
    z_crown = min(frame.z_max + 0.03 * h, z_base + 0.175 * h)
    hood_h = max(0.16, z_crown - z_base)
    hood_rx = max(0.105, frame.shoulder_half_x * 0.58) + ease_m * 0.70 + layer_off_m
    hood_ry = hood_rx * 1.14
    h_cy = cy + 0.015

    n_rows = max(6, min(10, int(round(hood_h / max(dens_m, 0.025))) + 1))
    n_cols = max(6, min(10, int(round(math.pi * hood_rx / max(dens_m, 0.025))) + 1))
    hood_w = 0.85 * math.pi * hood_rx
    v_off = z_span + 0.06
    grids = []

    for side_i, (name, a0, a1) in enumerate((
        ("Hood_Left", -0.28 * math.pi, 0.49 * math.pi),
        ("Hood_Right", 0.51 * math.pi, 1.28 * math.pi),
    )):
        th = np.linspace(a0, a1, n_cols)
        pos = np.zeros((n_rows, n_cols, 3), dtype=np.float64)
        uv = np.zeros((n_rows, n_cols, 2), dtype=np.float64)
        for r in range(n_rows):
            vt = r / float(n_rows - 1)
            dome = math.cos(vt * 0.44 * math.pi)
            z_r = z_base + hood_h * math.sin(vt * 0.5 * math.pi)
            pos[r, :, 0] = cx + hood_rx * dome * np.cos(th)
            pos[r, :, 1] = h_cy + hood_ry * (0.42 + 0.58 * dome) * np.sin(th)
            pos[r, :, 2] = z_r
            uv[r, :, 0] = side_i * (hood_w + 0.05) + np.linspace(0.0, hood_w, n_cols)
            uv[r, :, 1] = v_off + vt * hood_h
        pos, fl = orient_fn(pos, (cx, h_cy))
        if fl:
            uv = uv[:, ::-1, :].copy()
        g = append_fn(acc, name, uv, pos, pin_top=0.0, pin_bottom=0.88)
        acc["collar_verts"].extend(int(v) for v in g[0, :])
        grids.append((g, fl))

    gl, fl_l = grids[0]
    gr, fl_r = grids[1]
    # Center-back sagittal seam: +0.49*pi is col -1 before flip (col 0 after flip) on Left;
    # +0.51*pi is col 0 before flip (col -1 after flip) on Right.
    cb_l = gl[:, 0 if fl_l else -1]
    cb_r = gr[:, -1 if fl_r else 0]
    for r in range(n_rows):
        acc["seam_pairs"].append((int(cb_l[r]), int(cb_r[r])))
        acc["seam_verts"].extend((int(cb_l[r]), int(cb_r[r])))
    # Crown top seam connecting top edges of Hood_Left and Hood_Right.
    for c in range(n_cols):
        vl = int(gl[-1, c if not fl_l else (n_cols - 1 - c)])
        vr = int(gr[-1, (n_cols - 1 - c) if not fl_r else c])
        if vl != vr:
            acc["seam_pairs"].append((vl, vr))
            acc["seam_verts"].extend((vl, vr))


def make_cargo_trouser_panels(acc, frame, spec, *, ease_m, hem_off_m, dens_m, layer_off_m, make_trousers_fn, append_fn, orient_fn):
    """Draft divided cargo trousers plus left/right bellows side thigh pocket panels."""
    import numpy as np

    make_trousers_fn(acc, frame, spec, ease_m=ease_m, hem_off_m=hem_off_m, dens_m=dens_m, layer_off_m=layer_off_m)
    leg_verts = np.vstack(acc["verts"]).astype(np.float64)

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

    z_pk_top = frame.z_crotch - 0.015 * h
    z_pk_bot = max(z_bot + 0.06 * h, frame.z_crotch - 0.145 * h)
    pk_h = max(0.10, z_pk_top - z_pk_bot)
    pk_w = max(0.10, leg_r_top * 0.92)
    n_pr = max(4, min(7, int(round(pk_h / max(dens_m, 0.022))) + 1))
    n_pc = max(4, min(7, int(round(pk_w / max(dens_m, 0.022))) + 1))
    z_pk = np.linspace(z_pk_bot, z_pk_top, n_pr)
    v_off = z_span + 0.06

    for side_i, (name, sign, a0, a1) in enumerate((
        ("Cargo_Pocket_Left", 1.0, -0.28 * math.pi, 0.28 * math.pi),
        ("Cargo_Pocket_Right", -1.0, 0.72 * math.pi, 1.28 * math.pi),
    )):
        lcx = cx + sign * leg_cx_off
        th = np.linspace(a0, a1, n_pc)
        pos = np.zeros((n_pr, n_pc, 3), dtype=np.float64)
        uv = np.zeros((n_pr, n_pc, 2), dtype=np.float64)
        for r in range(n_pr):
            vt = r / float(n_pr - 1)
            leg_t = max(0.0, min(1.0, (z_pk[r] - z_bot) / max(z_span, 1e-4)))
            base_r = leg_r_hem * (1.0 - leg_t) + leg_r_top * leg_t
            for c in range(n_pc):
                ut = c / float(n_pc - 1)
                # Structured bellows depth: stands proud in pocket center, tucks cleanly at stitched borders.
                bellows = 0.005 + 0.013 * math.sin(ut * math.pi) * (0.35 + 0.65 * math.sin(min(1.0, vt * 1.15) * math.pi * 0.5))
                rad = base_r + bellows
                pos[r, c, 0] = lcx + rad * math.cos(th[c])
                pos[r, c, 1] = cy + rad * 0.94 * math.sin(th[c])
                pos[r, c, 2] = z_pk[r]
                uv[r, c, 0] = side_i * (pk_w + 0.06) + ut * pk_w
                uv[r, c, 1] = v_off + vt * pk_h
        pos, fl = orient_fn(pos, (lcx, cy))
        if fl:
            uv = uv[:, ::-1, :].copy()
        gp = append_fn(acc, name, uv, pos, pin_top=0.78, pin_bottom=0.84)
        # Sew bottom, front, and back edges of each cargo pocket to nearest trouser leg vertices (top opens).
        border_coords = (
            [(int(gp[0, c]), pos[0, c]) for c in range(n_pc)]
            + [(int(gp[r, 0]), pos[r, 0]) for r in range(1, n_pr)]
            + [(int(gp[r, -1]), pos[r, -1]) for r in range(1, n_pr)]
        )
        for pv, pt in border_coords:
            lv = _nearest_vert_idx(leg_verts, pt)
            if pv != lv:
                acc["seam_pairs"].append((pv, lv))
                acc["seam_verts"].extend((pv, lv))


def make_cape_panels(acc, frame, spec, *, ease_m, hem_off_m, dens_m, layer_off_m, append_fn, orient_fn):
    """Draft a tailored shoulder cape: contoured Cape_Yoke + flared Cape_Back_Left & Cape_Back_Right."""
    import numpy as np

    h = frame.height
    cx, cy = frame.center_x, frame.center_y
    z_top = min(frame.z_neck + 0.01 * h, frame.z_min + spec.top_ratio * h)
    z_yoke_bot = max(frame.z_shoulder - 0.045 * h, z_top - 0.10 * h)
    z_bot = max(frame.z_min + 0.08 * h, frame.z_min + spec.hem_ratio * h + hem_off_m)
    if z_yoke_bot - z_bot < 0.16 * h:
        z_bot = z_yoke_bot - 0.20 * h

    _, _, n_rx_a, n_ry_a = frame.sample_slice(np.array([z_top]))
    rx_neck = float(max(0.065, min(n_rx_a[0], frame.shoulder_half_x * 0.62))) + ease_m * 0.5 + layer_off_m
    ry_neck = float(max(0.065, min(n_ry_a[0], frame.shoulder_half_x * 0.58))) + ease_m * 0.5 + layer_off_m
    rx_sh = frame.shoulder_half_x * 1.10 + ease_m + layer_off_m
    ry_sh = frame.shoulder_half_x * 0.80 + ease_m + layer_off_m

    yoke_h = max(0.06, z_top - z_yoke_bot)
    body_h = max(0.20, z_yoke_bot - z_bot)
    half_cols = max(7, min(14, int(round(0.75 * math.pi * rx_sh / dens_m)) + 1))
    n_yr = max(4, min(7, int(round(yoke_h / max(dens_m, 0.02))) + 1))
    n_br = max(8, min(18, int(round(body_h / dens_m)) + 1))

    # 1. Contoured Shoulder Yoke (angles -0.22*pi around back +0.5*pi to +1.22*pi).
    n_yc = 2 * half_cols - 1
    th_y = np.linspace(-0.22 * math.pi, 1.22 * math.pi, n_yc)
    yoke_arc = 1.44 * math.pi * 0.5 * (rx_sh + ry_sh)
    pos_y = np.zeros((n_yr, n_yc, 3), dtype=np.float64)
    uv_y = np.zeros((n_yr, n_yc, 2), dtype=np.float64)
    for r in range(n_yr):
        t = r / float(n_yr - 1)  # 0=yoke bottom, 1=neck collar
        rx_r = rx_sh * (1.0 - t) + rx_neck * t
        ry_r = ry_sh * (1.0 - t) + ry_neck * t
        pos_y[r, :, 0] = cx + rx_r * np.cos(th_y)
        pos_y[r, :, 1] = cy + ry_r * np.sin(th_y)
        pos_y[r, :, 2] = z_yoke_bot + t * yoke_h
        uv_y[r, :, 0] = np.linspace(0.0, yoke_arc, n_yc)
        uv_y[r, :, 1] = body_h + 0.06 + t * yoke_h
    pos_y, fl_y = orient_fn(pos_y, (cx, cy))
    if fl_y:
        uv_y = uv_y[:, ::-1, :].copy()
    g_yoke = append_fn(acc, "Cape_Yoke", uv_y, pos_y, pin_top=0.96)
    acc["collar_verts"].extend(int(v) for v in g_yoke[-1, :])

    # 2. Flared Left & Right Back Cape Panels joined at center-back and to yoke bottom.
    half_arc = 0.72 * math.pi * 0.5 * (rx_sh + ry_sh + 0.16)
    body_grids = []
    for side_i, (name, a0, a1) in enumerate((
        ("Cape_Back_Left", -0.22 * math.pi, 0.49 * math.pi),
        ("Cape_Back_Right", 0.51 * math.pi, 1.22 * math.pi),
    )):
        th_b = np.linspace(a0, a1, half_cols)
        pos_b = np.zeros((n_br, half_cols, 3), dtype=np.float64)
        uv_b = np.zeros((n_br, half_cols, 2), dtype=np.float64)
        for r in range(n_br):
            t = r / float(n_br - 1)  # 0=hem, 1=yoke join
            rx_r = (rx_sh + 0.15) * (1.0 - t) + rx_sh * t
            ry_r = (ry_sh + 0.17) * (1.0 - t) + ry_sh * t
            pos_b[r, :, 0] = cx + rx_r * np.cos(th_b)
            pos_b[r, :, 1] = cy + ry_r * np.sin(th_b)
            pos_b[r, :, 2] = z_bot + t * body_h
            uv_b[r, :, 0] = side_i * (half_arc + 0.05) + np.linspace(0.0, half_arc, half_cols)
            uv_b[r, :, 1] = t * body_h
        pos_b, fl_b = orient_fn(pos_b, (cx, cy))
        if fl_b:
            uv_b = uv_b[:, ::-1, :].copy()
        gb = append_fn(acc, name, uv_b, pos_b, pin_top=0.85)
        acc["hem_verts"].extend(int(v) for v in gb[0, :])
        body_grids.append((gb, fl_b))

    gl, fl_l = body_grids[0]
    gr, fl_r = body_grids[1]
    cb_l = gl[:, 0 if fl_l else -1]
    cb_r = gr[:, -1 if fl_r else 0]
    for r in range(n_br):
        acc["seam_pairs"].append((int(cb_l[r]), int(cb_r[r])))
        acc["seam_verts"].extend((int(cb_l[r]), int(cb_r[r])))

    # Sew yoke bottom row to top rows of Cape_Back_Left and Cape_Back_Right.
    y_bot = g_yoke[0, ::-1] if fl_y else g_yoke[0, :]
    l_top = gl[-1, ::-1] if fl_l else gl[-1, :]
    r_top = gr[-1, ::-1] if fl_r else gr[-1, :]
    for c in range(half_cols):
        acc["seam_pairs"].append((int(l_top[c]), int(y_bot[c])))
        acc["seam_verts"].extend((int(l_top[c]), int(y_bot[c])))
        acc["seam_pairs"].append((int(r_top[c]), int(y_bot[half_cols - 1 + c])))
        acc["seam_verts"].extend((int(r_top[c]), int(y_bot[half_cols - 1 + c])))


def make_harness_panels(acc, frame, spec, *, ease_m, hem_off_m, dens_m, layer_off_m, append_fn, orient_fn):
    """Draft structured waist belt + left/right over-shoulder cross-body harness straps."""
    import numpy as np

    h = frame.height
    cx, cy = frame.center_x, frame.center_y
    z_waist = max(frame.z_min + 0.45 * h, frame.z_waist + hem_off_m * 0.25)
    belt_h = max(0.045, 0.042 * h)
    z_b0, z_b1 = z_waist - 0.5 * belt_h, z_waist + 0.5 * belt_h

    _, _, w_rx_a, w_ry_a = frame.sample_slice(np.array([z_waist]))
    rx_w = float(min(w_rx_a[0], frame.shoulder_half_x * 0.96)) + ease_m + layer_off_m
    ry_w = float(min(w_ry_a[0], frame.shoulder_half_x * 0.80)) + ease_m + layer_off_m
    circ = 2.0 * math.pi * 0.5 * (rx_w + ry_w)

    n_br = 4
    n_bc = max(14, min(24, int(round(circ / dens_m)) + 1))
    th_w = np.linspace(-0.96 * math.pi, 0.96 * math.pi, n_bc)
    pos_w = np.zeros((n_br, n_bc, 3), dtype=np.float64)
    uv_w = np.zeros((n_br, n_bc, 2), dtype=np.float64)
    for r in range(n_br):
        t = r / float(n_br - 1)
        pos_w[r, :, 0] = cx + rx_w * np.cos(th_w)
        pos_w[r, :, 1] = cy + ry_w * np.sin(th_w)
        pos_w[r, :, 2] = z_b0 + t * belt_h
        uv_w[r, :, 0] = np.linspace(0.0, circ, n_bc)
        uv_w[r, :, 1] = t * belt_h
    pos_w, flipped = orient_fn(pos_w, (cx, cy))
    if flipped:
        uv_w = uv_w[:, ::-1, :].copy()
    g_belt = append_fn(acc, "Waist_Belt_Strap", uv_w, pos_w, pin_top=0.94, pin_bottom=0.94)
    belt_verts = pos_w.reshape(-1, 3)
    acc["hem_verts"].extend(int(v) for v in g_belt[0, :])
    for r in range(n_br):
        acc["seam_pairs"].append((int(g_belt[r, 0]), int(g_belt[r, -1])))
        acc["seam_verts"].extend((int(g_belt[r, 0]), int(g_belt[r, -1])))

    # Cross-body over-shoulder straps (front waist -> chest -> over shoulder -> back waist).
    z_sh = min(frame.z_neck, frame.z_shoulder + 0.02 * h)
    z_chest = 0.5 * (z_waist + z_sh)
    _, _, c_rx_a, c_ry_a = frame.sample_slice(np.array([z_chest]))
    ry_ch = float(min(c_ry_a[0], frame.shoulder_half_x * 0.85)) + ease_m + layer_off_m + 0.012
    sh_x = frame.shoulder_half_x * 0.58
    strap_w = max(0.036, frame.shoulder_half_x * 0.22)
    n_sr, n_sc = 15, 4
    v_off = belt_h + 0.06
    strap_len = 2.0 * (z_sh - z_waist) + 0.14

    for side_i, (name, sign) in enumerate((("Harness_Strap_Left", 1.0), ("Harness_Strap_Right", -1.0))):
        # Centerline curve from front waist (-Y) over shoulder (+Z) down to back waist (+Y).
        s_vals = np.linspace(0.0, 1.0, n_sr)
        ctr = np.zeros((n_sr, 3), dtype=np.float64)
        for r, s in enumerate(s_vals):
            ang = math.pi * s  # 0=front waist, pi/2=shoulder top, pi=back waist
            # Diagonal cross across front chest, straight over shoulder, down back to hip.
            x_front = cx - sign * rx_w * 0.16
            x_sh = cx + sign * sh_x
            x_back = cx + sign * rx_w * 0.30
            if s <= 0.5:
                u = s * 2.0
                x_s = x_front * (1.0 - u) + x_sh * u
            else:
                u = (s - 0.5) * 2.0
                x_s = x_sh * (1.0 - u) + x_back * u
            y_s = cy - ry_ch * math.cos(ang)
            z_s = z_b1 + (z_sh - z_b1) * math.sin(ang)
            ctr[r] = (x_s, y_s, z_s)

        pos_s = np.zeros((n_sr, n_sc, 3), dtype=np.float64)
        uv_s = np.zeros((n_sr, n_sc, 2), dtype=np.float64)
        torso_mid = np.array([cx, cy, z_chest], dtype=np.float64)
        for r in range(n_sr):
            t_prev = ctr[max(0, r - 1)]
            t_next = ctr[min(n_sr - 1, r + 1)]
            tang = t_next - t_prev
            tn = float(np.linalg.norm(tang))
            tang = tang / max(tn, 1e-6)
            out_v = ctr[r] - torso_mid
            out_v = out_v / max(float(np.linalg.norm(out_v)), 1e-6)
            side_v = np.cross(tang, out_v)
            sn = float(np.linalg.norm(side_v))
            side_v = (side_v / sn) if sn > 1e-6 else np.array([1.0, 0.0, 0.0])
            for c in range(n_sc):
                ut = c / float(n_sc - 1) - 0.5
                pos_s[r, c] = ctr[r] + side_v * (ut * strap_w) + out_v * 0.004
                uv_s[r, c, 0] = side_i * (strap_w + 0.06) + (c / float(n_sc - 1)) * strap_w
                uv_s[r, c, 1] = v_off + s_vals[r] * strap_len

        # Orient strap quads outward relative to torso center.
        rm, cm = n_sr // 2, n_sc // 2
        du = pos_s[rm, min(cm + 1, n_sc - 1)] - pos_s[rm, cm]
        dv = pos_s[min(rm + 1, n_sr - 1), cm] - pos_s[rm, cm]
        if float(np.dot(np.cross(du, dv), pos_s[rm, cm] - torso_mid)) < 0.0:
            pos_s = pos_s[:, ::-1, :].copy()
            uv_s = uv_s[:, ::-1, :].copy()
        gs = append_fn(acc, name, uv_s, pos_s, pin_top=0.90, pin_bottom=0.90)
        acc["collar_verts"].extend(int(v) for v in gs[n_sr // 2, :])
        # Sew front end (row 0) and back end (row -1) of strap to nearest Waist_Belt_Strap vertices.
        for c in range(n_sc):
            for sv, pt in ((int(gs[0, c]), pos_s[0, c]), (int(gs[-1, c]), pos_s[-1, c])):
                bv = _nearest_vert_idx(belt_verts, pt)
                if sv != bv:
                    acc["seam_pairs"].append((sv, bv))
                    acc["seam_verts"].extend((sv, bv))
