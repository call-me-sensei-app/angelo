# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Zero-SciPy int64 packed spatial voxel hashing, voxel LOD downsampling & 27-neighbor SOR (NO_NUMPY_OK).

Shared by LiDAR Scan Studio and 3DGS Studio cleanup. Uses 3x21-bit signed voxel coordinates
packed into ``int64`` + sorted ``np.searchsorted`` across 27 neighbors (O(N log N), 3-OS identical).
"""

from __future__ import annotations

import math

_BIAS_21 = 1 << 20
_MASK_21 = (1 << 21) - 1


def pack_voxel_keys_np(points_3d, voxel_size: float):
    """Pack ``(N, 3)`` points into signed 3x21-bit ``int64`` voxel keys centered at point cloud min."""
    import numpy as np

    pts = np.asarray(points_3d, dtype=np.float64).reshape(-1, 3)
    if len(pts) == 0:
        return np.zeros(0, dtype=np.int64), np.zeros((0, 3), dtype=np.int64), np.zeros(3, dtype=np.float64)
    vs = max(float(voxel_size), 1e-5)
    # Robust median origin prevents a single extreme outlier at -1e9 from collapsing the 21-bit grid
    origin = np.median(pts, axis=0)
    ijk = np.floor((pts - origin[None, :]) / vs).astype(np.int64)
    # Clamp to safe 21-bit signed range [-2^20, 2^20 - 1]
    ijk_c = np.clip(ijk, -_BIAS_21 + 2, _BIAS_21 - 3)
    ux = (ijk_c[:, 0] + _BIAS_21) & _MASK_21
    uy = (ijk_c[:, 1] + _BIAS_21) & _MASK_21
    uz = (ijk_c[:, 2] + _BIAS_21) & _MASK_21
    keys = (ux << 42) | (uy << 21) | uz
    return keys, ijk_c, origin


def voxel_downsample_np(points_3d, *, voxel_size: float = 0.05, attributes=None):
    """Deterministic voxel-centroid downsampling returning averaged positions & optional attributes."""
    import numpy as np

    pts = np.asarray(points_3d, dtype=np.float64).reshape(-1, 3)
    n = len(pts)
    if n == 0:
        return pts.astype(np.float32), {}, np.zeros(0, dtype=np.int64)
    keys, _ijk, _orig = pack_voxel_keys_np(pts, voxel_size)
    order = np.argsort(keys, kind="mergesort")
    sorted_keys = keys[order]
    uniq_keys, first_idx, counts = np.unique(sorted_keys, return_index=True, return_counts=True)
    # Sum points per voxel with add.reduceat
    pts_sorted = pts[order]
    sums = np.add.reduceat(pts_sorted, first_idx, axis=0)
    centroids = (sums / counts[:, None]).astype(np.float64)
    rep_indices = order[first_idx]

    out_attrs = {}
    if isinstance(attributes, dict):
        for name, arr in attributes.items():
            a = np.asarray(arr)
            if len(a) != n:
                continue
            if np.issubdtype(a.dtype, np.floating):
                a_sorted = a[order].astype(np.float64)
                a_sums = np.add.reduceat(a_sorted, first_idx, axis=0)
                denom = counts[:, None] if a.ndim > 1 else counts
                out_attrs[name] = (a_sums / denom).astype(a.dtype)
            else:
                # Representative first sample in deterministic sorted order for integer/class labels
                out_attrs[name] = a[rep_indices]
    return centroids, out_attrs, rep_indices


def voxel_neighbor_counts_np(points_3d, *, voxel_size: float = 0.1):
    """Count total points inside the 3x3x3 = 27-voxel neighborhood around every point (zero SciPy)."""
    import numpy as np

    pts = np.asarray(points_3d, dtype=np.float64).reshape(-1, 3)
    n = len(pts)
    if n == 0:
        return np.zeros(0, dtype=np.int64)
    keys, ijk, _orig = pack_voxel_keys_np(pts, voxel_size)
    uniq_keys, uniq_counts = np.unique(keys, return_counts=True)
    m = len(uniq_keys)
    totals = np.zeros(n, dtype=np.int64)
    for dx in (-1, 0, 1):
        ux = (np.clip(ijk[:, 0] + dx, -_BIAS_21 + 1, _BIAS_21 - 2) + _BIAS_21) & _MASK_21
        for dy in (-1, 0, 1):
            uy = (np.clip(ijk[:, 1] + dy, -_BIAS_21 + 1, _BIAS_21 - 2) + _BIAS_21) & _MASK_21
            for dz in (-1, 0, 1):
                uz = (np.clip(ijk[:, 2] + dz, -_BIAS_21 + 1, _BIAS_21 - 2) + _BIAS_21) & _MASK_21
                qkeys = (ux << 42) | (uy << 21) | uz
                pos = np.searchsorted(uniq_keys, qkeys)
                safe_pos = np.minimum(pos, m - 1)
                hit = (pos < m) & (uniq_keys[safe_pos] == qkeys)
                totals[hit] += uniq_counts[safe_pos[hit]]
    return np.maximum(totals - 1, 0)  # exclude self


def voxel_sor_mask_np(points_3d, *, voxel_size: float = 0.1, min_neighbors: int = 4, z_sigma: float = 2.0):
    """Statistical Outlier Removal (SOR) mask via 27-neighbor voxel density.

    Returns ``(keep_mask, neighbor_counts, threshold_used)``.
    """
    import numpy as np

    pts = np.asarray(points_3d, dtype=np.float64).reshape(-1, 3)
    n = len(pts)
    if n == 0:
        return np.zeros(0, dtype=bool), np.zeros(0, dtype=np.int64), 0
    nb = voxel_neighbor_counts_np(pts, voxel_size=voxel_size)
    med = float(np.median(nb))
    mad = float(np.median(np.abs(nb.astype(np.float64) - med)))
    sigma = max(1.4826 * mad, 1.0)
    # Cap adaptive threshold at 25% of median density so clean uniform surfaces (mad ~ 0) never lose perimeter points
    raw_stat = int(math.floor(med - float(z_sigma) * sigma)) if med > min_neighbors else int(min_neighbors)
    cap_thresh = max(int(min_neighbors), int(math.floor(med * 0.25)))
    stat_thresh = max(int(min_neighbors), min(raw_stat, cap_thresh))
    keep = nb >= max(1, stat_thresh)
    return keep, nb, int(max(1, stat_thresh))


__all__ = (
    "pack_voxel_keys_np",
    "voxel_downsample_np",
    "voxel_neighbor_counts_np",
    "voxel_sor_mask_np",
)
