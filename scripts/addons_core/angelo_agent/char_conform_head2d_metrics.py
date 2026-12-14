# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native-resolution orthographic z-buffer rasterizer and objective 2D head-shape metrics (zero bpy/SciPy)."""

import math
import numpy as np

from . import char_conform_sil2d_lm as sil_lm, char_conform_sil2d_sdf as sdf_mod, ref_board_overlay


def fill_interior_holes(mask):
    """Fill enclosed interior background holes (e.g. bright sclera matching gray canvas) via border flood-fill."""
    m = np.asarray(mask, dtype=bool)
    if m.ndim != 2 or m.size == 0 or not np.any(m) or np.all(m):
        return m.copy()
    h, w = m.shape
    bg = ~m
    # Seed exterior background on all 4 borders
    ext = np.zeros((h, w), dtype=bool)
    ext[0, :] = bg[0, :]
    ext[-1, :] = bg[-1, :]
    ext[:, 0] |= bg[:, 0]
    ext[:, -1] |= bg[:, -1]
    if not np.any(ext):
        return np.ones_like(m)
    # Fast vectorized 4-connected BFS via frontier array (converges quickly for ~256x256 ROI & 1088px native)
    fr_r, fr_c = np.nonzero(ext)
    while len(fr_r):
        nr = np.concatenate([fr_r - 1, fr_r + 1, fr_r, fr_r])
        nc = np.concatenate([fr_c, fr_c, fr_c - 1, fr_c + 1])
        ok = (nr >= 0) & (nr < h) & (nc >= 0) & (nc < w)
        nr, nc = nr[ok], nc[ok]
        cand = bg[nr, nc] & (~ext[nr, nc])
        if not np.any(cand):
            break
        nr, nc = nr[cand], nc[cand]
        ext[nr, nc] = True
        # Deduplicate frontier via flat index
        u = np.unique(nr * w + nc)
        fr_r, fr_c = u // w, u % w
    return ~ext


def rasterize_ortho_zbuf(verts, tris, view_id, center, half_ext, resolution=240):
    """Vectorized orthographic rasterizer returning ``(mask, depth_along_d_ax, tri_id)`` (max depth = closest)."""
    res = max(32, min(512, int(resolution)))
    v_arr = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t_arr = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    mask = np.zeros((res, res), dtype=bool)
    zbuf = np.full((res, res), -1e9, dtype=np.float64)
    tid_map = np.full((res, res), -1, dtype=np.int32)
    if not len(v_arr) or not len(t_arr):
        return mask, zbuf, tid_map
    rx, ux, dx = ref_board_overlay._VIEW_BASES[str(view_id).lower()]
    rel = v_arr - np.asarray(center, dtype=np.float64)[None, :]
    sc = float(res - 1) / (2.0 * float(half_ext))
    px = (rel @ np.array(rx, dtype=np.float64) + float(half_ext)) * sc
    py = (rel @ np.array(ux, dtype=np.float64) + float(half_ext)) * sc
    pz = rel @ np.array(dx, dtype=np.float64)
    x0, y0, z0 = px[t_arr[:, 0]], py[t_arr[:, 0]], pz[t_arr[:, 0]]
    x1, y1, z1 = px[t_arr[:, 1]], py[t_arr[:, 1]], pz[t_arr[:, 1]]
    x2, y2, z2 = px[t_arr[:, 2]], py[t_arr[:, 2]], pz[t_arr[:, 2]]
    area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
    ix0 = np.maximum(0, np.floor(np.minimum(np.minimum(x0, x1), x2)).astype(np.int64))
    ix1 = np.minimum(res - 1, np.ceil(np.maximum(np.maximum(x0, x1), x2)).astype(np.int64))
    iy0 = np.maximum(0, np.floor(np.minimum(np.minimum(y0, y1), y2)).astype(np.int64))
    iy1 = np.minimum(res - 1, np.ceil(np.maximum(np.maximum(y0, y1), y2)).astype(np.int64))
    vis = (np.abs(area) >= 1e-6) & (ix1 >= ix0) & (iy1 >= iy0)
    if not np.any(vis):
        return mask, zbuf, tid_map
    v_idx = np.flatnonzero(vis)
    x0, y0, z0 = x0[vis], y0[vis], z0[vis]
    x1, y1, z1 = x1[vis], y1[vis], z1[vis]
    x2, y2, z2 = x2[vis], y2[vis], z2[vis]
    inv_a = 1.0 / area[vis]
    ix0, iy0 = ix0[vis], iy0[vis]
    bw, bh = ix1[vis] - ix0 + 1, iy1[vis] - iy0 + 1
    counts = bw * bh
    cs, n, s0 = np.cumsum(counts), len(counts), 0
    z_flat, t_flat = zbuf.ravel(), tid_map.ravel()
    while s0 < n:
        s1 = max(int(np.searchsorted(cs, (cs[s0 - 1] if s0 > 0 else 0) + 180000, side="right")), s0 + 1)
        cc = counts[s0:s1]
        lt = np.repeat(np.arange(s0, s1, dtype=np.int64), cc)
        loc = np.arange(len(lt), dtype=np.int64) - np.repeat(np.cumsum(cc) - cc, cc)
        bwr = bw[lt]
        gx = (ix0[lt] + (loc % bwr)).astype(np.float64)
        gy = (iy0[lt] + (loc // bwr)).astype(np.float64)
        w0 = ((x1[lt] - gx) * (y2[lt] - gy) - (x2[lt] - gx) * (y1[lt] - gy)) * inv_a[lt]
        w1 = ((x2[lt] - gx) * (y0[lt] - gy) - (x0[lt] - gx) * (y2[lt] - gy)) * inv_a[lt]
        w2 = 1.0 - w0 - w1
        ins = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
        if np.any(ins):
            gi = gy[ins].astype(np.int64) * res + gx[ins].astype(np.int64)
            zv = w0[ins] * z0[lt[ins]] + w1[ins] * z1[lt[ins]] + w2[ins] * z2[lt[ins]]
            ti = v_idx[lt[ins]].astype(np.int32)
            # Sort ascending by depth so later writes overwrite earlier (exact max zbuf + winning tri_id)
            order = np.argsort(zv, kind="stable")
            gi_s, zv_s, ti_s = gi[order], zv[order], ti[order]
            better = zv_s > z_flat[gi_s]
            if np.any(better):
                z_flat[gi_s[better]] = zv_s[better]
                t_flat[gi_s[better]] = ti_s[better]
        s0 = s1
    mask = zbuf > -1e8
    return mask, zbuf, tid_map


def _side_full_front_curve(side_mask):
    """Per-row rightmost (anterior) and leftmost (posterior) pixel across ALL runs (handles split chin runs)."""
    h = side_mask.shape[0]
    ant = np.full(h, np.nan, dtype=np.float64)
    post = np.full(h, np.nan, dtype=np.float64)
    for ry in range(h):
        xs = np.flatnonzero(side_mask[ry])
        if len(xs) >= 2:
            post[ry], ant[ry] = float(xs[0]), float(xs[-1])
    return ant, post


def _detect_side_chin_throat(side_mask):
    """Find ``(ry_crown, ry_menton, ry_pogonion, x_pogonion, ry_cervical, x_cervical)`` on canonical side mask."""
    ys = np.flatnonzero(np.any(side_mask, axis=1))
    if len(ys) < 16:
        return None
    y0, y1 = int(ys[0]), int(ys[-1])
    ant, post = _side_full_front_curve(side_mask)
    widths = ant - post + 1.0
    h = max(y1 - y0, 1)
    # Find widest cranium row in upper half, then search for true neck minimum below it
    # (skip jagged open cut-boundary rows when mask terminates above row 0, e.g. head submesh or bust!)
    up_band = np.arange(y0 + max(2, int(round(0.45 * h))), y1 + 1)
    ok_up = np.isfinite(widths[up_band])
    w_head = float(np.nanmax(widths[up_band])) if np.any(ok_up) else float(np.nanmax(widths[ys]))
    y_hmax = int(up_band[ok_up][int(np.argmax(widths[up_band[ok_up]]))]) if np.any(ok_up) else (y0 + int(0.70 * h))
    cut_pad = max(10, int(round(0.14 * h))) if y0 > 0 else 2
    lo_s = min(y_hmax - 6, y0 + cut_pad)
    lo_e = max(lo_s + 4, min(y_hmax - max(6, int(round(0.12 * h))), y0 + int(round(0.62 * h))))
    lo_band = np.arange(max(y0, lo_s), min(y1, lo_e) + 1)
    ok_lo = np.isfinite(widths[lo_band]) & (widths[lo_band] >= max(4.0, 0.16 * w_head))
    if not np.any(ok_lo):
        ok_lo = np.isfinite(widths[lo_band])
    if not np.any(ok_lo):
        return None
    ry_neck = int(lo_band[ok_lo][int(np.argmin(widths[lo_band[ok_lo]]))])
    # A slanted open cut across a bust can be much narrower than the neck.
    # At the lower search boundary, check for a throat that recedes and
    # advances again below the chin before trusting the width minimum.
    if ry_neck <= lo_band[0] + max(1, round(0.03 * h)):
        throat = lo_band[ok_lo]
        turn = int(throat[np.argmin(ant[throat])])
        rise = float(np.max(ant[throat[throat >= turn]]) - ant[turn])
        if min(ant[ry_neck] - ant[turn], rise) > 0.05 * w_head:
            ry_neck = turn
    hh = max(y1 - ry_neck, 10)
    # Detect chin overhang above neck (first strong anterior jump, scanning from slightly below neck)
    ry_ch = sil_lm.detect_head_chin_row(None, side_mask, ry_neck, y1)
    # Pogonion = most anterior pixel of the chin pad [ry_ch, ry_ch + 0.07*hh] (never climb up into lower lip!)
    p_hi = min(y1, ry_ch + max(2, int(round(0.07 * hh))))
    p_rows = np.arange(max(y0, ry_ch), p_hi + 1)
    p_ok = np.isfinite(ant[p_rows])
    if not np.any(p_ok):
        return None
    p_r = p_rows[p_ok]
    ip = int(np.argmax(ant[p_r]))
    ry_pog, x_pog = int(p_r[ip]), float(ant[p_r[ip]])
    # Menton = lowest row where anterior edge is still near pogonion (within 25% of overhang)
    # Cervical corner T = sharpest concave notch between narrow neck and pogonion (tilt-invariant chord concavity!)
    c_lo = max(y0, ry_neck - max(2, int(round(0.06 * hh))))
    c_hi = max(c_lo + 2, ry_pog - 1)
    c_rows = np.arange(c_lo, c_hi + 1)
    c_ok = np.isfinite(ant[c_rows])
    if np.any(c_ok):
        cr = c_rows[c_ok]
        a_lo = float(ant[cr[0]])
        chord = a_lo + (x_pog - a_lo) * ((cr - cr[0]) / float(max(ry_pog - cr[0], 1)))
        ic = int(np.argmax(chord - ant[cr]))
        ry_cerv, x_cerv = int(cr[ic]), float(ant[cr[ic]])
    else:
        ry_cerv, x_cerv = ry_neck, float(ant[ry_neck]) if np.isfinite(ant[ry_neck]) else x_pog
    overhang = max(x_pog - x_cerv, 1.0)
    # Menton = lowest row around/above cervical corner where anterior reaches >= 45% of chin overhang
    m_lo = max(y0, min(ry_ch, ry_cerv) - max(2, int(round(0.05 * hh))))
    m_rows = [r for r in range(m_lo, ry_pog + 1) if np.isfinite(ant[r]) and ant[r] >= x_cerv + 0.45 * overhang]
    ry_men = int(m_rows[0]) if m_rows else ry_ch
    return y1, ry_men, ry_pog, x_pog, ry_cerv, x_cerv


def _front_widths_by_row(mask):
    h = mask.shape[0]
    w = np.zeros(h, dtype=np.float64)
    for ry in range(h):
        xs = np.flatnonzero(mask[ry])
        if len(xs) >= 2:
            w[ry] = float(xs[-1] - xs[0] + 1)
    return w


def measure_head_2d_metrics(
    verts, tris, roi_masks, center, half_ext, *,
    collar_ref=None, collar_mask=None, v_ref_inv=None, z_eval_min=None,
):
    """Measure native-ROI head shape quality metrics in mm & degrees (never fooled by 320px full-body IoU)."""
    v = np.asarray(verts, dtype=np.float64).reshape(-1, 3)
    t = np.asarray(tris, dtype=np.int64).reshape(-1, 3)
    out = {}
    f_tgt = roi_masks.get("front")
    s_tgt = roi_masks.get("left") if "left" in roi_masks else (roi_masks["right"][:, ::-1] if "right" in roi_masks else None)
    ref_m = f_tgt if f_tgt is not None else s_tgt
    if ref_m is None or not len(v) or not len(t):
        return out
    res = int(ref_m.shape[0])
    mm_px = (2.0 * float(half_ext) * 1000.0) / float(max(1, res - 1))
    r_eval0 = int(np.clip(math.ceil((float(z_eval_min) - float(center[2]) + float(half_ext)) / max(mm_px / 1000.0, 1e-9)), 0, res - 1)) if z_eval_min is not None else 0
    out["roi_res"] = res
    out["roi_mm_px"] = round(mm_px, 3)

    # 1. Front z-buffer + outline + peanut index + front jawline depth step + neck widths
    if f_tgt is not None and np.any(f_tgt):
        f_tgt_f = fill_interior_holes(f_tgt)
        f_cur, f_zbuf, _ = rasterize_ortho_zbuf(v, t, "front", center, half_ext, res)
        fiou, fmean, fp95 = sdf_mod._pair_metrics_edt(f_cur[r_eval0:, :], f_tgt_f[r_eval0:, :], mm_px)
        out["front_roi_iou"] = round(fiou, 4)
        out["front_roi_mean_mm"] = round(fmean, 2)
        out["front_roi_p95_mm"] = round(fp95, 2)

        wt, wc = _front_widths_by_row(f_tgt_f), _front_widths_by_row(f_cur)
        ys_t = np.flatnonzero(wt > 2.0)
        if len(ys_t) >= 20:
            y_top = int(ys_t[-1])
            s_info = _detect_side_chin_throat(fill_interior_holes(s_tgt)) if (s_tgt is not None and np.any(s_tgt)) else None
            y_ch = s_info[1] if s_info is not None else int(ys_t[0] + 0.30 * (y_top - ys_t[0]))
            hh = max(y_top - y_ch, 10)
            # Cranium upper dome (60%..88% of head height) & temple/cheek (48%..62%)
            r_dom = np.arange(min(res - 1, y_ch + int(0.62 * hh)), min(res, y_ch + int(0.90 * hh)))
            r_tmp = np.arange(min(res - 1, y_ch + int(0.48 * hh)), min(res, y_ch + int(0.62 * hh)))
            if len(r_dom) and len(r_tmp):
                out["cranium_width_max_err_mm"] = round(float(np.max(np.abs(wc[r_dom] - wt[r_dom]))) * mm_px, 2)
                pi_t = float(np.min(wt[r_tmp])) / max(float(np.max(wt[r_dom])), 1.0)
                pi_c = float(np.min(wc[r_tmp])) / max(float(np.max(wc[r_dom])), 1.0)
                out["peanut_index_err"] = round(pi_c - pi_t, 4)
            # Neck widths at matched rows (below chin down to neck base)
            n_lo = max(int(ys_t[0]), y_ch - int(0.40 * hh))
            if y_ch - n_lo >= 6:
                n_rows = [int(round(n_lo + f * (y_ch - n_lo))) for f in (0.25, 0.50, 0.75)]
                n_errs = [abs(float(wc[r] - wt[r])) * mm_px for r in n_rows if wt[r] > 2.0]
                if n_errs:
                    out["neck_width_mean_err_mm"] = round(float(np.mean(n_errs)), 2)
                    out["neck_width_max_err_mm"] = round(float(np.max(n_errs)), 2)
            # Front z-buffer jaw depth step at chin midline (catches neck web when < 8mm!)
            mid_c = int(round(float(np.median(np.nonzero(f_cur)[1])))) if np.any(f_cur) else res // 2
            c_band = slice(max(0, mid_c - 3), min(res, mid_c + 4))
            r_above = slice(max(0, y_ch), min(res, y_ch + max(4, int(0.14 * hh))))
            r_below = slice(max(0, y_ch - max(5, int(0.16 * hh))), max(1, y_ch - 1))
            za, zb = f_zbuf[r_above, c_band], f_zbuf[r_below, c_band]
            if np.any(za > -1e8) and np.any(zb > -1e8):
                out["front_jaw_step_mm"] = round((float(np.percentile(za[za > -1e8], 90)) - float(np.median(zb[zb > -1e8]))) * 1000.0, 2)

    # 2. Side profile, chin depth/height, submental sag & jowl drop
    if s_tgt is not None and np.any(s_tgt):
        s_tgt_f = fill_interior_holes(s_tgt)
        s_cur, _, _ = rasterize_ortho_zbuf(v, t, "left", center, half_ext, res)
        siou, smean, sp95 = sdf_mod._pair_metrics_edt(s_cur[r_eval0:, :], s_tgt_f[r_eval0:, :], mm_px)
        out["side_roi_iou"] = round(siou, 4)
        out["side_roi_mean_mm"] = round(smean, 2)
        out["side_roi_p95_mm"] = round(sp95, 2)
        ts = _detect_side_chin_throat(s_tgt_f)
        cs = _detect_side_chin_throat(s_cur)
        if ts is not None and cs is not None:
            t_cr, t_men, t_pog, t_xp, t_cerv, t_xc = ts
            c_cr, c_men, c_pog, c_xp, c_cerv, c_xc = cs
            out["chin_depth_err_mm"] = round((c_xp - t_xp) * mm_px, 2)
            out["chin_height_err_mm"] = round((c_men - t_men) * mm_px, 2)
            out["throat_depth_err_mm"] = round((c_xc - t_xc) * mm_px, 2)
            # Submental sag: excess foreground pixels of s_cur projecting into under-chin background below chin-to-cervical chord
            ant_c, _ = _side_full_front_curve(s_cur)
            ant_t, _ = _side_full_front_curve(s_tgt_f)
            sub_rows = range(min(t_cerv, t_men), max(t_cerv, t_men) + 1)
            sags = [max(0.0, float(ant_c[r] - ant_t[r])) * mm_px for r in sub_rows if np.isfinite(ant_c[r]) and np.isfinite(ant_t[r])]
            out["submental_sag_max_mm"] = round(max(sags) if sags else 0.0, 2)
            # Jowl drop in 3D: lowest Z of lateral lower-face vs menton Z
            w_px_m = mm_px / 1000.0
            z_men = float(center[2]) + (float(t_men) * w_px_m - float(half_ext))
            z_top_w = float(center[2]) + (float(t_cr) * w_px_m - float(half_ext))
            hh_m = max(z_top_w - z_men, 0.05)
            xm = float(np.median(v[:, 0]))
            head_hw = max(float(np.percentile(np.abs(v[v[:, 2] >= z_men, 0] - xm), 95)) if np.any(v[:, 2] >= z_men) else 0.07, 0.03)
            y_cerv_w = float(center[1]) - (float(t_xc) * w_px_m - float(half_ext))
            jowl_m = (np.abs(v[:, 0] - xm) >= 0.30 * head_hw) & (np.abs(v[:, 0] - xm) <= 0.65 * head_hw) & (v[:, 1] < y_cerv_w - 0.005) & (v[:, 2] < z_men + 0.18 * hh_m) & (v[:, 2] > z_men - 0.12 * hh_m)
            out["jowl_drop_mm"] = round((float(v[jowl_m, 2].min()) - z_men) * 1000.0, 2) if np.any(jowl_m) else 0.0

    # 3. Collar seam & inverted triangle guards
    if collar_ref is not None and collar_mask is not None and np.any(collar_mask):
        out["collar_seam_max_mm"] = round(float(np.max(np.linalg.norm(v[collar_mask] - collar_ref[collar_mask], axis=1))) * 1000.0, 3)
    if v_ref_inv is not None and len(v_ref_inv) == len(v):
        na = np.cross(v_ref_inv[t[:, 1]] - v_ref_inv[t[:, 0]], v_ref_inv[t[:, 2]] - v_ref_inv[t[:, 0]])
        nb = np.cross(v[t[:, 1]] - v[t[:, 0]], v[t[:, 2]] - v[t[:, 0]])
        la, lb = np.linalg.norm(na, axis=1), np.linalg.norm(nb, axis=1)
        ok = la > 1e-12
        dots = np.sum(na[ok] * nb[ok], axis=1) / np.maximum(la[ok] * lb[ok], 1e-18)
        out["head_inv_tris"] = int(np.count_nonzero((lb[ok] <= 1e-12) | (dots < 0.0)))
    return out
