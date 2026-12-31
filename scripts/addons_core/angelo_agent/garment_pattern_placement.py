# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D avatar-conforming panel placement & arc-length seam compiler for 2D Pattern Graphs."""

import math

from .garment_pattern_layout import apply_lapel_prefold_and_overlap, shoulder_y_taper_from_outline


def _ellipse_perimeter(rx, ry):
    """Ramanujan perimeter approximation for an ellipse with semi-axes ``rx``, ``ry``."""
    a, b = max(float(rx), 1e-4), max(float(ry), 1e-4)
    return math.pi * (3.0 * (a + b) - math.sqrt(max(1e-8, (3.0 * a + b) * (a + 3.0 * b))))


def _chain_for_edge_range(edge_chains, n_orig, edge_range, panel_id=""):
    """Walk explicitly forward CCW along closed outline edges from vertex ``i0`` to ``i1`` (strict bounds)."""
    i0, i1 = int(edge_range[0]), int(edge_range[1])
    if i0 < 0 or i0 >= n_orig or i1 < 0 or i1 >= n_orig:
        raise ValueError("Edge range %r out of bounds [0, %d] on panel %r" % (list(edge_range), n_orig - 1, panel_id))
    if i0 == i1:
        return list(edge_chains[i0])
    fwd, cur = [], i0
    for _ in range(n_orig):
        ch = edge_chains[cur]
        fwd.extend(ch if not fwd else ch[1:])
        cur = (cur + 1) % n_orig
        if cur == i1:
            break
    return fwd


def _chain_cum_arc(pts_2d_m, chain):
    cum = [0.0]
    for k in range(len(chain) - 1):
        d = pts_2d_m[chain[k + 1]] - pts_2d_m[chain[k]]
        cum.append(cum[-1] + float(math.hypot(float(d[0]), float(d[1]))))
    return cum


def _sample_chain_by_arc(chain, cum_arc, frac):
    total = cum_arc[-1] if cum_arc else 0.0
    if total <= 1e-9 or len(chain) <= 1:
        return chain[0]
    target = max(0.0, min(total, frac * total))
    best_i, best_d = 0, abs(cum_arc[0] - target)
    for idx, s in enumerate(cum_arc):
        d = abs(s - target)
        if d < best_d:
            best_d, best_i = d, idx
    return chain[best_i]


def resolve_graph_seams(graph, panel_meshes, *, verts_3d=None):
    """Resolve seams by arc-length with strict indices, AUTO direction, FOLD angles/weights, elastic & telemetry."""
    import numpy as np

    stitches, stitch_rest, stitch_scale, stitch_seam_ids, stitch_kinds = [], [], [], [], []
    weldable_stitches, weldable_seam_ids, closure_pairs, button_pairs, zipper_pairs = [], [], [], [], []
    vert_puckering, fold_edge_angles, fold_edge_weights, seam_edge_elastic = {}, {}, {}, {}
    seam_metrics = []
    by_id = {pm["id"]: pm for pm in panel_meshes}

    for si, seam in enumerate(graph.get("seams") or ()):
        sid = str(seam.get("id") or f"seam_{si}")
        pa_id, pb_id = str(seam["panel_a"]), str(seam["panel_b"])
        if pa_id not in by_id or pb_id not in by_id:
            raise ValueError("Seam %r references unknown panel (%r -> %r; valid: %s)" % (sid, pa_id, pb_id, sorted(by_id)))
        pma, pmb = by_id[pa_id], by_id[pb_id]
        ila, ilb = seam.get("internal_line_a"), seam.get("internal_line_b")
        if ila:
            if ila not in pma["internal_chains"]:
                raise ValueError("Seam %r internal_line_a %r not found on panel %r (valid: %s)" % (sid, ila, pa_id, sorted(pma["internal_chains"])))
            ch_a = list(pma["internal_chains"][ila])
        else:
            if seam.get("edge_a") is None:
                raise ValueError("Seam %r requires edge_a or internal_line_a" % (sid,))
            ch_a = _chain_for_edge_range(pma["edge_chains"], pma["n_orig_edges"], seam["edge_a"], pa_id)
        if ilb:
            if ilb not in pmb["internal_chains"]:
                raise ValueError("Seam %r internal_line_b %r not found on panel %r (valid: %s)" % (sid, ilb, pb_id, sorted(pmb["internal_chains"])))
            ch_b = list(pmb["internal_chains"][ilb])
        else:
            if seam.get("edge_b") is None:
                raise ValueError("Seam %r requires edge_b or internal_line_b" % (sid,))
            ch_b = _chain_for_edge_range(pmb["edge_chains"], pmb["n_orig_edges"], seam["edge_b"], pb_id)

        if len(ch_a) < 2 or len(ch_b) < 2:
            continue
        rev_raw = seam.get("reversed", False)
        is_auto_rev = isinstance(rev_raw, str) and rev_raw.strip().upper() == "AUTO"
        twist_suspect, gap_mm = False, 0.0
        if verts_3d is not None and not (pa_id == pb_id and ch_a == ch_b):
            a0, a1 = verts_3d[pma["vert_offset"] + ch_a[0]], verts_3d[pma["vert_offset"] + ch_a[-1]]
            b0, b1 = verts_3d[pmb["vert_offset"] + ch_b[0]], verts_3d[pmb["vert_offset"] + ch_b[-1]]
            d_norm = float(np.linalg.norm(a0 - b0) + np.linalg.norm(a1 - b1))
            d_flip = float(np.linalg.norm(a0 - b1) + np.linalg.norm(a1 - b0))
            use_rev = (d_flip < d_norm) if is_auto_rev else bool(rev_raw)
            d_chosen, d_other = (d_flip, d_norm) if use_rev else (d_norm, d_flip)
            gap_mm = round(0.5 * d_chosen * 1000.0, 1)
            twist_suspect = (d_chosen > d_other + 0.04) and (d_chosen > 1.35 * max(d_other, 0.01))
        else:
            use_rev = False if is_auto_rev else bool(rev_raw)
        if use_rev:
            ch_b = list(reversed(ch_b))

        cum_a = _chain_cum_arc(pma["pts_2d_m"], ch_a)
        cum_b = _chain_cum_arc(pmb["pts_2d_m"], ch_b)
        len_a, len_b = cum_a[-1], cum_b[-1]
        kind = str(seam.get("seam_kind") or "STITCH").upper()
        puck = max(0.0, min(1.0, float(seam.get("puckering") or 0.0)))
        z_open = max(0.0, min(1.0, float(seam.get("zipper_open") or 0.0)))
        n_btn = max(1, min(16, int(seam.get("button_count") or 4)))
        el_ratio = max(0.5, min(1.3, float(seam.get("elastic_ratio") or 1.0)))
        planned_ratio = max(0.25, min(4.0, float(seam.get("planned_ba_ratio") or 1.0)))
        len_ratio = max(len_a, len_b) / max(min(len_a, len_b), 1e-5) if min(len_a, len_b) > 1e-5 else 1.0

        if abs(el_ratio - 1.0) > 1e-4:
            for pm, ch in ((pma, ch_a), (pmb, ch_b)):
                off = pm["vert_offset"]
                for k in range(len(ch) - 1):
                    u_v, w_v = off + ch[k], off + ch[k + 1]
                    seam_edge_elastic[(min(u_v, w_v), max(u_v, w_v))] = el_ratio

        if kind == "FOLD":
            raw_fa = seam.get("fold_angle_deg")
            fold_deg = 90.0 if raw_fa is None else float(raw_fa)
            fold_rad = math.radians(max(-180.0, min(180.0, fold_deg)))
            raw_fw = seam.get("fold_stiffness_mult")
            fold_w = max(0.5, min(40.0, 10.0 if raw_fw is None else float(raw_fw)))
            off_a = pma["vert_offset"]
            for k in range(len(ch_a) - 1):
                u_v, w_v = off_a + ch_a[k], off_a + ch_a[k + 1]
                ek = (min(u_v, w_v), max(u_v, w_v))
                fold_edge_angles[ek] = fold_rad
                fold_edge_weights[ek] = max(fold_edge_weights.get(ek, 0.0), fold_w)
            seam_metrics.append({
                "id": sid, "panel_a": pa_id, "panel_b": pb_id, "seam_kind": kind,
                "length_a_mm": round(len_a * 1000.0, 1), "length_b_mm": round(len_b * 1000.0, 1),
                "mismatch_mm": 0.0, "gap_mm": 0.0, "twist_suspect": False, "pair_count": 0,
                "planned_ba_ratio": round(planned_ratio, 3), "is_gathered": False,
                "fold_angle_deg": round(fold_deg, 2),
            })
            continue

        n_pairs = min(n_btn, max(len(ch_a), len(ch_b))) if kind == "BUTTONS" else max(len(ch_a), len(ch_b))
        raw_seam_pairs = []
        seen_a, seen_b, many_to_one = set(), set(), False
        for k in range(n_pairs):
            frac = 0.5 if n_pairs == 1 else (k / float(n_pairs - 1))
            va = pma["vert_offset"] + _sample_chain_by_arc(ch_a, cum_a, frac)
            vb = pmb["vert_offset"] + _sample_chain_by_arc(ch_b, cum_b, frac)
            if va == vb:
                continue
            if va in seen_a or vb in seen_b:
                many_to_one = True
            seen_a.add(va)
            seen_b.add(vb)
            raw_seam_pairs.append((frac, va, vb))
        # Require an explicit planned ratio or real length difference (> 18%) so 1-vert meshing deltas still weld.
        is_gathered = (kind == "STITCH") and (abs(planned_ratio - 1.0) > 0.08 or len_ratio > 1.18)
        if is_gathered and puck <= 1e-4 and abs(planned_ratio - 1.0) > 0.15:
            puck = 0.22
        added = 0
        for frac, va, vb in raw_seam_pairs:
            rest_m = 0.002 if kind == "BUTTONS" else 0.0
            sc = 1.0
            if kind == "ZIPPER":
                sc = 0.0 if (z_open >= 0.999 or frac > (1.0 - z_open)) else 1.25
            elif kind == "BUTTONS":
                sc = 1.4
            if sc > 0.0 or kind == "ZIPPER":
                stitches.append((va, vb))
                stitch_rest.append(rest_m)
                stitch_scale.append(sc)
                stitch_seam_ids.append(sid)
                ck = "BUTTON" if kind == "BUTTONS" else ("GATHER" if is_gathered else kind)
                stitch_kinds.append(ck)
                if kind in ("BUTTONS", "ZIPPER"):
                    closure_pairs.append({
                        "a": int(va), "b": int(vb), "kind": ck, "seam_id": sid,
                        "rest": round(float(rest_m), 5), "scale": round(float(sc), 4),
                    })
                    if kind == "BUTTONS":
                        button_pairs.append((va, vb))
                    else:
                        zipper_pairs.append((va, vb))
                elif not is_gathered:
                    weldable_stitches.append((va, vb))
                    weldable_seam_ids.append(sid)
                added += 1
            if puck > 1e-4:
                vert_puckering[va] = max(vert_puckering.get(va, 0.0), puck)
                vert_puckering[vb] = max(vert_puckering.get(vb, 0.0), puck)

        from .studios.tailor.allowance import extract_pattern_tailor_seam
        allow_mode, tailor_entry = extract_pattern_tailor_seam(sid, seam, raw_seam_pairs, fold_edge_angles, fold_edge_weights)
        seam_metrics.append({
            "id": sid, "panel_a": pa_id, "panel_b": pb_id, "seam_kind": kind,
            "length_a_mm": round(len_a * 1000.0, 1), "length_b_mm": round(len_b * 1000.0, 1),
            "mismatch_mm": round(abs(len_a - len_b) * 1000.0, 1),
            "gap_mm": gap_mm, "twist_suspect": twist_suspect, "pair_count": added,
            "planned_ba_ratio": round(planned_ratio, 3), "is_gathered": bool(is_gathered),
            "allowance_mode": allow_mode,
            **({"tailor_seam": tailor_entry} if tailor_entry is not None else {}),
        })
    return {
        "stitches": np.asarray(stitches, dtype=np.int32).reshape(-1, 2) if stitches else np.zeros((0, 2), dtype=np.int32),
        "weldable_stitches": np.asarray(weldable_stitches, dtype=np.int32).reshape(-1, 2) if weldable_stitches else np.zeros((0, 2), dtype=np.int32),
        "weldable_seam_ids": weldable_seam_ids,
        "closure_pairs": closure_pairs,
        "button_pairs": np.asarray(button_pairs, dtype=np.int32).reshape(-1, 2) if button_pairs else np.zeros((0, 2), dtype=np.int32),
        "zipper_pairs": np.asarray(zipper_pairs, dtype=np.int32).reshape(-1, 2) if zipper_pairs else np.zeros((0, 2), dtype=np.int32),
        "stitch_rest": np.asarray(stitch_rest, dtype=np.float32),
        "stitch_scale": np.asarray(stitch_scale, dtype=np.float32),
        "stitch_seam_ids": stitch_seam_ids,
        "stitch_kinds": stitch_kinds,
        "vert_puckering": vert_puckering,
        "fold_edge_angles": fold_edge_angles,
        "fold_edge_weights": fold_edge_weights,
        "seam_edge_elastic": seam_edge_elastic,
        "seam_metrics": seam_metrics,
    }


def _arm_polyline(body_frame, side_key, sgn, cx, cy, z0, h, rx_sh):
    """Return ``(shoulder, elbow, wrist)`` polyline and ``(r_sh, r_el, r_wr)`` radii for an arm side."""
    import numpy as np

    arm_paths = getattr(body_frame, "arm_paths", None) or {}
    arm_radii = getattr(body_frame, "arm_radii", None) or {}
    raw = arm_paths.get(side_key)
    pts = None
    if raw is not None and len(raw) >= 2:
        arr = np.asarray(raw, dtype=np.float64)
        if arr.ndim == 2 and arr.shape[1] == 3 and np.all(np.isfinite(arr)):
            if len(arr) >= 3:
                pts = arr[:3].copy()
            else:
                pts = np.vstack([arr[0], 0.5 * (arr[0] + arr[1]), arr[1]])
            if float(np.linalg.norm(pts[2] - pts[0])) <= 0.05 * h:
                pts = None
    if pts is None:
        arm_y = float(getattr(body_frame, "arm_y_" + side_key, cy))
        ang = max(-0.35, min(1.25, float(getattr(body_frame, "arm_angle_" + side_key, 0.69))))
        sh = np.array([cx + sgn * (rx_sh * 0.96), arm_y,
                       float(getattr(body_frame, "z_shoulder", z0 + 0.788 * h)) - 0.010 * h], dtype=np.float64)
        d = np.array([sgn * math.cos(ang), 0.0, -math.sin(ang)], dtype=np.float64)
        d /= max(float(np.linalg.norm(d)), 1e-8)
        pts = np.vstack([sh, sh + 0.165 * h * d, sh + 0.335 * h * d])

    r_raw = arm_radii.get(side_key)
    if r_raw is not None and len(r_raw) >= 3:
        r_arr = np.maximum(0.022, np.asarray(r_raw[:3], dtype=np.float64))
    else:
        r0 = max(0.032 * h, 0.34 * rx_sh)
        r_arr = np.array([r0, r0 * 0.83, r0 * 0.62], dtype=np.float64)
    return pts, r_arr


def _local_u_profile(u, v, u_min, u_max, v_min, v_max, u_span, v_span):
    """Estimate local horizontal span and midpoint as a smooth function of ``v``."""
    import numpy as np

    bins = np.linspace(v_min, v_max, 9)
    u_lo = np.array([
        float(u[np.abs(v - bv) <= v_span * 0.14].min()) if np.any(np.abs(v - bv) <= v_span * 0.14) else u_min
        for bv in bins
    ])
    u_hi = np.array([
        float(u[np.abs(v - bv) <= v_span * 0.14].max()) if np.any(np.abs(v - bv) <= v_span * 0.14) else u_max
        for bv in bins
    ])
    loc_span = np.maximum(np.interp(v, bins, u_hi - u_lo), u_span * 0.35)
    loc_mid = np.interp(v, bins, 0.5 * (u_lo + u_hi))
    return loc_span, loc_mid


def _place_arm_panel(u, v, u_min, u_max, v_min, v_max, u_span, v_span, placement, rad_off, body_frame, cx, cy, z0, h, rx_sh):
    """Sweep an arm/cuff panel smoothly along the full ``[shoulder, elbow, wrist]`` arm polyline at true ``v_span``."""
    import numpy as np

    sgn = 1.0 if placement in ("ARM_L", "CUFF_L") else -1.0
    side_key = "l" if sgn > 0 else "r"
    (sh, el, wr), arm_r = _arm_polyline(body_frame, side_key, sgn, cx, cy, z0, h, rx_sh)
    dv_up, dv_fo = el - sh, wr - el
    up_len = max(float(np.linalg.norm(dv_up)), 1e-4)
    fo_len = max(float(np.linalg.norm(dv_fo)), 1e-4)
    tot_len = up_len + fo_len
    u_up, u_fo = dv_up / up_len, dv_fo / fo_len

    t_along = (v_max - v) / v_span
    if placement in ("CUFF_L", "CUFF_R"):
        s_len = min(v_span, 0.09 * h)
        s_start = max(0.06 * h, tot_len - s_len * 0.90)
    else:
        s_start = 0.004
        # Preserve true sleeve pattern length — never squash past 115% arm length!
        s_len = float(v_span)

    s_arr = s_start + t_along * s_len
    s_up = np.minimum(s_arr, up_len)
    s_fo = np.clip(s_arr - up_len, 0.0, fo_len)
    s_hang = np.maximum(s_arr - tot_len, 0.0)
    # Excess sleeve length past the wrist hangs smoothly toward gravity without axial compression.
    u_hang = u_fo * 0.45 + np.array([0.0, 0.0, -0.893], dtype=np.float64)
    u_hang /= max(float(np.linalg.norm(u_hang)), 1e-8)
    base_pt = sh[None, :] + s_up[:, None] * u_up[None, :] + s_fo[:, None] * u_fo[None, :] + s_hang[:, None] * u_hang[None, :]
    blend = np.clip(0.5 + (s_arr - up_len) / max(2.0 * float(arm_r[1]), 0.06), 0.0, 1.0)
    axes = u_up[None, :] + blend[:, None] * (u_fo - u_up)[None, :]
    if np.any(s_hang > 0.0):
        h_blend = np.clip(s_hang / max(2.0 * float(arm_r[2]), 0.05), 0.0, 1.0)
        axes = axes + h_blend[:, None] * (u_hang[None, :] - axes)
    axes /= np.maximum(np.linalg.norm(axes, axis=1, keepdims=True), 1e-8)

    fwd_ref = np.array([0.0, -1.0, 0.0], dtype=np.float64)
    ortho_up = np.cross(fwd_ref[None, :], axes) * sgn
    up_n = np.linalg.norm(ortho_up, axis=1, keepdims=True)
    deg = up_n[:, 0] < 1e-5
    if np.any(deg):
        ortho_up[deg] = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        up_n = np.linalg.norm(ortho_up, axis=1, keepdims=True)
    ortho_up /= np.maximum(up_n, 1e-8)
    ortho_front = np.cross(axes, ortho_up) * sgn
    ortho_front /= np.maximum(np.linalg.norm(ortho_front, axis=1, keepdims=True), 1e-8)

    loc_span, loc_mid = _local_u_profile(u, v, u_min, u_max, v_min, v_max, u_span, v_span)
    r_body = np.interp(s_arr, [0.0, up_len, tot_len], arm_r)
    r_pat = loc_span / (math.tau * 0.94)
    r_loc = np.maximum(r_body + rad_off + 0.006, r_pat)
    phi = np.clip((u - loc_mid) / loc_span, -0.5, 0.5) * math.tau * 0.94
    return base_pt + r_loc[:, None] * (np.cos(phi)[:, None] * ortho_up + np.sin(phi)[:, None] * ortho_front)


def place_panel_3d(pts_2d_m, panel, body_frame=None, *, panel_index=0):
    """Wrap a 2D pattern panel strictly OUTSIDE avatar cross-sections around ``body_frame``."""
    import numpy as np

    placement = str(panel.get("placement") or "TORSO_FRONT").upper()
    clr = max(0.002, float(panel.get("clearance_mm") or 6.0) * 0.001)
    layer_off = max(0, int(panel.get("layer_order") or 1)) * 0.004
    rad_off = clr + layer_off
    off_mm = panel.get("offset_mm") or (0.0, 0.0, 0.0)
    ox_m = float(off_mm[0]) * 0.001 if len(off_mm) >= 1 else 0.0
    oy_m = float(off_mm[1]) * 0.001 if len(off_mm) >= 2 else 0.0
    oz_m = float(off_mm[2]) * 0.001 if len(off_mm) >= 3 else 0.0

    u, v = pts_2d_m[:, 0], pts_2d_m[:, 1]
    u_min, u_max, v_min, v_max = float(u.min()), float(u.max()), float(v.min()), float(v.max())
    u_mid = 0.5 * (u_min + u_max)
    u_span, v_span = max(u_max - u_min, 0.04), max(v_max - v_min, 0.04)
    u_rel, v_rel = u - u_mid, v - v_min

    if body_frame is None or placement == "FLAT":
        out = np.zeros((len(pts_2d_m), 3), dtype=np.float64)
        out[:, 0] = u + ox_m if (abs(u_min) > 1e-3 or abs(ox_m) > 1e-4) else (u_rel + panel_index * (u_span + 0.06))
        out[:, 1] = -rad_off + oy_m
        out[:, 2] = 0.90 + v_rel + oz_m
        return out

    h = float(body_frame.height)
    cx, cy, z0 = float(body_frame.center_x), float(body_frame.center_y), float(body_frame.z_min)
    rx_sh = float(body_frame.shoulder_half_x)
    z_samples = np.linspace(z0 + 0.50 * h, z0 + 0.78 * h, 9)
    _, _, srx_arr, sry_arr = body_frame.sample_slice(z_samples)
    rx_t = float(max(np.median(srx_arr), min(float(srx_arr.max()), rx_sh * 1.02))) + rad_off + 0.008
    ry_t = float(np.percentile(sry_arr, 85)) + rad_off + 0.010
    z_neck = float(np.clip(getattr(body_frame, "z_neck", z0 + 0.848 * h), z0 + 0.78 * h, z0 + 0.88 * h))
    z_sh = float(getattr(body_frame, "z_shoulder", z0 + 0.815 * h))
    z_waist = float(np.clip(getattr(body_frame, "z_waist", z0 + 0.56 * h), z0 + 0.48 * h, z0 + 0.66 * h))
    z_crotch = float(np.clip(getattr(body_frame, "z_crotch", z0 + 0.45 * h), z0 + 0.36 * h, z0 + 0.52 * h))
    # Top of torso panels must clear the trapezius/deltoid skin crown (~3-4% h above joint center z_neck/z_shoulder)
    # so front/back shoulder seams meet OVER the shoulder instead of colliding across chest/deltoid flesh.
    z_top_torso = min(z0 + 0.905 * h, max(z_neck + 0.032 * h, z_sh + 0.044 * h))
    perim_t = _ellipse_perimeter(rx_t, ry_t)
    out = np.zeros((len(pts_2d_m), 3), dtype=np.float64)

    if placement in ("TORSO_FRONT", "WAIST_FRONT", "POCKET_FRONT"):
        extra = 0.020 if placement == "POCKET_FRONT" else 0.0
        if panel.get("height_frac") is not None:
            z_base = z0 + float(panel["height_frac"]) * h
        elif placement == "WAIST_FRONT":
            z_base = z_waist - v_span * 0.5
        elif placement == "POCKET_FRONT":
            z_base = z_top_torso - 0.315 * h
        else:
            z_base = z_top_torso - v_span
        z_v = z_base + v_rel
        _, _, z_rx, z_ry = body_frame.sample_slice(np.clip(z_v, z0 + 0.1 * h, z0 + 0.90 * h))
        ry_eff = np.maximum(z_ry + rad_off + 0.008, ry_t * 0.78) + extra
        rx_eff = np.maximum(np.minimum(z_rx, rx_sh * 1.06) + rad_off + 0.008, rx_t * 0.88) + extra
        ang0 = -0.5 * math.pi + math.radians(float(panel.get("around_deg") or 0.0))
        ang_span = min(math.pi * 0.96, (u_span / max(perim_t, 0.35)) * math.tau)
        th = ang0 + (u_rel / max(u_span, 1e-4)) * ang_span
        if placement == "TORSO_FRONT":
            y_tap, z_lift = shoulder_y_taper_from_outline(u, th, z_v, z_base, u_min, u_max, v_min, v_max, panel)
        else:
            y_tap, z_lift = 1.0, 0.0
        out[:, 0], out[:, 1], out[:, 2] = cx + rx_eff * np.cos(th), cy + ry_eff * y_tap * np.sin(th), z_v + z_lift
        if placement == "TORSO_FRONT":
            out = apply_lapel_prefold_and_overlap(out, pts_2d_m, panel, body_frame)
    elif placement in ("TORSO_BACK", "WAIST_BACK"):
        if panel.get("height_frac") is not None:
            z_base = z0 + float(panel["height_frac"]) * h
        elif placement == "WAIST_BACK":
            z_base = z_waist - v_span * 0.5
        else:
            z_base = z_top_torso - v_span
        z_v = z_base + v_rel
        _, _, z_rx, z_ry = body_frame.sample_slice(np.clip(z_v, z0 + 0.1 * h, z0 + 0.90 * h))
        ry_eff = np.maximum(z_ry + rad_off + 0.008, ry_t * 0.78)
        rx_eff = np.maximum(np.minimum(z_rx, rx_sh * 1.06) + rad_off + 0.008, rx_t * 0.88)
        ang0 = 0.5 * math.pi + math.radians(float(panel.get("around_deg") or 0.0))
        ang_span = min(math.pi * 0.96, (u_span / max(perim_t, 0.35)) * math.tau)
        th = ang0 + (u_rel / max(u_span, 1e-4)) * ang_span
        if placement == "TORSO_BACK":
            y_tap, z_lift = shoulder_y_taper_from_outline(u, th, z_v, z_base, u_min, u_max, v_min, v_max, panel)
        else:
            y_tap, z_lift = 1.0, 0.0
        out[:, 0], out[:, 1], out[:, 2] = cx + rx_eff * np.cos(th), cy + ry_eff * y_tap * np.sin(th), z_v + z_lift
    elif placement == "COLLAR":
        ncx_a, ncy_a, nrx_a, nry_a = body_frame.sample_slice(np.array([z_neck]))
        ncx, ncy = float(ncx_a[0]), float(ncy_a[0])
        rx_n = max(0.060, min(float(nrx_a[0]), rx_sh * 0.54)) + rad_off + 0.006
        ry_n = max(0.060, min(float(nry_a[0]), rx_sh * 0.52)) + rad_off + 0.006
        perim_n = _ellipse_perimeter(rx_n, ry_n)
        ang0 = 0.5 * math.pi + math.radians(float(panel.get("around_deg") or 0.0))
        ang_span = min(math.tau * 0.92, (u_span / max(perim_n, 0.28)) * math.tau)
        th = ang0 + (u_rel / max(u_span, 1e-4)) * ang_span
        vf = np.clip(v_rel / v_span, 0.0, 1.0)
        flare = 1.0 + 0.20 * vf
        z_base = (z0 + float(panel["height_frac"]) * h) if panel.get("height_frac") is not None else (z_top_torso - 0.012)
        out[:, 0] = ncx + rx_n * flare * np.cos(th)
        out[:, 1] = ncy + ry_n * flare * np.sin(th)
        out[:, 2] = z_base + v_rel * 0.72
    elif placement in ("HOOD_L", "HOOD_R"):
        sgn = 1.0 if placement == "HOOD_L" else -1.0
        z_base = z_top_torso + 0.008
        r_h = max(0.140, rx_sh * 0.68) + rad_off
        vf = np.clip(v_rel / v_span, 0.0, 1.0)
        sweep = (0.78 - 0.34 * vf) * math.pi
        th = 0.5 * math.pi - sgn * ((u_max - u) / u_span) * sweep
        dome = np.cos(vf * 0.28 * math.pi)
        out[:, 0] = cx + r_h * (0.45 + 0.55 * dome) * np.cos(th)
        out[:, 1] = cy + 0.035 + 0.055 * vf + r_h * 1.10 * (0.55 + 0.45 * dome) * np.sin(th)
        out[:, 2] = z_base + v_rel * 0.90
    elif placement in ("ARM_L", "ARM_R", "CUFF_L", "CUFF_R"):
        out = _place_arm_panel(u, v, u_min, u_max, v_min, v_max, u_span, v_span, placement, rad_off, body_frame, cx, cy, z0, h, rx_sh)
    elif placement in ("LEG_L", "LEG_R", "POCKET_LEG_L", "POCKET_LEG_R"):
        sgn = 1.0 if placement in ("LEG_L", "POCKET_LEG_L") else -1.0
        r_leg = max(0.068, rx_t * 0.42) + rad_off
        lcx = cx + sgn * max(rx_sh * 0.58, r_leg * 1.04)
        if placement in ("POCKET_LEG_L", "POCKET_LEG_R"):
            z_base = z0 + float(panel.get("height_frac") or 0.31) * h
            r_p = r_leg + 0.018
            ang_c = 0.0 if sgn > 0 else math.pi
            ang_span = min(math.pi * 0.48, u_span / max(r_p, 0.08))
            th = ang_c + sgn * (u_rel / u_span) * ang_span
            out[:, 0], out[:, 1], out[:, 2] = lcx + r_p * np.cos(th), cy + r_p * np.sin(th), z_base + v_rel
        else:
            z_base = (z0 + float(panel["height_frac"]) * h) if panel.get("height_frac") is not None else max(z0 + 0.025 * h, z_waist - v_span)
            z_v = z_base + v_rel
            loc_span, loc_mid = _local_u_profile(u, v, u_min, u_max, v_min, v_max, u_span, v_span)
            vf = np.clip(v_rel / v_span, 0.0, 1.0)
            r_min_z = r_leg * (0.68 + 0.34 * vf)
            r_loc = np.maximum(r_min_z, loc_span / (math.tau * 0.94))
            hip_t = np.clip((z_v - z_crotch) / max(z_waist - z_crotch, 0.04), 0.0, 1.0)
            rcx = lcx * (1.0 - 0.16 * hip_t) + cx * (0.16 * hip_t)
            ang_out = 0.0 if sgn > 0 else math.pi
            phi = np.clip((u - loc_mid) / loc_span, -0.5, 0.5) * math.tau * 0.94
            px = rcx + r_loc * np.cos(ang_out + sgn * phi)
            # Keep leg inseams strictly on their own side of the midline so body pushout never splits them!
            px = np.maximum(cx + 0.004 * (1.0 - hip_t), px) if sgn > 0 else np.minimum(cx - 0.004 * (1.0 - hip_t), px)
            out[:, 0] = px
            out[:, 1] = cy + r_loc * 0.94 * np.sin(ang_out + sgn * phi)
            out[:, 2] = z_v
    else:
        ang0 = math.radians(float(panel.get("around_deg") or 0.0)) - 0.5 * math.pi
        z_base = z0 + float(panel.get("height_frac") or 0.55) * h
        ang_span = min(math.pi * 0.9, u_span / max(rx_t, 0.12))
        th = ang0 + (u_rel / u_span) * ang_span
        out[:, 0], out[:, 1], out[:, 2] = cx + rx_t * np.cos(th), cy + ry_t * np.sin(th), z_base + v_rel

    if ox_m != 0.0 or oy_m != 0.0 or oz_m != 0.0:
        out[:, 0] += ox_m
        out[:, 1] += oy_m
        out[:, 2] += oz_m
    return out
