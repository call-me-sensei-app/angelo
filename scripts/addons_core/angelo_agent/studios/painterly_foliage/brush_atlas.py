# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Clean-room procedural painterly brushstroke 2x2 RGBA atlas generator (NumPy only, no bpy).

Atlas channel layout (Non-Color, STRAIGHT alpha, packed):
- R: interior brushstroke value modulation (centered around 0.50; base-to-tip & per-dab variation)
- G: normalized edge proximity (0.0 at dense cluster core -> 1.0 near stroke tips for sunlit rim/translucency)
- B: per-stroke dab ID in [0, 1]
- A: crisp analytically anti-aliased painterly alpha cutout (~1.5-2.0 px AA ramp)

Optimized with tight bounding-box stroke rasterization, fast separable 4-pass defringe, and a bounded
in-process LRU cache so 1024x1024 generation stays responsive (<0.35s cold, <1ms cached).
"""

from functools import lru_cache
import hashlib
import math

import numpy as np

from .spec import clamp_atlas_resolution


def _smooth_min(a, b, k):
    """Polynomial smooth minimum (Inigo Quilez) for painterly gouache cluster cohesion."""
    if k <= 1e-6:
        return np.minimum(a, b)
    h = np.clip(0.5 + 0.5 * (b - a) / float(k), 0.0, 1.0)
    return b * (1.0 - h) + a * h - float(k) * h * (1.0 - h)


def _smooth_value_noise_2d(h, w, grid_n, rng):
    """Low-frequency smooth quintic value noise in [-1, 1] (never high-freq Perlin speckle)."""
    gn = max(2, int(grid_n))
    grid = rng.uniform(-1.0, 1.0, size=(gn + 1, gn + 1)).astype(np.float32)
    grid[-1, :] = grid[0, :]
    grid[:, -1] = grid[:, 0]
    ys = np.linspace(0.0, float(gn), h, endpoint=False, dtype=np.float32)
    xs = np.linspace(0.0, float(gn), w, endpoint=False, dtype=np.float32)
    y0 = np.floor(ys).astype(np.int32) % gn
    x0 = np.floor(xs).astype(np.int32) % gn
    y1 = (y0 + 1) % gn
    x1 = (x0 + 1) % gn
    fy = ys - np.floor(ys)
    fx = xs - np.floor(xs)
    fy = fy * fy * fy * (fy * (fy * 6.0 - 15.0) + 10.0)
    fx = fx * fx * fx * (fx * (fx * 6.0 - 15.0) + 10.0)
    top = grid[y0[:, None], x0[None, :]] + (grid[y0[:, None], x1[None, :]] - grid[y0[:, None], x0[None, :]]) * fx[None, :]
    bot = grid[y1[:, None], x0[None, :]] + (grid[y1[:, None], x1[None, :]] - grid[y1[:, None], x0[None, :]]) * fx[None, :]
    return top + (bot - top) * fy[:, None]


def _two_octave_fbm(h, w, rng):
    """Exactly 2 low-frequency octaves of smooth FBM for organic gouache edge tooth."""
    return (0.68 * _smooth_value_noise_2d(h, w, 6, rng) + 0.32 * _smooth_value_noise_2d(h, w, 12, rng)).astype(np.float32)


def _rasterize_bezier_stroke_sdf(xs, ys, p0, p1, p2, width, taper=0.72, samples=10):
    """Evaluate tight bounding-box-cropped tapered quadratic-Bezier brushstroke SDF & spine param t."""
    t = np.linspace(0.0, 1.0, int(samples), dtype=np.float32)[:, None]
    omt = 1.0 - t
    pts = (omt * omt) * p0[None, :] + (2.0 * omt * t) * p1[None, :] + (t * t) * p2[None, :]
    tt = t[:, 0]
    w_prof = float(width) * (np.sin(math.pi * np.clip(tt, 0.03, 0.97)) ** 0.56) * (1.0 - float(taper) * tt * 0.68)
    w_prof = np.maximum(w_prof, float(width) * 0.16).astype(np.float32)

    pad = float(np.max(w_prof)) + 0.035
    ix0 = max(0, int(np.searchsorted(xs, float(pts[:, 0].min()) - pad, side="left")))
    ix1 = min(len(xs), int(np.searchsorted(xs, float(pts[:, 0].max()) + pad, side="right")))
    iy0 = max(0, int(np.searchsorted(ys, float(pts[:, 1].min()) - pad, side="left")))
    iy1 = min(len(ys), int(np.searchsorted(ys, float(pts[:, 1].max()) + pad, side="right")))
    if ix1 <= ix0 or iy1 <= iy0:
        return None

    sub_x = xs[ix0:ix1][None, :]
    sub_y = ys[iy0:iy1][:, None]
    ax = pts[:-1, 0]
    ay = pts[:-1, 1]
    abx = pts[1:, 0] - ax
    aby = pts[1:, 1] - ay
    inv_ab2 = (1.0 / np.maximum(abx * abx + aby * aby, 1e-10)).astype(np.float32)
    wa = w_prof[:-1]
    dw = w_prof[1:] - wa
    ta = tt[:-1]
    dt = tt[1:] - ta

    sh, sw = iy1 - iy0, ix1 - ix0
    best_sdf = np.full((sh, sw), 1e3, dtype=np.float32)
    best_t = np.zeros((sh, sw), dtype=np.float32)
    # Segment loop avoids allocating a huge 3D (sh, sw, n_seg) tensor on CPU cache.
    for i in range(len(ax)):
        px = sub_x - ax[i]
        py = sub_y - ay[i]
        proj = np.clip((px * abx[i] + py * aby[i]) * inv_ab2[i], 0.0, 1.0)
        dx = px - proj * abx[i]
        dy = py - proj * aby[i]
        sdf_i = np.sqrt(dx * dx + dy * dy) - (wa[i] + proj * dw[i])
        better = sdf_i < best_sdf
        if better.any():
            best_sdf = np.where(better, sdf_i, best_sdf)
            best_t = np.where(better, ta[i] + proj * dt[i], best_t)
    return iy0, iy1, ix0, ix1, best_sdf, best_t


def _ellipse_sdf(gx, gy, cx, cy, rx, ry, angle=0.0):
    ca, sa = math.cos(angle), math.sin(angle)
    dx = gx - float(cx)
    dy = gy - float(cy)
    lx = dx * ca + dy * sa
    ly = -dx * sa + dy * ca
    nx = lx / max(float(rx), 1e-5)
    ny = ly / max(float(ry), 1e-5)
    return (np.sqrt(nx * nx + ny * ny) - 1.0) * min(float(rx), float(ry))


def defringe_rgba(rgba, *, alpha_threshold=1.0 / 255.0, passes=8):
    """Fast 4-connected in-place RGB dilation into transparent border pixels (zero dark mip halos)."""
    arr = np.asarray(rgba, dtype=np.float32).copy()
    if arr.ndim != 3 or arr.shape[2] < 4:
        return arr
    h, w, _ = arr.shape
    if h < 2 or w < 2:
        return arr
    rgb = arr[:, :, :3]
    valid = arr[:, :, 3] >= float(alpha_threshold)
    if not valid.any() or valid.all():
        return arr

    # Preallocate padded working buffers once (zero per-pass allocations).
    pad_rgb = np.zeros((h + 2, w + 2, 3), dtype=np.float32)
    pad_m = np.zeros((h + 2, w + 2), dtype=np.float32)
    pad_rgb[1:-1, 1:-1] = np.where(valid[:, :, None], rgb, 0.0)
    pad_m[1:-1, 1:-1] = valid.astype(np.float32)
    acc = np.empty((h, w, 3), dtype=np.float32)
    cnt = np.empty((h, w), dtype=np.float32)

    for _ in range(max(1, int(passes))):
        np.add(pad_m[:-2, 1:-1], pad_m[2:, 1:-1], out=cnt)
        cnt += pad_m[1:-1, :-2]
        cnt += pad_m[1:-1, 2:]
        grow = (pad_m[1:-1, 1:-1] == 0.0) & (cnt > 0.0)
        if not grow.any():
            break
        np.add(pad_rgb[:-2, 1:-1], pad_rgb[2:, 1:-1], out=acc)
        acc += pad_rgb[1:-1, :-2]
        acc += pad_rgb[1:-1, 2:]
        pad_rgb[1:-1, 1:-1][grow] = acc[grow] / cnt[grow, None]
        pad_m[1:-1, 1:-1][grow] = 1.0

    arr[:, :, :3] = np.where(valid[:, :, None], rgb, pad_rgb[1:-1, 1:-1])
    return arr


def _render_cell(style, cell_px, rng):
    """Render one analytically anti-aliased painterly brushstroke cluster cell ``(cell_px, cell_px, 4)``."""
    ss = int(cell_px)
    coords = np.linspace(-0.5, 0.5, ss, dtype=np.float32)
    gx, gy = np.meshgrid(coords, coords)
    sdf = np.full((ss, ss), 1e3, dtype=np.float32)
    val_map = np.full((ss, ss), 0.50, dtype=np.float32)
    dab_map = np.full((ss, ss), 0.50, dtype=np.float32)

    style_u = str(style or "GOUACHE_CLUSTER").upper()
    fbm = _two_octave_fbm(ss, ss, rng) if style_u != "CLOUD_PUFF" else np.zeros((ss, ss), dtype=np.float32)

    if style_u == "CLOUD_PUFF":
        puffs = (
            (0.0, 0.00, 0.25), (-0.20, -0.05, 0.19), (0.20, -0.04, 0.19),
            (-0.10, 0.14, 0.20), (0.11, 0.13, 0.19), (0.0, 0.22, 0.15),
            (-0.30, -0.09, 0.13), (0.30, -0.09, 0.13),
        )
        for idx, (cx, cy, rad) in enumerate(puffs):
            jx = cx + float(rng.uniform(-0.025, 0.025))
            jy = cy + float(rng.uniform(-0.02, 0.02))
            jr = rad * float(rng.uniform(0.92, 1.08))
            d = np.sqrt((gx - jx) ** 2 + (gy - jy) ** 2) - jr
            better = d < sdf
            sdf = _smooth_min(sdf, d, 0.06)
            v_dab = 0.50 + 0.12 * (jy / 0.24) + float(rng.uniform(-0.025, 0.025))
            val_map = np.where(better, v_dab, val_map)
            dab_map = np.where(better, (idx + 0.5) / len(puffs), dab_map)
        sdf = np.maximum(sdf, (-0.24 - gy) - 0.03)
    elif style_u == "SAKURA_BLOSSOM":
        blossoms = [
            (0.0, 0.02, 0.24, float(rng.uniform(0.0, 2.0 * math.pi))),
            (-0.19, -0.14, 0.19, float(rng.uniform(0.0, 2.0 * math.pi))),
            (0.20, -0.12, 0.19, float(rng.uniform(0.0, 2.0 * math.pi))),
            (0.03, 0.21, 0.17, float(rng.uniform(0.0, 2.0 * math.pi))),
            (-0.20, 0.14, 0.16, float(rng.uniform(0.0, 2.0 * math.pi))),
            (0.21, 0.14, 0.16, float(rng.uniform(0.0, 2.0 * math.pi))),
            (0.0, -0.22, 0.15, float(rng.uniform(0.0, 2.0 * math.pi))),
        ]
        for b_idx, (bx, by, brad, rot0) in enumerate(blossoms):
            bx += float(rng.uniform(-0.02, 0.02))
            by += float(rng.uniform(-0.02, 0.02))
            pad = brad * 1.25
            ix0 = max(0, int(np.searchsorted(coords, bx - pad, side="left")))
            ix1 = min(ss, int(np.searchsorted(coords, bx + pad, side="right")))
            iy0 = max(0, int(np.searchsorted(coords, by - pad, side="left")))
            iy1 = min(ss, int(np.searchsorted(coords, by + pad, side="right")))
            if ix1 <= ix0 or iy1 <= iy0:
                continue
            sx, sy = gx[iy0:iy1, ix0:ix1], gy[iy0:iy1, ix0:ix1]
            b_sdf = np.full(sx.shape, 1e3, dtype=np.float32)
            for p_i in range(5):
                ang = rot0 + p_i * (2.0 * math.pi / 5.0) + float(rng.uniform(-0.06, 0.06))
                dx, dy = math.cos(ang), math.sin(ang)
                pet = _ellipse_sdf(sx, sy, bx + dx * brad * 0.52, by + dy * brad * 0.52, brad * 0.52, brad * 0.33, ang)
                notch = np.sqrt((sx - (bx + dx * brad * 1.04)) ** 2 + (sy - (by + dy * brad * 1.04)) ** 2) - brad * 0.17
                b_sdf = _smooth_min(b_sdf, np.maximum(pet, -notch), 0.009)
            cur = sdf[iy0:iy1, ix0:ix1]
            better = b_sdf < cur
            sdf[iy0:iy1, ix0:ix1] = _smooth_min(cur, b_sdf, 0.016)
            radial = np.clip(np.sqrt((sx - bx) ** 2 + (sy - by) ** 2) / max(brad, 1e-4), 0.0, 1.0)
            v_dab = 0.43 + 0.16 * radial + float(rng.uniform(-0.035, 0.035))
            val_map[iy0:iy1, ix0:ix1] = np.where(better, v_dab, val_map[iy0:iy1, ix0:ix1])
            dab_map[iy0:iy1, ix0:ix1] = np.where(better, (b_idx + 0.5) / len(blossoms), dab_map[iy0:iy1, ix0:ix1])
        sdf = sdf + 0.008 * fbm
    elif style_u == "PINE_DAB":
        n_strokes = int(rng.integers(36, 44))
        base_mass = _ellipse_sdf(gx, gy, 0.0, -0.05, 0.29, 0.13, 0.0)
        sdf = base_mass
        val_map = np.where(base_mass < 0.0, 0.42, val_map)
        for s_i in range(n_strokes):
            frac = (s_i + 0.5) / float(n_strokes)
            tier = s_i % 3
            ang = math.pi * 0.5 + math.radians(-86.0 + frac * 172.0 + float(rng.uniform(-9.0, 9.0)))
            ox = (frac - 0.5) * 0.52 + float(rng.uniform(-0.03, 0.03))
            oy = (-0.21 if tier == 0 else (-0.04 if tier == 1 else 0.11)) + float(rng.uniform(-0.03, 0.03))
            length = float(rng.uniform(0.32, 0.45)) * (1.0 - 0.10 * abs(frac - 0.5) * 2.0)
            bend = float(rng.uniform(-0.07, 0.07))
            dx, dy = math.cos(ang), math.sin(ang)
            nx, ny = -dy, dx
            p0 = np.array([ox, oy], dtype=np.float32)
            p2 = np.array([np.clip(ox + dx * length, -0.45, 0.45), np.clip(oy + dy * length, -0.26, 0.45)], dtype=np.float32)
            p1 = 0.5 * (p0 + p2) + np.array([nx * bend, ny * bend], dtype=np.float32)
            res = _rasterize_bezier_stroke_sdf(coords, coords, p0, p1, p2, width=float(rng.uniform(0.062, 0.086)), taper=0.88, samples=8)
            if res is None:
                continue
            iy0, iy1, ix0, ix1, ssdf, st = res
            cur = sdf[iy0:iy1, ix0:ix1]
            better = ssdf < cur
            sdf[iy0:iy1, ix0:ix1] = _smooth_min(cur, ssdf, 0.003)
            dab_val = 0.42 + 0.18 * st + float(rng.uniform(-0.03, 0.03))
            val_map[iy0:iy1, ix0:ix1] = np.where(better, dab_val, val_map[iy0:iy1, ix0:ix1])
            dab_map[iy0:iy1, ix0:ix1] = np.where(better, frac, dab_map[iy0:iy1, ix0:ix1])
        sdf = np.maximum(sdf, (-0.26 - gy) - 0.025) + 0.011 * fbm
    else:
        is_crisp = (style_u == "ANIME_CRISP")
        n_strokes = int(rng.integers(10, 14)) if is_crisp else int(rng.integers(11, 15))
        taper = 0.82 if is_crisp else 0.62
        smooth_k = 0.012 if is_crisp else 0.028
        anchor = _ellipse_sdf(
            gx, gy, float(rng.uniform(-0.02, 0.02)), float(rng.uniform(-0.02, 0.02)),
            0.18 if is_crisp else 0.21, 0.15 if is_crisp else 0.19, float(rng.uniform(-0.3, 0.3)),
        )
        sdf = anchor
        val_map = np.where(anchor < 0.0, 0.44, val_map)
        golden = 2.399963229728653
        rot_base = float(rng.uniform(0.0, 2.0 * math.pi))
        for s_i in range(n_strokes):
            ang = rot_base + s_i * (2.0 * math.pi / n_strokes) + float(rng.uniform(-0.22, 0.22))
            if s_i >= n_strokes // 2:
                ang += golden * 0.16
            dx, dy = math.cos(ang), math.sin(ang)
            nx, ny = -dy, dx
            r0 = float(rng.uniform(0.02, 0.11))
            length = float(rng.uniform(0.28, 0.40))
            bend = float(rng.uniform(-0.09, 0.09))
            p0 = np.array([dx * r0 + float(rng.uniform(-0.025, 0.025)), dy * r0 + float(rng.uniform(-0.025, 0.025))], dtype=np.float32)
            tip = np.array([dx * (r0 + length), dy * (r0 + length)], dtype=np.float32)
            tip_r = float(np.linalg.norm(tip))
            if tip_r > 0.42:
                tip *= 0.42 / tip_r
            p1 = 0.52 * (p0 + tip) + np.array([nx * bend, ny * bend], dtype=np.float32)
            w_stroke = float(rng.uniform(0.068, 0.095)) if is_crisp else float(rng.uniform(0.082, 0.115))
            res = _rasterize_bezier_stroke_sdf(coords, coords, p0, p1, tip, width=w_stroke, taper=taper, samples=10)
            if res is None:
                continue
            iy0, iy1, ix0, ix1, ssdf, st = res
            cur = sdf[iy0:iy1, ix0:ix1]
            better = ssdf < cur
            sdf[iy0:iy1, ix0:ix1] = _smooth_min(cur, ssdf, smooth_k)
            dab_val = 0.42 + 0.18 * st + float(rng.uniform(-0.04, 0.04))
            val_map[iy0:iy1, ix0:ix1] = np.where(better, dab_val, val_map[iy0:iy1, ix0:ix1])
            dab_map[iy0:iy1, ix0:ix1] = np.where(better, (s_i + 0.5) / n_strokes, dab_map[iy0:iy1, ix0:ix1])
        sdf = sdf + (0.014 if is_crisp else 0.018) * fbm

    oct_margin = np.maximum(np.maximum(np.abs(gx), np.abs(gy)) - 0.45, (np.abs(gx) + np.abs(gy)) * 0.7071 - 0.45)
    sdf = np.maximum(sdf, oct_margin)

    px_w = 1.80 / float(ss)
    u = np.clip(0.5 - sdf / px_w, 0.0, 1.0)
    alpha = (u * u * (3.0 - 2.0 * u)).astype(np.float32)
    edge = np.clip(1.0 - np.clip(-sdf / 0.13, 0.0, 1.0), 0.0, 1.0).astype(np.float32)
    val = np.clip(val_map, 0.0, 1.0).astype(np.float32)
    dab = np.clip(dab_map, 0.0, 1.0).astype(np.float32)

    cell = np.stack([val, edge, dab, alpha], axis=2).astype(np.float32)
    return defringe_rgba(cell, alpha_threshold=0.5, passes=8)


def _area_resize_2d(chan, out_h, out_w):
    """Box-prefiltered bilinear resize so shrinking large custom brush images never aliases."""
    sh, sw = chan.shape
    work = chan
    # Integer box-downsample while source is >= 2x target in either axis.
    while work.shape[0] >= 2 * out_h:
        h2 = (work.shape[0] // 2) * 2
        work = 0.5 * (work[:h2:2, :] + work[1:h2:2, :])
    while work.shape[1] >= 2 * out_w:
        w2 = (work.shape[1] // 2) * 2
        work = 0.5 * (work[:, :w2:2] + work[:, 1:w2:2])
    sh, sw = work.shape
    ys = np.clip(np.linspace(0, sh - 1, out_h), 0, sh - 1)
    xs = np.clip(np.linspace(0, sw - 1, out_w), 0, sw - 1)
    y0 = np.floor(ys).astype(np.int32)
    x0 = np.floor(xs).astype(np.int32)
    y1 = np.minimum(y0 + 1, sh - 1)
    x1 = np.minimum(x0 + 1, sw - 1)
    fy = (ys - y0).astype(np.float32)[:, None]
    fx = (xs - x0).astype(np.float32)[None, :]
    top = work[y0[:, None], x0[None, :]] * (1.0 - fx) + work[y0[:, None], x1[None, :]] * fx
    bot = work[y1[:, None], x0[None, :]] * (1.0 - fx) + work[y1[:, None], x1[None, :]] * fx
    return (top * (1.0 - fy) + bot * fy).astype(np.float32)


def ingest_custom_brush_rgba(src_rgba, resolution=1024, *, tile_2x2=True):
    """Normalize a user-supplied brush/leaf image into a defringed painterly RGBA mask atlas.

    When ``tile_2x2=True`` (default for scattered cards), fits the image with preserved aspect inside
    the octagon safety margin (<= 0.44 radius) and packs 4 rotated/flipped variants into a 2x2 grid.
    When ``tile_2x2=False`` (preserving existing source leaf UVs in ``RESTYLE_MESH``), packs 1:1.
    """
    res = clamp_atlas_resolution(resolution, 1024)
    arr = np.asarray(src_rgba, dtype=np.float32)
    if arr.ndim != 3 or arr.shape[0] < 1 or arr.shape[1] < 1 or arr.shape[2] < 3:
        raise ValueError("Custom brush image must be a non-empty (H, W, 3..4) array")
    arr = np.nan_to_num(arr, nan=0.0, posinf=1.0, neginf=0.0)
    rgb = np.clip(arr[:, :, :3], 0.0, 1.0)
    luma = (0.299 * rgb[:, :, 0] + 0.587 * rgb[:, :, 1] + 0.114 * rgb[:, :, 2]).astype(np.float32)
    if arr.shape[2] >= 4 and float(arr[:, :, 3].min()) < 0.95:
        alpha = np.clip(arr[:, :, 3], 0.0, 1.0).astype(np.float32)
    else:
        border = np.concatenate([luma[0, :], luma[-1, :], luma[:, 0], luma[:, -1]])
        bg = float(np.median(border))
        alpha = np.clip(np.abs(luma - bg) * 1.4, 0.0, 1.0).astype(np.float32)

    if not tile_2x2:
        a_c = _area_resize_2d(alpha, res, res)
        l_c = _area_resize_2d(luma, res, res)
        pad = np.pad(a_c, 4, mode="constant", constant_values=0.0)
        blur = (pad[:-8, :-8] + pad[:-8, 8:] + pad[8:, :-8] + pad[8:, 8:] + 2.0 * pad[4:-4, 4:-4]) / 6.0
        edge_c = np.clip(1.0 - blur, 0.0, 1.0).astype(np.float32)
        val_c = np.clip(0.35 + 0.30 * l_c, 0.0, 1.0).astype(np.float32)
        dab_c = np.full_like(val_c, 0.5)
        return defringe_rgba(np.stack([val_c, edge_c, dab_c, a_c], axis=2), passes=8)

    cell = res // 2
    # Preserve aspect ratio inside inscribed octagon safe inner square (~0.76 of cell).
    sh, sw = alpha.shape
    max_side = max(16, int(round(cell * 0.78)))
    if sw >= sh:
        tw = max_side
        th = max(4, int(round(max_side * (sh / float(sw)))))
    else:
        th = max_side
        tw = max(4, int(round(max_side * (sw / float(sh)))))
    a_fit = _area_resize_2d(alpha, th, tw)
    l_fit = _area_resize_2d(luma, th, tw)
    a_c = np.zeros((cell, cell), dtype=np.float32)
    l_c = np.full((cell, cell), 0.5, dtype=np.float32)
    y0 = (cell - th) // 2
    x0 = (cell - tw) // 2
    a_c[y0:y0 + th, x0:x0 + tw] = a_fit
    l_c[y0:y0 + th, x0:x0 + tw] = l_fit

    pad = np.pad(a_c, 4, mode="constant", constant_values=0.0)
    blur = (pad[:-8, :-8] + pad[:-8, 8:] + pad[8:, :-8] + pad[8:, 8:] + 2.0 * pad[4:-4, 4:-4]) / 6.0
    edge_c = np.clip(1.0 - blur, 0.0, 1.0).astype(np.float32)
    val_c = np.clip(0.35 + 0.30 * l_c, 0.0, 1.0).astype(np.float32)
    dab_c = np.full_like(val_c, 0.5)
    base_cell = defringe_rgba(np.stack([val_c, edge_c, dab_c, a_c], axis=2), passes=8)

    atlas = np.zeros((res, res, 4), dtype=np.float32)
    variants = (base_cell, np.flip(base_cell, axis=1), np.rot90(base_cell, k=1), np.flip(np.rot90(base_cell, k=3), axis=1))
    for idx, v in enumerate(variants):
        r0, c0 = (idx // 2) * cell, (idx % 2) * cell
        atlas[r0:r0 + cell, c0:c0 + cell, :] = v
    return atlas


@lru_cache(maxsize=16)
def _cached_procedural_atlas(style_u, res, seed_i):
    rng = np.random.default_rng(int(seed_i) & 0xFFFFFFFF)
    cell = res // 2
    atlas = np.zeros((res, res, 4), dtype=np.float32)
    for row in range(2):
        for col in range(2):
            atlas[row * cell:(row + 1) * cell, col * cell:(col + 1) * cell, :] = _render_cell(style_u, cell, rng)
    atlas = np.clip(atlas, 0.0, 1.0).astype(np.float32)
    digest = hashlib.sha256(np.round(atlas * 255.0).astype(np.uint8).tobytes()).hexdigest()
    atlas.setflags(write=False)
    return atlas, digest


def generate_brush_atlas(style="GOUACHE_CLUSTER", resolution=1024, seed=7, custom_rgba=None, *, tile_2x2=True):
    """Generate a deterministic painterly brushstroke RGBA atlas ``(res, res, 4)`` float32 + SHA-256."""
    res = clamp_atlas_resolution(resolution, 1024)
    style_u = str(style or "GOUACHE_CLUSTER").upper()
    if style_u == "CUSTOM" and custom_rgba is not None:
        atlas = np.clip(ingest_custom_brush_rgba(custom_rgba, resolution=res, tile_2x2=tile_2x2), 0.0, 1.0).astype(np.float32)
        digest = hashlib.sha256(np.round(atlas * 255.0).astype(np.uint8).tobytes()).hexdigest()
        return atlas, digest
    cached, digest = _cached_procedural_atlas(style_u, res, int(seed) & 0xFFFFFFFF)
    return cached.copy(), digest


def build_baked_albedo_atlas(mask_atlas, lit_rgb, mid_rgb, shadow_rgb):
    """Tint the procedural RGBA mask atlas into an export-ready sRGB color + alpha texture for game engines."""
    arr = np.asarray(mask_atlas, dtype=np.float32)
    val, edge, alpha = arr[:, :, 0], arr[:, :, 1], arr[:, :, 3]
    lit = np.asarray(lit_rgb[:3], dtype=np.float32)
    mid = np.asarray(mid_rgb[:3], dtype=np.float32)
    sh = np.asarray(shadow_rgb[:3], dtype=np.float32)
    t_hi = np.clip((val - 0.45) * 1.4 + edge * 0.25, 0.0, 1.0)[:, :, None]
    t_lo = np.clip((0.45 - val) * 1.6, 0.0, 1.0)[:, :, None]
    rgb = np.clip(mid[None, None, :] * (1.0 - t_hi - t_lo) + lit[None, None, :] * t_hi + sh[None, None, :] * t_lo, 0.0, 1.0)
    srgb = np.where(rgb <= 0.0031308, 12.92 * rgb, 1.055 * np.power(np.maximum(rgb, 1e-8), 1.0 / 2.4) - 0.055)
    out = np.concatenate([np.clip(srgb, 0.0, 1.0), alpha[:, :, None]], axis=2).astype(np.float32)
    return defringe_rgba(out, passes=6)


def measure_atlas_cell_metrics(atlas):
    """Measure per-cell coverage, isoperimetric quotient, AA edge width & 1-px defringe color drift."""
    arr = np.asarray(atlas, dtype=np.float32)
    h, w, _ = arr.shape
    ch, cw = h // 2, w // 2
    cells = []
    for row in range(2):
        for col in range(2):
            sub = arr[row * ch:(row + 1) * ch, col * cw:(col + 1) * cw, :]
            a = sub[:, :, 3]
            solid = a > 0.5
            area = float(solid.sum())
            coverage = area / float(ch * cw)
            hx = np.abs(np.diff(solid.astype(np.int8), axis=1)).sum()
            hy = np.abs(np.diff(solid.astype(np.int8), axis=0)).sum()
            perim = float(hx + hy) * (math.pi / 4.0)
            iso_q = (perim * perim) / max(4.0 * math.pi * area, 1e-6)
            aa_width = float(((a > 0.05) & (a < 0.95)).sum()) / max(perim, 1.0)
            pad_s = np.pad(solid, 1, mode="constant", constant_values=False)
            ring_out = (pad_s[:-2, 1:-1] | pad_s[2:, 1:-1] | pad_s[1:-1, :-2] | pad_s[1:-1, 2:]) & (~solid)
            defringe_err = 0.0
            if ring_out.any() and solid.any():
                rgb = sub[:, :, :3]
                acc = np.zeros_like(rgb)
                cnt = np.zeros((ch, cw), dtype=np.float32)
                for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
                    sy0, sy1 = max(0, -dy), min(ch, ch - dy)
                    sx0, sx1 = max(0, -dx), min(cw, cw - dx)
                    ty0, ty1 = max(0, dy), min(ch, ch + dy)
                    tx0, tx1 = max(0, dx), min(cw, cw + dx)
                    m = solid[sy0:sy1, sx0:sx1]
                    acc[ty0:ty1, tx0:tx1] += rgb[sy0:sy1, sx0:sx1] * m[:, :, None]
                    cnt[ty0:ty1, tx0:tx1] += m.astype(np.float32)
                valid_ring = ring_out & (cnt > 0.0)
                if valid_ring.any():
                    nbr = acc[valid_ring] / cnt[valid_ring, None]
                    defringe_err = float(np.linalg.norm(rgb[valid_ring] - nbr, axis=1).mean())
            cells.append({
                "coverage": round(coverage, 4),
                "isoperimetric_quotient": round(iso_q, 4),
                "aa_width_px": round(aa_width, 4),
                "defringe_delta": round(defringe_err, 5),
            })
    return cells
