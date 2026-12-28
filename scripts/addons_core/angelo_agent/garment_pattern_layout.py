# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Avatar-conforming pattern placement helpers: outline shoulder taper, lapel pre-fold, patches & sleeve caps.

Split out of ``garment_pattern_placement`` so every module stays strictly under the 500-line ceiling.
Lazy-imports ``numpy`` inside execution functions so pure-Python callers remain dependency-free.
"""

import math


def _smoothstep(x):
    return x * x * (3.0 - 2.0 * x)


def _outline_upper_envelope(u, outline_m, v_min, v_max):
    """Evaluate upper outline height ``v_top(u)`` at each horizontal coordinate ``u``."""
    import numpy as np

    v_top = np.full_like(u, -1e9, dtype=np.float64)
    n = len(outline_m)
    for i in range(n):
        x0, y0 = outline_m[i]
        x1, y1 = outline_m[(i + 1) % n]
        if abs(x1 - x0) < 1e-6:
            continue
        lo, hi = (x0, x1) if x0 < x1 else (x1, x0)
        mask = (u >= lo - 1e-5) & (u <= hi + 1e-5)
        if not np.any(mask):
            continue
        t = np.clip((u[mask] - x0) / (x1 - x0), 0.0, 1.0)
        yv = y0 + t * (y1 - y0)
        v_top[mask] = np.maximum(v_top[mask], yv)
    v_span = max(v_max - v_min, 0.04)
    return np.where(v_top > -1e8, np.clip(v_top, v_min + 0.50 * v_span, v_max), v_max)


def _detect_shoulder_intervals(outline_m, u_min, u_max, v_min, v_max, placement, around_deg):
    """Detect shoulder ``(u_lo, u_hi)`` span(s) on the upper CCW outline without capturing neck/gorge edges."""
    n = len(outline_m)
    v_span = max(v_max - v_min, 0.04)
    u_span = max(u_max - u_min, 0.04)
    top_edges = []
    for i in range(n):
        x0, y0 = outline_m[i]
        x1, y1 = outline_m[(i + 1) % n]
        du = x1 - x0
        dv = y1 - y0
        if du >= -0.012:
            continue
        if min(y0, y1) < v_min + 0.74 * v_span or max(y0, y1) < v_min + 0.88 * v_span:
            continue
        if abs(dv) / max(abs(du), 1e-5) > 1.30:
            continue
        top_edges.append((x1, x0, dv))  # x1 < x0 on CCW top
    if not top_edges:
        return []

    want_right = True
    want_left = True
    if abs(around_deg) >= 10.0:
        # Both TORSO_FRONT (-pi/2 + around_deg) and TORSO_BACK (+pi/2 + around_deg) sweep
        # theta = ang0 + (u_rel/u_span)*ang_span, so around_deg > 0 always places the outer edge at +u (right).
        outer_is_right = around_deg > 0.0
        want_right = outer_is_right
        want_left = not outer_is_right

    sloping = [e for e in top_edges if abs(e[2]) > 0.004]
    intervals = []
    if sloping:
        if want_right:
            r_cands = [e for e in sloping if e[2] > 0.0]
            if r_cands:
                best = max(r_cands, key=lambda e: e[1])
                intervals.append((best[0], best[1]))
        if want_left:
            l_cands = [e for e in sloping if e[2] < 0.0]
            if l_cands:
                best = min(l_cands, key=lambda e: e[0])
                intervals.append((best[0], best[1]))
        if intervals:
            return intervals

    flat_top = [e for e in top_edges if abs(e[2]) <= 0.004 and (e[1] - e[0]) < 0.88 * u_span]
    if flat_top:
        if want_right:
            best = max(flat_top, key=lambda e: e[1])
            if best[1] >= u_max - 0.25 * u_span:
                intervals.append((best[0], best[1]))
        if want_left:
            best = min(flat_top, key=lambda e: e[0])
            if best[0] <= u_min + 0.25 * u_span:
                intervals.append((best[0], best[1]))
    return intervals


def shoulder_y_taper_from_outline(u, th_arr, z_arr, z_base, u_min, u_max, v_min, v_max, panel):
    """Compute shoulder Y-taper & Z-crown lift from the panel's own top outline (falls back cleanly for rects)."""
    import numpy as np

    v_span = max(v_max - v_min, 0.04)
    if v_span < 0.20:
        return np.ones_like(th_arr), np.zeros_like(th_arr)

    raw_out = panel.get("outline_mm") or ()
    placement = str(panel.get("placement") or "TORSO_FRONT").upper()
    around_deg = float(panel.get("around_deg") or 0.0)
    if len(raw_out) >= 3:
        outline_m = [(float(p[0]) * 0.001, float(p[1]) * 0.001) for p in raw_out]
        intervals = _detect_shoulder_intervals(outline_m, u_min, u_max, v_min, v_max, placement, around_deg)
    else:
        outline_m, intervals = [], []

    if intervals:
        v_top = _outline_upper_envelope(u, outline_m, v_min, v_max)
        su = np.zeros_like(u, dtype=np.float64)
        for s_lo, s_hi in intervals:
            dist_out = np.maximum(0.0, np.maximum(s_lo - u, u - s_hi))
            su_i = _smoothstep(np.clip(1.0 - dist_out / 0.045, 0.0, 1.0))
            su = np.maximum(su, su_i)
        band = max(0.16 * v_span, 0.04)
        top_u = np.clip((z_arr - (z_base + (v_top - v_min) - band)) / band, 0.0, 1.0)
        tu = top_u ** 1.30
        return 1.0 - 0.94 * tu * su, 0.014 * tu * su

    su = _smoothstep(np.clip((np.abs(np.cos(th_arr)) - 0.30) / 0.26, 0.0, 1.0))
    top_u = np.clip((z_arr - (z_base + v_span - 0.16 * v_span)) / max(0.16 * v_span, 0.04), 0.0, 1.0)
    tu = top_u ** 1.30
    return 1.0 - 0.86 * tu * su, 0.014 * tu * su


def apply_lapel_prefold_and_overlap(pts_3d, pts_2d_m, panel, body_frame):
    """Pre-kink notched lapels outward along their roll line and separate overlapping jacket fronts below break_y."""
    import numpy as np

    placement = str(panel.get("placement") or "").upper()
    if placement != "TORSO_FRONT" or len(pts_3d) == 0:
        return pts_3d

    ilines = panel.get("internal_lines") or ()
    roll_line = next(
        (il for il in ilines if "lapel_roll" in str(il.get("name") or "").lower() and len(il.get("points_mm") or ()) >= 2),
        None,
    )
    if roll_line is None:
        return pts_3d

    out = pts_3d.copy()
    pts_mm = roll_line["points_mm"]
    p0 = np.array([float(pts_mm[0][0]) * 0.001, float(pts_mm[0][1]) * 0.001], dtype=np.float64)
    p1 = np.array([float(pts_mm[-1][0]) * 0.001, float(pts_mm[-1][1]) * 0.001], dtype=np.float64)
    if p1[1] < p0[1]:
        p0, p1 = p1, p0
    d = p1 - p0
    d_len = float(np.linalg.norm(d))
    around_deg = float(panel.get("around_deg") or 0.0)
    cx = float(getattr(body_frame, "center_x", 0.0)) if body_frame is not None else 0.0
    cy = float(getattr(body_frame, "center_y", 0.0)) if body_frame is not None else 0.0

    # 1. Pre-fold lapel flap outward by min(6 mm, 0.6*h + 0.5 mm) along outward normal to break flat-plane bifurcation.
    if d_len > 1e-4:
        t2 = d / d_len
        rel = pts_2d_m - p0[None, :]
        s_along = rel[:, 0] * t2[0] + rel[:, 1] * t2[1]
        cross_z = t2[0] * rel[:, 1] - t2[1] * rel[:, 0]
        # Front_L (around_deg > 0): lapel sits to the left of p0->p1 (+cross_z); Front_R: right (-cross_z).
        h_dist = cross_z if around_deg >= 0.0 else (-cross_z)
        lap_mask = (h_dist > 0.001) & (s_along >= -0.004)
        if np.any(lap_mask):
            rad = np.column_stack([out[lap_mask, 0] - cx, out[lap_mask, 1] - cy, np.zeros(int(np.count_nonzero(lap_mask)))])
            rn = np.linalg.norm(rad, axis=1, keepdims=True)
            n_out = np.where(rn > 1e-5, rad / np.maximum(rn, 1e-5), np.array([[0.0, -1.0, 0.0]]))
            off = np.minimum(0.006, 0.6 * h_dist[lap_mask] + 0.0005)
            out[lap_mask] += n_out * off[:, None]

    # 2. Separate overlapping Front_L cleanly forward (-Y) ONLY below break_y (fades to 0 well below collar gorge!).
    if around_deg > 10.0:
        break_v = float(p0[1])
        v = pts_2d_m[:, 1]
        w_ov = _smoothstep(np.clip((break_v + 0.055 - v) / 0.055, 0.0, 1.0))
        out[:, 1] -= 0.006 * w_ov
    return out


def _sample_seam_chains(seam, by_id, verts_3d=None):
    """Resolve seam vertex chains and arc-length sampled index pairs between ``panel_a`` and ``panel_b``."""
    import numpy as np
    from .garment_pattern_placement import _chain_cum_arc, _chain_for_edge_range, _sample_chain_by_arc

    pa_id, pb_id = str(seam.get("panel_a") or ""), str(seam.get("panel_b") or "")
    if pa_id not in by_id or pb_id not in by_id:
        return [], []
    pma, pmb = by_id[pa_id], by_id[pb_id]
    ila, ilb = seam.get("internal_line_a"), seam.get("internal_line_b")
    ch_a = list(pma["internal_chains"].get(ila, ())) if ila else (
        _chain_for_edge_range(pma["edge_chains"], pma["n_orig_edges"], seam["edge_a"], pa_id) if seam.get("edge_a") is not None else []
    )
    ch_b = list(pmb["internal_chains"].get(ilb, ())) if ilb else (
        _chain_for_edge_range(pmb["edge_chains"], pmb["n_orig_edges"], seam["edge_b"], pb_id) if seam.get("edge_b") is not None else []
    )
    if len(ch_a) < 2 or len(ch_b) < 2:
        return [], []
    rev_raw = seam.get("reversed", False)
    if isinstance(rev_raw, str) and rev_raw.strip().upper() == "AUTO" and verts_3d is not None:
        a0, a1 = verts_3d[pma["vert_offset"] + ch_a[0]], verts_3d[pma["vert_offset"] + ch_a[-1]]
        b0, b1 = verts_3d[pmb["vert_offset"] + ch_b[0]], verts_3d[pmb["vert_offset"] + ch_b[-1]]
        use_rev = float(np.linalg.norm(a0 - b1) + np.linalg.norm(a1 - b0)) < float(np.linalg.norm(a0 - b0) + np.linalg.norm(a1 - b1))
    else:
        use_rev = False if isinstance(rev_raw, str) else bool(rev_raw)
    if use_rev:
        ch_b = list(reversed(ch_b))
    cum_a = _chain_cum_arc(pma["pts_2d_m"], ch_a)
    cum_b = _chain_cum_arc(pmb["pts_2d_m"], ch_b)
    n_pairs = max(len(ch_a), len(ch_b))
    ia_list, ib_list = [], []
    for k in range(n_pairs):
        frac = 0.5 if n_pairs == 1 else (k / float(n_pairs - 1))
        ia_list.append(_sample_chain_by_arc(ch_a, cum_a, frac))
        ib_list.append(_sample_chain_by_arc(ch_b, cum_b, frac))
    return ia_list, ib_list


def _eval_parent_surface_at_uv(parent_pm, query_uv):
    """Evaluate 3D surface positions and unit outward normals on ``parent_pm`` at 2D pattern coordinates."""
    import numpy as np

    uv_p = parent_pm["pts_2d_m"]
    p3 = parent_pm["pts_3d"]
    tris = parent_pm["tris"]
    n_q = len(query_uv)
    if len(tris) == 0 or n_q == 0:
        return None, None

    t0, t1, t2 = uv_p[tris[:, 0]], uv_p[tris[:, 1]], uv_p[tris[:, 2]]
    v0 = t1 - t0
    v1 = t2 - t0
    denom = v0[:, 0] * v1[:, 1] - v0[:, 1] * v1[:, 0]
    good = np.abs(denom) > 1e-12
    if not np.any(good):
        return None, None
    tris_g = tris[good]
    t0, v0, v1, denom = t0[good], v0[good], v1[good], denom[good]
    inv_d = 1.0 / denom

    a3, b3, c3 = p3[tris_g[:, 0]], p3[tris_g[:, 1]], p3[tris_g[:, 2]]
    fn = np.cross(b3 - a3, c3 - a3)
    fn_l = np.linalg.norm(fn, axis=1, keepdims=True)
    fn_u = np.where(fn_l > 1e-8, fn / np.maximum(fn_l, 1e-8), np.array([[0.0, -1.0, 0.0]]))
    tri_cent = (t0 + uv_p[tris_g[:, 1]] + uv_p[tris_g[:, 2]]) / 3.0

    out_pos = np.empty((n_q, 3), dtype=np.float64)
    out_nrm = np.empty((n_q, 3), dtype=np.float64)
    for qi in range(n_q):
        qp = query_uv[qi]
        dv = qp[None, :] - t0
        u_b = (dv[:, 0] * v1[:, 1] - dv[:, 1] * v1[:, 0]) * inv_d
        v_b = (v0[:, 0] * dv[:, 1] - v0[:, 1] * dv[:, 0]) * inv_d
        w_b = 1.0 - u_b - v_b
        inside = (u_b >= -1e-4) & (v_b >= -1e-4) & (w_b >= -1e-4)
        if np.any(inside):
            ti = int(np.flatnonzero(inside)[0])
            bw0, bw1, bw2 = float(w_b[ti]), float(u_b[ti]), float(v_b[ti])
        else:
            ti = int(np.argmin(np.sum((tri_cent - qp[None, :]) ** 2, axis=1)))
            bw0 = max(0.0, min(1.0, float(w_b[ti])))
            bw1 = max(0.0, min(1.0, float(u_b[ti])))
            bw2 = max(0.0, min(1.0, float(v_b[ti])))
            bs = bw0 + bw1 + bw2
            if bs > 1e-8:
                bw0, bw1, bw2 = bw0 / bs, bw1 / bs, bw2 / bs
            else:
                bw0 = bw1 = bw2 = 1.0 / 3.0
        out_pos[qi] = bw0 * a3[ti] + bw1 * b3[ti] + bw2 * c3[ti]
        out_nrm[qi] = fn_u[ti]
    return out_pos, out_nrm


def _fit_2d_affine(src_uv, dst_uv):
    """Fit least-squares 2D affine transform (or rigid translation+scale when collinear) from ``src_uv`` to ``dst_uv``."""
    import numpy as np

    if len(src_uv) < 2:
        return None
    X = np.column_stack([src_uv, np.ones(len(src_uv), dtype=np.float64)])
    s_vals = np.linalg.svd(X, compute_uv=False)
    if len(src_uv) >= 3 and s_vals[-1] > 1e-4 * max(s_vals[0], 1e-6):
        coef, _, _, _ = np.linalg.lstsq(X, dst_uv, rcond=None)
        return coef  # (3, 2)
    # Collinear fallback (single stitch edge): similarity transform (scale + rotation + translation).
    sc = src_uv.mean(axis=0)
    dc = dst_uv.mean(axis=0)
    ds = src_uv - sc
    dd = dst_uv - dc
    den = float(np.sum(ds * ds))
    if den < 1e-10:
        return np.array([[1.0, 0.0], [0.0, 1.0], [dc[0] - sc[0], dc[1] - sc[1]]], dtype=np.float64)
    a = float(np.sum(ds[:, 0] * dd[:, 0] + ds[:, 1] * dd[:, 1])) / den
    b = float(np.sum(ds[:, 0] * dd[:, 1] - ds[:, 1] * dd[:, 0])) / den
    R = np.array([[a, b], [-b, a]], dtype=np.float64)
    t = dc - sc @ R
    return np.vstack([R, t[None, :]])


def align_patch_panels_to_parents(panel_meshes, seams, *, offset_m=0.006, orient_tris_fn=None, frame=None):
    """Map POCKET_* patch panels directly onto their parent panel's placed 3D surface + ``offset_m`` outward."""
    import numpy as np

    if not panel_meshes or not seams:
        return 0
    by_id = {pm["id"]: pm for pm in panel_meshes}
    all_3d = np.vstack([pm["pts_3d"] for pm in panel_meshes])
    moved = 0

    for pm in panel_meshes:
        pl = str(pm["panel"].get("placement") or "").upper()
        if not pl.startswith("POCKET_"):
            continue
        pid = pm["id"]
        parent_pairs = {}
        for s in seams:
            if str(s.get("seam_kind") or "STITCH").upper() == "FOLD":
                continue
            pa, pb = str(s.get("panel_a") or ""), str(s.get("panel_b") or "")
            if pa == pb or (pa != pid and pb != pid):
                continue
            ia, ib = _sample_seam_chains(s, by_id, verts_3d=all_3d)
            if not ia:
                continue
            other = pb if pa == pid else pa
            patch_idx, par_idx = (ia, ib) if pa == pid else (ib, ia)
            parent_pairs.setdefault(other, []).extend(zip(patch_idx, par_idx))
        if len(parent_pairs) != 1:
            continue
        par_id, pairs = next(iter(parent_pairs.items()))
        if len(pairs) < 2 or par_id not in by_id:
            continue
        par_pm = by_id[par_id]
        src_uv = np.array([pm["pts_2d_m"][i] for i, _ in pairs], dtype=np.float64)
        dst_uv = np.array([par_pm["pts_2d_m"][j] for _, j in pairs], dtype=np.float64)
        A = _fit_2d_affine(src_uv, dst_uv)
        if A is None:
            continue
        X_all = np.column_stack([pm["pts_2d_m"], np.ones(len(pm["pts_2d_m"]), dtype=np.float64)])
        mapped_uv = X_all @ A
        surf_pos, surf_nrm = _eval_parent_surface_at_uv(par_pm, mapped_uv)
        if surf_pos is None:
            continue
        new_3d = surf_pos + float(offset_m) * surf_nrm
        pm["pts_3d"] = new_3d
        if orient_tris_fn is not None and frame is not None:
            orient = getattr(frame, "orient", None)
            canon_3d = orient.to_canonical(new_3d) if (orient is not None and not orient.is_canonical) else new_3d
            pm["tris"] = orient_tris_fn(canon_3d, pm["tris"], pl, frame)
        moved += 1
    return moved


def align_sleeve_caps_to_armholes(panel_meshes, seams, *, blend_factor=0.88):
    """Smoothly pull each sleeve cap loop onto its torso armhole seams while keeping wrist cuffs anchored."""
    import numpy as np

    if not panel_meshes or not seams:
        return 0
    by_id = {pm["id"]: pm for pm in panel_meshes}
    all_3d = np.vstack([pm["pts_3d"] for pm in panel_meshes])
    aligned = 0

    for pm in panel_meshes:
        pl = str(pm["panel"].get("placement") or "").upper()
        if pl not in ("ARM_L", "ARM_R"):
            continue
        pid = pm["id"]
        cap_targets = {}
        for s in seams:
            if str(s.get("seam_kind") or "STITCH").upper() == "FOLD":
                continue
            pa, pb = str(s.get("panel_a") or ""), str(s.get("panel_b") or "")
            if pa == pb or (pa != pid and pb != pid):
                continue
            other_id = pb if pa == pid else pa
            if other_id not in by_id:
                continue
            other_pl = str(by_id[other_id]["panel"].get("placement") or "").upper()
            if not other_pl.startswith("TORSO_"):
                continue
            ia, ib = _sample_seam_chains(s, by_id, verts_3d=all_3d)
            if not ia:
                continue
            slv_idx, tor_idx = (ia, ib) if pa == pid else (ib, ia)
            tor_pts = by_id[other_id]["pts_3d"]
            for vi, ti in zip(slv_idx, tor_idx):
                cap_targets.setdefault(int(vi), []).append(tor_pts[int(ti)])
        if len(cap_targets) < 3:
            continue

        pts_2d = pm["pts_2d_m"]
        pts_3d = pm["pts_3d"]
        v = pts_2d[:, 1]
        v_min, v_max = float(v.min()), float(v.max())
        v_span = max(v_max - v_min, 0.04)
        s_down = (v_max - v) / v_span

        cap_ids = sorted(cap_targets.keys())
        cap_uv = pts_2d[cap_ids]
        cap_delta = np.array([
            (np.mean(cap_targets[vi], axis=0) - pts_3d[vi]) * float(blend_factor) for vi in cap_ids
        ], dtype=np.float64)

        s_arm_max = min(0.55, max(0.18, float(s_down[cap_ids].max())))
        fade_end = min(0.75, s_arm_max + 0.30)
        fade = _smoothstep(np.clip((fade_end - s_down) / max(fade_end - s_arm_max, 0.08), 0.0, 1.0))

        # Regularized inverse-distance interpolation in 2D pattern space prevents cap foldovers.
        diff_uv = pts_2d[:, None, :] - cap_uv[None, :, :]
        d2 = np.sum(diff_uv * diff_uv, axis=2)
        w = 1.0 / (d2 + 1.6e-4)  # (12.6 mm)^2 smoothing kernel
        w /= np.maximum(np.sum(w, axis=1, keepdims=True), 1e-12)
        delta_all = w @ cap_delta
        pm["pts_3d"] = pts_3d + fade[:, None] * delta_all
        aligned += 1
    return aligned
