# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python + NumPy 2D Jump-Flooding SDF & organic sculpted hair fluting math (zero bpy)."""

import math
import numpy as np


def mask_sdf_jfa_2d(mask_bool):
    """Exact pure-NumPy 2D signed Euclidean distance field via Jump Flooding Algorithm.

    Returns ``(sdf, near_x, near_y)`` where ``sdf > 0`` outside ``mask_bool`` and ``sdf <= 0`` inside.
    """
    m = np.asarray(mask_bool, dtype=bool)
    h, w = m.shape
    if not m.any():
        far = np.full((h, w), float(max(h, w)), dtype=np.float32)
        return far, np.full((h, w), w // 2, dtype=np.int32), np.full((h, w), h // 2, dtype=np.int32)
    if m.all():
        far = np.full((h, w), -float(max(h, w)), dtype=np.float32)
        return far, np.zeros((h, w), dtype=np.int32), np.zeros((h, w), dtype=np.int32)

    pad = np.pad(m, 1, mode='constant', constant_values=False)
    eroded = pad[1:-1, 1:-1] & pad[:-2, 1:-1] & pad[2:, 1:-1] & pad[1:-1, :-2] & pad[1:-1, 2:]
    bdy = m & (~eroded)
    ys, xs = np.indices((h, w), dtype=np.int32)
    ny = np.where(bdy, ys, -1)
    nx = np.where(bdy, xs, -1)
    best_d2 = np.where(bdy, 0.0, 1e18).astype(np.float32)

    step = 1
    while step < max(h, w):
        step <<= 1
    step >>= 1
    while step >= 1:
        for dy in (-step, 0, step):
            y0_d, y1_d = max(0, -dy), min(h, h - dy)
            y0_s, y1_s = max(0, dy), min(h, h + dy)
            if y1_d <= y0_d:
                continue
            for dx in (-step, 0, step):
                if dy == 0 and dx == 0:
                    continue
                x0_d, x1_d = max(0, -dx), min(w, w - dx)
                x0_s, x1_s = max(0, dx), min(w, w + dx)
                if x1_d <= x0_d:
                    continue
                cy = ny[y0_s:y1_s, x0_s:x1_s]
                cx = nx[y0_s:y1_s, x0_s:x1_s]
                valid = cy >= 0
                if not valid.any():
                    continue
                d2 = (ys[y0_d:y1_d, x0_d:x1_d] - cy).astype(np.float32) ** 2 + (
                    xs[y0_d:y1_d, x0_d:x1_d] - cx
                ).astype(np.float32) ** 2
                better = valid & (d2 < best_d2[y0_d:y1_d, x0_d:x1_d])
                best_d2[y0_d:y1_d, x0_d:x1_d] = np.where(better, d2, best_d2[y0_d:y1_d, x0_d:x1_d])
                ny[y0_d:y1_d, x0_d:x1_d] = np.where(better, cy, ny[y0_d:y1_d, x0_d:x1_d])
                nx[y0_d:y1_d, x0_d:x1_d] = np.where(better, cx, nx[y0_d:y1_d, x0_d:x1_d])
        step >>= 1

    dist = np.sqrt(np.maximum(best_d2, 0.0))
    sdf = np.where(m, -dist, dist).astype(np.float32)
    return sdf, nx, ny


def flute_wave(phi, count, seed_phase=0.37):
    """Organic varied-width anime hair strand-fluting wave in [-1, 1] (no mechanical sawtooth)."""
    a = math.sin(phi * count + seed_phase)
    b = 0.42 * math.sin(phi * (count * 0.5 + 1.0) - 1.1)
    c = 0.22 * math.cos(phi * (count * 1.5 - 2.0) + 0.6)
    return (a + b + c) / 1.64


def clamp_elliptical_visual_hull_xy(ring_xy, center_xy, max_rho=1.03):
    """Clamp 45-degree 4-view visual-hull box corners onto a natural elliptical cross-section.

    Cardinal silhouette extrema ``(±X_max, 0)`` and ``(0, ±Y_max)`` have ``rho == 1.0`` and are
    preserved verbatim; diagonal visual-hull corners (``rho -> sqrt(2)``) are pulled smoothly
    inward to ``<= max_rho`` so overhead and 3/4 views stay rounded instead of rectangular.
    """
    pts = np.asarray(ring_xy, dtype=np.float64)
    if pts.ndim != 2 or pts.shape[0] < 4:
        return pts.copy()
    dx = pts[:, 0] - float(center_xy[0])
    dy = pts[:, 1] - float(center_xy[1])
    rx_l = float(max(1e-4, np.max(-dx)))
    rx_r = float(max(1e-4, np.max(dx)))
    r_ref = max(rx_l, rx_r)
    ry_b = float(max(0.55 * r_ref, np.max(dy)))
    ry_f = float(max(0.55 * max(r_ref, ry_b), np.max(-dy)))
    ax = np.where(dx < 0.0, rx_l, rx_r)
    ay = np.where(dy < 0.0, ry_f, ry_b)
    rho = np.hypot(dx / ax, dy / ay)
    scale = np.where(rho > max_rho, max_rho / np.maximum(rho, 1e-6), 1.0)
    out = pts.copy()
    out[:, 0] = float(center_xy[0]) + dx * scale
    out[:, 1] = float(center_xy[1]) + dy * scale
    return out
