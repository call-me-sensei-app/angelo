# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy turnaround clay renderer, silhouette comparator, and side-by-side PNG composer.

Runs identically in headless background Blender, artist Python scripts, and GUI viewports across
macOS, Windows, and Linux with zero GPU context and zero external image library dependencies.
"""

import math

import numpy as np

from . import hair_multiview_math as mvmath
from .char_conform_sil2d_sdf import _boundary_mask, _edt2d_sq, clean_mask_specks
from .view_png import encode_png

GAP_PX = 4
HEADER_H = 26
BG_RGB = np.array([235, 237, 242], dtype=np.uint8)
DIVIDER_RGB = np.array([34, 38, 46], dtype=np.uint8)
HEADER_BG_RGB = np.array([28, 31, 38], dtype=np.uint8)
HEADER_FG_RGB = np.array([236, 240, 248], dtype=np.uint8)
REF_ONLY_RGB = np.array([242, 92, 76], dtype=np.float32)     # Missing volume vs turnaround (coral)
MODEL_ONLY_RGB = np.array([46, 206, 224], dtype=np.float32)  # Excess volume vs turnaround (cyan)

# Minimal 5x7 uppercase bitmap font (zero font-file / PIL dependencies)
_FONT_5X7 = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "J": ("00111", "00010", "00010", "00010", "10010", "10010", "01100"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "Q": ("01110", "10001", "10001", "10001", "10101", "10010", "01101"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "V": ("10001", "10001", "10001", "10001", "10001", "01010", "00100"),
    "W": ("10001", "10001", "10001", "10101", "10101", "11011", "10001"),
    "X": ("10001", "10001", "01010", "00100", "01010", "10001", "10001"),
    "Y": ("10001", "10001", "01010", "00100", "00100", "00100", "00100"),
    "Z": ("11111", "00001", "00010", "00100", "01000", "10000", "11111"),
    "0": ("01110", "10011", "10101", "10101", "11001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "4": ("00010", "00110", "01010", "10010", "11111", "00010", "00010"),
    "5": ("11111", "10000", "11110", "00001", "00001", "10001", "01110"),
    "6": ("01110", "10000", "11110", "10001", "10001", "10001", "01110"),
    "7": ("11111", "00001", "00010", "00100", "01000", "01000", "01000"),
    "8": ("01110", "10001", "10001", "01110", "10001", "10001", "01110"),
    "9": ("01110", "10001", "10001", "01111", "00001", "00010", "01100"),
    "/": ("00001", "00010", "00010", "00100", "01000", "01000", "10000"),
    ".": ("00000", "00000", "00000", "00000", "00000", "01100", "01100"),
    ":": ("00000", "01100", "01100", "00000", "01100", "01100", "00000"),
    "-": ("00000", "00000", "00000", "11111", "00000", "00000", "00000"),
    "|": ("00100", "00100", "00100", "00100", "00100", "00100", "00100"),
    "%": ("11001", "11010", "00100", "00100", "01011", "10011", "00000"),
    "(": ("00010", "00100", "01000", "01000", "01000", "00100", "00010"),
    ")": ("01000", "00100", "00010", "00010", "00010", "00100", "01000"),
    " ": ("00000", "00000", "00000", "00000", "00000", "00000", "00000"),
}


def draw_text_u8(canvas, text, x0, y0, color=HEADER_FG_RGB, scale=2):
    """Draw crisp bitmap text onto an ``(H, W, 4)`` uint8 RGBA image (top row first)."""
    h, w, _ = canvas.shape
    sc = max(1, int(scale))
    cx = int(x0)
    cy = int(y0)
    for ch in str(text).upper():
        glyph = _FONT_5X7.get(ch, _FONT_5X7[" "])
        if cx + 5 * sc > w:
            break
        for gy, row in enumerate(glyph):
            for gx, bit in enumerate(row):
                if bit == "1":
                    y_a, y_b = cy + gy * sc, min(h, cy + (gy + 1) * sc)
                    x_a, x_b = cx + gx * sc, min(w, cx + (gx + 1) * sc)
                    if y_a < y_b and x_a < x_b and y_a >= 0 and x_a >= 0:
                        canvas[y_a:y_b, x_a:x_b, :3] = color
                        canvas[y_a:y_b, x_a:x_b, 3] = 255
        cx += 6 * sc


def resize_rgba_u8(img_u8, out_w, out_h):
    """Bilinear resize of an ``(H, W, 4)`` uint8 image (top row first) using pure NumPy."""
    h, w, _ = img_u8.shape
    ow, oh = max(1, int(out_w)), max(1, int(out_h))
    if h == oh and w == ow:
        return img_u8.copy()
    ys = np.linspace(0.0, max(0, h - 1), oh, dtype=np.float32)
    xs = np.linspace(0.0, max(0, w - 1), ow, dtype=np.float32)
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(h - 1, y0 + 1)
    x1 = np.minimum(w - 1, x0 + 1)
    wy = (ys - y0)[:, None, None]
    wx = (xs - x0)[None, :, None]
    src = img_u8.astype(np.float32)
    top = src[y0][:, x0] * (1.0 - wx) + src[y0][:, x1] * wx
    bot = src[y1][:, x0] * (1.0 - wx) + src[y1][:, x1] * wx
    out = top * (1.0 - wy) + bot * wy
    return np.clip(out + 0.5, 0.0, 255.0).astype(np.uint8)


def fit_rgba_letterbox(img_u8, target_w, target_h, bg_rgb=BG_RGB):
    """Aspect-preserving fit of ``img_u8`` into ``(target_h, target_w, 4)`` over neutral background."""
    h, w, _ = img_u8.shape
    tw, th = max(1, int(target_w)), max(1, int(target_h))
    canvas = np.empty((th, tw, 4), dtype=np.uint8)
    canvas[:, :, :3] = bg_rgb
    canvas[:, :, 3] = 255
    if h <= 0 or w <= 0:
        return canvas
    scale = min(tw / float(w), th / float(h))
    nw = max(1, min(tw, int(round(w * scale))))
    nh = max(1, min(th, int(round(h * scale))))
    resized = resize_rgba_u8(img_u8, nw, nh)
    # Composite alpha onto neutral background
    a = resized[:, :, 3:4].astype(np.float32) / 255.0
    rgb = resized[:, :, :3].astype(np.float32) * a + bg_rgb[None, None, :].astype(np.float32) * (1.0 - a)
    ox, oy = (tw - nw) // 2, (th - nh) // 2
    canvas[oy:oy + nh, ox:ox + nw, :3] = np.clip(rgb + 0.5, 0.0, 255.0).astype(np.uint8)
    return canvas


def fit_mask_letterbox(mask_bool, target_w, target_h):
    """Aspect-preserving nearest-neighbor letterbox of a boolean mask matching ``fit_rgba_letterbox``."""
    m = np.asarray(mask_bool, dtype=bool)
    h, w = m.shape[:2]
    tw, th = max(1, int(target_w)), max(1, int(target_h))
    out = np.zeros((th, tw), dtype=bool)
    if h <= 0 or w <= 0:
        return out
    scale = min(tw / float(w), th / float(h))
    nw = max(1, min(tw, int(round(w * scale))))
    nh = max(1, min(th, int(round(h * scale))))
    ys = np.round(np.linspace(0.0, max(0, h - 1), nh)).astype(np.int32)
    xs = np.round(np.linspace(0.0, max(0, w - 1), nw)).astype(np.int32)
    ox, oy = (tw - nw) // 2, (th - nh) // 2
    out[oy:oy + nh, ox:ox + nw] = m[ys][:, xs]
    return out


def extract_foreground_mask_u8(img_u8):
    """Extract boolean foreground mask from an ``(H, W, 4)`` uint8 turnaround image."""
    h, w, _ = img_u8.shape
    if h <= 0 or w <= 0:
        return np.zeros((max(1, h), max(1, w)), dtype=bool)
    alpha = img_u8[:, :, 3]
    if int(alpha.min()) < 240 and int(alpha.max()) > 16:
        raw = alpha >= 128
    else:
        rgb = img_u8[:, :, :3].astype(np.float64) / 255.0
        border = (
            np.concatenate([rgb[0, :], rgb[-1, :], rgb[1:-1, 0], rgb[1:-1, -1]], axis=0)
            if (h >= 2 and w >= 2)
            else rgb.reshape(-1, 3)
        )
        bg = np.median(border, axis=0)
        diff = rgb - bg[None, None, :]
        dist = np.sqrt(np.sum(diff * diff, axis=2))
        bd = np.concatenate([dist[0, :], dist[-1, :], dist[1:-1, 0], dist[1:-1, -1]]) if (h >= 2 and w >= 2) else dist.ravel()
        med = float(np.median(bd))
        sigma = max(1.4826 * float(np.median(np.abs(bd - med))), med)
        thr = float(np.clip(max(0.06, 4.5 * sigma), 0.05, 0.18))
        raw = dist >= thr
    cnt = int(np.count_nonzero(raw))
    if cnt == 0 or cnt == raw.size:
        return raw
    cleaned = clean_mask_specks(raw)
    return cleaned if np.any(cleaned) else raw


def compute_turnaround_bounds(mesh_groups, padding_ratio=0.14):
    """Compute shared cubic orthographic bounds ``(center_xyz, half_extent)`` across mesh groups."""
    pts = [np.asarray(g["verts"], dtype=np.float64) for g in mesh_groups if len(g.get("verts", ())) > 0]
    if not pts:
        return np.array([0.0, 0.0, 1.55], dtype=np.float64), 0.25
    all_pts = np.vstack(pts)
    lo, hi = all_pts.min(axis=0), all_pts.max(axis=0)
    center = 0.5 * (lo + hi)
    half_ext = max(0.05, 0.5 * float(np.max(hi - lo)) * (1.0 + max(0.02, float(padding_ratio))))
    return center, half_ext


def render_shaded_ortho_view(mesh_groups, raw_angle, center, half_ext, resolution=384):
    """Fast pure-NumPy 3-point shaded orthographic clay render for any turnaround angle.

    ``mesh_groups`` is a list of dicts: ``{"verts": (N,3), "tris": (M,3), "albedo": (r,g,b), "is_target": bool}``.
    Returns ``(rgba_u8_top_first, target_mask_bool, all_mask_bool)``.
    """
    res = max(64, min(1024, int(resolution)))
    rx, ux, tc, _ld = mvmath.angle_camera_basis(raw_angle)
    r_ax = np.array(rx, dtype=np.float64)
    u_ax = np.array(ux, dtype=np.float64)
    d_ax = np.array(tc, dtype=np.float64)  # +depth is closer to camera

    # Key/fill/rim light directions expressed in camera basis
    key_dir = 0.45 * r_ax + 0.55 * u_ax + 0.70 * d_ax
    key_dir /= np.linalg.norm(key_dir)
    fill_dir = -0.65 * r_ax - 0.15 * u_ax + 0.74 * d_ax
    fill_dir /= np.linalg.norm(fill_dir)

    img = np.empty((res, res, 4), dtype=np.uint8)
    img[:, :, :3] = BG_RGB
    img[:, :, 3] = 255
    depth = np.full((res, res), -1e12, dtype=np.float64)
    target_mask = np.zeros((res, res), dtype=bool)
    all_mask = np.zeros((res, res), dtype=bool)

    c_arr = np.asarray(center, dtype=np.float64)
    scale = (res - 1) / (2.0 * max(float(half_ext), 1e-6))

    for grp in mesh_groups:
        verts = np.asarray(grp.get("verts", ()), dtype=np.float64)
        tris = np.asarray(grp.get("tris", ()), dtype=np.int64).reshape(-1, 3)
        if len(verts) == 0 or len(tris) == 0:
            continue
        albedo = np.array(grp.get("albedo", (0.76, 0.64, 0.56)), dtype=np.float64)
        is_tgt = bool(grp.get("is_target", True))

        v0, v1, v2 = verts[tris[:, 0]], verts[tris[:, 1]], verts[tris[:, 2]]
        fn = np.cross(v1 - v0, v2 - v0)
        fn_len = np.linalg.norm(fn, axis=1, keepdims=True)
        valid_n = fn_len[:, 0] > 1e-12
        if not np.any(valid_n):
            continue
        tris, v0, v1, v2, fn = tris[valid_n], v0[valid_n], v1[valid_n], v2[valid_n], fn[valid_n] / fn_len[valid_n]
        # Double-sided shading so open hair ribbons render brightly from both front and back!
        nd_cam = fn @ d_ax
        fn = np.where((nd_cam < 0.0)[:, None], -fn, fn)
        nd_cam = np.abs(nd_cam)
        key_l = np.maximum(0.0, fn @ key_dir)
        fill_l = np.maximum(0.0, fn @ fill_dir)
        rim_l = (1.0 - np.clip(nd_cam, 0.0, 1.0)) ** 2.2
        shade = 0.24 + 0.66 * key_l + 0.22 * fill_l + 0.16 * rim_l
        tri_rgb = np.clip(albedo[None, :] * shade[:, None] * 255.0, 0.0, 255.0).astype(np.uint8)

        rel = verts - c_arr[None, :]
        px = (rel @ r_ax + float(half_ext)) * scale
        # Top-down pixel row: +up -> row 0
        py = (float(half_ext) - (rel @ u_ax)) * scale
        pz = rel @ d_ax

        x0, y0, z0 = px[tris[:, 0]], py[tris[:, 0]], pz[tris[:, 0]]
        x1, y1, z1 = px[tris[:, 1]], py[tris[:, 1]], pz[tris[:, 1]]
        x2, y2, z2 = px[tris[:, 2]], py[tris[:, 2]], pz[tris[:, 2]]
        area = (x1 - x0) * (y2 - y0) - (x2 - x0) * (y1 - y0)
        ix0 = np.maximum(0, np.floor(np.minimum(np.minimum(x0, x1), x2)).astype(np.int64))
        ix1 = np.minimum(res - 1, np.ceil(np.maximum(np.maximum(x0, x1), x2)).astype(np.int64))
        iy0 = np.maximum(0, np.floor(np.minimum(np.minimum(y0, y1), y2)).astype(np.int64))
        iy1 = np.minimum(res - 1, np.ceil(np.maximum(np.maximum(y0, y1), y2)).astype(np.int64))
        vis = (np.abs(area) >= 1e-6) & (ix1 >= ix0) & (iy1 >= iy0)
        if not np.any(vis):
            continue
        x0, y0, z0 = x0[vis], y0[vis], z0[vis]
        x1, y1, z1 = x1[vis], y1[vis], z1[vis]
        x2, y2, z2 = x2[vis], y2[vis], z2[vis]
        inv_a = 1.0 / area[vis]
        tri_rgb = tri_rgb[vis]
        ix0, iy0 = ix0[vis], iy0[vis]
        bw, bh = ix1[vis] - ix0 + 1, iy1[vis] - iy0 + 1

        def _splat(tid, gx, gy):
            w0 = ((x1[tid] - gx) * (y2[tid] - gy) - (x2[tid] - gx) * (y1[tid] - gy)) * inv_a[tid]
            w1 = ((x2[tid] - gx) * (y0[tid] - gy) - (x0[tid] - gx) * (y2[tid] - gy)) * inv_a[tid]
            w2 = 1.0 - w0 - w1
            ins = (w0 >= -1e-4) & (w1 >= -1e-4) & (w2 >= -1e-4)
            if not np.any(ins):
                return
            ti = tid[ins]
            oy = gy[ins].astype(np.int64)
            ox = gx[ins].astype(np.int64)
            zf = w0[ins] * z0[ti] + w1[ins] * z1[ti] + w2[ins] * z2[ti]
            # Sort ascending by z so farthest writes first and closest wins deterministically!
            order = np.argsort(zf, kind="mergesort")
            ti, oy, ox, zf = ti[order], oy[order], ox[order], zf[order]
            # Filter against existing depth buffer, then scatter in sorted order
            nearer = zf > depth[oy, ox]
            if not np.any(nearer):
                return
            ti, oy, ox, zf = ti[nearer], oy[nearer], ox[nearer], zf[nearer]
            depth[oy, ox] = zf
            img[oy, ox, :3] = tri_rgb[ti]
            all_mask[oy, ox] = True
            if is_tgt:
                target_mask[oy, ox] = True

        counts = bw * bh
        cs = np.cumsum(counts)
        n_vis, s0 = len(counts), 0
        while s0 < n_vis:
            lim = (cs[s0 - 1] if s0 > 0 else 0) + 220000
            s1 = max(int(np.searchsorted(cs, lim, side="right")), s0 + 1)
            cc = counts[s0:s1]
            tid = np.repeat(np.arange(s0, s1, dtype=np.int64), cc)
            loc = np.arange(len(tid), dtype=np.int64) - np.repeat(np.cumsum(cc) - cc, cc)
            bwr = bw[tid]
            _splat(tid, (ix0[tid] + (loc % bwr)).astype(np.float64), (iy0[tid] + (loc // bwr)).astype(np.float64))
            s0 = s1

    return img, target_mask, all_mask


def score_silhouette_masks(model_mask, ref_mask, mm_per_px):
    """Compute IoU, mean/p95/max symmetric outline distance in mm, and under/over pixel counts."""
    m_t = np.asarray(model_mask, dtype=bool)
    m_r = np.asarray(ref_mask, dtype=bool)
    inter = int(np.count_nonzero(m_t & m_r))
    union = int(np.count_nonzero(m_t | m_r))
    iou = float(inter) / float(union) if union > 0 else 1.0
    under_px = int(np.count_nonzero(m_r & (~m_t)))
    over_px = int(np.count_nonzero(m_t & (~m_r)))

    bt, br = _boundary_mask(m_t), _boundary_mask(m_r)
    if np.any(bt) and np.any(br):
        dt = np.sqrt(np.maximum(_edt2d_sq(br)[bt].astype(np.float64), 0.0))
        dr = np.sqrt(np.maximum(_edt2d_sq(bt)[br].astype(np.float64), 0.0))
        both = np.concatenate([dt, dr])
        mean_mm = round(float(np.mean(both)) * float(mm_per_px), 2)
        p95_mm = round(float(np.percentile(both, 95)) * float(mm_per_px), 2)
        max_mm = round(float(np.max(both)) * float(mm_per_px), 2)
    elif union == 0:
        mean_mm, p95_mm, max_mm = 0.0, 0.0, 0.0
    else:
        mean_mm, p95_mm, max_mm = None, None, None

    cov_ratio = float(np.count_nonzero(m_t)) / float(max(1, int(np.count_nonzero(m_r))))
    return {
        "iou": round(iou, 4),
        "mean_mm": mean_mm,
        "p95_mm": p95_mm,
        "max_mm": max_mm,
        "under_pixels": under_px,
        "over_pixels": over_px,
        "coverage_ratio": round(cov_ratio, 3),
    }


def align_and_score_bbox_masks(model_mask, ref_mask, mm_per_px):
    """Shared-scale robust foreground alignment returning ``(aligned_ref_mask, metrics_dict)``."""
    m_t = np.asarray(model_mask, dtype=bool)
    m_r = np.asarray(ref_mask, dtype=bool)
    h, w = m_t.shape[:2]
    aligned = np.zeros((h, w), dtype=bool)
    if not np.any(m_t) or not np.any(m_r):
        empty_dist = 0.0 if (not np.any(m_t) and not np.any(m_r)) else None
        return aligned, {"bbox_aligned_iou": 1.0 if empty_dist == 0.0 else 0.0, "bbox_aligned_p95_mm": empty_dist}
    mys, mxs = np.nonzero(m_t)
    rys, rxs = np.nonzero(m_r)
    ry0, ry1, rx0, rx1 = int(rys.min()), int(rys.max()), int(rxs.min()), int(rxs.max())
    rh, rw = ry1 - ry0 + 1, rx1 - rx0 + 1
    # Use 2nd-98th percentile spans + centroids so a 1-2% thin hair-tip difference never skews whole-head scale
    mw_r = max(1.0, float(np.percentile(mxs, 98) - np.percentile(mxs, 2)))
    mh_r = max(1.0, float(np.percentile(mys, 98) - np.percentile(mys, 2)))
    rw_r = max(1.0, float(np.percentile(rxs, 98) - np.percentile(rxs, 2)))
    rh_r = max(1.0, float(np.percentile(rys, 98) - np.percentile(rys, 2)))
    scale = 0.5 * (mw_r / rw_r + mh_r / rh_r) if (rw_r > 4.0 and rh_r > 4.0) else min(mw_r / rw_r, mh_r / rh_r)
    nh, nw = max(1, int(round(rh * scale))), max(1, int(round(rw * scale)))
    crop = m_r[ry0:ry1 + 1, rx0:rx1 + 1]
    ys = np.round(np.linspace(0.0, max(0, rh - 1), nh)).astype(np.int32)
    xs = np.round(np.linspace(0.0, max(0, rw - 1), nw)).astype(np.int32)
    res_crop = crop[ys][:, xs]
    oy = int(round(float(np.mean(mys)) - (float(np.mean(rys)) - ry0) * scale))
    ox = int(round(float(np.mean(mxs)) - (float(np.mean(rxs)) - rx0) * scale))
    sy0, sy1 = max(0, -oy), min(nh, h - oy)
    sx0, sx1 = max(0, -ox), min(nw, w - ox)
    if sy1 > sy0 and sx1 > sx0:
        aligned[oy + sy0:oy + sy1, ox + sx0:ox + sx1] = res_crop[sy0:sy1, sx0:sx1]
    sc = score_silhouette_masks(m_t, aligned, mm_per_px)
    return aligned, {"bbox_aligned_iou": sc["iou"], "bbox_aligned_p95_mm": sc["p95_mm"]}


def score_bbox_aligned_masks(model_mask, ref_mask, mm_per_px):
    """Shared-scale foreground-bbox alignment score for unregistered standalone images/sheets."""
    return align_and_score_bbox_masks(model_mask, ref_mask, mm_per_px)[1]


def build_outline_diff_panel(model_img_u8, model_mask, ref_mask):
    """Render an overlay diff tile: Coral = missing vs turnaround, Cyan = excess vs turnaround."""
    out = model_img_u8.astype(np.float32)
    m_t = np.asarray(model_mask, dtype=bool)
    m_r = np.asarray(ref_mask, dtype=bool)
    only_r = m_r & (~m_t)
    only_t = m_t & (~m_r)
    out[only_r, :3] = out[only_r, :3] * 0.45 + REF_ONLY_RGB * 0.55
    out[only_t, :3] = out[only_t, :3] * 0.45 + MODEL_ONLY_RGB * 0.55
    # Crisp 1px outlines
    br, bt = _boundary_mask(m_r), _boundary_mask(m_t)
    out[br, :3] = REF_ONLY_RGB
    out[bt, :3] = MODEL_ONLY_RGB
    res = np.clip(out + 0.5, 0.0, 255.0).astype(np.uint8)
    res[:, :, 3] = 255
    return res


def compose_turnaround_pair(
    ref_u8,
    model_u8,
    angle_label,
    *,
    metrics=None,
    diff_u8=None,
    has_reference=True,
    registration=None,
):
    """Compose one crisp side-by-side ``[Turnaround | 3D Model (| Diff)]`` tile with header bar."""
    h, w, _ = model_u8.shape
    panels = [
        fit_rgba_letterbox(ref_u8, w, h) if (has_reference and ref_u8 is not None) else _placeholder_ref(w, h, angle_label),
        fit_rgba_letterbox(model_u8, w, h),
    ]
    if diff_u8 is not None:
        panels.append(fit_rgba_letterbox(diff_u8, w, h))

    n_p = len(panels)
    total_w = w * n_p + GAP_PX * (n_p - 1)
    total_h = HEADER_H + h
    sheet = np.empty((total_h, total_w, 4), dtype=np.uint8)
    sheet[:, :, :3] = DIVIDER_RGB
    sheet[:, :, 3] = 255
    sheet[:HEADER_H, :, :3] = HEADER_BG_RGB

    for idx, pnl in enumerate(panels):
        x0 = idx * (w + GAP_PX)
        sheet[HEADER_H:, x0:x0 + w] = pnl

    hdr_left = f"{angle_label} | TURNAROUND" if has_reference else f"{angle_label} | NO REF"
    draw_text_u8(sheet, hdr_left, 8, 6, scale=2)
    hdr_mid = "3D MODEL"
    if metrics is not None and has_reference:
        if registration == "UNREGISTERED_CANVAS":
            fit_iou = metrics.get("bbox_aligned_iou", metrics["iou"])
            hdr_mid = f"3D MODEL  FIT:{fit_iou:.2f} (UNREG)"
        else:
            p95 = metrics.get("p95_mm")
            p95_txt = f"{p95:.1f}MM" if p95 is not None else "N/A"
            hdr_mid = f"3D MODEL  IOU:{metrics['iou']:.2f}  P95:{p95_txt}"
    draw_text_u8(sheet, hdr_mid, w + GAP_PX + 8, 6, scale=2)
    if n_p >= 3:
        draw_text_u8(sheet, "DIFF CORAL:MISS CYAN:OVER", 2 * (w + GAP_PX) + 8, 6, scale=2)
    return sheet


def _placeholder_ref(w, h, angle_label):
    pnl = np.empty((h, w, 4), dtype=np.uint8)
    pnl[:, :, :3] = np.array([218, 221, 228], dtype=np.uint8)
    pnl[:, :, 3] = 255
    draw_text_u8(pnl, f"NO {angle_label} REF", max(8, w // 2 - 70), max(8, h // 2 - 8),
                 color=np.array([96, 102, 114], dtype=np.uint8), scale=2)
    return pnl


def compose_turnaround_sheet(pair_tiles):
    """Stack per-angle side-by-side pair tiles vertically with dark dividers into one contact sheet."""
    if not pair_tiles:
        raise ValueError("compose_turnaround_sheet requires at least one pair tile")
    max_w = max(t.shape[1] for t in pair_tiles)
    total_h = sum(t.shape[0] for t in pair_tiles) + GAP_PX * (len(pair_tiles) - 1)
    sheet = np.empty((total_h, max_w, 4), dtype=np.uint8)
    sheet[:, :, :3] = DIVIDER_RGB
    sheet[:, :, 3] = 255
    y = 0
    for tile in pair_tiles:
        th, tw, _ = tile.shape
        sheet[y:y + th, :tw] = tile
        y += th + GAP_PX
    return sheet


def encode_rgba_png(rgba_u8):
    """Encode an ``(H, W, 4)`` top-row-first uint8 array into PNG bytes via ``view_png.encode_png``."""
    h, w, _ = rgba_u8.shape
    return encode_png(np.ascontiguousarray(rgba_u8, dtype=np.uint8), int(w), int(h), bottom_up=False)
