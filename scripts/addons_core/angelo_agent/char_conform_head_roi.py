# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native-resolution view sampler, world<->pixel affine tracking, and zoomed Head ROI pass (zero bpy/SciPy)."""

import math
import numpy as np

from . import (
    char_conform_head2d_eyes as eyes,
    char_conform_head2d_feat as hfeat,
    char_conform_head2d_metrics as hmet,
    char_conform_head2d_mouth as mouth,
    char_conform_sil2d_lm as sil_lm,
    char_conform_sil2d_sdf as sdf_mod,
    ref_board_overlay,
)


def _smoothstep(x, e0, e1):
    t = np.clip((x - e0) / max(e1 - e0, 1e-9), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def build_uncalibrated_xforms(stats, res, y0_o, y1_o, mid_o, center, half_ext, clean_cov, native_luma=None):
    """Build exact native-pixel <-> world affines for uncalibrated vertical views.

    For any 3D world point ``X`` with view-plane coords ``w_r = X @ r_ax``, ``w_u = X @ u_ax``:
        ``[c_nat, r_nat]^T = M @ [w_r, w_u]^T + b``
    matching ``_place_cov_iso`` to machine precision.
    """
    xforms = {}
    w_px = (2.0 * float(half_ext)) / float(max(1, res - 1))
    ctr = np.asarray(center, dtype=np.float64).reshape(3)
    luma_d = native_luma if isinstance(native_luma, dict) else {}
    for vid, (ylo, sh, xmed) in (stats or {}).items():
        if vid not in clean_cov:
            continue
        rx, ux, _dx = ref_board_overlay._VIEW_BASES[vid]
        r_ax, u_ax = np.array(rx, dtype=np.float64), np.array(ux, dtype=np.float64)
        s_px = (float(y1_o) - float(y0_o)) / max(float(sh), 1.0)
        a = 1.0 / max(s_px * w_px, 1e-12)
        b_c = float(xmed) + ((float(half_ext) - float(np.dot(ctr, r_ax))) / w_px - float(mid_o)) / s_px
        b_r = float(ylo) + ((float(half_ext) - float(np.dot(ctr, u_ax))) / w_px - float(y0_o)) / s_px
        cov_raw = np.asarray(clean_cov[vid], dtype=np.float64)
        filled_m = hmet.fill_interior_holes(cov_raw >= 0.5)
        cov_clean = np.where(filled_m & (cov_raw < 0.5), 1.0, cov_raw)
        lu = luma_d.get(vid)
        if lu is not None and np.asarray(lu).shape != cov_clean.shape:
            lu = None
        xforms[vid] = {
            "M": np.array([[a, 0.0], [0.0, a]], dtype=np.float64),
            "b": np.array([b_c, b_r], dtype=np.float64),
            "cov": cov_clean,
            "luma": (np.asarray(lu, dtype=np.float64) if lu is not None else None),
            "native_px_per_m": abs(a),
        }
    return xforms


def build_calibrated_xforms(aligned_specs, fallback_specs, center, half_ext, res, lo, hi, native_luma=None):
    """Build exact native-pixel <-> world affines for calibrated Blender image empties."""
    xforms = {}
    luma_d = native_luma if isinstance(native_luma, dict) else {}
    ctr = np.asarray(center, dtype=np.float64).reshape(3)
    w_px = (2.0 * float(half_ext)) / float(max(1, res - 1))
    scale = float(res - 1) / (2.0 * float(half_ext))
    for vid, (cov_src, ih, iw, pw, ph, ox, oy, mw, r_ax, u_ax, d_ax, _jaw) in (aligned_specs or {}).items():
        loc, ex, ey = mw[:3, 3], mw[:3, 0], mw[:3, 1]
        # Exact 2x2 projected plane basis: [w_r - loc_r, w_u - loc_u]^T = P @ [u_n + ox, v_n + oy]^T
        P = np.array([
            [float(np.dot(r_ax, ex)) * pw, float(np.dot(r_ax, ey)) * ph],
            [float(np.dot(u_ax, ex)) * pw, float(np.dot(u_ax, ey)) * ph],
        ], dtype=np.float64)
        det = float(P[0, 0] * P[1, 1] - P[0, 1] * P[1, 0])
        if abs(det) < 1e-12:
            continue
        inv_P = np.array([[P[1, 1], -P[0, 1]], [-P[1, 0], P[0, 0]]], dtype=np.float64) / det
        s_img = np.array([float(max(iw - 1, 1)), float(max(ih - 1, 1))], dtype=np.float64)
        M = s_img[:, None] * inv_P
        loc_ru = np.array([float(np.dot(loc, r_ax)), float(np.dot(loc, u_ax))], dtype=np.float64)
        b = -(M @ loc_ru) - s_img * np.array([float(ox), float(oy)], dtype=np.float64)
        cov_raw = np.asarray(cov_src, dtype=np.float64)
        filled_m = hmet.fill_interior_holes(cov_raw >= 0.5)
        cov_clean = np.where(filled_m & (cov_raw < 0.5), 1.0, cov_raw)
        lu = luma_d.get(vid)
        if lu is not None and np.asarray(lu).shape != cov_clean.shape:
            lu = None
        px_per_m = 0.5 * (float(np.linalg.norm(M[0])) + float(np.linalg.norm(M[1])))
        xforms[vid] = {"M": M, "b": b, "cov": cov_clean, "luma": (np.asarray(lu, dtype=np.float64) if lu is not None else None), "native_px_per_m": px_per_m}
    for vid, (fg, cov_src) in (fallback_specs or {}).items():
        ys, xs = np.nonzero(fg)
        if not len(ys):
            continue
        rx, ux, _dx = ref_board_overlay._VIEW_BASES[vid]
        r_ax, u_ax = np.array(rx, dtype=np.float64), np.array(ux, dtype=np.float64)
        c_pts = np.array([lo, hi], dtype=np.float64) - ctr[None, :]
        rc_b, uc_b = c_pts @ r_ax, c_pts @ u_ax
        y0_o, y1_o = (float(min(uc_b)) + float(half_ext)) * scale, (float(max(uc_b)) + float(half_ext)) * scale
        mid_o = (0.5 * float(rc_b[0] + rc_b[1]) + float(half_ext)) * scale
        s_px = max(y1_o - y0_o, 1.0) / max(float(ys.max() - ys.min()), 1.0)
        a = 1.0 / max(s_px * w_px, 1e-12)
        b_c = float(np.median(xs)) + ((float(half_ext) - float(np.dot(ctr, r_ax))) / w_px - mid_o) / s_px
        b_r = float(ys.min()) + ((float(half_ext) - float(np.dot(ctr, u_ax))) / w_px - y0_o) / s_px
        cov_raw = np.asarray(cov_src, dtype=np.float64)
        filled_m = hmet.fill_interior_holes(cov_raw >= 0.5)
        cov_clean = np.where(filled_m & (cov_raw < 0.5), 1.0, cov_raw)
        lu = luma_d.get(vid)
        if lu is not None and np.asarray(lu).shape != cov_clean.shape:
            lu = None
        xforms[vid] = {"M": np.array([[a, 0.0], [0.0, a]], dtype=np.float64), "b": np.array([b_c, b_r], dtype=np.float64),
                       "cov": cov_clean, "luma": (np.asarray(lu, dtype=np.float64) if lu is not None else None), "native_px_per_m": abs(a)}
    return xforms


def shift_xform_opposite(xforms, vb, sdx, sdy, half_ext, res):
    """Apply ``align_opposite_views`` shift ``(sdx, sdy)`` (in output grid px) to ``xforms[vb]``."""
    if not isinstance(xforms, dict) or vb not in xforms or half_ext is None:
        return
    w_px = (2.0 * float(half_ext)) / float(max(1, res - 1))
    M = xforms[vb]["M"]
    xforms[vb]["b"] = xforms[vb]["b"] + M @ np.array([float(sdx) * w_px, -float(sdy) * w_px], dtype=np.float64)


def world_to_native_px(entry, vid, pts_3d):
    """Project 3D world points ``(N, 3)`` directly to native image ``(col, row)`` via ``entry``."""
    rx, ux, _dx = ref_board_overlay._VIEW_BASES[vid]
    p = np.asarray(pts_3d, dtype=np.float64).reshape(-1, 3)
    wr, wu = p @ np.array(rx, dtype=np.float64), p @ np.array(ux, dtype=np.float64)
    M, b = entry["M"], entry["b"]
    return M[0, 0] * wr + M[0, 1] * wu + b[0], M[1, 0] * wr + M[1, 1] * wu + b[1]


def sample_view_window(entry, vid, center_h, half_ext_h, res_h):
    """Box-resample native ``cov`` and optional ``luma`` into arbitrary world window ``(center_h, half_ext_h, res_h)``."""
    cov_nat, luma_nat = entry["cov"], entry.get("luma")
    ih, iw = cov_nat.shape
    M, b = entry["M"], entry["b"]
    rx, ux, _dx = ref_board_overlay._VIEW_BASES[vid]
    ctr = np.asarray(center_h, dtype=np.float64).reshape(3)
    w_px = (2.0 * float(half_ext_h)) / float(max(1, res_h - 1))
    idx = np.arange(res_h, dtype=np.float64)
    w_r = float(np.dot(ctr, np.array(rx, dtype=np.float64))) + idx * w_px - float(half_ext_h)
    w_u = float(np.dot(ctr, np.array(ux, dtype=np.float64))) + idx * w_px - float(half_ext_h)

    if abs(float(M[0, 1])) < 1e-9 and abs(float(M[1, 0])) < 1e-9:
        sx_c = M[0, 0] * w_r + b[0] + 0.5
        sy_c = M[1, 1] * w_u + b[1] + 0.5
        wx = max(1.0, abs(float(M[0, 0])) * w_px)
        wy = max(1.0, abs(float(M[1, 1])) * w_px)
        cov_o = sdf_mod._box_resample_2d(cov_nat, sy_c, sx_c, wy, wx)
        luma_o = sdf_mod._box_resample_2d(luma_nat, sy_c, sx_c, wy, wx) if luma_nat is not None else None
        return cov_o, luma_o

    # General affine / rotated empty via exact integral-image SAT sampling
    wr_g, wu_g = np.meshgrid(w_r, w_u)
    c_nat = M[0, 0] * wr_g + M[0, 1] * wu_g + b[0]
    r_nat = M[1, 0] * wr_g + M[1, 1] * wu_g + b[1]
    u_n, v_n = c_nat / float(max(iw - 1, 1)), r_nat / float(max(ih - 1, 1))
    ok = (u_n >= 0.0) & (u_n <= 1.0) & (v_n >= 0.0) & (v_n <= 1.0)
    hu = max(1.0, w_px * float(np.linalg.norm(M[0])))
    hv = max(1.0, w_px * float(np.linalg.norm(M[1])))
    cov_o = sdf_mod._sat_sample_uv(cov_nat, u_n, v_n, ok, hu, hv)
    luma_o = sdf_mod._sat_sample_uv(luma_nat, u_n, v_n, ok, hu, hv) if luma_nat is not None else None
    return cov_o, luma_o


def sample_front_features(entry, front, side):
    """Recover eyelids and the lip line when a wide bust dilutes the working grid."""
    if not entry or entry.get("luma") is None or not front or not side:
        return {}
    height = front["hh_m"]
    pixels = min(320, round(height * entry.get("native_px_per_m", 0.0)))
    if height <= 0.0 or pixels <= front["hh_px"]:
        return {}
    center = np.array([front["x_mid_w"], 0.0, side["z_men"] + 0.5 * height])
    cov, luma = sample_view_window(entry, "front", center, 0.5 * height, pixels + 1)
    evidence = hfeat._edge_evidence_map(luma, cov >= 0.5)
    row = min(len(front["hw_cran"]) - 1, int(front["ry_chin"] + 0.46 * front["hh_px"]))
    half_width = front["hw_cran"][row] * pixels / front["hh_px"]
    measured = eyes.measure_eye_band(evidence, 0.5 * pixels, 0, pixels, half_width, height / pixels,
                                     side["z_men"], luma=luma)
    features = measured if eyes.has_eye_anchor(measured) else {}
    if features.get("paired_lids") and front.get("eye_z_m") is not None:
        # Do not promote a weak native response on a different structure.
        if abs(features["eye_z_m"] - front["eye_z_m"]) > features["eye_h_m"]:
            features = {}
    features.update(mouth.measure_mouth(luma, 0.5 * pixels, 0, pixels, side))
    return features


def _shift_2d(arr, dx, dy):
    """Bilinearly shift a 2D array by ``(dx, dy)`` pixels (filling outside with edge/0)."""
    if arr is None or (abs(dx) < 0.04 and abs(dy) < 0.04):
        return arr
    h, w = arr.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float64)
    sx, sy = xx - float(dx), yy - float(dy)
    ok = (sx >= 0.0) & (sx <= float(w - 1)) & (sy >= 0.0) & (sy <= float(h - 1))
    out = np.zeros((h, w), dtype=np.float64)
    if np.any(ok):
        out[ok] = sdf_mod._bilinear_sample(arr, sx[ok], sy[ok])
    return out


def _register_roi_views(roi_masks, roi_covs, roi_luma):
    """Sub-pixel align opposite views & synchronize side Z to front Z inside the head ROI."""
    # 1. Align opposite pairs (front/back, left/right) and also shift luma in lockstep
    for va, vb in (("front", "back"), ("left", "right")):
        if va not in roi_masks or vb not in roi_masks:
            continue
        ma, mb_m = roi_masks[va], roi_masks[vb][:, ::-1]
        h, w = ma.shape
        aa, ab = int(np.count_nonzero(ma)), int(np.count_nonzero(mb_m))
        if aa == 0 or ab == 0:
            continue
        ms = 6
        grid, best, bdx, bdy = np.zeros((2 * ms + 1, 2 * ms + 1)), -1.0, 0, 0
        for iy, dy in enumerate(range(-ms, ms + 1)):
            ya0, ya1, yb0, yb1 = max(0, dy), min(h, h + dy), max(0, -dy), min(h, h - dy)
            for ix, dx in enumerate(range(-ms, ms + 1)):
                xa0, xa1, xb0, xb1 = max(0, dx), min(w, w + dx), max(0, -dx), min(w, w - dx)
                inter = int(np.count_nonzero(ma[ya0:ya1, xa0:xa1] & mb_m[yb0:yb1, xb0:xb1]))
                iou = float(inter) / float(max(aa + ab - inter, 1))
                grid[iy, ix] = iou
                if iou > best:
                    best, bdx, bdy = iou, dx, dy
        ix0, iy0, sdx, sdy = bdx + ms, bdy + ms, float(bdx), float(bdy)
        if 0 < ix0 < 2 * ms and (d := grid[iy0, ix0 - 1] - 2.0 * grid[iy0, ix0] + grid[iy0, ix0 + 1]) < -1e-6:
            sdx += float(np.clip(0.5 * (grid[iy0, ix0 - 1] - grid[iy0, ix0 + 1]) / d, -0.5, 0.5))
        if 0 < iy0 < 2 * ms and (d := grid[iy0 - 1, ix0] - 2.0 * grid[iy0, ix0] + grid[iy0 + 1, ix0]) < -1e-6:
            sdy += float(np.clip(0.5 * (grid[iy0 - 1, ix0] - grid[iy0 + 1, ix0]) / d, -0.5, 0.5))
        if abs(sdx) > 0.05 or abs(sdy) > 0.05:
            cb_m = roi_covs[vb][:, ::-1]
            sh_c = _shift_2d(cb_m, sdx, sdy)[:, ::-1]
            roi_covs[vb] = sh_c
            roi_masks[vb] = hmet.fill_interior_holes(sh_c >= 0.5)
            if roi_luma.get(vb) is not None:
                roi_luma[vb] = _shift_2d(roi_luma[vb][:, ::-1], sdx, sdy)[:, ::-1]

    # 2. Align side Z to front crown row (clamped to +-4 px) so front & side share exact Z
    f_ref = roi_masks.get("front") if "front" in roi_masks else (roi_masks["back"][:, ::-1] if "back" in roi_masks else None)
    if f_ref is not None and np.any(f_ref):
        fy_top = float(np.flatnonzero(np.any(f_ref, axis=1))[-1])
        for sv in ("left", "right"):
            if sv not in roi_masks or not np.any(roi_masks[sv]):
                continue
            sy_top = float(np.flatnonzero(np.any(roi_masks[sv], axis=1))[-1])
            dz = float(np.clip(fy_top - sy_top, -4.0, 4.0))
            if abs(dz) >= 0.5:
                roi_covs[sv] = _shift_2d(roi_covs[sv], 0.0, dz)
                roi_masks[sv] = hmet.fill_interior_holes(roi_covs[sv] >= 0.5)
                if roi_luma.get(sv) is not None:
                    roi_luma[sv] = _shift_2d(roi_luma[sv], 0.0, dz)


def compute_head_roi_box(verts, s1_info, xforms, resolved, pivot_x):
    """Compute world-space head+neck ROI ``(center_h, half_ext_h, res_h, z_lo, neck_base_z, h_head)``."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    spans = (s1_info or {}).get("spans") or {}
    z_top = float(v[:, 2].max())
    if resolved == "HEAD":
        z_bot_all = float(v[:, 2].min())
        h_head = max(float(spans.get("head_h", 0.72 * (z_top - z_bot_all))), 0.10)
        head_z_min = float(spans["head_z_min"]) if "head_z_min" in spans else z_bot_all
        # If source is a taller bust/shoulders than the target head crop, center ROI on the target head+neck!
        if z_bot_all < head_z_min - 0.04 * h_head:
            neck_base_z = head_z_min
            z_lo = head_z_min - 0.06 * h_head
        else:
            neck_base_z = z_bot_all
            z_lo = z_bot_all - 0.04 * h_head
    else:
        body_h = max(z_top - float(v[:, 2].min()), 0.30)
        neck_z = float(spans.get("neck_z", z_top - 0.145 * body_h))
        chin_z = float(spans.get("chin_z", neck_z + 0.015 * body_h))
        h_head = max(z_top - chin_z, 0.10 * body_h)
        # Include full neck + upper trapezius collar so the entire slender neck is free to conform!
        neck_base_z = min(neck_z - 0.28 * h_head, chin_z - 0.36 * h_head)
        z_lo = neck_base_z - 0.24 * h_head
    z_hi = z_top + 0.09 * h_head
    hm = v[:, 2] >= max(z_lo, z_top - 1.35 * h_head)
    head_y = float(np.median(v[hm, 1])) if np.any(hm) else float(np.median(v[:, 1]))
    head_w = float(np.ptp(v[hm, 0])) if np.any(hm) else 0.22
    head_d = float(np.ptp(v[hm, 1])) if np.any(hm) else 0.24
    center_h = np.array([float(pivot_x), head_y, 0.5 * (z_lo + z_hi)], dtype=np.float64)
    half_ext_h = max(0.08, 0.55 * max(z_hi - z_lo, head_w * 1.15, head_d * 1.15))
    px_per_m = max((float(e.get("native_px_per_m", 0.0)) for e in (xforms or {}).values()), default=0.0)
    if px_per_m > 1.0:
        res_h = int(np.clip(round(1.30 * px_per_m * 2.0 * half_ext_h), 192, 272))
    else:
        res_h = 224
    return center_h, float(half_ext_h), res_h, float(z_lo), float(neck_base_z), float(h_head)


def sample_head_roi(xforms, center_h, half_ext_h, res_h):
    """Sample all available native views into the head ROI and register opposite/orthogonal views."""
    roi_masks, roi_covs, roi_luma = {}, {}, {}
    for vid in ("front", "back", "left", "right"):
        if vid not in (xforms or {}):
            continue
        c_o, l_o = sample_view_window(xforms[vid], vid, center_h, half_ext_h, res_h)
        m_o = hmet.fill_interior_holes(c_o >= 0.5)
        if np.any(m_o):
            roi_covs[vid] = np.where(m_o & (c_o < 0.5), 1.0, c_o)
            roi_masks[vid] = m_o
            roi_luma[vid] = l_o
    if roi_masks:
        _register_roi_views(roi_masks, roi_covs, roi_luma)
    return roi_masks, roi_covs, roi_luma


def refine_head_roi(
    verts, tris, xforms, s1_info, *, v_ref=None, resolved="FULL_BODY", pivot_x=0.0,
    symmetry_x=True, preserve_loops=True, stiffness=1.0, iterations=4,
    lock_weights=None, lock_behavior="PRESERVE_SHAPE", pins=(),
):
    """Run native-resolution layered 2D Head ROI refinement with exact pinned collar stitch."""
    from . import char_conform_head2d_solve as hsolve

    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    if not len(v) or not len(t) or not isinstance(xforms, dict) or not xforms:
        return v, {}
    if resolved not in ("FULL_BODY", "HEAD"):
        return v, {}
    center_h, half_ext_h, res_h, z_lo, neck_base_z, h_head = compute_head_roi_box(v, s1_info, xforms, resolved, pivot_x)
    roi_masks, roi_covs, roi_luma = sample_head_roi(xforms, center_h, half_ext_h, res_h)
    if not roi_masks or ("front" not in roi_masks and "back" not in roi_masks and "left" not in roi_masks and "right" not in roi_masks):
        return v, {}

    # Extract head+neck+collar submesh cleanly
    z_eval_clip = neck_base_z if resolved == "FULL_BODY" else None
    if resolved == "HEAD":
        h_idx = np.arange(len(v), dtype=np.int64)
        sub_v, sub_t = v.copy(), t.copy()
        collar_w = np.zeros(len(v), dtype=np.float64)
        z_min_h = float(v[:, 2].min())
        # For bust meshes (tall neck/shoulders below target cut), pin below target cut cleanly so chest never crushes!
        if neck_base_z > z_min_h + 0.04 * h_head:
            collar_w = 1.0 - _smoothstep(v[:, 2], neck_base_z - 0.02 * h_head, neck_base_z + 0.14 * h_head)
            z_eval_clip = neck_base_z + 0.02 * h_head
        elif (float(v[:, 2].max()) - z_min_h) > 1.45 * h_head:
            collar_w = 1.0 - _smoothstep(v[:, 2], z_min_h + 0.02 * h_head, z_min_h + 0.16 * h_head)
    else:
        keep_v = v[:, 2] >= (z_lo - 0.06 * h_head)
        tri_ok = keep_v[t].all(axis=1)
        if int(np.count_nonzero(tri_ok)) < 40:
            return v, {}
        used = np.unique(t[tri_ok].ravel())
        if len(used) < 40:
            return v, {}
        remap = np.full(len(v), -1, dtype=np.int64)
        remap[used] = np.arange(len(used), dtype=np.int64)
        h_idx = used
        sub_v = v[h_idx].copy()
        sub_t = remap[t[tri_ok]]
        # Boundary vertices of submesh + lower collar ramp pinned exactly to body pass (zero seam!)
        # Find open submesh cut boundary vertices (those incident to excluded triangles)
        cut_v = np.zeros(len(v), dtype=bool)
        if np.any(~tri_ok):
            cut_v[t[~tri_ok].ravel()] = True
        sub_cut = cut_v[h_idx]
        collar_w = 1.0 - _smoothstep(sub_v[:, 2], neck_base_z - 0.10 * h_head, neck_base_z + 0.06 * h_head)
        collar_w[sub_cut] = 1.0

    # Merge user lock weights if provided
    sub_lock = collar_w.copy()
    if lock_weights is not None and len(lock_weights) == len(v):
        lw_u = np.clip(np.asarray(lock_weights, dtype=np.float64).reshape(-1)[h_idx], 0.0, 1.0)
        if str(lock_behavior or "").upper() == "PIN_WORLD":
            sub_lock = np.maximum(sub_lock, lw_u)
        else:
            # Preserve user PRESERVE_SHAPE while still pinning collar cut strictly
            sub_lock = np.maximum(sub_lock, lw_u * 0.5)

    sub_ref = (np.asarray(v_ref, dtype=np.float64).reshape(-1, 3)[h_idx] if (v_ref is not None and len(v_ref) == len(v)) else None)
    # Keep the exact picks from the body pass. A nearest-point search here
    # can select the opposite lip or an interior vertex after alignment.
    sub_pins = pins if resolved == "HEAD" else [
        (remap[i], target, weight) for i, target, weight in pins if remap[i] >= 0]
    sub_out, head_rep = hsolve.solve_head_2d(
        sub_v, sub_t, roi_masks, roi_covs, roi_luma, center_h, half_ext_h,
        sub_v_ref=sub_ref, pivot_x=float(pivot_x), symmetry_x=symmetry_x, preserve_loops=preserve_loops,
        stiffness=stiffness, iterations=iterations, collar_lock=sub_lock,
        collar_mask=(sub_lock >= 0.99), is_full_body=(resolved == "FULL_BODY"),
        z_eval_min=z_eval_clip, pins=sub_pins, front_entry=xforms.get("front"),
    )
    out = v.copy()
    out[h_idx] = sub_out
    head_rep["roi_res"] = res_h
    head_rep["roi_mm_px"] = round((2.0 * half_ext_h * 1000.0) / float(max(1, res_h - 1)), 3)
    return out, head_rep
