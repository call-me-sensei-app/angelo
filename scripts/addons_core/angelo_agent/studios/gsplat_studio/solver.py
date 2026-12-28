# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 3DGS Production Cleanup, SH0 EOTF Color Decode, 2D Lasso Projection & Shadow Catcher."""

from __future__ import annotations

import numpy as np

from .._shared.voxel_grid import voxel_sor_mask_np

SH_C0 = 0.28209479177387814


def srgb_eotf_np(srgb):
    """Exact IEC 61966-2-1 sRGB -> linear Rec.709 EOTF."""
    c = np.clip(np.asarray(srgb, dtype=np.float64), 0.0, 1.0)
    return np.where(c <= 0.04045, c / 12.92, ((c + 0.055) / 1.055) ** 2.4)


def decode_sh0_to_linear_np(sh0_rgb):
    """Decode Gaussian Splatting ``f_dc`` SH0 coefficients to display sRGB then linearize via sRGB EOTF."""
    srgb = np.clip(0.5 + SH_C0 * np.asarray(sh0_rgb, dtype=np.float64), 0.0, 1.0)
    return srgb_eotf_np(srgb)


def compute_floater_mask_np(
    positions,
    opacities,
    scales,
    *,
    voxel_size_m: float = 0.12,
    min_neighbors: int = 4,
    min_opacity: float = 0.05,
    max_scale_ratio: float = 40.0,
):
    """Classify 3DGS floaters via 27-neighbor voxel SOR + opacity + scale anisotropy (zero SciPy)."""
    pts = np.asarray(positions, dtype=np.float64).reshape(-1, 3)
    n = len(pts)
    if n == 0:
        return np.zeros(0, dtype=bool), {"sor": 0, "opacity": 0, "anisotropy": 0}

    keep_sor, _nb, _thr = voxel_sor_mask_np(pts, voxel_size=voxel_size_m, min_neighbors=min_neighbors)
    rm_sor = ~keep_sor

    op = np.asarray(opacities, dtype=np.float64).reshape(-1)
    # Handle either linear [0, 1] alpha or raw logit opacities
    if len(op) and (op.min() < 0.0 or op.max() > 1.0):
        op = 1.0 / (1.0 + np.exp(-np.clip(op, -20.0, 20.0)))
    rm_op = op < float(min_opacity)

    sc = np.asarray(scales, dtype=np.float64).reshape(-1, 3)
    sc_pos = np.maximum(np.abs(sc), 1e-7)
    ratio = sc_pos.max(axis=1) / sc_pos.min(axis=1)
    rm_aniso = ratio > float(max_scale_ratio)

    remove_mask = rm_sor | rm_op | rm_aniso
    return remove_mask, {
        "sor": int(rm_sor.sum()),
        "opacity": int(rm_op.sum()),
        "anisotropy": int(rm_aniso.sum()),
    }


def points_in_polygon_2d_np(uv_pts, poly_2d):
    """Vectorized even-odd ray-casting point-in-polygon mask over normalized 2D coordinates."""
    pts = np.asarray(uv_pts, dtype=np.float64).reshape(-1, 2)
    poly = np.asarray(poly_2d, dtype=np.float64).reshape(-1, 2)
    n = len(pts)
    m = len(poly)
    if n == 0 or m < 3:
        return np.zeros(n, dtype=bool)
    px, py = pts[:, 0], pts[:, 1]
    inside = np.zeros(n, dtype=bool)
    j = m - 1
    for i in range(m):
        xi, yi = poly[i, 0], poly[i, 1]
        xj, yj = poly[j, 0], poly[j, 1]
        cond = ((yi > py) != (yj > py)) & (px < (xj - xi) * (py - yi) / ((yj - yi) if abs(yj - yi) > 1e-12 else 1e-12) + xi)
        inside ^= cond
        j = i
    return inside


__all__ = (
    "SH_C0",
    "compute_floater_mask_np",
    "decode_sh0_to_linear_np",
    "points_in_polygon_2d_np",
    "srgb_eotf_np",
)
