# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy canopy lobe fitting (k-means + PCA ellipsoids) & analytic metaball gradients (no bpy)."""

import numpy as np


def eval_metaball_field_and_gradient(points, lobes, threshold=0.35):
    """Evaluate smooth quadratic-falloff metaball potential and outward unit normal gradient at ``points`` (N, 3)."""
    pts = np.asarray(points, dtype=np.float64)
    if pts.ndim == 1:
        pts = pts[None, :]
    if not lobes:
        nrm = np.tile(np.array([[0.0, 0.0, 1.0]], dtype=np.float32), (len(pts), 1))
        return np.full((len(pts),), -float(threshold), dtype=np.float32), nrm
    field = np.zeros((len(pts),), dtype=np.float64)
    grad = np.zeros((len(pts), 3), dtype=np.float64)

    for lb in lobes:
        c = np.asarray(lb["center"], dtype=np.float64)
        r = np.maximum(np.asarray(lb["radii"], dtype=np.float64), 1e-4)
        w = float(lb.get("weight", 1.0))
        d = (pts - c[None, :]) / r[None, :]
        r2 = (d * d).sum(axis=1)
        # Smooth Wyvill/Blender-like metaball kernel f(r2) = (1 - r2 / R2)^3 for r2 < R2 (R2 = 2.25).
        R2 = 2.25
        active = r2 < R2
        if not active.any():
            continue
        u = 1.0 - r2[active] / R2
        field[active] += w * (u * u * u)
        # df/dp = w * 3 * u^2 * (-2 / R2) * (p - c) / r^2
        # Outward normal points along -grad(field) (away from high interior density).
        coeff = (6.0 * w / R2) * (u * u)
        grad[active] += coeff[:, None] * (d[active] / r[None, :])

    gn = np.linalg.norm(grad, axis=1, keepdims=True)
    # Fallback to radial vector from overall lobe centroid where gradient is degenerate.
    if (gn < 1e-8).any():
        center = np.mean([lb["center"] for lb in lobes], axis=0)
        fallback = pts - center[None, :]
        fn = np.maximum(np.linalg.norm(fallback, axis=1, keepdims=True), 1e-6)
        normals = np.where(gn >= 1e-8, grad / np.maximum(gn, 1e-8), fallback / fn)
    else:
        normals = grad / gn
    return (field - float(threshold)).astype(np.float32), normals.astype(np.float32)


def fit_canopy_lobes_from_points(points, k=5, seed=7):
    """Fit ``k`` smooth overlapping PCA ellipsoid lobes around arbitrary foliage vertices (for ``RESTYLE_MESH``)."""
    pts = np.asarray(points, dtype=np.float64)
    if len(pts) == 0:
        return []
    k = max(1, min(int(k), max(1, len(pts) // 8)))
    rng = np.random.default_rng(int(seed) & 0xFFFFFFFF)

    # K-means++ deterministic seeding
    centers = np.empty((k, 3), dtype=np.float64)
    centers[0] = pts[int(rng.integers(0, len(pts)))]
    for ci in range(1, k):
        d2 = np.min(((pts[:, None, :] - centers[None, :ci, :]) ** 2).sum(axis=2), axis=1)
        d2 = np.nan_to_num(d2, nan=0.0, posinf=0.0, neginf=0.0)
        d2 = np.maximum(d2, 0.0)
        total = float(d2.sum())
        if not np.isfinite(total) or total <= 1e-12:
            centers[ci] = pts[int(rng.integers(0, len(pts)))]
        else:
            probs = d2 / total
            probs /= probs.sum()
            centers[ci] = pts[int(rng.choice(len(pts), p=probs))]

    labels = np.zeros((len(pts),), dtype=np.int32)
    for _ in range(18):
        d2 = ((pts[:, None, :] - centers[None, :, :]) ** 2).sum(axis=2)
        new_labels = np.argmin(d2, axis=1).astype(np.int32)
        if np.array_equal(new_labels, labels):
            break
        labels = new_labels
        for ci in range(k):
            mask = labels == ci
            if mask.any():
                centers[ci] = pts[mask].mean(axis=0)

    # Fit axis-aligned / percentile-robust ellipsoid radii per cluster (1.15x padding so lobes overlap smoothly).
    lobes = []
    bbox_diag = float(np.linalg.norm(pts.max(axis=0) - pts.min(axis=0)))
    min_r = max(0.12, bbox_diag * 0.08)
    for ci in range(k):
        mask = labels == ci
        if int(mask.sum()) < 3:
            continue
        sub = pts[mask]
        c = sub.mean(axis=0)
        rel = sub - c[None, :]
        # Robust radius via 92nd percentile along XYZ so stray outlier leaves don't blow up lobes.
        rad = np.percentile(np.abs(rel), 92.0, axis=0) * 1.18
        rad = np.maximum(rad, min_r)
        lobes.append({
            "center": (float(c[0]), float(c[1]), float(c[2])),
            "radii": (float(rad[0]), float(rad[1]), float(rad[2])),
            "weight": 1.0,
        })
    if not lobes:
        c = pts.mean(axis=0)
        rad = np.maximum(np.std(pts - c[None, :], axis=0) * 2.0, min_r)
        lobes.append({
            "center": (float(c[0]), float(c[1]), float(c[2])),
            "radii": (float(rad[0]), float(rad[1]), float(rad[2])),
            "weight": 1.0,
        })
    return lobes


def compute_smooth_radial_normals(points, lobes):
    """Compute smooth outward canopy normals for any point cloud from fitted canopy lobes."""
    _field, normals = eval_metaball_field_and_gradient(points, lobes)
    return normals
