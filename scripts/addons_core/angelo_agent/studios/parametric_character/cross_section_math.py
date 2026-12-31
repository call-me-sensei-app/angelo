# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy millimeter cross-section extractor, anatomical profile fitter & body_fat expander."""

import math

_BODY_FAT_BOUNDS = {
    "chest_scale": (0.60, 1.50),
    "waist_scale": (0.60, 1.50),
    "hip_scale": (0.60, 1.50),
    "torso_depth": (0.65, 1.45),
    "arm_thickness": (0.60, 1.50),
    "thigh_scale": (0.60, 1.50),
    "calf_scale": (0.60, 1.50),
    "neck_thickness": (0.65, 1.45),
}


def expand_body_fat_controls(params):
    """Map unified ``body_fat`` (-1..1) onto soft-tissue scales respecting per-control schema bounds."""
    out = dict(params or {})
    fat = float(out.get("body_fat") or 0.0)
    if abs(fat) < 1e-6:
        return out
    fat = max(-1.0, min(1.0, fat))
    mults = {
        "chest_scale": 1.0 + 0.16 * fat,
        "waist_scale": 1.0 + 0.24 * fat,
        "hip_scale": 1.0 + 0.20 * fat,
        "torso_depth": 1.0 + 0.22 * fat,
        "arm_thickness": 1.0 + 0.18 * fat,
        "thigh_scale": 1.0 + 0.22 * fat,
        "calf_scale": 1.0 + 0.14 * fat,
        "neck_thickness": 1.0 + 0.09 * fat,
    }
    for k, m in mults.items():
        lo, hi = _BODY_FAT_BOUNDS[k]
        base = float(out.get(k, 1.0))
        out[k] = max(lo, min(hi, base * m))
    return out


def _facing_basis(facing_axis):
    """Return right-handed horizontal basis ``(lat_vec, fwd_vec)`` for ``facing_axis``."""
    ax = str(facing_axis or "-Y").strip().upper()
    if ax == "+Y":
        return (-1.0, 0.0), (0.0, 1.0)
    if ax == "+X":
        return (0.0, 1.0), (1.0, 0.0)
    if ax == "-X":
        return (0.0, -1.0), (-1.0, 0.0)
    return (1.0, 0.0), (0.0, -1.0)


def _to_canonical(v, facing_axis="-Y"):
    import numpy as np

    lat_v, fwd_v = _facing_basis(facing_axis)
    out = np.empty_like(v, dtype=np.float64)
    out[:, 0] = v[:, 0] * lat_v[0] + v[:, 1] * lat_v[1]
    out[:, 1] = -(v[:, 0] * fwd_v[0] + v[:, 1] * fwd_v[1])  # -Y forward convention
    out[:, 2] = v[:, 2]
    return out


def _from_canonical(vc, facing_axis="-Y"):
    import numpy as np

    lat_v, fwd_v = _facing_basis(facing_axis)
    out = np.empty_like(vc, dtype=np.float64)
    fwd = -vc[:, 1]
    out[:, 0] = vc[:, 0] * lat_v[0] + fwd * fwd_v[0]
    out[:, 1] = vc[:, 0] * lat_v[1] + fwd * fwd_v[1]
    out[:, 2] = vc[:, 2]
    return out


def _split_x_clusters(pts, gap_thresh):
    """Split horizontal slice points along X wherever adjacent sorted X differs by ``> gap_thresh``."""
    import numpy as np

    if len(pts) < 3:
        return [pts] if len(pts) else []
    order = np.argsort(pts[:, 0])
    spts = pts[order]
    diffs = np.diff(spts[:, 0])
    splits = np.flatnonzero(diffs > gap_thresh) + 1
    return list(np.split(spts, splits))


def _torso_core_and_arms(band, cx_glob, h):
    """Separate torso cluster from left/right arm clusters via X-gap detection (no hip clipping)."""
    import numpy as np

    gap_thresh = max(0.025 * h, 0.012)
    clusters = _split_x_clusters(band, gap_thresh)
    if len(clusters) == 1:
        # Single continuous slice (e.g., wide hips or shoulders): keep entire torso intact.
        return clusters[0], np.empty((0, 3), dtype=np.float64), np.empty((0, 3), dtype=np.float64)
    # Central cluster is the one closest to cx_glob.
    centers = [float(0.5 * (c[:, 0].min() + c[:, 0].max())) for c in clusters]
    core_i = min(range(len(clusters)), key=lambda i: abs(centers[i] - cx_glob))
    core = clusters[core_i]
    arm_l_parts = [c for i, c in enumerate(clusters) if i != core_i and centers[i] > cx_glob]
    arm_r_parts = [c for i, c in enumerate(clusters) if i != core_i and centers[i] < cx_glob]
    arm_l = np.vstack(arm_l_parts) if arm_l_parts else np.empty((0, 3), dtype=np.float64)
    arm_r = np.vstack(arm_r_parts) if arm_r_parts else np.empty((0, 3), dtype=np.float64)
    return core, arm_l, arm_r


def _slice_tris_at_z(vc, tris, z_target):
    """Intersect triangles with plane ``z = z_target`` to yield exact horizontal contour points."""
    import numpy as np

    tz = vc[tris, 2]
    lo = tz.min(axis=1)
    hi = tz.max(axis=1)
    hit = np.flatnonzero((lo <= z_target) & (hi >= z_target) & ((hi - lo) > 1e-12))
    if len(hit) == 0:
        return np.empty((0, 3), dtype=np.float64)
    t_hit = tris[hit]
    pts = []
    for e_a, e_b in ((0, 1), (1, 2), (2, 0)):
        pa = vc[t_hit[:, e_a]]
        pb = vc[t_hit[:, e_b]]
        za, zb = pa[:, 2], pb[:, 2]
        cross = ((za <= z_target) & (zb > z_target)) | ((zb <= z_target) & (za > z_target))
        if np.any(cross):
            pa_c, pb_c = pa[cross], pb[cross]
            t_param = (z_target - pa_c[:, 2]) / (pb_c[:, 2] - pa_c[:, 2])
            pts.append(pa_c + (pb_c - pa_c) * t_param[:, None])
    return np.vstack(pts) if pts else np.empty((0, 3), dtype=np.float64)


def _detect_anatomical_splits(vc, z_min, h, cx_glob):
    """Estimate ``(crotch_zr, neck_zr, head_zr)`` dynamically from silhouette width profile."""
    import numpy as np

    zr_v = np.clip((vc[:, 2] - z_min) / h, 0.0, 1.0)
    # Detect neck narrowest band in upper third [0.68..0.90] (handles both realistic 0.85 and Chibi 0.72).
    best_neck_zr = 0.835
    best_w = float("inf")
    for k in range(22):
        zr = 0.68 + k * 0.01
        b = vc[(zr_v >= zr - 0.012) & (zr_v <= zr + 0.012)]
        if len(b) >= 4:
            core, _, _ = _torso_core_and_arms(b, cx_glob, h)
            w = float(np.ptp(core[:, 0])) if len(core) >= 3 else float(np.ptp(b[:, 0]))
            if w < best_w:
                best_w, best_neck_zr = w, zr
    neck_lo = max(0.64, min(0.84, best_neck_zr - 0.018))
    head_lo = max(neck_lo + 0.03, min(0.90, best_neck_zr + 0.025))
    # Detect crotch split where two symmetric leg clusters first appear below 0.54.
    crotch_zr = 0.48
    for k in range(28, 54):
        zr = k * 0.01
        b = vc[(zr_v >= zr - 0.015) & (zr_v <= zr + 0.015)]
        if len(b) < 6:
            continue
        clusters = [c for c in _split_x_clusters(b, max(0.012 * h, 0.008)) if len(c) >= 3]
        inner = [c for c in clusters if abs(float(np.median(c[:, 0])) - cx_glob) < 0.22 * h]
        if len(inner) >= 2:
            crotch_zr = max(crotch_zr, zr + 0.015)
    return min(crotch_zr, neck_lo - 0.15), neck_lo, head_lo


def _row_dict(zr, pts, cx_glob, cy_glob, zone):
    import numpy as np

    w_mm = float(np.ptp(pts[:, 0]) * 1000.0)
    d_mm = float(np.ptp(pts[:, 1]) * 1000.0)
    if w_mm < 3.0 or d_mm < 3.0:
        return None
    return {
        "z_ratio": round(float(zr), 4),
        "width_mm": round(w_mm, 2),
        "depth_mm": round(d_mm, 2),
        "center_x_mm": round(float(0.5 * (pts[:, 0].min() + pts[:, 0].max()) - cx_glob) * 1000.0, 2),
        "center_y_mm": round(float(0.5 * (pts[:, 1].min() + pts[:, 1].max()) - cy_glob) * 1000.0, 2),
        "zone": zone,
    }


def extract_cross_section_table_mm(verts, tris=None, *, n_rings=48, facing_axis="-Y"):
    """Extract millimeter cross-section rows across HEAD/NECK/TORSO/ARM_L/ARM_R/LEG_L/LEG_R."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    if len(v) < 8:
        return []
    vc = _to_canonical(v, facing_axis)
    tr = np.asarray(tris, dtype=np.int32).reshape(-1, 3) if tris is not None and len(tris) > 0 else None
    z_min, z_max = float(vc[:, 2].min()), float(vc[:, 2].max())
    h = max(z_max - z_min, 1e-4)
    cx_glob = float(0.5 * (vc[:, 0].min() + vc[:, 0].max()))
    cy_glob = float(0.5 * (vc[:, 1].min() + vc[:, 1].max()))
    n_r = max(12, min(128, int(n_rings or 48)))
    band_half = max(0.55 * h / float(n_r), 0.008 * h)
    crotch_zr, neck_lo, head_lo = _detect_anatomical_splits(vc, z_min, h, cx_glob)

    rows = []
    for i in range(n_r):
        zr = (i + 0.5) / float(n_r)
        z_t = z_min + zr * h
        band = _slice_tris_at_z(vc, tr, z_t) if tr is not None else np.empty((0, 3), dtype=np.float64)
        if len(band) < 3:
            band = vc[np.abs(vc[:, 2] - z_t) <= band_half]
        if len(band) < 3:
            continue
        if zr >= head_lo:
            r = _row_dict(zr, band, cx_glob, cy_glob, "HEAD")
            if r:
                rows.append(r)
        elif zr >= neck_lo:
            r = _row_dict(zr, band, cx_glob, cy_glob, "NECK")
            if r:
                rows.append(r)
        elif zr >= crotch_zr:
            core, arm_l, arm_r = _torso_core_and_arms(band, cx_glob, h)
            for z_lbl, sub in (("TORSO", core), ("ARM_L", arm_l), ("ARM_R", arm_r)):
                if len(sub) >= 3:
                    r = _row_dict(zr, sub, cx_glob, cy_glob, z_lbl)
                    if r:
                        rows.append(r)
        else:
            clusters = [c for c in _split_x_clusters(band, max(0.015 * h, 0.008)) if len(c) >= 3]
            # Keep inner leg clusters (filter hanging A-pose hands outside leg corridor).
            leg_lim = 0.24 * h
            left_c = [c for c in clusters if 0.0 <= float(np.median(c[:, 0])) - cx_glob <= leg_lim]
            right_c = [c for c in clusters if -leg_lim <= float(np.median(c[:, 0])) - cx_glob < 0.0]
            left_p = np.vstack(left_c) if left_c else band[(band[:, 0] >= cx_glob) & (band[:, 0] <= cx_glob + leg_lim)]
            right_p = np.vstack(right_c) if right_c else band[(band[:, 0] < cx_glob) & (band[:, 0] >= cx_glob - leg_lim)]
            emitted = False
            for z_lbl, sub in (("LEG_L", left_p), ("LEG_R", right_p)):
                if len(sub) >= 3:
                    r = _row_dict(zr, sub, cx_glob, cy_glob, z_lbl)
                    if r:
                        rows.append(r)
                        emitted = True
            if not emitted:
                r = _row_dict(zr, band, cx_glob, cy_glob, "TORSO")
                if r:
                    rows.append(r)
    return rows


def _zone_vertex_indices(vc, z_min, h, cx_glob, crotch_zr, neck_lo, head_lo):
    """Pre-freeze anatomical zone vertex indices from rest geometry (aligned with extractor)."""
    import numpy as np

    zr_v = np.clip((vc[:, 2] - z_min) / h, 0.0, 1.0)
    dx = vc[:, 0] - cx_glob
    torso_mask = np.zeros(len(vc), dtype=bool)
    arm_l_mask = np.zeros(len(vc), dtype=bool)
    arm_r_mask = np.zeros(len(vc), dtype=bool)
    # Classify torso vs arms per horizontal slab using the same X-gap detector as extraction.
    n_slabs = 20
    for s in range(n_slabs):
        z0 = crotch_zr + (neck_lo - crotch_zr) * (s / float(n_slabs))
        z1 = crotch_zr + (neck_lo - crotch_zr) * ((s + 1) / float(n_slabs)) + 1e-6
        s_idx = np.flatnonzero((zr_v >= z0) & (zr_v < z1))
        if len(s_idx) < 3:
            continue
        core, arm_l, arm_r = _torso_core_and_arms(vc[s_idx], cx_glob, h)
        if len(arm_l) > 0:
            x_min_l = float(arm_l[:, 0].min()) - 1e-6
            arm_l_mask[s_idx[vc[s_idx, 0] >= x_min_l]] = True
        if len(arm_r) > 0:
            x_max_r = float(arm_r[:, 0].max()) + 1e-6
            arm_r_mask[s_idx[vc[s_idx, 0] <= x_max_r]] = True
        torso_mask[s_idx] = ~(arm_l_mask[s_idx] | arm_r_mask[s_idx])

    leg_lim = 0.24 * h
    return {
        "HEAD": np.flatnonzero(zr_v >= head_lo),
        "NECK": np.flatnonzero((zr_v >= neck_lo) & (zr_v < head_lo)),
        "TORSO": np.flatnonzero(torso_mask),
        "ARM_L": np.flatnonzero(arm_l_mask),
        "ARM_R": np.flatnonzero(arm_r_mask),
        "LEG_L": np.flatnonzero((zr_v < crotch_zr) & (dx >= 0.0) & (dx <= leg_lim)),
        "LEG_R": np.flatnonzero((zr_v < crotch_zr) & (dx < 0.0) & (dx >= -leg_lim)),
    }


def fit_cross_section_table_mm(verts, table_rows, *, symmetry_x=True, iterations=5, facing_axis="-Y"):
    """Fit ``verts`` ``(N, 3)`` to millimeter ``table_rows`` honoring width, depth, centers & symmetry."""
    import numpy as np

    v0 = np.asarray(verts, dtype=np.float64)
    if len(v0) < 8 or not table_rows:
        return v0.copy(), {
            "rows_used": 0,
            "rows_unavailable": len(table_rows or ()),
            "cross_section_rmse_mm": None,
            "cross_section_max_err_mm": None,
        }

    vc = _to_canonical(v0, facing_axis)
    vc_rest = vc.copy()
    z_min, z_max = float(vc[:, 2].min()), float(vc[:, 2].max())
    h = max(z_max - z_min, 1e-4)
    cx_glob = float(0.5 * (vc[:, 0].min() + vc[:, 0].max()))
    cy_glob = float(0.5 * (vc[:, 1].min() + vc[:, 1].max()))
    zr_v = np.clip((vc[:, 2] - z_min) / h, 0.0, 1.0)
    crotch_zr, neck_lo, head_lo = _detect_anatomical_splits(vc, z_min, h, cx_glob)
    zone_indices = _zone_vertex_indices(vc, z_min, h, cx_glob, crotch_zr, neck_lo, head_lo)

    # Normalize & optionally symmetrize requested rows across L/R pairs.
    norm_rows = [dict(r, zone=str(r.get("zone") or "TORSO").upper()) for r in table_rows]
    if symmetry_x:
        by_key = {(r["zone"], round(float(r["z_ratio"]), 3)): r for r in norm_rows}
        for z_l, z_r in (("LEG_L", "LEG_R"), ("ARM_L", "ARM_R")):
            for (zk, zrk), rl in list(by_key.items()):
                if zk == z_l and (z_r, zrk) in by_key:
                    rr = by_key[(z_r, zrk)]
                    avg_w = 0.5 * (float(rl["width_mm"]) + float(rr["width_mm"]))
                    avg_d = 0.5 * (float(rl["depth_mm"]) + float(rr["depth_mm"]))
                    rl["width_mm"] = rr["width_mm"] = avg_w
                    rl["depth_mm"] = rr["depth_mm"] = avg_d

    by_zone = {}
    for r in norm_rows:
        by_zone.setdefault(r["zone"], []).append(r)

    n_distinct_z = max(12, len({round(float(r["z_ratio"]), 3) for r in norm_rows}))
    band_r = max(0.55 / float(n_distinct_z), 0.012)

    used_keys = set()
    for _it in range(max(1, min(8, int(iterations or 5)))):
        for z_key, rows in by_zone.items():
            z_idx = zone_indices.get(z_key)
            if z_idx is None or len(z_idx) < 4:
                continue
            rows_sorted = sorted(rows, key=lambda r: float(r["z_ratio"]))
            dz_span = max(0.05, float(rows_sorted[-1]["z_ratio"]) - float(rows_sorted[0]["z_ratio"]))
            sigma = max(0.012, 0.72 * dz_span / max(float(len(rows_sorted) - 1), 1.0))
            sx_acc = np.zeros(len(z_idx), dtype=np.float64)
            sy_acc = np.zeros(len(z_idx), dtype=np.float64)
            dx_acc = np.zeros(len(z_idx), dtype=np.float64)
            dy_acc = np.zeros(len(z_idx), dtype=np.float64)
            cx_acc = np.zeros(len(z_idx), dtype=np.float64)
            cy_acc = np.zeros(len(z_idx), dtype=np.float64)
            w_acc = np.zeros(len(z_idx), dtype=np.float64)
            zv_sub, cur_sub = zr_v[z_idx], vc[z_idx]

            for ri, r in enumerate(rows_sorted):
                zr_t = float(r["z_ratio"])
                in_b = np.abs(zv_sub - zr_t) <= band_r
                if np.count_nonzero(in_b) < 3:
                    continue
                used_keys.add((z_key, ri))
                b_pts = cur_sub[in_b]
                cur_w = max(float(np.ptp(b_pts[:, 0])), 1e-4)
                cur_d = max(float(np.ptp(b_pts[:, 1])), 1e-4)
                cur_cx = 0.5 * (float(b_pts[:, 0].min()) + float(b_pts[:, 0].max()))
                cur_cy = 0.5 * (float(b_pts[:, 1].min()) + float(b_pts[:, 1].max()))
                rx = float(np.clip((float(r["width_mm"]) / 1000.0) / cur_w, 0.60, 1.65))
                ry = float(np.clip((float(r["depth_mm"]) / 1000.0) / cur_d, 0.60, 1.65))
                # Apply center_x_mm / center_y_mm targets when supplied (respecting symmetry_x on midline).
                req_cx = r.get("center_x_mm")
                req_cy = r.get("center_y_mm")
                if req_cx is not None and not (symmetry_x and z_key in ("HEAD", "NECK", "TORSO")):
                    tx = cx_glob + float(req_cx) / 1000.0 - cur_cx
                else:
                    tx = 0.0
                ty = (cy_glob + float(req_cy) / 1000.0 - cur_cy) if req_cy is not None else 0.0
                gw = np.exp(-0.5 * ((zv_sub - zr_t) / sigma) ** 2)
                sx_acc += gw * rx
                sy_acc += gw * ry
                dx_acc += gw * tx
                dy_acc += gw * ty
                cx_acc += gw * cur_cx
                cy_acc += gw * cur_cy
                w_acc += gw

            ok = w_acc > 1e-4
            if not np.any(ok):
                continue
            blend = np.clip(w_acc[ok] / (w_acc[ok] + 0.06), 0.0, 1.0)
            sx = 1.0 + blend * ((sx_acc[ok] / w_acc[ok]) - 1.0)
            sy = 1.0 + blend * ((sy_acc[ok] / w_acc[ok]) - 1.0)
            dx_c = blend * (dx_acc[ok] / w_acc[ok])
            dy_c = blend * (dy_acc[ok] / w_acc[ok])
            cx_loc = cx_acc[ok] / w_acc[ok]
            cy_loc = cy_acc[ok] / w_acc[ok]
            idx_ok = z_idx[ok]
            nx = cx_loc + (vc[idx_ok, 0] - cx_loc) * sx + dx_c
            ny = cy_loc + (vc[idx_ok, 1] - cy_loc) * sy + dy_c
            # Cap cumulative lateral/sagittal excursion relative to rest to prevent multi-iter runaway.
            max_ex = 0.35 * h
            vc[idx_ok, 0] = np.clip(nx, vc_rest[idx_ok, 0] - max_ex, vc_rest[idx_ok, 0] + max_ex)
            vc[idx_ok, 1] = np.clip(ny, vc_rest[idx_ok, 1] - max_ex, vc_rest[idx_ok, 1] + max_ex)

    # Independent post-fit measurement of width, depth, and requested center residuals.
    errs_mm = []
    for z_key, rows in by_zone.items():
        z_idx = zone_indices.get(z_key)
        if z_idx is None or len(z_idx) < 4:
            continue
        zv_sub, cur_sub = zr_v[z_idx], vc[z_idx]
        for r in rows:
            in_b = np.abs(zv_sub - float(r["z_ratio"])) <= band_r
            if np.count_nonzero(in_b) < 3:
                continue
            b_pts = cur_sub[in_b]
            errs_mm.append(abs(float(np.ptp(b_pts[:, 0]) * 1000.0) - float(r["width_mm"])))
            errs_mm.append(abs(float(np.ptp(b_pts[:, 1]) * 1000.0) - float(r["depth_mm"])))
            if r.get("center_x_mm") is not None and not (symmetry_x and z_key in ("HEAD", "NECK", "TORSO")):
                c_x_mm = (0.5 * (float(b_pts[:, 0].min()) + float(b_pts[:, 0].max())) - cx_glob) * 1000.0
                errs_mm.append(abs(c_x_mm - float(r["center_x_mm"])))
            if r.get("center_y_mm") is not None:
                c_y_mm = (0.5 * (float(b_pts[:, 1].min()) + float(b_pts[:, 1].max())) - cy_glob) * 1000.0
                errs_mm.append(abs(c_y_mm - float(r["center_y_mm"])))

    rows_used = len(used_keys)
    rows_unavail = max(0, len(norm_rows) - rows_used)
    rmse = round(math.sqrt(sum(e * e for e in errs_mm) / len(errs_mm)), 3) if errs_mm else None
    max_e = round(max(errs_mm), 3) if errs_mm else None
    return _from_canonical(vc, facing_axis), {
        "rows_used": int(rows_used),
        "rows_unavailable": int(rows_unavail),
        "cross_section_rmse_mm": rmse,
        "cross_section_max_err_mm": max_e,
    }


def transfer_displacement_knn(src_old, src_new, query_pts, k=8):
    """Smooth IDW-weighted displacement transfer from deformed body vertices to garment/bone points."""
    import numpy as np

    so = np.asarray(src_old, dtype=np.float64)
    delta = np.asarray(src_new, dtype=np.float64) - so
    qp = np.asarray(query_pts, dtype=np.float64)
    if len(so) == 0 or len(qp) == 0:
        return qp.copy()
    stride = max(1, len(so) // 2400)
    so_s, d_s = so[::stride], delta[::stride]
    kk = min(max(1, int(k)), len(so_s))
    out = np.empty_like(qp)
    for start in range(0, len(qp), 512):
        q_c = qp[start:start + 512]
        diff = q_c[:, None, :] - so_s[None, :, :]
        dist2 = np.sum(diff * diff, axis=2)
        if kk < len(so_s):
            idx = np.argpartition(dist2, kk - 1, axis=1)[:, :kk]
            d2_k = np.take_along_axis(dist2, idx, axis=1)
        else:
            idx = np.broadcast_to(np.arange(len(so_s)), (len(q_c), len(so_s)))
            d2_k = dist2
        w = 1.0 / (d2_k + 1e-6)
        w /= np.sum(w, axis=1, keepdims=True)
        out[start:start + 512] = q_c + np.sum(d_s[idx] * w[:, :, None], axis=1)
    return out
