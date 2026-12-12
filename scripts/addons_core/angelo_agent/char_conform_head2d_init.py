# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Head 2D ROI initialization: 4-part segmentation, injective smooth retarget, 3D jaw floor, 2D->3D ears & smooth face relief."""

import math
import numpy as np

from . import char_conform_ear3d as ear3d, char_conform_face3d as face3d, char_conform_head2d_eyes as eyes
from . import char_conform_head2d_feat as features


def _smoothstep(x, e0, e1):
    t = np.clip((x - e0) / np.maximum(e1 - e0, 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def vertex_normals(v, t):
    fn = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
    vn = np.zeros_like(v)
    for k in range(3):
        np.add.at(vn, t[:, k], fn)
    nl = np.linalg.norm(vn, axis=1)
    vn[nl > 1e-12] /= nl[nl > 1e-12, None]
    vn[nl <= 1e-12] = (0.0, 0.0, 1.0)
    return vn, fn


def _laplacian_smooth_weighted(v, edges, w_vert, steps=8, lam=0.45, *, preserve_volume=True):
    """Smooth positions with Taubin steps or diffuse a displacement field with positive steps."""
    out = v.copy()
    if not len(edges) or float(np.max(w_vert)) <= 1e-6:
        return out
    u, w = edges[:, 0], edges[:, 1]; n = len(v); deg = np.zeros(n, dtype=np.float64)
    np.add.at(deg, u, 1.0); np.add.at(deg, w, 1.0)
    inv_d = np.where(deg > 0.0, 1.0 / np.maximum(deg, 1.0), 0.0)
    idx = np.flatnonzero((w_vert > 1e-4) & (deg > 0.0)); wv = w_vert[idx, None]
    for _ in range(steps):
        for sgn in ((lam, -lam * 0.96) if preserve_volume else (lam,)):
            acc = np.zeros_like(out); np.add.at(acc, u, out[w]); np.add.at(acc, w, out[u])
            out[idx] = out[idx] + (sgn * wv) * ((acc * inv_d[:, None])[idx] - out[idx])
    return out


def _diffuse_mask(mask, edges, n, steps=4):
    """Smoothly diffuse a boolean vertex mask over mesh edges into ``[0, 1]`` for seamless part blending."""
    w = mask.astype(np.float64)
    if not len(edges) or steps <= 0:
        return w
    u, v = edges[:, 0], edges[:, 1]; deg = np.zeros(n, dtype=np.float64)
    np.add.at(deg, u, 1.0); np.add.at(deg, v, 1.0)
    inv_d = np.where(deg > 0.0, 1.0 / np.maximum(deg, 1.0), 0.0)
    for _ in range(steps):
        acc = np.zeros(n, dtype=np.float64); np.add.at(acc, u, w[v]); np.add.at(acc, v, w[u])
        w = 0.5 * w + 0.5 * acc * inv_d
    return np.clip(w, 0.0, 1.0)


def segment_head_parts(v_cur, v_ear_ref, t, edges, s_side, s_front, pivot_x):
    """Partition source head submesh into ``src_ears, ear_mask, neck_mask, submental_mask, cran_mask, cav_mask``."""
    v = v_cur
    vr = v_ear_ref if (v_ear_ref is not None and len(v_ear_ref) == len(v)) else v
    n, z_top = len(v), float(v[:, 2].max())
    z_men = float(s_side["z_men"]) if s_side else (z_top - 0.22)
    z_cerv = float(s_side["z_cerv"]) if s_side else (z_men - 0.015)
    z_nape = float(s_side["z_nape"]) if s_side else z_cerv
    y_pog = float(s_side["y_pog"]) if s_side else float(np.percentile(v[:, 1], 3))
    y_cerv = float(s_side["y_cerv"]) if s_side else (y_pog + 0.04)
    y_nape = float(s_side["y_nape"]) if s_side else float(np.percentile(v[:, 1], 95))
    hh = max(z_top - z_men, 0.10)

    zr_top, xr_piv = float(vr[:, 2].max()), float(np.median(vr[:, 0]))
    hr_est = max(hh * max(float(np.ptp(vr[:, 2])), 0.05) / max(float(np.ptp(v[:, 2])), 0.05), 0.12)
    head_r = vr[:, 2] >= (zr_top - 1.05 * hr_est)
    vr_h = vr[head_r] if int(np.count_nonzero(head_r)) >= 24 else vr
    yr_f, yr_b = float(np.percentile(vr_h[:, 1], 2)), float(np.percentile(vr_h[:, 1], 98))
    lm_r = {"HEAD_TOP": np.array([xr_piv, 0.5 * (yr_f + yr_b), zr_top]),
            "CHIN": np.array([xr_piv, yr_f + 0.15 * (yr_b - yr_f), zr_top - hr_est]),
            "NOSE_TIP": np.array([xr_piv, yr_f, zr_top - 0.56 * hr_est])}
    src_ears = ear3d.detect_ear_envelopes(vr, t, lm_r)
    ear_mask = (src_ears.get("ear_mask_l", np.zeros(n, dtype=bool)) | src_ears.get("ear_mask_r", np.zeros(n, dtype=bool))) if isinstance(src_ears, dict) else np.zeros(n, dtype=bool)

    cav_mask, hm_c = np.zeros(n, dtype=bool), v[:, 2] >= (z_cerv - 0.05 * hh)
    if int(np.count_nonzero(hm_c)) >= 32:
        hi = np.flatnonzero(hm_c); rm = np.full(n, -1, dtype=np.int64); rm[hi] = np.arange(len(hi), dtype=np.int64)
        sub_t = rm[t[hm_c[t].all(axis=1)]]
        if len(sub_t) >= 16: cav_mask[hi] = face3d.classify_face_cavities(vr[hi], sub_t)

    # True 3D mandible+nape dividing surface: throat -> sub-ear gonion -> nape (gentle <=35deg anatomical slope)
    ear_z_bot = float(v[ear_mask, 2].min()) if np.any(ear_mask) else (z_cerv + 0.30 * hh)
    y_ear_c = float(np.median(v[ear_mask, 1])) if np.any(ear_mask) else (0.5 * (y_cerv + y_nape))
    z_gon = float(np.clip(ear_z_bot - 0.015 * hh, z_cerv + 0.14 * hh, z_cerv + 0.30 * hh))
    y_gon = float(np.clip(max(y_ear_c - 0.03 * hh, y_cerv + 0.14 * hh), y_cerv + 0.025, y_nape - 0.010))
    z_nape_cut = float(np.clip(z_nape, z_cerv + 0.10 * hh, min(z_cerv + 0.30 * hh, ear_z_bot + 0.02 * hh)))
    t_front_j = np.clip((v[:, 1] - y_cerv) / max(y_gon - y_cerv, 0.020), 0.0, 1.0)
    t_back_j = np.clip((v[:, 1] - y_gon) / max(y_nape - y_gon, 0.015), 0.0, 1.0)
    z_cut = np.where(v[:, 1] <= y_gon, z_cerv + (z_gon - z_cerv) * t_front_j, z_gon + (z_nape_cut - z_gon) * t_back_j)
    is_ant_chin = (v[:, 1] < y_cerv - 0.008) & (v[:, 2] >= min(z_men, z_cerv) - 0.025 * hh)
    neck_mask = (~ear_mask) & (~is_ant_chin) & (v[:, 2] < z_cut)

    vn_r, _ = vertex_normals(vr, t)
    z_jaw_line = z_men + (z_gon - z_men) * np.clip((v[:, 1] - y_pog) / max(y_gon - y_pog, 0.02), 0.0, 1.0)
    in_jaw_z = (v[:, 2] >= z_cut - 0.02 * hh) & (v[:, 2] <= z_jaw_line + 0.02 * hh) & (v[:, 1] <= y_gon + 0.03 * hh)
    submental_mask = (~ear_mask) & (~neck_mask) & (~cav_mask) & in_jaw_z & ((vn_r[:, 2] < -0.22) | ((vn_r[:, 2] < -0.06) & (v[:, 2] < z_jaw_line - 0.012 * hh)))
    if len(edges) and np.any(submental_mask):
        u, w = edges[:, 0], edges[:, 1]; nb_sub = np.zeros(n, dtype=np.int32)
        np.add.at(nb_sub, u, submental_mask[w].astype(np.int32)); np.add.at(nb_sub, w, submental_mask[u].astype(np.int32))
        submental_mask &= (nb_sub >= 2)
    return src_ears, ear_mask, neck_mask, submental_mask, (~ear_mask) & (~neck_mask) & (~submental_mask), cav_mask


def _monotonic_z_remap(z_vals, s_pts, t_pts, collar_lock):
    if len(s_pts) < 2:
        return z_vals.copy()
    pairs = sorted(zip(s_pts, t_pts), key=lambda p: p[0])
    ks, kt = [pairs[0][0]], [pairs[0][1]]
    for sz, tz in pairs[1:]:
        if sz > ks[-1] + 0.012 and tz > kt[-1] + 0.008:
            ks.append(sz); kt.append(tz)
    if len(ks) < 2:
        return z_vals.copy()
    ks_a, kt_a = np.asarray(ks, dtype=np.float64), np.asarray(kt, dtype=np.float64)
    # Sample on 128-point grid, enforce Jacobian bound dz'/dz in [0.68, 1.48], and C1-smooth (zero face pinches!)
    g_s = np.linspace(float(ks_a[0]), float(ks_a[-1]), 128)
    g_t = np.interp(g_s, ks_a, kt_a)
    ds = float(g_s[1] - g_s[0])
    if ds > 1e-9:
        for _ in range(2):
            g_t[1:-1] = 0.25 * g_t[:-2] + 0.50 * g_t[1:-1] + 0.25 * g_t[2:]
        dt = np.clip(np.diff(g_t), 0.58 * ds, 1.72 * ds)
        span_t = float(kt_a[-1] - kt_a[0])
        if float(np.sum(dt)) > 1e-9 and (0.58 * float(ks_a[-1] - ks_a[0]) <= span_t <= 1.72 * float(ks_a[-1] - ks_a[0])):
            dt *= span_t / float(np.sum(dt))
            dt = np.clip(dt, 0.55 * ds, 1.75 * ds)
        g_t = np.concatenate([[float(kt_a[0])], float(kt_a[0]) + np.cumsum(dt)])
    zm = np.interp(z_vals, g_s, g_t)
    hi, lo = z_vals > g_s[-1], z_vals < g_s[0]
    if np.any(hi): zm[hi] = g_t[-1] + (z_vals[hi] - g_s[-1])
    if np.any(lo): zm[lo] = g_t[0] + (z_vals[lo] - g_s[0])
    return collar_lock * z_vals + (1.0 - collar_lock) * zm


def _part_row_extents(pts, edges, part_mask, z_to_row, res):
    """Exact continuous horizontal slice bounds via mesh-edge interpolation (zero ring-aliasing on low-poly meshes!)."""
    xc, xhw, yf, yb = (np.full(res, np.nan) for _ in range(4))
    if not len(pts) or not np.any(part_mask):
        return xc, xhw, yf, yb
    rz = z_to_row(pts[:, 2])
    if len(edges):
        em = part_mask[edges[:, 0]] & part_mask[edges[:, 1]]
        if not np.any(em):
            em = part_mask[edges[:, 0]] | part_mask[edges[:, 1]]
        e_sub = edges[em]
    else:
        e_sub = np.empty((0, 2), dtype=np.int64)
    if len(e_sub):
        u, w = e_sub[:, 0], e_sub[:, 1]
        ru, rw = rz[u], rz[w]
        r_lo, r_hi = np.minimum(ru, rw), np.maximum(ru, rw)
        dr = rw - ru
        xu, xw, yu, yw = pts[u, 0], pts[w, 0], pts[u, 1], pts[w, 1]
        for r in range(res):
            hit = (r_lo <= float(r) + 0.5) & (r_hi >= float(r) - 0.5)
            if int(np.count_nonzero(hit)) >= 4:
                t = np.where(np.abs(dr[hit]) > 1e-6, np.clip((float(r) - ru[hit]) / np.where(np.abs(dr[hit]) > 1e-6, dr[hit], 1.0), 0.0, 1.0), 0.5)
                xs = xu[hit] + t * (xw[hit] - xu[hit])
                ys = yu[hit] + t * (yw[hit] - yu[hit])
                x0, x1 = float(np.percentile(xs, 1)), float(np.percentile(xs, 99))
                y0, y1 = float(np.percentile(ys, 1)), float(np.percentile(ys, 99))
                xc[r], xhw[r], yf[r], yb[r] = 0.5 * (x0 + x1), max(0.5 * (x1 - x0), 0.004), y0, y1
    else:
        sub = pts[part_mask]
        rows = np.clip(np.round(rz[part_mask]).astype(np.int64), 0, res - 1)
        for r in range(res):
            m = np.abs(rows - r) <= 4
            if int(np.count_nonzero(m)) >= 4:
                s = sub[m]
                x0, x1 = float(np.percentile(s[:, 0], 1)), float(np.percentile(s[:, 0], 99))
                y0, y1 = float(np.percentile(s[:, 1], 1)), float(np.percentile(s[:, 1], 99))
                xc[r], xhw[r], yf[r], yb[r] = 0.5 * (x0 + x1), max(0.5 * (x1 - x0), 0.004), y0, y1
    idx = np.arange(res)
    for arr in (xc, xhw, yf, yb):
        ok = np.isfinite(arr)
        if np.any(ok):
            arr[:] = np.interp(idx, idx[ok], arr[ok])
            for _ in range(2):
                arr[1:-1] = 0.25 * arr[:-2] + 0.50 * arr[1:-1] + 0.25 * arr[2:]
    return xc, xhw, yf, yb


def compute_smooth_part_targets(
    v_in, t_side, t_front, s_side, s_front, edges,
    ear_mask, neck_mask, submental_mask, cran_mask, cav_mask,
    center_h, half_ext_h, res_h, pivot_x, collar_lock,
):
    """Compute strictly injective (fold-free) smooth 3D targets: cranium+V-jaw, slender neck, and lifted 3D jaw floor."""
    n = len(v_in)
    w_px = (2.0 * float(half_ext_h)) / float(max(1, res_h - 1))
    z_to_row = lambda z: (z - float(center_h[2]) + float(half_ext_h)) / w_px
    px_y = lambda c: float(center_h[1]) - (float(c) * w_px - float(half_ext_h))
    px_z = lambda r: float(center_h[2]) + (float(r) * w_px - float(half_ext_h))

    # 1. Monotone height maps for the skull and the face.
    v_z = v_in.copy()
    skull_z = None
    # A free neck cut may be above the target chin. Only a real lock anchors it.
    z_col = float(v_in[collar_lock >= 0.9, 2].max()) if np.any(collar_lock >= 0.9) else -np.inf
    s_z, t_z = ([z_col], [z_col]) if np.isfinite(z_col) else ([], [])
    if s_side is not None and t_side is not None:
        for ky in ("z_men", "z_nose", "z_crown"):
            if ky in s_side and ky in t_side and s_side[ky] > z_col + 0.008 and t_side[ky] > z_col + 0.008:
                s_z.append(float(s_side[ky])); t_z.append(float(t_side[ky]))
        hh_t = max(float(t_side["z_crown"]) - float(t_side["z_men"]), 0.10)
        s_nose_z = float(s_side["z_nose"])
        eye_rim = eyes.eye_rims(v_in, edges, cav_mask, ear_mask, s_side, pivot_x)
        if int(np.count_nonzero(eye_rim)) >= 12:
            e_pts = v_in[eye_rim]
            s_eye_z = 0.5 * (float(np.percentile(e_pts[:, 2], 5)) + float(np.percentile(e_pts[:, 2], 95)))
            t_eye_z = eyes.height_anchor(t_front, t_side)
            if t_eye_z is not None and s_eye_z > s_nose_z + 0.012 and t_eye_z > float(t_side["z_nose"]) + 0.04 * hh_t:
                if t_front and not t_front.get("ear_info"):
                    skull_z = _monotonic_z_remap(v_in[:, 2], s_z, t_z, collar_lock)
                s_z.append(s_eye_z); t_z.append(t_eye_z)
    elif s_front is not None and t_front is not None:
        s_z.extend([px_z(s_front["ry_chin"]), px_z(s_front["ry_crown"])])
        t_z.extend([px_z(t_front["ry_chin"]), px_z(t_front["ry_crown"])])
    v_z[:, 2] = _monotonic_z_remap(v_in[:, 2], s_z, t_z, collar_lock)
    if skull_z is not None:
        # Without an ear target, taper eye motion behind the sockets.
        depth = v_in[:, 1] - float(np.max(e_pts[:, 1]))
        v_z[:, 2] += (skull_z - v_z[:, 2]) * _smoothstep(depth, 0, 0.30 * s_side["hh_m"])

    # 2. Target per-row CRANIUM+V-JAW width & FULL smooth skull side depth
    x_mid_t = float(t_front["x_mid_w"]) if t_front is not None else float(pivot_x)
    t_cran_hw, jaw_curve_xz = None, None
    if t_front is not None:
        hw_c = t_front["hw_cran"].copy() * w_px
        r_ch, r_cr, r_jt = int(t_front["ry_chin"]), int(t_front["ry_crown"]), int(t_front["r_jaw_top"])
        head_max_hw = max(float(np.max(hw_c[r_ch:r_cr + 1])), 0.04)
        min_tip_hw = max(0.006, 0.09 * head_max_hw)
        if t_front.get("front_jaw_conf", 0.0) >= 1.8 and t_front.get("jaw_hw_px"):
            for ry_j, jw_px in t_front["jaw_hw_px"].items():
                if 0 <= ry_j < res_h:
                    b = float(np.clip((r_jt - ry_j) / 6.0, 0.0, 1.0))
                    hw_c[ry_j] = (1.0 - b) * hw_c[ry_j] + b * max(float(jw_px) * w_px, min_tip_hw)
            if r_ch > 0:
                hw_c[:r_ch] = hw_c[r_ch]
            r_jrows = np.arange(r_ch, min(res_h, r_jt + 1), dtype=np.int64)
            if len(r_jrows) >= 4:
                x_j = np.maximum.accumulate(np.array([float(hw_c[r]) for r in r_jrows], dtype=np.float64))
                z_j = np.array([px_z(r) for r in r_jrows], dtype=np.float64)
                keep_x = np.concatenate([[True], np.diff(x_j) > 1e-4])
                if int(np.count_nonzero(keep_x)) >= 3:
                    jaw_curve_xz = (x_j[keep_x], z_j[keep_x], float(px_z(r_jt)))
        for _ in range(2):
            hw_c[1:-1] = 0.25 * hw_c[:-2] + 0.50 * hw_c[1:-1] + 0.25 * hw_c[2:]
        t_cran_hw = np.maximum(hw_c, min_tip_hw)
    t_ant_y = np.array([px_y(c) for c in t_side["ant"]], dtype=np.float64) if t_side is not None else None
    t_post_y = np.array([px_y(c) for c in t_side["post"]], dtype=np.float64) if t_side is not None else None
    rows_g = np.arange(res_h, dtype=np.float64)
    r_all = np.clip(z_to_row(v_z[:, 2]), 0.0, float(res_h - 1))

    # 3. Precompute NECK smooth cylindrical extents & receding anterior target ``na_y`` FIRST so CRANIUM matches Y at seam!
    w_n_sm = _diffuse_mask(neck_mask, edges, n, steps=4)
    w_ear_sm = _diffuse_mask(ear_mask, edges, n, steps=3)
    v_neck, s_nyf, na_y = v_z.copy(), None, None
    if np.any(neck_mask):
        s_nxc, s_nxhw, s_nyf, s_nyb = _part_row_extents(v_z, edges, neck_mask, z_to_row, res_h)
        r_cv_s = int(np.clip(round(z_to_row(float(s_side["z_cerv"]))), 2, res_h - 2)) if s_side is not None else int(res_h * 0.35)
        r_sh = max(1, r_cv_s - 2)
        s_nxhw[r_sh:] = np.maximum(s_nxhw[r_sh:], s_nxhw[r_sh])
        s_nyf[r_sh:] = np.minimum(s_nyf[r_sh:], s_nyf[r_sh])
        s_nyb[r_sh:] = np.maximum(s_nyb[r_sh:], s_nyb[r_sh])
        if t_front is not None:
            nw_t = features.neck_half_widths(t_front) * w_px
            sx = np.clip(np.maximum(np.interp(r_all, rows_g, nw_t), 0.012) / np.maximum(np.interp(r_all, rows_g, s_nxhw), 0.012), 0.50, 1.45)
            v_neck[:, 0] = x_mid_t + (v_z[:, 0] - np.interp(r_all, rows_g, s_nxc)) * sx
        if t_ant_y is not None and t_post_y is not None:
            na_y, np_y = t_ant_y.copy(), t_post_y.copy()
            r_cerv, r_nape = int(t_side["ry_cerv"]), int(t_side["ry_nape"])
            y_cv, y_gn = float(t_side["y_cerv"]), float(t_side["y_gonion"])
            r_gn = int(np.clip(round(z_to_row(float(t_side["z_gonion"]))), r_cerv + 4, res_h - 1))
            for rr_n in range(r_cerv, res_h):
                tn = float(np.clip((rr_n - r_cerv) / float(max(r_gn - r_cerv, 1)), 0.0, 1.0))
                na_y[rr_n] = y_cv + (max(y_gn, y_cv) - y_cv) * (0.45 * tn)
            if r_nape < res_h: np_y[r_nape:] = t_post_y[r_nape]
            for _ in range(3):
                na_y[1:-1] = 0.25 * na_y[:-2] + 0.50 * na_y[1:-1] + 0.25 * na_y[2:]
                np_y[1:-1] = 0.25 * np_y[:-2] + 0.50 * np_y[1:-1] + 0.25 * np_y[2:]
            yf_t, yb_t = np.interp(r_all, rows_g, na_y), np.interp(r_all, rows_g, np_y)
            yf_s, yb_s = np.interp(r_all, rows_g, s_nyf), np.interp(r_all, rows_g, s_nyb)
            sy = np.clip(np.maximum(yb_t - yf_t, 0.030) / np.maximum(yb_s - yf_s, 0.030), 0.55, 1.45)
            v_neck[:, 1] = 0.5 * (yf_t + yb_t) + (v_z[:, 1] - 0.5 * (yf_s + yb_s)) * sy

    # 4. CRANIUM_FACE smooth injective X & 3-point Y mapping (measure s_yf/s_yb on FULL ~ear head+neck so s_yb NEVER cliffs at z_nape!)
    v_cran = v_z.copy()
    if np.any(cran_mask):
        s_xc, s_xhw, _, _ = _part_row_extents(v_z, edges, (cran_mask | submental_mask) & (~cav_mask), z_to_row, res_h)
        _, _, s_yf, s_yb = _part_row_extents(v_z, edges, (~ear_mask) & (~cav_mask), z_to_row, res_h)
        if t_cran_hw is not None:
            if jaw_curve_xz is not None and t_side is not None:
                xj_t, zj_t, z_jt_t = jaw_curve_xz
                hh_t = max(float(t_side["z_crown"]) - float(t_side["z_men"]), 0.10)
                yc_t, yg_t = float(t_side["y_cerv"]), float(t_side["y_gonion"])
                r_ch_s, r_jt_s = int(t_front["ry_chin"]), int(t_front["r_jaw_top"])
                r_sr = np.arange(r_ch_s, min(res_h, r_jt_s + 1), dtype=np.int64)
                if len(r_sr) >= 4:
                    xs_j = np.maximum.accumulate(s_xhw[r_sr])
                    zs_j = np.array([px_z(r) for r in r_sr], dtype=np.float64)
                    ks = np.concatenate([[True], np.diff(xs_j) > 1e-4])
                    if int(np.count_nonzero(ks)) >= 3:
                        hw_jt = max(float(t_cran_hw[r_jt_s]), 0.025)
                        sc_uj = float(np.clip(hw_jt / max(float(s_xhw[r_jt_s]), 0.015), 0.50, 1.50))
                        ax_t = np.abs(v_z[:, 0] - np.interp(r_all, rows_g, s_xc)) * sc_uj
                        z_t_b, z_s_b = np.interp(ax_t, xj_t, zj_t), np.interp(ax_t, xs_j[ks] * sc_uj, zs_j[ks])
                        z_hi_j = z_jt_t + 0.28 * hh_t
                        span_z = np.maximum(z_hi_j - z_s_b, 0.045)
                        dz_jaw = np.clip(z_t_b - z_s_b, -0.28 * span_z, 0.44 * span_z)
                        t_up = np.clip((z_hi_j - v_z[:, 2]) / span_z, 0.0, 1.0)
                        w_lat_m = _smoothstep(ax_t, 0.30 * hw_jt, 0.65 * hw_jt)
                        w_xy = w_lat_m * (1.0 - _smoothstep(v_z[:, 1], yc_t - 0.008, max(yg_t, yc_t + 0.020))) * (1.0 - w_n_sm) * (1.0 - w_ear_sm)
                        v_cran[:, 2] = v_z[:, 2] + dz_jaw * (t_up ** 1.15) * w_xy
            r_cr = np.clip(z_to_row(v_cran[:, 2]), 0.0, float(res_h - 1))
            sx = np.clip(np.interp(r_cr, rows_g, t_cran_hw) / np.maximum(np.interp(r_all, rows_g, s_xhw), 0.008), 0.38, 1.85)
            v_cran[:, 0] = x_mid_t + (v_z[:, 0] - np.interp(r_all, rows_g, s_xc)) * sx
        if t_ant_y is not None and t_post_y is not None:
            ta_c, tp_c = t_ant_y.copy(), t_post_y.copy()
            r_men_c = int(t_side["ry_men"])
            if 0 < r_men_c < res_h: ta_c[:r_men_c] = ta_c[r_men_c]
            for _ in range(3):
                ta_c[1:-1] = 0.25 * ta_c[:-2] + 0.50 * ta_c[1:-1] + 0.25 * ta_c[2:]
                tp_c[1:-1] = 0.25 * tp_c[:-2] + 0.50 * tp_c[1:-1] + 0.25 * tp_c[2:]
            r_cr = np.clip(z_to_row(v_cran[:, 2]), 0.0, float(res_h - 1))
            yf_t, yb_t = np.interp(r_cr, rows_g, ta_c), np.interp(r_cr, rows_g, tp_c)
            yf_s, yb_s = np.interp(r_all, rows_g, s_yf), np.interp(r_all, rows_g, s_yb)
            sy = np.clip(np.maximum(yb_t - yf_t, 0.020) / np.maximum(yb_s - yf_s, 0.020), 0.45, 1.85)
            y_2pt = 0.5 * (yf_t + yb_t) + (v_z[:, 1] - 0.5 * (yf_s + yb_s)) * sy
            if s_nyf is not None and na_y is not None:
                ym_s = np.clip(np.interp(r_all, rows_g, s_nyf), yf_s + 0.015, yb_s - 0.015)
                ym_t = np.clip(np.interp(r_cr, rows_g, na_y), yf_t + 0.015, yb_t - 0.015)
                y_3pt = np.where(v_z[:, 1] <= ym_s, yf_t + (v_z[:, 1] - yf_s) * (ym_t - yf_t) / np.maximum(ym_s - yf_s, 0.015),
                                 ym_t + (v_z[:, 1] - ym_s) * (yb_t - ym_t) / np.maximum(yb_s - ym_s, 0.015))
                hh_t = max(float(t_side["z_crown"]) - float(t_side["z_men"]), 0.10)
                w_3pt = 1.0 - _smoothstep(v_z[:, 2], float(t_side["z_gonion"]), float(t_side["z_gonion"]) + 0.14 * hh_t)
                v_cran[:, 1] = w_3pt * y_3pt + (1.0 - w_3pt) * y_2pt
            else:
                v_cran[:, 1] = y_2pt

    w_n = w_n_sm.copy()
    if t_side is not None:
        hh_t = max(float(t_side["z_crown"]) - float(t_side["z_men"]), 0.10)
        yc_t, zc_t = float(t_side["y_cerv"]), float(t_side["z_cerv"])
        f_ant = (1.0 - _smoothstep(v_z[:, 1], yc_t - 0.022, yc_t + 0.002)) * _smoothstep(v_z[:, 2], zc_t + 0.005 * hh_t, zc_t + 0.06 * hh_t)
        w_n = w_n * (1.0 - f_ant)
    v_blend = (1.0 - w_n[:, None]) * v_cran + w_n[:, None] * v_neck
    if t_side is not None:
        # A profile gives the foremost point of a row. Applying its sharp
        # nose/lip offsets across the entire row stamps ridges into the cheeks.
        # Diffuse the displacement away from the centre, keeping the source
        # cheek curvature, the profile itself and the lateral outline.
        z_face = (v_z[:, 2] - float(t_side["z_men"])) / hh_t
        lateral = np.abs(v_cran[:, 0] - x_mid_t) / hh_t
        cheek = _smoothstep(lateral, 0.015, 0.09) * (1.0 - _smoothstep(lateral, 0.24, 0.35))
        cheek *= _smoothstep(z_face, 0.03, 0.14) * (1.0 - _smoothstep(z_face, 0.43, 0.60))
        cheek *= (1.0 - _smoothstep(v_z[:, 1], yc_t - 0.04 * hh_t, yc_t + 0.10 * hh_t))
        cheek *= (1.0 - w_n) * (1.0 - w_ear_sm) * (1.0 - collar_lock)
        depth = _laplacian_smooth_weighted(
            (v_blend - v_z)[:, 1:2], edges, cheek, steps=18, preserve_volume=False)
        v_blend[:, 1] = v_z[:, 1] + depth[:, 0]

    jaw_floor = None
    if t_side is not None:
        z_men_t, y_pog_t = float(t_side["z_men"]), float(t_side["y_pog"])
        z_cerv_t, y_cerv_t = float(t_side["z_cerv"]), float(t_side["y_cerv"])
        z_gon_t, y_gon_t = float(t_side["z_gonion"]), float(t_side["y_gonion"])
        sj_y = t_side.get("side_jaw_y") or {}
        if sj_y and len(sj_y) >= 4:
            r_list = sorted(sj_y.keys())
            y_arr = np.array([float(sj_y[r]) for r in r_list], dtype=np.float64)
            z_arr = np.array([px_z(r) for r in r_list], dtype=np.float64)
            y_mono = np.maximum.accumulate(y_arr)
            keep_y = np.concatenate([[True], np.diff(y_mono) > 1e-4])
            y_jaw_k, z_jaw_k = y_mono[keep_y], z_arr[keep_y]
        else:
            y_jaw_k = np.array([y_pog_t, y_gon_t], dtype=np.float64)
            z_jaw_k = np.array([z_men_t, z_gon_t], dtype=np.float64)

        if len(y_jaw_k) >= 2 and y_jaw_k[-1] > y_jaw_k[0] + 0.008:
            w_sub = _diffuse_mask(submental_mask, edges, n, steps=3) * np.clip(1.0 - 1.8 * w_n, 0.0, 1.0)
            hw_jaw_ref = float(t_cran_hw[int(np.clip(round(z_to_row(z_gon_t)), 0, res_h - 1))]) if t_cran_hw is not None else 0.055
            # Let harmonic Step-A bridge submental smoothly without hard pre-lift; Stage-D enforces jaw_floor cleanly!
            jaw_floor = (y_jaw_k, z_jaw_k, z_men_t, y_pog_t, z_cerv_t, y_cerv_t, x_mid_t, hw_jaw_ref, w_sub)

    w_free = 1.0 - collar_lock
    v_tgt = (1.0 - w_free[:, None]) * v_in + w_free[:, None] * v_blend
    return v_tgt, jaw_floor


def retarget_ears_head2d(v_cur, v_ear_ref, src_ears, edges, *, front_ear_info=None, side_ear_box=None, pivot_x=0.0, lock_weights=None, half_width=None):
    """Seat and scale UN-SQUASHED 3D ears onto high-res Head ROI front protrusion + side ear box."""
    vc, vr = np.asarray(v_cur, dtype=np.float64).reshape(-1, 3), np.asarray(v_ear_ref, dtype=np.float64).reshape(-1, 3)
    n, out, ear_mask, ear_groups = len(vc), vc.copy(), np.zeros(len(vc), dtype=bool), []
    if n == 0 or not isinstance(src_ears, dict):
        return out, ear_mask, ear_groups
    lw = np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(n), 0.0, 1.0) if lock_weights is not None else np.zeros(n)
    fei = front_ear_info if isinstance(front_ear_info, dict) else None
    seb = side_ear_box if isinstance(side_ear_box, dict) else None
    for key, side in (("L", 1.0), ("R", -1.0)):
        se = src_ears.get(key)
        if not isinstance(se, dict) or len(se.get("vert_idx", ())) < 8:
            continue
        f_idx = np.asarray(se["vert_idx"], dtype=np.int64)
        w_f = ear3d._root_collar_weights(se["vert_mask"], edges, n)[f_idx]
        if float(w_f.max()) <= 1e-4:
            w_f = np.clip(np.asarray(se.get("h_hat", np.zeros(len(f_idx))), dtype=np.float64), 0.0, 1.0)
        elif float(w_f.max()) < 0.85:
            w_f = np.clip(w_f / float(w_f.max()), 0.0, 1.0)
        if float(w_f.max()) <= 1e-4:
            continue
        r_idx = f_idx[w_f <= 0.15] if int(np.count_nonzero(w_f <= 0.15)) >= 4 else f_idx
        c_ref, c_cur = np.mean(vr[r_idx], axis=0), np.mean(vc[r_idx], axis=0)
        s_cran = float(np.clip(max(float(np.sqrt(np.mean(np.sum((vc[r_idx] - c_cur[None, :]) ** 2, axis=1)))), 1e-5) /
                               max(float(np.sqrt(np.mean(np.sum((vr[r_idx] - c_ref[None, :]) ** 2, axis=1)))), 1e-5), 0.45, 2.0))
        lat, up, fwd = se["lat"], se["up"], se["fwd"]
        rel = vr[f_idx] - c_ref[None, :]
        d_lat, d_up, d_fwd = (rel @ lat) * side, rel @ up, rel @ fwd
        s_up, s_fwd, s_lat, dz, dy = s_cran, s_cran, s_cran, 0.0, 0.0
        ear_h_base, ear_d_base = max(float(np.ptp(d_up)) * s_cran, 0.015), max(float(np.ptp(d_fwd)) * s_cran, 0.010)
        mid_up, mid_fwd = 0.5 * (float(d_up.min()) + float(d_up.max())), 0.5 * (float(d_fwd.min()) + float(d_fwd.max()))
        d_lat_base = max(float(np.percentile(d_lat, 98)), float(se["P_max"]), 0.006) * s_cran
        if fei is not None:
            t_eh = max(float(fei["z_top"]) - float(fei["z_bot"]), 0.015)
            s_up = s_cran * float(np.clip(t_eh / ear_h_base, 0.40, 1.75))
            x_ear_t = float(pivot_x) + side * float(fei["ear_hw_m"])
            s_lat = s_cran * float(np.clip(max(float(fei["protrusion_m"]), side * (x_ear_t - float(c_cur[0]))) / d_lat_base, 0.35, 2.10))
            s_lat = float(np.clip(s_lat, 0.42 * s_up, 1.45 * s_up))
            dz = float(np.clip(0.5 * (float(fei["z_top"]) + float(fei["z_bot"])) - (float(c_cur[2]) + mid_up * s_up), -0.65 * t_eh, 0.65 * t_eh))
            s_fwd = s_up
        elif half_width is not None:
            available = half_width - abs(c_cur[0] - pivot_x)
            s_lat *= float(np.clip(available / d_lat_base, 0.42, 1.0))
        if seb is not None and float(seb.get("conf", 0.0)) >= 2.2:
            t_ed = max(abs(float(seb["y_back"]) - float(seb["y_front"])), 0.012)
            s_fwd = s_cran * float(np.clip(t_ed / ear_d_base, 0.45, 1.35))
            dy = float(np.clip(0.5 * (float(seb["y_back"]) + float(seb["y_front"])) - (float(c_cur[1]) + mid_fwd * s_fwd), -0.40 * t_ed, 0.40 * t_ed))
        y_ef = float(out[f_idx, 1].min())
        w_tz = _diffuse_mask(se["vert_mask"], edges, n, steps=5) * (1.0 - lw) * _smoothstep(out[:, 1], y_ef - 0.035, y_ef - 0.004)
        w_tz[f_idx] = 1.0 - lw[f_idx]
        k_uz = float(np.clip(s_up / max(s_cran, 1e-5), 0.50, 1.60))
        out[:, 2] = out[:, 2] + w_tz * ((c_cur[2] + dz + (out[:, 2] - c_cur[2]) * k_uz) - out[:, 2])
        out[:, 1] = out[:, 1] + w_tz * dy
        c_new = np.mean(out[r_idx], axis=0)
        z_t_mid = (0.5 * (float(fei["z_top"]) + float(fei["z_bot"])) - c_new[2]) if fei is not None else mid_up * s_up
        x_clean = c_new[None, :] + (side * s_lat * d_lat)[:, None] * lat[None, :] + (s_up * (d_up - mid_up) + z_t_mid)[:, None] * up[None, :] + (s_fwd * d_fwd)[:, None] * fwd[None, :]
        eff_w = (w_f ** 1.15) * (1.0 - lw[f_idx])
        out[f_idx] = (1.0 - eff_w)[:, None] * out[f_idx] + eff_w[:, None] * x_clean
        ear_mask[f_idx] = True; ear_groups.append((f_idx, w_f, x_clean))
    return out, ear_mask, ear_groups


def adapt_face_relief(v, edges, t_side, s_side, cran_mask, cav_mask, ear_mask, prot, pivot_x, collar_lock, t_front=None):
    """Step C: Adapt eyelid-rim aperture height, sleek lower-face/cheek planes & nose width from 2D features."""
    if t_side is None or s_side is None or not len(edges): return v
    n = len(v)
    out = eyes.fit_eye_rims(v.copy(), edges, cav_mask, ear_mask, t_side, t_front, pivot_x, collar_lock)
    z_men, z_top = float(t_side["z_men"]), float(t_side["z_crown"])
    hh, y_cerv = max(z_top - z_men, 0.10), float(t_side["y_cerv"])
    excl = _diffuse_mask(cav_mask | ear_mask | (collar_lock > 0.05), edges, n, steps=2)
    zf, xf = (out[:, 2] - z_men) / hh, np.abs(out[:, 0] - pivot_x) / max(hh * 0.36, 0.04)
    k_nose = float(np.clip(t_side["nose_prom_m"] / max(s_side["nose_prom_m"], 0.005), 0.45, 1.25))
    k_lip = float(np.clip(t_side["lip_prom_m"] / max(s_side["lip_prom_m"], 0.004), 0.25, 1.15))
    sleek = float(np.clip((0.75 - k_lip) / 0.45, 0.0, 1.0))
    w_lip = np.exp(-(((zf - 0.20) / (0.11 + 0.03 * sleek)) ** 2 + (xf / (0.68 + 0.18 * sleek)) ** 2)) * _smoothstep(zf, 0.03, 0.09)
    w_nose = np.exp(-(((zf - 0.31) / 0.09) ** 2 + (xf / 0.32) ** 2))
    w_zone = cran_mask.astype(np.float64) * np.clip(1.0 - 1.6 * excl, 0.0, 1.0) * np.clip(w_lip + w_nose, 0.0, 1.0) * (1.0 - _smoothstep(out[:, 1], y_cerv - 0.01 * hh, y_cerv + 0.08 * hh))
    if int(np.count_nonzero(w_zone > 0.15)) < 16: return out
    v_sm = _laplacian_smooth_weighted(out, edges, w_zone, steps=int(round(6 + 14 * sleek)), lam=0.45,
                                     preserve_volume=False)
    w_ridge = np.exp(-((np.abs(out[:, 0] - pivot_x) / 0.007) ** 2)) * w_nose
    k_n_eff = w_ridge * k_nose + (1.0 - w_ridge) * (k_nose * (1.0 - 0.55 * sleek))
    k_eff = 1.0 - w_zone * (1.0 - (w_lip * k_lip + w_nose * k_n_eff) / np.maximum(w_lip + w_nose, 1e-6))
    out[:, 1] = v_sm[:, 1] + k_eff * (out[:, 1] - v_sm[:, 1])
    if sleek > 0.10:
        # Warp nostril walls and interiors together. Taper the protruding
        # part towards the measured ridge without moving the tip or lips.
        nose_z = (float(t_side["z_nose"]) - z_men) / hh
        lip_z = (float(t_side["z_stomion"]) - z_men) / hh
        y_tip = float(t_side["y_nose"])
        prominence = np.clip(float(t_side["nose_prom_m"]), 0.0, 0.10 * hh)
        lateral = np.abs(out[:, 0] - pivot_x) / hh
        wing = np.exp(-(((zf - nose_z) / 0.08) ** 2 + (lateral / 0.16) ** 2))
        wing *= (1.0 - collar_lock) * cran_mask * sleek
        wing *= 1.0 - _smoothstep(out[:, 1], y_tip + 0.095 * hh, y_tip + 0.185 * hh)
        wing *= _smoothstep(zf, lip_z, nose_z - 0.025) * (1.0 - _smoothstep(zf, nose_z + 0.04, nose_z + 0.11))
        out[:, 0] -= 0.50 * wing * (out[:, 0] - pivot_x)
        relief = np.clip(y_tip + 1.35 * prominence - out[:, 1], 0.0, prominence)
        out[:, 1] += wing * relief * _smoothstep(lateral, 0.0, 0.09)
        fair = wing * _smoothstep(lateral, 0.0, 0.06)
        smooth = _laplacian_smooth_weighted(out, edges, fair, steps=16, preserve_volume=False)
        out += 0.70 * (smooth - out)
    return out
