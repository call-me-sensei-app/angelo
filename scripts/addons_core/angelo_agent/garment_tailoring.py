# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Tailored all-quad collar, notched lapel, front overlap, dart shaping & interlining builders.

Keeps ``garment_patterns_2d.py`` concise and strictly 2-manifold (zero T-junctions after seam
welding, all quads positive planar winding, lazy NumPy imports).
"""

import math


def apply_blazer_front_overlap_and_roll(pos, uv, *, side_sign, break_r, sh_n, frame):
    """Shape single-breasted front overlap below ``break_r`` and diagonal lapel roll line above ``break_r``.

    Operates strictly on the inner ``0 .. n_half - sh_n - 1`` columns (leaving outer shoulder seam
    and armhole vertices untouched) so sleeve cap seams remain bit-for-bit coincident.
    """
    import numpy as np

    n_rows, n_half = pos.shape[:2]
    # Left (+1): inner center-front col is 0 before orient flip; Right (-1): inner col is n_half - 1.
    inner_cols = list(range(n_half)) if side_sign > 0 else list(range(n_half - 1, -1, -1))
    max_blend = max(1, min(3, n_half - max(2, sh_n)))
    overlap_m = min(0.024, max(0.014, frame.shoulder_half_x * 0.115))
    roll_out_m = min(0.048, max(0.026, frame.shoulder_half_x * 0.22))
    # Subtle Y offset so Left front overlaps cleanly 4.5 mm in front of Right front (-Y is front).
    y_lap = -0.0045 if side_sign > 0 else 0.0005

    for r in range(n_rows):
        if r <= break_r:
            dx_edge = -side_sign * overlap_m
            dy_edge = y_lap
        else:
            t_lap = (r - break_r) / float(max(1, n_rows - 1 - break_r))
            dx_edge = -side_sign * overlap_m * (1.0 - t_lap) + side_sign * roll_out_m * t_lap
            dy_edge = y_lap * (1.0 - t_lap)
        for bi in range(max_blend):
            c = inner_cols[bi]
            w = (1.0 - bi / float(max_blend)) ** 1.4
            pos[r, c, 0] += dx_edge * w
            pos[r, c, 1] += dy_edge * w
            uv[r, c, 0] += dx_edge * w * 0.7


def append_blazer_lapels(acc, frame, front_grids, front_positions, break_r, u_start, append_fn, orient_fn):
    """Append 100% 2-manifold notched all-quad lapels sewn along each front panel's diagonal roll line."""
    import numpy as np

    cx, cy = frame.center_x, frame.center_y
    n_rows = front_grids[0][0].shape[0]
    n_lap = max(2, n_rows - break_r)
    lap_max_w = min(0.056, max(0.036, frame.shoulder_half_x * 0.26))
    lap_cols = 3
    lapel_ids = []

    for side_i, (name, sgn, (gf, fl_flip), pos_f) in enumerate(zip(
        ("Lapel_Left", "Lapel_Right"), (1.0, -1.0), front_grids, front_positions,
    )):
        # Inner roll-line column index on gf/pos_f (post orient_panel_outward!).
        if sgn > 0:
            inner_c = (gf.shape[1] - 1) if fl_flip else 0
        else:
            inner_c = 0 if fl_flip else (gf.shape[1] - 1)
        roll_ids = [int(gf[r, inner_c]) for r in range(break_r, n_rows)]
        roll_pts = pos_f[break_r:n_rows, inner_c, :].copy()

        pos_l = np.zeros((n_lap, lap_cols, 3), dtype=np.float64)
        uv_l = np.zeros((n_lap, lap_cols, 2), dtype=np.float64)
        lap_h = max(0.08, float(np.linalg.norm(roll_pts[-1] - roll_pts[0])))
        for i in range(n_lap):
            t = i / float(max(1, n_lap - 1))
            # Classic notched lapel width profile: narrow at button break -> wide peak -> gorge notch.
            if t < 0.74:
                wf = 0.16 + 0.84 * (t / 0.74) ** 0.85
            elif t < 0.88:
                u_n = (t - 0.74) / 0.14
                wf = 1.00 - 0.28 * u_n
            else:
                u_g = (t - 0.88) / 0.12
                wf = 0.72 - 0.24 * u_g
            w_row = lap_max_w * wf
            base_p = roll_pts[i]
            # Fold cleanly forward (-Y) and outward (+sgn * X) over upper chest.
            for c in range(lap_cols):
                ct = c / float(lap_cols - 1)
                fwd_lift = 0.0045 + 0.0075 * math.sin(min(1.0, ct * 1.15) * 0.5 * math.pi)
                pos_l[i, c, 0] = base_p[0] + sgn * w_row * ct
                pos_l[i, c, 1] = base_p[1] - fwd_lift * (0.25 + 0.75 * ct)
                pos_l[i, c, 2] = base_p[2] - 0.004 * ct * (1.0 - 0.5 * t)
                uv_l[i, c, 0] = u_start + side_i * (lap_max_w + 0.04) + ct * w_row
                uv_l[i, c, 1] = t * lap_h

        pos_l, fl_l = orient_fn(pos_l, (cx, cy))
        if fl_l:
            uv_l = uv_l[:, ::-1, :].copy()
        gl = append_fn(acc, name, uv_l, pos_l, pin_top=0.72)
        seam_c = (lap_cols - 1) if fl_l else 0
        for i in range(n_lap):
            lv, fv = int(gl[i, seam_c]), roll_ids[i]
            acc["seam_pairs"].append((lv, fv))
            acc["pleat_verts"].extend((lv, fv))
            if i + 1 < n_lap:
                ek = (min(lv, int(gl[i + 1, seam_c])), max(lv, int(gl[i + 1, seam_c])))
                acc["fold_edge_angles"][ek] = math.radians(152.0)
                acc["fold_edge_weights"][ek] = 15.0
                ek_f = (min(fv, roll_ids[i + 1]), max(fv, roll_ids[i + 1]))
                acc["fold_edge_angles"][ek_f] = math.radians(152.0)
                acc["fold_edge_weights"][ek_f] = 15.0
        lapel_ids.append(gl)
    return lapel_ids


def collect_blazer_button_pairs(front_grids, break_r, count=3):
    """Collect overlapping front button closure pairs below ``break_r`` (simulated, not T-welded)."""
    (fl_grid, fl_flip), (fr_grid, fr_flip) = front_grids
    if break_r < 2:
        return []
    fl_inner = (fl_grid.shape[1] - 1) if fl_flip else 0
    fr_inner = 0 if fr_flip else (fr_grid.shape[1] - 1)
    # Pair Left front inner edge to Right front inner edge (shifted 1 col inward for genuine overlap!).
    fr_btn_c = min(fr_grid.shape[1] - 1, fr_inner + 1) if fr_flip else max(0, fr_inner - 1)
    n_b = max(2, min(int(count), break_r))
    pairs = []
    for k in range(n_b):
        frac = 0.25 + 0.75 * (k / float(max(1, n_b - 1)))
        r = max(1, min(break_r, int(round(frac * break_r))))
        va, vb = int(fl_grid[r, fl_inner]), int(fr_grid[r, fr_btn_c])
        if va != vb:
            pairs.append((va, vb))
    return pairs


def collect_collar_neck_ids(g_back, flipped_b, front_info, *, open_front, n_cols, sh_n):
    """Build ordered unique open neckline vertex IDs (right front -> back -> left front) for 2-manifold collar."""
    b_top = g_back[-1, ::-1] if flipped_b else g_back[-1, :]
    bk_neck = [int(b_top[i]) for i in range(n_cols - sh_n, sh_n - 2, -1)]
    if open_front:
        (fl_grid, fl_flip), (fr_grid, fr_flip) = front_info
        n_half = fl_grid.shape[1]
        fl_top = fl_grid[-1, ::-1] if fl_flip else fl_grid[-1, :]
        fr_top = fr_grid[-1, ::-1] if fr_flip else fr_grid[-1, :]
        return (
            [int(fr_top[i]) for i in range(n_half - 1, sh_n - 1, -1)]
            + bk_neck
            + [int(fl_top[i]) for i in range(n_half - sh_n - 1, -1, -1)]
        )
    gf, fl_f = front_info
    f_top = gf[-1, ::-1] if fl_f else gf[-1, :]
    mid = n_cols // 2
    left_stop = (mid - 1) if (n_cols % 2 == 0) else mid
    return (
        [int(f_top[i]) for i in range(max(sh_n, mid - 1), sh_n - 1, -1)]
        + bk_neck
        + [int(f_top[i]) for i in range(n_cols - sh_n - 1, min(n_cols - sh_n - 1, left_stop), -1)]
    )


def append_two_piece_collar(acc, frame, spec, neck_ids, neck_pts, u_start, append_fn, orient_fn):
    """Append a continuous 2-piece structured collar (upright stand + folded leaf) sewn 1-to-1 to ``neck_ids``."""
    import numpy as np

    m = len(neck_ids)
    if m < 4:
        return None
    pts = np.asarray(neck_pts, dtype=np.float64)
    n_cx = float(pts[:, 0].mean())
    n_cy = float(pts[:, 1].mean())
    # Smooth horizontal radial outward normals around the neck loop.
    raw_n = np.zeros((m, 3), dtype=np.float64)
    for i in range(m):
        v = np.array([pts[i, 0] - n_cx, pts[i, 1] - n_cy, 0.0], dtype=np.float64)
        ln = float(np.linalg.norm(v))
        raw_n[i] = (v / ln) if ln > 1e-5 else np.array([0.0, 1.0, 0.0])
    sm_n = raw_n.copy()
    for i in range(m):
        im, ip = max(0, i - 1), min(m - 1, i + 1)
        nv = 0.25 * raw_n[im] + 0.50 * raw_n[i] + 0.25 * raw_n[ip]
        ln = float(np.linalg.norm(nv))
        sm_n[i] = (nv / ln) if ln > 1e-5 else raw_n[i]

    is_blazer = (spec.key == "TAILORED_BLAZER")
    stand_h = 0.024 if is_blazer else 0.022
    leaf_h = 0.042 if is_blazer else 0.036
    n_rows = 5  # 0=neck base, 1=stand mid, 2=fold crease, 3=leaf mid, 4=leaf outer edge
    pos = np.zeros((n_rows, m, 3), dtype=np.float64)
    uv = np.zeros((n_rows, m, 2), dtype=np.float64)

    raw_steps = [float(np.linalg.norm(pts[i + 1] - pts[i])) for i in range(m - 1)]
    med_step = float(np.median(raw_steps)) if raw_steps else 0.02
    seg_lens = [0.0]
    for i in range(m - 1):
        seg_lens.append(seg_lens[-1] + min(float(np.linalg.norm(pts[i + 1] - pts[i])), 1.4 * med_step))
    v_prof = [0.0, 0.5 * stand_h, stand_h, stand_h + 0.5 * leaf_h, stand_h + leaf_h]

    for i in range(m):
        et = min(i, m - 1 - i) / max(1.5, 0.22 * m)
        et = max(0.0, min(1.0, et))
        s_taper = 0.62 + 0.38 * (et * et * (3.0 - 2.0 * et))
        # Classic shirt collar points extend slightly longer at the front tips.
        tip_ext = (0.008 * (1.0 - et)) if (not is_blazer) else 0.0
        sh = stand_h * s_taper
        lh = leaf_h * (0.82 + 0.18 * s_taper) + tip_ext
        no = sm_n[i]
        p0 = pts[i]
        p1 = p0 + np.array([0.0, 0.0, 0.52 * sh]) + no * 0.0035
        p2 = p0 + np.array([0.0, 0.0, sh]) + no * 0.0075
        p3 = p2 + no * 0.0115 - np.array([0.0, 0.0, 0.45 * lh])
        p4 = p2 + no * 0.0195 - np.array([0.0, 0.0, lh])
        pos[0, i], pos[1, i], pos[2, i], pos[3, i], pos[4, i] = p0, p1, p2, p3, p4
        for r in range(n_rows):
            uv[r, i, 0] = u_start + seg_lens[i]
            uv[r, i, 1] = v_prof[r]

    # Orient based on upright stand (rows 0..2) so base row matches bodice outward winding.
    _, fl_c = orient_fn(pos[:3], (n_cx, n_cy))
    if fl_c:
        pos = pos[:, ::-1, :].copy()
        uv = uv[:, ::-1, :].copy()
        neck_ids = list(reversed(neck_ids))

    gc = append_fn(acc, "Collar_Panel", uv, pos, pin_top=0.0, pin_bottom=0.86)
    # Include neck base + fold crease (NOT leaf outer hem) in collar_verts so trim_shade won't double-collar.
    acc["collar_verts"].extend(int(v) for v in gc[0, :])
    acc["collar_verts"].extend(int(v) for v in gc[2, :])
    acc["pleat_verts"].extend(int(v) for v in gc[2, :])
    for i in range(m):
        cv, nv = int(gc[0, i]), int(neck_ids[i])
        acc["seam_pairs"].append((cv, nv))
        if i + 1 < m:
            ek = (min(int(gc[2, i]), int(gc[2, i + 1])), max(int(gc[2, i]), int(gc[2, i + 1])))
            acc["fold_edge_angles"][ek] = math.radians(148.0)
            acc["fold_edge_weights"][ek] = 18.0
    return gc


def build_tailored_structure_maps(spec, frame, verts_3d, panel_names, quads, panel_ids, pins):
    """Build per-vertex ``(stiff_scale, bend_scale, pins)`` interlining & shoulder-pad maps."""
    import numpy as np

    if spec.key not in ("TAILORED_BLAZER", "COLLARED_SHIRT"):
        return None, None, pins
    n = len(verts_3d)
    stiff = np.ones(n, dtype=np.float64)
    bend = np.ones(n, dtype=np.float64)
    pins_out = pins.copy()

    panel_verts = {}
    for pid, pname in enumerate(panel_names):
        qmask = (panel_ids == pid)
        if np.any(qmask):
            panel_verts[pname] = np.unique(quads[qmask])

    h = max(float(frame.height), 0.5)
    z_sh = float(getattr(frame, "z_shoulder", frame.z_min + 0.79 * h))
    z_w = float(getattr(frame, "z_waist", frame.z_min + 0.58 * h))

    if "Collar_Panel" in panel_verts:
        cv = panel_verts["Collar_Panel"]
        stiff[cv] = np.maximum(stiff[cv], 1.75 if spec.key == "TAILORED_BLAZER" else 1.55)
        bend[cv] = np.maximum(bend[cv], 5.0 if spec.key == "TAILORED_BLAZER" else 4.5)

    if spec.key == "TAILORED_BLAZER":
        for lname in ("Lapel_Left", "Lapel_Right"):
            if lname in panel_verts:
                lv = panel_verts[lname]
                stiff[lv] = np.maximum(stiff[lv], 1.65)
                bend[lv] = np.maximum(bend[lv], 4.5)
        for fname in ("Front_Left_Panel", "Front_Right_Panel", "Front_Panel"):
            if fname in panel_verts:
                fv = panel_verts[fname]
                chest_m = verts_3d[fv, 2] >= (z_w + 0.02 * h)
                stiff[fv[chest_m]] = np.maximum(stiff[fv[chest_m]], 1.45)
                bend[fv[chest_m]] = np.maximum(bend[fv[chest_m]], 3.8)
        # Structured shoulder pad crown on Back + Fronts near z_shoulder (keep open seam vertices mobile so seams close!).
        for bname in ("Back_Panel", "Front_Left_Panel", "Front_Right_Panel", "Front_Panel"):
            if bname in panel_verts:
                bv = panel_verts[bname]
                sh_m = verts_3d[bv, 2] >= (z_sh - 0.025 * h)
                if np.any(sh_m):
                    sv = bv[sh_m]
                    stiff[sv] = np.maximum(stiff[sv], 1.75)
                    bend[sv] = np.maximum(bend[sv], 5.5)
    elif spec.key == "COLLARED_SHIRT":
        if "Front_Panel" in panel_verts:
            fv = panel_verts["Front_Panel"]
            plack = np.abs(verts_3d[fv, 0] - frame.center_x) <= 0.028
            if np.any(plack):
                stiff[fv[plack]] = np.maximum(stiff[fv[plack]], 1.6)
                bend[fv[plack]] = np.maximum(bend[fv[plack]], 2.0)

    return stiff, bend, pins_out


def _reconstruct_panel_grid(draft, panel_name, verts_canon):
    """Recover ``(grid_idx, pos_grid, uv_grid, flipped)`` for one structured panel in a ``DraftedPattern``."""
    import numpy as np

    if panel_name not in draft.panel_names:
        return None
    pid = draft.panel_names.index(panel_name)
    qmask = (draft.panel_ids == pid)
    pquads = draft.quads[qmask]
    if len(pquads) == 0:
        return None
    v_min = int(pquads.min())
    v_max = int(pquads.max())
    n_v = v_max - v_min + 1
    # Row stride from first quad (r, c), (r, c+1), (r+1, c+1), (r+1, c) -> q[3] - q[0] == cols!
    cols = int(pquads[0, 3]) - int(pquads[0, 0])
    if cols < 2 or n_v % cols != 0:
        return None
    rows = n_v // cols
    grid = np.arange(v_min, v_max + 1, dtype=np.int32).reshape(rows, cols)
    pos = verts_canon[grid].copy()
    uv = draft.uv_2d_metric[grid].copy()
    mid_r = rows // 2
    # Detect horizontal orientation flip relative to drafting angle sweep:
    # Back sweeps +X -> -X (flipped if col 0 has lower X than col -1); Front sweeps -X -> +X (flipped if col 0 > col -1).
    if panel_name == "Back_Panel":
        flipped = float(pos[mid_r, 0, 0]) < float(pos[mid_r, -1, 0])
    else:
        flipped = float(pos[mid_r, 0, 0]) > float(pos[mid_r, -1, 0])
    return grid, pos, uv, flipped


def enhance_tailored_studio_draft(draft, frame, spec, *, _already_canonical=False):
    """Wire lapel panels, 2-piece collar stand/leaf, front button closures & chest canvas into a Studio draft."""
    import numpy as np
    from .garment_patterns_2d import DraftedPattern, _append_panel_grid, _orient_panel_outward

    if spec.key not in ("TAILORED_BLAZER", "COLLARED_SHIRT"):
        return draft, {}
    if getattr(draft, "tailor_meta", None) is not None:
        return draft, dict(draft.tailor_meta)
    if "Collar_Panel" in (draft.panel_names or ()):
        return draft, {}

    orient = getattr(frame, "orient", None)
    v_canon = (
        np.asarray(draft.verts_3d, dtype=np.float64).copy()
        if (_already_canonical or orient is None or orient.is_canonical)
        else orient.to_canonical(draft.verts_3d)
    )
    uv_all = np.asarray(draft.uv_2d_metric, dtype=np.float64).copy()
    pins_all = np.asarray(draft.pin_weights, dtype=np.float64).copy()

    acc = {
        "n_verts": len(v_canon),
        "verts": [v_canon],
        "uvs": [uv_all],
        "pins": [pins_all],
        "quads": [tuple(int(x) for x in q) for q in draft.quads],
        "panel_ids": [int(p) for p in draft.panel_ids],
        "panel_names": list(draft.panel_names),
        "seam_pairs": [(int(a), int(b)) for a, b in draft.seam_pairs],
        "seam_verts": list(draft.seam_verts),
        "hem_verts": list(draft.hem_verts),
        "cuff_verts": list(draft.cuff_verts),
        "collar_verts": list(draft.collar_verts),
        "pleat_verts": list(draft.pleat_verts),
        "fold_edge_angles": {},
        "fold_edge_weights": {},
    }

    back_rec = _reconstruct_panel_grid(draft, "Back_Panel", v_canon)
    if back_rec is None:
        if _already_canonical and orient is not None and not orient.is_canonical:
            draft.verts_3d = orient.from_canonical(v_canon)
        return draft, {}
    g_back, _pos_b, _uv_b, fl_b = back_rec
    n_rows, n_cols = g_back.shape
    u_start = float(uv_all[:, 0].max()) + 0.06 if len(uv_all) else 1.5

    button_pairs = []
    lapel_verts = []
    per_panel_il = {}

    if spec.key == "TAILORED_BLAZER" and "Front_Left_Panel" in draft.panel_names and "Front_Right_Panel" in draft.panel_names:
        fl_rec = _reconstruct_panel_grid(draft, "Front_Left_Panel", v_canon)
        fr_rec = _reconstruct_panel_grid(draft, "Front_Right_Panel", v_canon)
        if fl_rec is not None and fr_rec is not None:
            fl_grid, fl_pos, fl_uv, fl_flip = fl_rec
            fr_grid, fr_pos, fr_uv, fr_flip = fr_rec
            n_half = fl_grid.shape[1]
            break_r = max(2, int(round(n_rows * 0.48)))
            sh_n = max(2, n_half // 2)
            # Apply single-breasted front overlap below break_r and lapel roll line above break_r.
            for sgn, grid_f, pos_f, uv_f, is_fl in (
                (1.0, fl_grid, fl_pos, fl_uv, fl_flip),
                (-1.0, fr_grid, fr_pos, fr_uv, fr_flip),
            ):
                p_unfl = pos_f[:, ::-1, :].copy() if is_fl else pos_f.copy()
                u_unfl = uv_f[:, ::-1, :].copy() if is_fl else uv_f.copy()
                apply_blazer_front_overlap_and_roll(p_unfl, u_unfl, side_sign=sgn, break_r=break_r, sh_n=sh_n, frame=frame)
                p_final = p_unfl[:, ::-1, :] if is_fl else p_unfl
                u_final = u_unfl[:, ::-1, :] if is_fl else u_unfl
                v_canon[grid_f] = p_final
                uv_all[grid_f] = u_final

            front_grids = [(fl_grid, fl_flip), (fr_grid, fr_flip)]
            front_positions = [v_canon[fl_grid], v_canon[fr_grid]]
            lapel_grids = append_blazer_lapels(
                acc, frame, front_grids, front_positions, break_r, u_start, _append_panel_grid, _orient_panel_outward,
            )
            for lg in lapel_grids:
                lapel_verts.extend(int(v) for v in lg.ravel())
            u_start += 0.24
            button_pairs = collect_blazer_button_pairs(front_grids, break_r, count=3)

            neck_ids = collect_collar_neck_ids(g_back, fl_b, front_grids, open_front=True, n_cols=n_cols, sh_n=sh_n)
            all_cur_v = np.vstack(acc["verts"])
            neck_pts = all_cur_v[neck_ids]
            append_two_piece_collar(acc, frame, spec, neck_ids, neck_pts, u_start, _append_panel_grid, _orient_panel_outward)
            per_panel_il = {
                "Collar_Panel": {"interlining": "HEAVY_CANVAS_COLLAR"},
                "Lapel_Left": {"interlining": "TAILORED_CANVAS"},
                "Lapel_Right": {"interlining": "TAILORED_CANVAS"},
                "Front_Left_Panel": {"interlining": "LIGHT_FUSIBLE"},
                "Front_Right_Panel": {"interlining": "LIGHT_FUSIBLE"},
            }
    elif spec.key == "COLLARED_SHIRT" and "Front_Panel" in draft.panel_names:
        f_rec = _reconstruct_panel_grid(draft, "Front_Panel", v_canon)
        if f_rec is not None:
            gf, _pf, _uf, fl_f = f_rec
            sh_n = max(2, n_cols // 4)
            neck_ids = collect_collar_neck_ids(g_back, fl_b, (gf, fl_f), open_front=False, n_cols=n_cols, sh_n=sh_n)
            all_cur_v = np.vstack(acc["verts"])
            neck_pts = all_cur_v[neck_ids]
            append_two_piece_collar(acc, frame, spec, neck_ids, neck_pts, u_start, _append_panel_grid, _orient_panel_outward)
            per_panel_il = {"Collar_Panel": {"interlining": "MEDIUM_WOVEN"}}

    v_canon_out = np.vstack(acc["verts"]).astype(np.float64)
    uv_out = np.vstack(acc["uvs"]).astype(np.float64)
    pins_out = np.concatenate(acc["pins"]).astype(np.float64)
    quads_out = np.asarray(acc["quads"], dtype=np.int32).reshape(-1, 4)
    pids_out = np.asarray(acc["panel_ids"], dtype=np.int32)
    pnames_out = tuple(acc["panel_names"])

    stiff_sc, bend_sc, pins_out = build_tailored_structure_maps(
        spec, frame, v_canon_out, pnames_out, quads_out, pids_out, pins_out,
    )
    inter_w = np.zeros(len(v_canon_out), dtype=np.float64)
    if bend_sc is not None:
        inter_w = np.clip((bend_sc - 1.0) / 4.5, 0.0, 1.0)

    verts_world = orient.from_canonical(v_canon_out) if (orient is not None and not orient.is_canonical) else v_canon_out
    seams_out = np.asarray(acc["seam_pairs"], dtype=np.int32).reshape(-1, 2) if acc["seam_pairs"] else np.zeros((0, 2), dtype=np.int32)
    closure_pairs = [
        {"a": int(a), "b": int(b), "kind": "BUTTON", "seam_id": "front_buttons"}
        for a, b in button_pairs
    ]
    tail_meta = {
        "button_pairs": [[int(a), int(b)] for a, b in button_pairs],
        "closure_pairs": closure_pairs,
        "fold_edge_angles": {f"{a},{b}": round(float(ang), 4) for (a, b), ang in acc["fold_edge_angles"].items()},
        "fold_edge_weights": {f"{a},{b}": round(float(wt), 3) for (a, b), wt in acc["fold_edge_weights"].items()},
        "stiff_scale": stiff_sc,
        "bend_scale": bend_sc,
        "interlining_weights": inter_w,
        "lapel_verts": sorted(set(lapel_verts)),
        "per_panel_interlining": per_panel_il,
    }
    enhanced = DraftedPattern(
        block=draft.block, fabric_preset=draft.fabric_preset, layer_order=draft.layer_order,
        verts_3d=verts_world, uv_2d_metric=uv_out, quads=quads_out,
        panel_ids=pids_out, panel_names=pnames_out,
        seam_pairs=seams_out, seam_verts=sorted(set(acc["seam_verts"])),
        hem_verts=sorted(set(acc["hem_verts"])), cuff_verts=sorted(set(acc["cuff_verts"])),
        collar_verts=sorted(set(acc["collar_verts"])), pleat_verts=sorted(set(acc["pleat_verts"])),
        pin_weights=pins_out,
        button_pairs=tail_meta["button_pairs"],
        fold_edge_angles=tail_meta["fold_edge_angles"],
        fold_edge_weights=tail_meta["fold_edge_weights"],
        stiff_scale=stiff_sc,
        bend_scale=bend_sc,
        tailor_meta=tail_meta,
    )
    return enhanced, dict(tail_meta)
