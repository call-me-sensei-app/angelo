# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy surface-space Spherical Harmonics (9-term L2) + residual albedo delighter (zero bpy)."""

from __future__ import annotations

import math
import numpy as np


def sh_basis_l2(normals_n3):
    """Evaluate real 9-term order-2 Spherical Harmonics basis ``Y_0..Y_8`` for unit normals ``(N, 3)``."""
    n = np.asarray(normals_n3, dtype=np.float64)
    lens = np.maximum(1e-8, np.linalg.norm(n, axis=1, keepdims=True))
    u = n / lens
    x, y, z = u[:, 0], u[:, 1], u[:, 2]
    c0 = 0.28209479177387814
    c1 = 0.4886025119029199
    c2 = 1.0925484305920792
    c3 = 0.31539156525252005
    c4 = 0.5462742152960396
    return np.column_stack([
        np.full_like(x, c0),
        c1 * y,
        c1 * z,
        c1 * x,
        c2 * x * y,
        c2 * y * z,
        c3 * (3.0 * z * z - 1.0),
        c2 * x * z,
        c4 * (x * x - y * y),
    ])


def _srgb_to_linear(arr):
    x = np.clip(np.asarray(arr, dtype=np.float64), 0.0, 10.0)
    return np.where(x <= 0.04045, x / 12.92, np.power((x + 0.055) / 1.055, 2.4))


def _linear_to_srgb(arr):
    x = np.clip(np.asarray(arr, dtype=np.float64), 0.0, 1.0)
    return np.where(x <= 0.0031308, x * 12.92, 1.055 * np.power(x, 1.0 / 2.4) - 0.055)


def delight_surface_samples(rgb_n3, normals_n3, ao_n=None, *, strength=0.85, min_r2=0.15, is_srgb=False):
    """Fit ``L ≈ ao * sum(c_k Y_k(normal))`` in linear light via Huber IRLS and divide RGB by clamped shading.

    Returns ``(delighted_rgb_n3, metrics_dict)``. If the SH fit is weak (``r2 < min_r2``), skips SH division
    gracefully so flat/unlit textures are never damaged!
    """
    rgb_in = np.clip(np.asarray(rgb_n3, dtype=np.float64), 0.0, 10.0)
    if rgb_in.ndim != 2 or rgb_in.shape[1] != 3 or len(rgb_in) == 0:
        raise ValueError("rgb_n3 must be non-empty (N, 3)")
    rgb = _srgb_to_linear(rgb_in) if is_srgb else rgb_in
    n_pts = len(rgb)
    ao = np.ones(n_pts, dtype=np.float64) if ao_n is None else np.clip(np.asarray(ao_n, dtype=np.float64), 0.15, 1.0)
    luma = 0.2126 * rgb[:, 0] + 0.7152 * rgb[:, 1] + 0.0722 * rgb[:, 2]

    Y = sh_basis_l2(normals_n3) * ao[:, None]
    w = np.ones(n_pts, dtype=np.float64)
    coeffs = np.zeros(9, dtype=np.float64)
    delta = max(0.05, float(np.std(luma)) * 0.75)
    for _ in range(5):
        sw = np.sqrt(w)[:, None]
        A = Y * sw
        b = luma * sw[:, 0]
        reg = np.eye(9, dtype=np.float64) * 1e-4
        reg[0, 0] = 1e-7
        coeffs = np.linalg.solve(A.T @ A + reg, A.T @ b)
        pred = Y @ coeffs
        res = np.abs(luma - pred)
        w = np.where(res <= delta, 1.0, delta / np.maximum(1e-6, res))

    shading = Y @ coeffs
    mean_luma = float(np.mean(luma))
    ss_tot = float(np.sum((luma - mean_luma) ** 2))
    ss_res = float(np.sum((luma - shading) ** 2))
    r2 = max(0.0, 1.0 - ss_res / max(1e-9, ss_tot)) if ss_tot > 1e-8 else 0.0

    str_f = max(0.0, min(1.0, float(strength)))
    if r2 < float(min_r2) or str_f <= 1e-4:
        return rgb_in.astype(np.float32), {
            "delight_r2": round(float(r2), 4),
            "applied": False,
            "reason": "weak_shading_fit_skipped" if r2 < float(min_r2) else "zero_strength",
            "mean_gain": 1.0,
        }

    med_s = max(0.08, float(np.median(shading)))
    rel_shading = np.clip(shading / med_s, 0.30, 2.50)
    gain = np.power(1.0 / rel_shading, str_f)
    delighted_lin = np.clip(rgb * gain[:, None], 0.0, 1.0)
    delighted_out = _linear_to_srgb(delighted_lin) if is_srgb else delighted_lin
    return delighted_out.astype(np.float32), {
        "delight_r2": round(float(r2), 4),
        "applied": True,
        "reason": "surface_sh_l2_delighted",
        "mean_gain": round(float(np.mean(gain)), 4),
        "min_gain": round(float(np.min(gain)), 4),
        "max_gain": round(float(np.max(gain)), 4),
    }


def delight_image_with_normals(albedo_rgba, normal_rgb, ao_gray=None, *, strength=0.85, min_r2=0.15, is_srgb=False):
    """Apply surface-SH delighting to baked ``(H, W, 4)`` albedo using ``(H, W, 3)`` world normals & optional AO."""
    alb = np.asarray(albedo_rgba, dtype=np.float32)
    nrm = np.asarray(normal_rgb, dtype=np.float32)
    h, w = alb.shape[:2]
    mask = alb[..., 3] > 0.05 if alb.shape[2] == 4 else np.ones((h, w), dtype=bool)
    if not np.any(mask):
        return alb.copy(), {"delight_r2": 0.0, "applied": False, "reason": "empty_alpha"}
    rgb_valid = alb[..., :3][mask]
    nrm_valid = nrm[mask]
    ao_valid = ao_gray[mask] if ao_gray is not None else None
    delighted_valid, metrics = delight_surface_samples(
        rgb_valid, nrm_valid, ao_valid, strength=strength, min_r2=min_r2, is_srgb=is_srgb,
    )
    out = alb.copy()
    out[..., :3][mask] = delighted_valid
    return out, metrics
