# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy vectorized 2D EDT, sub-pixel coverage SDF, integral-image resampling, and view alignment.

Zero ``bpy``, zero SciPy, and zero UI dependencies.
"""

import math
import numpy as np

from . import char_conform_sil2d_lm as sil_lm, ref_board_overlay

_VALID_VIEWS, _VERT_VIEWS = ("front", "back", "left", "right", "top"), ("front", "back", "left", "right")
_OPPOSITE_PAIRS = (("front", "back"), ("left", "right"))
_OPP_MAP = {"front": "back", "back": "front", "left": "right", "right": "left"}


class _MaskDict(dict):
    """Dict of 2D boolean masks carrying optional ``.coverage_masks`` float64 arrays."""


def _dilate1(mask):
    p = np.pad(mask, 1, mode="constant", constant_values=False)
    return p[:-2, :-2] | p[:-2, 1:-1] | p[:-2, 2:] | p[1:-1, :-2] | p[1:-1, 1:-1] | p[1:-1, 2:] | p[2:, :-2] | p[2:, 1:-1] | p[2:, 2:]


def _bilinear_sample(grid, px, py):
    h, w = grid.shape
    x, y = np.clip(px, 0.0, float(w - 1)), np.clip(py, 0.0, float(h - 1))
    x0, y0 = np.floor(x).astype(np.int64), np.floor(y).astype(np.int64)
    x1, y1, fx, fy = np.minimum(x0 + 1, w - 1), np.minimum(y0 + 1, h - 1), x - x0, y - y0
    return (1.0 - fy) * ((1.0 - fx) * grid[y0, x0] + fx * grid[y0, x1]) + fy * ((1.0 - fx) * grid[y1, x0] + fx * grid[y1, x1])


def _edt2d_sq(seed_mask):
    """Bit-exact float32 squared 2D Euclidean distance transform via chunked tropical sweep."""
    seed = np.asarray(seed_mask, dtype=bool)
    h, w = seed.shape
    inf = np.float32(max(1e9, 4.0 * float(h * h + w * w)))
    if h == 0 or w == 0 or not np.any(seed): return np.full((h, w), inf, dtype=np.float32)
    dx, one = np.full((h, w), inf, dtype=np.float32), np.float32(1.0)
    dx[:, 0] = np.where(seed[:, 0], np.float32(0.0), inf)
    for x in range(1, w): dx[:, x] = np.where(seed[:, x], np.float32(0.0), dx[:, x - 1] + one)
    for x in range(w - 2, -1, -1): dx[:, x] = np.minimum(dx[:, x], dx[:, x + 1] + one)
    f2, valid = np.where(dx < inf * np.float32(0.5), dx * dx, inf), np.any(seed, axis=1)
    vy, f2_t = np.flatnonzero(valid).astype(np.float32), np.ascontiguousarray(f2[valid].T)
    dy2 = (np.arange(h, dtype=np.float32)[:, None] - vy[None, :]) ** 2
    out_t, cy = np.empty((w, h), dtype=np.float32), max(1, min(32, (8 * 1024 * 1024) // max(1, w * len(vy) * 4)))
    for y0 in range(0, h, cy):
        out_t[:, y0:min(h, y0 + cy)] = np.min(f2_t[:, None, :] + dy2[None, y0:min(h, y0 + cy), :], axis=2)
    return np.ascontiguousarray(out_t.T)


def _smooth_3x3(arr):
    p = np.pad(arr, 1, mode="edge")
    hx = 0.25 * p[:, :-2] + 0.5 * p[:, 1:-1] + 0.25 * p[:, 2:]
    return 0.25 * hx[:-2, :] + 0.5 * hx[1:-1, :] + 0.25 * hx[2:, :]
def _grad_unit(sdf, smooth_grad=False):
    gy, gx = np.gradient(sdf)
    if smooth_grad: gx, gy = _smooth_3x3(gx), _smooth_3x3(gy)
    mag = np.hypot(gx, gy); good = mag > 1e-6; safe = np.where(good, mag, 1.0)
    return np.where(good, gx / safe, 0.0), np.where(good, gy / safe, 0.0)
def _base_sdf(m):
    h, w, cnt = m.shape[0], m.shape[1], int(np.count_nonzero(m))
    if cnt == 0 or cnt == m.size:
        return np.full((h, w), float(max(h, w)) * (-1.0 if cnt == m.size else 1.0), dtype=np.float64), True
    d_in = np.sqrt(np.maximum(_edt2d_sq(~m).astype(np.float64), 0.0))
    d_out = np.sqrt(np.maximum(_edt2d_sq(m).astype(np.float64), 0.0))
    return np.where(m, -(d_in - 0.5), d_out - 0.5), False
def compute_mask_sdf(mask_bool, smooth_grad=False):
    """Return exact signed Euclidean distance ``(sdf, grad_x, grad_y)`` (``< 0`` inside, ``> 0`` outside)."""
    m = np.asarray(mask_bool, dtype=bool)
    if m.ndim != 2 or m.size == 0: raise ValueError("compute_mask_sdf requires a non-empty 2D boolean mask")
    sdf, const = _base_sdf(m)
    return (sdf, np.zeros_like(sdf), np.zeros_like(sdf)) if const else (sdf, *_grad_unit(sdf, smooth_grad=smooth_grad))
def compute_coverage_sdf(cov, smooth_grad=False):
    """Return sub-pixel signed Euclidean distance ``(sdf, gx, gy)`` from coverage ``c in [0, 1]``."""
    c = np.clip(np.asarray(cov, dtype=np.float64), 0.0, 1.0)
    if c.ndim != 2 or c.size == 0: raise ValueError("compute_coverage_sdf requires a non-empty 2D coverage array")
    sdf0, const = _base_sdf(c >= 0.5)
    if const: return sdf0, np.zeros_like(sdf0), np.zeros_like(sdf0)
    sdf = np.where((c > 0.02) & (c < 0.98) & (np.abs(sdf0) <= 1.2), 0.5 - c, sdf0)
    return (sdf, *_grad_unit(sdf, smooth_grad=smooth_grad))


def chamfer_edge_dist(mask):
    """3-pass isotropic (1, sqrt(2)) Chamfer distance inward from the exterior boundary (< 1 ms)."""
    m = np.asarray(mask, dtype=bool)
    if m.ndim != 2 or not np.any(m): return np.zeros(m.shape, dtype=np.float32)
    d, one, dw = np.where(m, np.float32(4.0), np.float32(0.0)), np.float32(1.0), np.float32(1.4142135)
    for _ in range(3):
        p = np.pad(d, 1, mode="constant", constant_values=np.float32(0.0))
        orth = np.minimum(np.minimum(p[:-2, 1:-1], p[2:, 1:-1]), np.minimum(p[1:-1, :-2], p[1:-1, 2:])) + one
        diag = np.minimum(np.minimum(p[:-2, :-2], p[:-2, 2:]), np.minimum(p[2:, :-2], p[2:, 2:])) + dw
        d = np.where(m, np.minimum(d, np.minimum(orth, diag)), np.float32(0.0))
    return d


def _boundary_mask(mask):
    m = np.asarray(mask, dtype=bool)
    if m.ndim != 2 or not np.any(m): return np.zeros_like(m, dtype=bool)
    p = np.pad(m, 1, mode="constant", constant_values=False)
    return m & (~(p[1:-1, 1:-1] & p[:-2, 1:-1] & p[2:, 1:-1] & p[1:-1, :-2] & p[1:-1, 2:]))


def _strip_small_islands(mask, min_frac=0.005):
    p = np.pad(mask, ((0, 0), (1, 1)), mode="constant", constant_values=False)
    diff = p[:, 1:].astype(np.int8) - p[:, :-1].astype(np.int8)
    ry_s, rx_s = np.nonzero(diff == 1); rx_e = np.nonzero(diff == -1)[1]; n_r = len(ry_s)
    if n_r <= 1: return mask
    parent, sizes, ry_l, s_l, e_l = list(range(n_r)), (rx_e - rx_s).tolist(), ry_s.tolist(), rx_s.tolist(), rx_e.tolist()
    def _find(x):
        while parent[x] != x: parent[x] = parent[parent[x]]; x = parent[x]
        return x
    rs = np.flatnonzero(np.concatenate([[True], ry_s[1:] != ry_s[:-1], [True]]))
    for idx in range(len(rs) - 2):
        a0, a1, b0, b1 = int(rs[idx]), int(rs[idx + 1]), int(rs[idx + 1]), int(rs[idx + 2])
        if ry_l[b0] != ry_l[a0] + 1: continue
        i, j = a0, b0
        while i < a1 and j < b1:
            if s_l[i] <= e_l[j] and s_l[j] <= e_l[i]:
                ra, rb = _find(i), _find(j)
                if ra != rb:
                    if sizes[ra] < sizes[rb]: ra, rb = rb, ra
                    parent[rb] = ra; sizes[ra] += sizes[rb]
            if e_l[i] < e_l[j]: i += 1
            else: j += 1
    roots = [_find(k) for k in range(n_r)]
    thresh = max(1, int(min_frac * float(max(sizes[r] for r in roots))))
    drop = [k for k in range(n_r) if sizes[roots[k]] < thresh]
    if not drop: return mask
    out = mask.copy()
    for k in drop: out[ry_l[k], s_l[k]:e_l[k]] = False
    return out


def clean_mask_specks(mask):
    """Strip isolated 1-2px noise specks and small (< 0.5%) disconnected watermark/label islands."""
    m = np.asarray(mask, dtype=bool)
    cnt = int(np.count_nonzero(m)) if m.ndim == 2 else 0
    if m.ndim != 2 or cnt < 64 or min(m.shape) < 32: return m.copy()
    p = np.pad(m, 1, mode="constant", constant_values=False)
    nb = p[:-2, :-2].astype(np.uint8) + p[:-2, 1:-1] + p[:-2, 2:] + p[1:-1, :-2] + p[1:-1, 2:] + p[2:, :-2] + p[2:, 1:-1] + p[2:, 2:]
    cleaned = _strip_small_islands(m & (nb >= 2), min_frac=0.005)
    kept = int(np.count_nonzero(cleaned))
    return cleaned if (kept > 0 and kept >= int(0.88 * cnt)) else m.copy()


def _box_resample_2d(arr, sy_c, sx_c, wy, wx):
    a = np.asarray(arr, dtype=np.float64); ih, iw = a.shape
    def _ev(cs, pos, ax):
        n = cs.shape[ax] - 1; t = np.clip(pos, 0.0, float(n)); i0 = np.floor(t).astype(np.int64); i1, f = np.minimum(i0 + 1, n), t - i0
        return (cs[:, i0] + f[None, :] * (cs[:, i1] - cs[:, i0])) if ax == 1 else (cs[i0, :] + f[:, None] * (cs[i1, :] - cs[i0, :]))
    cs_x = np.zeros((ih, iw + 1), dtype=np.float64); cs_x[:, 1:] = np.cumsum(a, axis=1)
    hx = (_ev(cs_x, sx_c + 0.5 * wx, 1) - _ev(cs_x, sx_c - 0.5 * wx, 1)) / max(wx, 1e-8)
    cs_y = np.zeros((ih + 1, len(sx_c)), dtype=np.float64); cs_y[1:, :] = np.cumsum(hx, axis=0)
    return np.clip((_ev(cs_y, sy_c + 0.5 * wy, 0) - _ev(cs_y, sy_c - 0.5 * wy, 0)) / max(wy, 1e-8), 0.0, 1.0)


def _resample_coverage(arr, res):
    """Endpoint-aligned aspect-preserving integral-image resample of 2D coverage onto ``(res, res)``."""
    a = np.clip(np.asarray(arr, dtype=np.float64), 0.0, 1.0); ih, iw = a.shape
    if ih == res and iw == res: return a.copy()
    side_span, u = float(max(max(ih, iw) - 1, 1)), np.linspace(0.0, 1.0, res, dtype=np.float64) - 0.5
    wb = max(side_span / float(max(res - 1, 1)), 1.0)
    return _box_resample_2d(a, 0.5 * float(ih) + u * side_span, 0.5 * float(iw) + u * side_span, wb, wb)


def _resample_mask(mask, res):
    """Endpoint-aligned aspect-preserving letterbox resample of a 2D boolean mask onto ``(res, res)``."""
    m = clean_mask_specks(mask)
    if m.shape == (res, res): return m
    cov = _resample_coverage(m.astype(np.float64), res)
    return (cov >= 0.5) if (np.any(cov >= 0.5) or not np.any(m)) else (cov > 0.25)


def _place_cov_iso(arr, res, y0_out, cx_out, px_per_src, y_lo, x_ref):
    inv_s, idx = 1.0 / max(float(px_per_src), 1e-8), np.arange(res, dtype=np.float64)
    wb = max(inv_s, 1.0)
    return _box_resample_2d(arr, float(y_lo) + 0.5 + (idx - float(y0_out)) * inv_s, float(x_ref) + 0.5 + (idx - float(cx_out)) * inv_s, wb, wb)


def align_opposite_views(masks, covs, warnings, *, max_shift=4, pairs=_OPPOSITE_PAIRS, half_ext=None):
    """Align opposite views (front/back, left/right) within ``+-max_shift`` px by IoU with sub-pixel refinement."""
    from . import char_conform_head_roi as head_roi
    for va, vb in pairs:
        if va not in masks or vb not in masks: continue
        ma, mb_m = masks[va], masks[vb][:, ::-1]
        h, w, aa, ab = ma.shape[0], ma.shape[1], int(np.count_nonzero(ma)), int(np.count_nonzero(mb_m))
        if aa == 0 or ab == 0: continue
        grid, best_iou, bdx, bdy = np.zeros((2 * max_shift + 1, 2 * max_shift + 1)), -1.0, 0, 0
        for iy, dy in enumerate(range(-max_shift, max_shift + 1)):
            ya0, ya1, yb0, yb1 = max(0, dy), min(h, h + dy), max(0, -dy), min(h, h - dy)
            for ix, dx in enumerate(range(-max_shift, max_shift + 1)):
                xa0, xa1, xb0, xb1 = max(0, dx), min(w, w + dx), max(0, -dx), min(w, w - dx)
                inter = int(np.count_nonzero(ma[ya0:ya1, xa0:xa1] & mb_m[yb0:yb1, xb0:xb1]))
                iou = float(inter) / float(max(aa + ab - inter, 1)); grid[iy, ix] = iou
                if iou > best_iou: best_iou, bdx, bdy = iou, dx, dy
        ix0, iy0, sdx, sdy = bdx + max_shift, bdy + max_shift, float(bdx), float(bdy)
        if 0 < ix0 < 2 * max_shift and (den := grid[iy0, ix0 - 1] - 2.0 * grid[iy0, ix0] + grid[iy0, ix0 + 1]) < -1e-6:
            sdx += float(np.clip(0.5 * (grid[iy0, ix0 - 1] - grid[iy0, ix0 + 1]) / den, -0.5, 0.5))
        if 0 < iy0 < 2 * max_shift and (den := grid[iy0 - 1, ix0] - 2.0 * grid[iy0, ix0] + grid[iy0 + 1, ix0]) < -1e-6:
            sdy += float(np.clip(0.5 * (grid[iy0 - 1, ix0] - grid[iy0 + 1, ix0]) / den, -0.5, 0.5))
        if abs(sdx) > 0.05 or abs(sdy) > 0.05:
            cb_m = (covs[vb] if (covs and vb in covs) else masks[vb].astype(np.float64))[:, ::-1]
            yy, xx = np.mgrid[0:h, 0:w].astype(np.float64); sx, sy = xx - sdx, yy - sdy
            ok = (sx >= 0.0) & (sx <= float(w - 1)) & (sy >= 0.0) & (sy <= float(h - 1))
            sh = np.zeros((h, w), dtype=np.float64)
            if np.any(ok): sh[ok] = _bilinear_sample(cb_m, sx[ok], sy[ok])
            sh = sh[:, ::-1]
            if covs is not None: covs[vb] = sh
            masks[vb] = sh >= 0.5
            head_roi.shift_xform_opposite(getattr(masks, "view_xform", None), vb, sdx, sdy, half_ext, h)
        fiou = float(np.count_nonzero(masks[va] & masks[vb][:, ::-1])) / float(max(int(np.count_nonzero(masks[va] | masks[vb][:, ::-1])), 1))
        if fiou < 0.90: warnings.append(f"opposite views '{va}'/'{vb}' IoU is {fiou:.3f} (< 0.90); check turnaround consistency")


def _check_front_side_z_consistency(masks, warnings):
    fb = masks.get("front") if "front" in masks else (masks["back"][:, ::-1] if "back" in masks else None)
    sd = masks.get("left") if "left" in masks else (masks["right"][:, ::-1] if "right" in masks else None)
    if fb is None or sd is None or not (np.any(fb) and np.any(sd)): return
    f_ys, f_xs = np.nonzero(fb)
    if len(f_ys) < 64: return
    fy0, fy1 = int(f_ys.min()), int(f_ys.max()); fh = max(float(fy1 - fy0), 1.0)
    if fh < 40.0: return
    f_neck, f_groin = sil_lm._detect_neck_groin(fb, float(np.median(f_xs)), fy0, fy1, fh, "FULL_BODY")
    sc = sil_lm.extract_side_core(sd)
    if len(sc) < 32: return
    sc = sil_lm.clean_side_core_merges(sc, sil_lm.extract_side_detached_arm(sd, sc))
    sy0, sy1 = min(sc), max(sc); sh = max(float(sy1 - sy0), 1.0)
    s_band = [ry for ry in sc if sy0 + 0.76 * sh <= ry <= sy0 + 0.92 * sh]
    if s_band and (dn := abs((f_neck - fy0) / fh - (min(s_band, key=lambda r: sc[r][1] - sc[r][0] + 1) - sy0) / sh)) > 0.05:
        warnings.append(f"front vs side neck Z-fraction diverges by {dn * 100.0:.1f}% (> 5%)")
    fx = np.nonzero(sd[sy0:sy0 + max(2, int(0.07 * sh))])[1]; sx = np.nonzero(sd[sy0 + int(0.10 * sh):sy0 + int(0.24 * sh)])[1]
    post_i = 1 if (len(fx) and len(sx) and float(np.median(fx)) < float(np.median(sx))) else 0
    g_band = sorted(ry for ry in sc if sy0 + 0.40 * sh <= ry <= sy0 + 0.56 * sh)
    if len(g_band) >= 6:
        s_gl = max(g_band, key=lambda r: sc[r][1]) if post_i else min(g_band, key=lambda r: sc[r][0])
        sub = [ry for ry in g_band if s_gl - max(4, int(0.10 * sh)) <= ry <= s_gl and (ry + 2) in sc and (ry - 2) in sc]
        if sub:
            s_gr = max(sub, key=lambda r: (sc[r + 2][1] - sc[r - 2][1]) if post_i else (sc[r - 2][0] - sc[r + 2][0]))
            if (dg := abs((f_groin - fy0) / fh - (s_gr - sy0) / sh)) > 0.05:
                warnings.append(f"front vs side groin Z-fraction diverges by {dg * 100.0:.1f}% (> 5%)")


def normalize_uncalibrated_masks(view_masks, res, sv, coverage_masks=None):
    """Aspect-preserving letterbox normalization + opposite-view alignment + consistency warnings."""
    cleaned, clean_cov, warnings = {}, {}, []
    for k, m in (view_masks or {}).items():
        vk = str(k).lower()
        if vk not in _VALID_VIEWS or m is None: continue
        cm = clean_mask_specks(m)
        if not np.any(cm): continue
        cleaned[vk] = cm
        rc = coverage_masks.get(vk, coverage_masks.get(k)) if isinstance(coverage_masks, dict) else None
        clean_cov[vk] = np.where(_dilate1(cm), np.clip(np.asarray(rc, dtype=np.float64), 0.0, 1.0), 0.0) if (rc is not None and np.asarray(rc).shape == cm.shape) else cm.astype(np.float64)
    if not cleaned: return _MaskDict(), {}, np.zeros(3, dtype=np.float64), 0.5, warnings
    v_vert, stats, worst_hx = [v for v in _VERT_VIEWS if v in cleaned], {}, 0.0
    for vid in v_vert:
        ys, xs = np.nonzero(cleaned[vid])
        ylo, xmed, sh = float(ys.min()), float(np.median(xs)), max(float(ys.max() - ys.min()), 1.0)
        worst_hx = max(worst_hx, max(xmed - float(xs.min()), float(xs.max()) - xmed) / sh); stats[vid] = (ylo, sh, xmed)
    v_frac = min(0.84, 0.44 / max(worst_hx, 1e-6)) if v_vert else 0.84
    y0_o, y1_o, mid_o = 0.5 * (1.0 - v_frac) * float(res - 1), (1.0 - 0.5 * (1.0 - v_frac)) * float(res - 1), 0.5 * float(res - 1)
    out, out_cov = _MaskDict(), {}
    for vid in v_vert:
        ylo, sh, xmed = stats[vid]
        co = _place_cov_iso(clean_cov[vid], res, y0_o, mid_o, (y1_o - y0_o) / sh, ylo, xmed)
        if np.any(co >= 0.5): out[vid], out_cov[vid] = (co >= 0.5), co
    if isinstance(coverage_masks, dict) and "front_jaw" in coverage_masks and "front" in stats and coverage_masks["front_jaw"] is not None:
        ylo, sh, xmed = stats["front"]
        cj = _place_cov_iso(np.asarray(coverage_masks["front_jaw"], dtype=np.float64), res, y0_o, mid_o, (y1_o - y0_o) / sh, ylo, xmed)
        if np.any(cj >= 0.5): out_cov["front_jaw"] = cj
    if "top" in cleaned:
        ys, xs = np.nonzero(cleaned["top"])
        ylo, sw, sh = float(ys.min()), max(float(xs.max() - xs.min()), 1.0), max(float(ys.max() - ys.min()), 1.0)
        px_s = (v_frac * float(res - 1)) / max(sw, sh)
        for fb in ("front", "back"):
            if fb in out and len(fx := np.flatnonzero(np.any(out[fb], axis=0))) >= 2: px_s = min(px_s, float(fx[-1] - fx[0]) / sw); break
        ct = _place_cov_iso(clean_cov["top"], res, mid_o - (float(np.median(ys)) - ylo) * px_s, mid_o, px_s, ylo, float(np.median(xs)))
        if np.any(ct >= 0.5): out["top"], out_cov["top"] = (ct >= 0.5), ct
    if len(sv):
        lo, hi = sv.min(axis=0), sv.max(axis=0); center, sp = 0.5 * (lo + hi), hi - lo
        half_ext = max(0.05, 0.5 * float(sp[2]) / v_frac, 0.5 * float(max(sp[0], sp[1])) / 0.92) if v_vert else max(0.05, 0.5 * float(max(sp[0], sp[1])) / v_frac)
    else: center, half_ext = np.zeros(3, dtype=np.float64), 0.5
    from . import char_conform_head_roi as head_roi
    nat_lu = coverage_masks.get("_native_luma") if isinstance(coverage_masks, dict) else None
    out.view_xform = head_roi.build_uncalibrated_xforms(stats, res, y0_o, y1_o, mid_o, center, half_ext, clean_cov, native_luma=nat_lu)
    align_opposite_views(out, out_cov, warnings, half_ext=half_ext)
    _check_front_side_z_consistency(out, warnings); out.coverage_masks = out_cov
    return out, out_cov, center, float(half_ext), warnings


def _sat_sample_uv(cov, u_n, v_n, ok, hu, hv):
    ih, iw = cov.shape; sat = np.zeros((ih + 1, iw + 1), dtype=np.float64); sat[1:, 1:] = np.cumsum(np.cumsum(cov, axis=0), axis=1)
    out = np.zeros(u_n.shape, dtype=np.float64)
    if not np.any(ok): return out
    sx, sy = u_n[ok] * float(max(iw - 1, 1)) + 0.5, v_n[ok] * float(max(ih - 1, 1)) + 0.5
    y0, y1, x0, x1 = sy - 0.5 * hv, sy + 0.5 * hv, sx - 0.5 * hu, sx + 0.5 * hu
    out[ok] = np.clip((_bilinear_sample(sat, x1, y1) - _bilinear_sample(sat, x1, y0) - _bilinear_sample(sat, x0, y1) + _bilinear_sample(sat, x0, y0)) / max(hu * hv, 1e-8), 0.0, 1.0)
    return out


def project_ref_empties(src_verts, empty_specs, resolution=320, *, return_coverage=False):
    """Project aligned ``Angelo_Ref_*`` planes onto shared in-plane bounds with continuous coverage."""
    sv = np.asarray(src_verts, dtype=np.float64).reshape(-1, 3)
    lo, hi = (sv.min(axis=0).copy(), sv.max(axis=0).copy()) if len(sv) else (np.zeros(3), np.ones(3))
    aligned, fallback = {}, {}
    for vid, spec in (empty_specs or {}).items():
        raw_fg, disp, off, mw, raw_cov = spec[0], spec[1], spec[2], spec[3], (spec[4] if len(spec) >= 5 else None)
        if raw_cov is None and np.issubdtype(np.asarray(raw_fg).dtype, np.floating): raw_cov, raw_fg = np.asarray(raw_fg), np.asarray(raw_fg) >= 0.5
        fg = clean_mask_specks(raw_fg)
        if not np.any(fg): continue
        cov_src = np.where(_dilate1(fg), np.clip(np.asarray(raw_cov, dtype=np.float64), 0.0, 1.0), 0.0) if (raw_cov is not None and np.asarray(raw_cov).shape == fg.shape) else fg.astype(np.float64)
        ih, iw = fg.shape; pw, ph, ox, oy = max(1e-5, float(disp) * iw / max(iw, ih)), max(1e-5, float(disp) * ih / max(iw, ih)), float(off[0]), float(off[1])
        rx, ux, dx = ref_board_overlay._VIEW_BASES[vid]; r_ax, u_ax, d_ax = np.array(rx, dtype=np.float64), np.array(ux, dtype=np.float64), np.array(dx, dtype=np.float64)
        ex, ey = mw[:3, 0], mw[:3, 1]; ex_n, ey_n = float(np.linalg.norm(ex)), float(np.linalg.norm(ey))
        if ex_n <= 1e-6 or ey_n <= 1e-6 or abs(float(np.dot(ex, r_ax) * np.dot(ey, u_ax) - np.dot(ex, u_ax) * np.dot(ey, r_ax))) / max(ex_n * ey_n, 1e-12) < 0.5:
            fallback[vid] = (fg, cov_src); continue
        aligned[vid] = (cov_src, ih, iw, pw, ph, ox, oy, mw, r_ax, u_ax, d_ax, spec[5] if len(spec) >= 6 else None); ys, xs = np.nonzero(fg)
        corners = [(mw @ np.array([(u + ox) * pw, (v + oy) * ph, 0.0, 1.0]))[:3] for u in (float(xs.min()) / iw, float(xs.max() + 1) / iw) for v in (float(ys.min()) / ih, float(ys.max() + 1) / ih)]
        for ax in (i for i in range(3) if abs(rx[i]) > 0.5 or abs(ux[i]) > 0.5):
            vals = [float(p[ax]) for p in corners]; lo[ax], hi[ax] = min(lo[ax], min(vals)), max(hi[ax], max(vals))
    if not aligned:
        fb_m, fb_c = _MaskDict({k: v[0] for k, v in fallback.items()}), {k: v[1] for k, v in fallback.items()}; fb_m.coverage_masks = fb_c
        return (fb_m, fb_c, None) if return_coverage else (fb_m, None)
    center, half_ext, res = 0.5 * (lo + hi), max(0.05, 0.5 * float(np.max(hi - lo)) * 1.10), max(64, min(512, int(resolution)))
    rc, uc = np.meshgrid(*([np.linspace(-float(half_ext), float(half_ext), res, dtype=np.float64)] * 2))
    masks, covs, scale, px_step = _MaskDict(), {}, float(res - 1) / (2.0 * float(half_ext)), (2.0 * float(half_ext)) / float(max(res - 1, 1))
    for vid, (cov_src, ih, iw, pw, ph, ox, oy, mw, r_ax, u_ax, d_ax, jaw_src) in aligned.items():
        loc, ex, ey = mw[:3, 3], mw[:3, 0], mw[:3, 1]; ex2, ey2 = max(1e-8, float(np.dot(ex, ex))), max(1e-8, float(np.dot(ey, ey)))
        rel = ((center - loc) - float(np.dot(center - loc, d_ax)) * d_ax)[None, None, :] + rc[:, :, None] * r_ax + uc[:, :, None] * u_ax
        u_n, v_n = ((rel @ ex) / ex2) / pw - ox, ((rel @ ey) / ey2) / ph - oy
        ok = (u_n >= 0.0) & (u_n <= 1.0) & (v_n >= 0.0) & (v_n <= 1.0)
        hu = max(1.0, px_step * math.hypot(float(np.dot(r_ax, ex)), float(np.dot(u_ax, ex))) / (ex2 * pw) * float(iw))
        hv = max(1.0, px_step * math.hypot(float(np.dot(r_ax, ey)), float(np.dot(u_ax, ey))) / (ey2 * ph) * float(ih))
        if np.any((co := _sat_sample_uv(cov_src, u_n, v_n, ok, hu, hv)) >= 0.5): masks[vid], covs[vid] = (co >= 0.5), co
        if vid == "front" and jaw_src is not None and np.asarray(jaw_src).shape == (ih, iw):
            if np.any((cj := _sat_sample_uv(np.asarray(jaw_src, dtype=np.float64), u_n, v_n, ok, hu, hv)) >= 0.5): covs["front_jaw"] = cj
    for vid, (fg, cov_src) in fallback.items():
        ys, xs = np.nonzero(fg); rx, ux, _dx = ref_board_overlay._VIEW_BASES[vid]; c_pts = np.array([lo, hi], dtype=np.float64) - center[None, :]
        rc_b, uc_b = c_pts @ np.array(rx, dtype=np.float64), c_pts @ np.array(ux, dtype=np.float64)
        y0_o, y1_o = (min(uc_b) + half_ext) * scale, (max(uc_b) + half_ext) * scale
        co = _place_cov_iso(cov_src, res, y0_o, (0.5 * (rc_b[0] + rc_b[1]) + half_ext) * scale, max(y1_o - y0_o, 1.0) / max(float(ys.max() - ys.min()), 1.0), float(ys.min()), float(np.median(xs)))
        if np.any(co >= 0.5): masks[vid], covs[vid] = (co >= 0.5), co
    from . import char_conform_head_roi as head_roi
    nat_lu = {k: sp[6] for k, sp in (empty_specs or {}).items() if len(sp) >= 7 and sp[6] is not None}
    masks.view_xform = head_roi.build_calibrated_xforms(aligned, fallback, center, half_ext, res, lo, hi, native_luma=nat_lu)
    masks.coverage_masks = covs; bounds = (center, float(half_ext))
    return (masks, covs, bounds) if return_coverage else (masks, bounds)


def _pair_metrics_edt(cur_mask, tgt_mask, mm_px):
    inter, union = int(np.count_nonzero(cur_mask & tgt_mask)), int(np.count_nonzero(cur_mask | tgt_mask))
    iou = float(inter) / float(union) if union > 0 else 1.0
    bt, br = _boundary_mask(cur_mask), _boundary_mask(tgt_mask)
    if not np.any(bt) or not np.any(br): return iou, 0.0, 0.0
    both = np.concatenate([np.sqrt(np.maximum(_edt2d_sq(br)[bt].astype(np.float64), 0.0)),
                           np.sqrt(np.maximum(_edt2d_sq(bt)[br].astype(np.float64), 0.0))])
    return iou, float(np.mean(both)) * mm_px, float(np.percentile(both, 95)) * mm_px


def measure_view(verts, tris, vid, tgt_mask, center, half_ext, res, *, z_min_clip=None, cur_mask_cache=None, fov_deg=0.0):
    """Exact-EDT silhouette IoU & outline mm measurement, with optional cranial clip above ``z_min_clip``."""
    vkey, cur_mask = str(vid).lower(), None
    if cur_mask_cache is not None:
        if vkey in cur_mask_cache: cur_mask = cur_mask_cache[vkey]
        elif float(fov_deg) <= 0.0 and _OPP_MAP.get(vkey) in cur_mask_cache:
            cur_mask = cur_mask_cache[_OPP_MAP[vkey]][:, ::-1]; cur_mask_cache[vkey] = cur_mask
    if cur_mask is None:
        cur_mask = sil_lm.rasterize_ortho_mask_fast(verts, tris, vkey, center, half_ext, res, fov_deg=fov_deg)
        if cur_mask_cache is not None: cur_mask_cache[vkey] = cur_mask
    mm_px = (2.0 * float(half_ext) * 1000.0) / float(max(1, res - 1))
    iou, mean_mm, p95_mm = _pair_metrics_edt(cur_mask, tgt_mask, mm_px)
    if z_min_clip is None: return iou, mean_mm, p95_mm
    if vkey in _VERT_VIEWS:
        r0 = int(np.clip(math.floor((float(z_min_clip) - float(center[2]) + float(half_ext)) / max((2.0 * float(half_ext)) / float(max(1, res - 1)), 1e-9)), 0, res - 1))
        c_iou, _cm, c_p95 = _pair_metrics_edt(cur_mask[r0:, :], tgt_mask[r0:, :], mm_px)
        return iou, mean_mm, p95_mm, c_iou, c_p95
    return iou, mean_mm, p95_mm, iou, p95_mm


def extract_front_jaw_mask(rgb_or_luma, fg_mask, *, region="AUTO"):
    """Extract pure-NumPy front face/jawline coverage mask when RGB shading or ink reveals a chin occluded by the neck."""
    fg = np.asarray(fg_mask, dtype=bool)
    if fg.ndim != 2 or not np.any(fg): return None
    h, w = fg.shape
    arr = np.asarray(rgb_or_luma, dtype=np.float64)
    if arr.ndim == 3 and arr.shape[:2] == (h, w) and arr.shape[2] >= 3:
        lum = 0.299 * arr[:, :, 0] + 0.587 * arr[:, :, 1] + 0.114 * arr[:, :, 2]
    elif arr.ndim == 2 and arr.shape == (h, w): lum = arr
    else: return None
    if float(np.max(lum)) > 1.5: lum = lum / 255.0
    ys, xs = np.nonzero(fg); y0, y1 = int(ys.min()), int(ys.max()); full_h = max(float(y1 - y0), 1.0)
    if full_h < 32.0: return None
    mx = float(np.median(xs))
    if str(region or "AUTO").upper() == "HEAD": sp = sil_lm.head_cranial_row_span(fg); yn, yt = sp[0], sp[1]
    else:
        yn, _gr = sil_lm._detect_neck_groin(fg, mx, y0, y1, full_h, "FULL_BODY"); yt = y1
        if (yt - yn) < 12 or (yt - yn) > 0.45 * full_h: sp = sil_lm.head_cranial_row_span(fg); yn, yt = sp[0], sp[1]
    hh = max(float(yt - yn), 1.0)
    if hh < 16.0: return None
    cx = int(np.clip(round(mx), 2, w - 3))
    head_xs = np.nonzero(fg[int(yn + 0.40 * hh):int(min(h, yt))])[1]
    head_hw = max(4.0, 0.5 * float(np.percentile(head_xs, 95) - np.percentile(head_xs, 5))) if len(head_xs) >= 16 else 0.30 * hh
    f_r0, f_r1 = int(np.clip(yn + 0.30 * hh, 0, h - 1)), int(np.clip(yn + 0.55 * hh, 0, h))
    fx0, fx1 = max(0, int(round(mx - 0.30 * head_hw))), min(w, int(round(mx + 0.30 * head_hw)) + 1)
    face_p = lum[f_r0:f_r1, fx0:fx1][fg[f_r0:f_r1, fx0:fx1]]
    if len(face_p) < 16 or (face_med := float(np.median(face_p))) < 0.20: return None
    r_lo, r_hi = max(y0, int(round(yn - 0.15 * hh))), min(yt - 2, int(round(yn + 0.50 * hh)))
    if r_hi - r_lo < 10: return None
    c_lum = np.array([float(np.median(lum[ry, max(0, cx - 2):min(w, cx + 3)])) for ry in range(r_lo, r_hi + 1)])
    sh_hi = max(3, min(len(c_lum), int(round(yn + 0.28 * hh)) - r_lo + 1))
    neck_min = float(np.percentile(c_lum[:sh_hi], 15))
    thr = max(face_med - max(0.11, 0.17 * face_med), (0.5 * (face_med + neck_min)) if (face_med - neck_min >= 0.06) else 0.0)
    nr = r_hi - r_lo + 1; jaw_hw, fg_hw = np.zeros(nr), np.zeros(nr)
    for i, ry in enumerate(range(r_lo, r_hi + 1)):
        runs = [rn for rn in sil_lm.runs_1d(fg[ry]) if rn[0] <= cx <= rn[1]]
        if not runs: continue
        x_a, x_b = runs[0]; fg_hw[i] = 0.5 * float(x_b - x_a)
        c_ok = [c for c in range(max(x_a, cx - 1), min(x_b, cx + 1) + 1) if lum[ry, c] >= thr]
        if not c_ok: continue
        xl = xr = c_ok[len(c_ok) // 2]
        while xl > x_a and lum[ry, xl - 1] >= thr: xl -= 1
        while xr < x_b and lum[ry, xr + 1] >= thr: xr += 1
        jaw_hw[i] = 0.5 * float(xr - xl)
    # Locate the dark under-chin shadow / chin-line band below mouth and take apex right above it
    best_len, best_end, cur_len = 0, -1, 0
    for i in range(sh_hi):
        if jaw_hw[i] <= 0.5 and fg_hw[i] > 2.0:
            cur_len += 1
            if cur_len >= best_len: best_len, best_end = cur_len, i
        else: cur_len = 0
    if best_len < 1 or best_end + 3 >= nr: return None
    apex_i = next((i for i in range(best_end + 1, nr - 3) if jaw_hw[i] > 0.5 and jaw_hw[i + 1] > 0.5 and jaw_hw[i + 2] > 0.5), None)
    if apex_i is None: return None
    mono, fg_sub = np.maximum.accumulate(jaw_hw[apex_i:]), fg_hw[apex_i:]
    span_k = next((k for k in range(3, len(mono)) if fg_sub[k] > 2.0 and mono[k] >= 0.88 * fg_sub[k]), len(mono) - 1)
    if span_k < max(4, int(round(0.08 * hh))) or span_k > int(round(0.45 * hh)): return None
    w_apex, w_merge = float(mono[min(1, span_k)]), max(float(fg_sub[span_k]), 1.0)
    if w_apex > 0.58 * w_merge or float(fg_sub[0]) < 1.30 * max(w_apex, 1.0): return None
    sm = mono[:span_k + 1].copy()
    if len(sm) >= 5: sm[1:-1] = 0.25 * sm[:-2] + 0.50 * sm[1:-1] + 0.25 * sm[2:]
    out, chin_abs, xx = fg.astype(np.float32).copy(), r_lo + apex_i, np.arange(w, dtype=np.float64)
    out[:chin_abs, :] = 0.0
    for k in range(span_k + 1):
        ry = chin_abs + k
        out[ry, :] = np.where(fg[ry], np.clip(0.5 + sm[k] - np.abs(xx - mx), 0.0, 1.0), 0.0).astype(np.float32)
    return out


def extract_front_jaw_from_image(img, fg_mask):
    """Extract a front jawline coverage mask directly from a Blender Image datablock."""
    if img is None or fg_mask is None: return None
    w, h = int(img.size[0]), int(img.size[1])
    if w <= 0 or h <= 0 or fg_mask.shape != (h, w): return None
    px = np.empty(w * h * 4, dtype=np.float32); img.pixels.foreach_get(px)
    return extract_front_jaw_mask(px.reshape((h, w, 4)), fg_mask)


def apply_front_jaw_taper(jaw_cov, px, py, verts, x_rest, hm, ear_mask, cav_2d, h_sp, z_h1, yf, yb, w_px, max_step_px, r_ax, H, rhs, prot, lw, center, half_ext, *, face_env=None):
    """Apply fixed-target proportional horizontal (X-only) continuous cheek-to-chin tapering onto front face contour."""
    jc = np.clip(np.asarray(jaw_cov, dtype=np.float64), 0.0, 1.0)
    if not np.any(jc >= 0.5): return
    res = jc.shape[0]; ys, xs = np.nonzero(jc >= 0.5); mx_j, r_lo, r_hi_m = float(np.median(xs)), int(ys.min()), int(ys.max())
    mx_w = float(center[0]) + (mx_j * float(w_px) - float(half_ext))
    ch_z = float(h_sp.get("chin_z", float(x_rest[hm, 2].min()))) if np.any(hm) else 0.0
    hh, y_span = max(float(z_h1) - ch_z, 1e-4), max(float(yb - yf), 1e-4)
    ny_f = float(h_sp.get("neck_y_f", float(yf) + 0.45 * y_span))
    hh_px = hh / max(float(w_px), 1e-6); hw_min = max(0.65, 0.035 * hh_px)
    hw_row = np.full(res, float(res), dtype=np.float64)
    for ry in range(r_lo, r_hi_m + 1):
        w_sum = 0.5 * float(np.sum(jc[ry]))
        if w_sum >= 0.25: hw_row[ry] = max(hw_min, w_sum)
    if face_env is not None:
        yc0, cr_e, cl_e = face_env[0], face_env[1], face_env[2]
        for r_i in range(len(cr_e)):
            if 0 <= (ry := int(yc0) + r_i) < res: hw_row[ry] = min(hw_row[ry], max(hw_min, 0.5 * float(cr_e[r_i] + cl_e[r_i])))
    hw_row[:r_lo] = max(hw_min, hw_row[r_lo])
    sm = lambda v, e0, e1: (t := np.clip((v - e0) / np.maximum(e1 - e0, 1e-9), 0.0, 1.0)) * t * (3.0 - 2.0 * t)
    # Strictly above slanted mandible plane (yf->ny_f) & below eye sockets so neck & eyes stay 100% undistorted
    z_jaw = ch_z + 0.16 * hh * sm(x_rest[:, 1], float(yf) + 0.16 * y_span, ny_f + 0.02 * y_span)
    wz = sm(x_rest[:, 2], z_jaw - 0.04 * hh, z_jaw + 0.015 * hh) * (1.0 - sm(x_rest[:, 2], ch_z + 0.34 * hh, ch_z + 0.46 * hh))
    wy = 1.0 - sm(x_rest[:, 1], ny_f + 0.06 * y_span, ny_f + 0.24 * y_span)
    wj = wz * wy * (hm & (~ear_mask) & (~cav_2d)).astype(np.float64) * (1.0 - 0.30 * prot) * (1.0 if lw is None else (1.0 - lw))
    if len(act := np.flatnonzero(wj > 0.02)) < 8: return
    pr_x = (x_rest[:, 0] - mx_w) / max(float(w_px), 1e-6); pr_y = ((x_rest[:, 2] - float(center[2])) + float(half_ext)) / max(float(w_px), 1e-6)
    core = np.flatnonzero(wj > 0.50)
    if len(core) < 6: core = act
    hw_rest = np.zeros(res, dtype=np.float64)
    for ry in np.unique(np.clip(np.round(pr_y[core]).astype(np.int64), 0, res - 1)):
        if int(np.count_nonzero(sel := np.abs(pr_y[core] - float(ry)) <= 0.70)) >= 3: hw_rest[ry] = float(np.percentile(np.abs(pr_x[core[sel]]), 98))
    if not np.any(ok_r := hw_rest > 0.5): return
    hw_c = np.interp(pr_y[act], np.flatnonzero(ok_r).astype(np.float64), hw_rest[ok_r]); hw_t = np.interp(pr_y[act], np.arange(res, dtype=np.float64), hw_row)
    if not np.any(shrink := (ratio := np.clip(hw_t / np.maximum(hw_c, 1e-4), 0.16, 1.0)) < 0.985): return
    ai = act[shrink]; step_m = np.clip((mx_w + (x_rest[ai, 0] - mx_w) * ratio[shrink]) - verts[ai, 0], -max_step_px * w_px, max_step_px * w_px)
    wt = 3.0 * wj[ai] * np.clip((1.0 - ratio[shrink]) / 0.12, 0.0, 1.0)
    H[ai] += wt[:, None, None] * (r_ax[:, None] * r_ax[None, :])[None, :, :]; rhs[ai] += wt[:, None] * (step_m[:, None] * r_ax[None, :])
