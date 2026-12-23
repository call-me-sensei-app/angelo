# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""3D avatar-conforming panel placement & arc-length seam compiler for 2D Pattern Graphs."""

import math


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
    """Resolve seams by arc-length with strict indices, AUTO direction, FOLD angles, elastic_ratio & twist telemetry."""
    import numpy as np

    stitches, stitch_rest, stitch_scale = [], [], []
    vert_puckering, fold_edge_angles, seam_edge_elastic = {}, {}, {}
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

        if abs(el_ratio - 1.0) > 1e-4:
            for pm, ch in ((pma, ch_a), (pmb, ch_b)):
                off = pm["vert_offset"]
                for k in range(len(ch) - 1):
                    u_v, w_v = off + ch[k], off + ch[k + 1]
                    seam_edge_elastic[(min(u_v, w_v), max(u_v, w_v))] = el_ratio

        if kind == "FOLD":
            fold_rad = math.radians(max(-180.0, min(180.0, float(seam.get("fold_angle_deg") or 90.0))))
            off_a = pma["vert_offset"]
            for k in range(len(ch_a) - 1):
                u_v, w_v = off_a + ch_a[k], off_a + ch_a[k + 1]
                fold_edge_angles[(min(u_v, w_v), max(u_v, w_v))] = fold_rad
            seam_metrics.append({
                "id": sid, "panel_a": pa_id, "panel_b": pb_id, "seam_kind": kind,
                "length_a_mm": round(len_a * 1000.0, 1), "length_b_mm": round(len_b * 1000.0, 1),
                "mismatch_mm": 0.0, "gap_mm": 0.0, "twist_suspect": False, "pair_count": 0,
            })
            continue

        n_pairs = min(n_btn, max(len(ch_a), len(ch_b))) if kind == "BUTTONS" else max(len(ch_a), len(ch_b))
        added = 0
        for k in range(n_pairs):
            frac = 0.5 if n_pairs == 1 else (k / float(n_pairs - 1))
            va = pma["vert_offset"] + _sample_chain_by_arc(ch_a, cum_a, frac)
            vb = pmb["vert_offset"] + _sample_chain_by_arc(ch_b, cum_b, frac)
            if va == vb:
                continue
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
                added += 1
            if puck > 1e-4:
                vert_puckering[va] = max(vert_puckering.get(va, 0.0), puck)
                vert_puckering[vb] = max(vert_puckering.get(vb, 0.0), puck)

        seam_metrics.append({
            "id": sid, "panel_a": pa_id, "panel_b": pb_id, "seam_kind": kind,
            "length_a_mm": round(len_a * 1000.0, 1), "length_b_mm": round(len_b * 1000.0, 1),
            "mismatch_mm": round(abs(len_a - len_b) * 1000.0, 1),
            "gap_mm": gap_mm, "twist_suspect": twist_suspect, "pair_count": added,
        })
    return {
        "stitches": np.asarray(stitches, dtype=np.int32).reshape(-1, 2) if stitches else np.zeros((0, 2), dtype=np.int32),
        "stitch_rest": np.asarray(stitch_rest, dtype=np.float32),
        "stitch_scale": np.asarray(stitch_scale, dtype=np.float32),
        "vert_puckering": vert_puckering,
        "fold_edge_angles": fold_edge_angles,
        "seam_edge_elastic": seam_edge_elastic,
        "seam_metrics": seam_metrics,
    }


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
    rx_t = float(max(np.median(srx_arr), min(float(srx_arr.max()), rx_sh * 1.06))) + rad_off + 0.028
    ry_t = float(sry_arr.max()) + rad_off + 0.032
    z_top_torso = z0 + 0.848 * h
    out = np.zeros((len(pts_2d_m), 3), dtype=np.float64)

    if placement in ("TORSO_FRONT", "WAIST_FRONT", "POCKET_FRONT"):
        extra = 0.026 if placement == "POCKET_FRONT" else 0.0
        if panel.get("height_frac") is not None:
            z_base = z0 + float(panel["height_frac"]) * h
        elif placement == "WAIST_FRONT":
            z_base = z_top_torso - 0.34 * h - v_span
        elif placement == "POCKET_FRONT":
            z_base = z_top_torso - 0.315 * h
        else:
            z_base = z_top_torso - v_span
        z_v = z_base + v_rel
        _, _, z_rx, z_ry = body_frame.sample_slice(np.clip(z_v, z0 + 0.1 * h, z0 + 0.90 * h))
        ry_eff = np.maximum(z_ry + rad_off + 0.022, ry_t * 0.82) + extra
        rx_eff = np.maximum(np.minimum(z_rx, rx_sh * 1.12) + rad_off + 0.022, rx_t) + extra
        ang0 = -0.5 * math.pi + math.radians(float(panel.get("around_deg") or 0.0))
        ang_span = min(math.pi * 0.90, u_span / max(0.5 * (rx_t + ry_t), 0.14))
        th = ang0 + (u_rel / max(u_span, 1e-4)) * ang_span
        out[:, 0], out[:, 1], out[:, 2] = cx + rx_eff * np.cos(th), cy + ry_eff * np.sin(th), z_v
    elif placement in ("TORSO_BACK", "WAIST_BACK"):
        if panel.get("height_frac") is not None:
            z_base = z0 + float(panel["height_frac"]) * h
        elif placement == "WAIST_BACK":
            z_base = z_top_torso - 0.34 * h - v_span
        else:
            z_base = z_top_torso - v_span
        z_v = z_base + v_rel
        _, _, z_rx, z_ry = body_frame.sample_slice(np.clip(z_v, z0 + 0.1 * h, z0 + 0.90 * h))
        ry_eff = np.maximum(z_ry + rad_off + 0.022, ry_t * 0.82)
        rx_eff = np.maximum(np.minimum(z_rx, rx_sh * 1.12) + rad_off + 0.022, rx_t)
        ang_span = min(math.pi * 0.90, u_span / max(0.5 * (rx_t + ry_t), 0.14))
        th = 0.5 * math.pi + (u_rel / max(u_span, 1e-4)) * ang_span
        out[:, 0], out[:, 1], out[:, 2] = cx + rx_eff * np.cos(th), cy + ry_eff * np.sin(th), z_v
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
        sgn = 1.0 if placement in ("ARM_L", "CUFF_L") else -1.0
        side_key = "l" if sgn > 0 else "r"
        r_arm = max(0.074, rx_t * 0.34) + rad_off * 0.8
        arm_y = float(getattr(body_frame, "arm_y_" + side_key, cy))
        ang = max(-0.35, min(1.25, float(getattr(body_frame, "arm_angle_" + side_key, 0.69))))
        sh_x = cx + sgn * (rx_sh * 0.96)
        sh_z = float(getattr(body_frame, "z_shoulder", z0 + 0.788 * h)) - 0.010 * h
        arm_dir = np.array([sgn * math.cos(ang), 0.0, -math.sin(ang)], dtype=np.float64)
        arm_paths = getattr(body_frame, "arm_paths", None) or {}
        if side_key in arm_paths and len(arm_paths[side_key]) >= 2:
            sh_pt = np.asarray(arm_paths[side_key][0], dtype=np.float64)
            end_pt = np.asarray(arm_paths[side_key][-1], dtype=np.float64)
            dv = end_pt - sh_pt
            dn = float(np.linalg.norm(dv))
            if dn > 0.05 * h:
                sh_x, arm_y, sh_z = float(sh_pt[0]), float(sh_pt[1]), float(sh_pt[2])
                arm_dir = dv / dn
        else:
            arm_dir /= max(float(np.linalg.norm(arm_dir)), 1e-8)
        t_along = (v_max - v) / v_span
        s_start, s_len = (0.224 * h, min(0.052 * h, v_span)) if placement in ("CUFF_L", "CUFF_R") else (0.004, min(0.220 * h, v_span * 0.88))
        if placement in ("CUFF_L", "CUFF_R"):
            r_arm *= 0.92
        bins = np.linspace(v_min, v_max, 9)
        u_lo = np.array([float(u[np.abs(v - bv) <= v_span * 0.14].min()) if np.any(np.abs(v - bv) <= v_span * 0.14) else u_min for bv in bins])
        u_hi = np.array([float(u[np.abs(v - bv) <= v_span * 0.14].max()) if np.any(np.abs(v - bv) <= v_span * 0.14) else u_max for bv in bins])
        loc_span = np.maximum(np.interp(v, bins, u_hi - u_lo), u_span * 0.35)
        loc_mid = np.interp(v, bins, 0.5 * (u_lo + u_hi))
        r_loc = np.maximum(0.064, r_arm * (loc_span / u_span))
        fwd_ref = np.array([0.0, -1.0, 0.0], dtype=np.float64)
        ortho_up = np.cross(fwd_ref, arm_dir) * sgn
        if float(np.linalg.norm(ortho_up)) < 1e-5:
            ortho_up = np.array([0.0, 0.0, 1.0], dtype=np.float64)
        else:
            ortho_up /= float(np.linalg.norm(ortho_up))
        ortho_front = np.cross(arm_dir, ortho_up) * sgn
        ortho_front /= max(float(np.linalg.norm(ortho_front)), 1e-8)
        phi = np.clip((u - loc_mid) / loc_span, -0.5, 0.5) * math.tau * 0.94
        base_pt = np.array([sh_x, arm_y, sh_z])[None, :] + (s_start + t_along * s_len)[:, None] * arm_dir[None, :]
        out = base_pt + r_loc[:, None] * (np.cos(phi)[:, None] * ortho_up[None, :] + np.sin(phi)[:, None] * ortho_front[None, :])
    elif placement in ("LEG_L", "LEG_R", "POCKET_LEG_L", "POCKET_LEG_R"):
        sgn = 1.0 if placement in ("LEG_L", "POCKET_LEG_L") else -1.0
        lcx = cx + sgn * (rx_sh * 0.46)
        r_leg = max(0.072, rx_t * 0.44) + rad_off
        if placement in ("POCKET_LEG_L", "POCKET_LEG_R"):
            z_base = z0 + float(panel.get("height_frac") or 0.31) * h
            r_p = r_leg + 0.018
            ang_c = 0.0 if sgn > 0 else math.pi
            ang_span = min(math.pi * 0.48, u_span / max(r_p, 0.08))
            th = ang_c + sgn * (u_rel / u_span) * ang_span
            out[:, 0], out[:, 1], out[:, 2] = lcx + r_p * np.cos(th), cy + r_p * np.sin(th), z_base + v_rel
        else:
            z_base = z0 + 0.08 * h
            ang_out = 0.0 if sgn > 0 else math.pi
            phi = (u_rel / u_span) * math.tau * 0.94
            out[:, 0] = lcx + r_leg * np.cos(ang_out + sgn * phi)
            out[:, 1] = cy + r_leg * np.sin(ang_out + sgn * phi)
            out[:, 2] = z_base + v_rel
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
