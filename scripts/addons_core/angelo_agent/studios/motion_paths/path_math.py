# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-NumPy 3D motion path arc smoothing, constant arc-length spacing, retiming & Bezier handle normalization."""

from __future__ import annotations

import math
import numpy as np


def compute_arc_metrics(points_n3, frames, *, max_speeds_returned=128):
    """Compute cumulative arc length, per-frame speed (m/frame), and capped speed profile."""
    P = np.asarray(points_n3, dtype=np.float64)
    F = np.asarray(frames, dtype=np.float64)
    if len(P) < 2:
        return {"total_length_m": 0.0, "max_speed": 0.0, "mean_speed": 0.0, "speeds": [0.0] * len(P)}
    # Ensure ascending frame order so speeds are always finite and non-negative
    if np.any(np.diff(F) < 0.0):
        order = np.argsort(F, kind="stable")
        F = F[order]
        P = P[order]
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    dt = np.maximum(1e-6, np.diff(F))
    v_seg = seg / dt
    speeds = np.empty(len(P), dtype=np.float64)
    speeds[0] = v_seg[0]
    speeds[-1] = v_seg[-1]
    if len(P) > 2:
        speeds[1:-1] = 0.5 * (v_seg[:-1] + v_seg[1:])
    if max_speeds_returned and len(speeds) > int(max_speeds_returned):
        idx = np.linspace(0, len(speeds) - 1, int(max_speeds_returned)).round().astype(np.int64)
        speeds_out = [round(float(speeds[i]), 5) for i in idx]
    else:
        speeds_out = [round(float(s), 5) for s in speeds]
    return {
        "total_length_m": round(float(np.sum(seg)), 5),
        "max_speed": round(float(np.max(speeds)), 5),
        "mean_speed": round(float(np.mean(speeds)), 5),
        "speed_sample_count": int(len(speeds)),
        "speeds": speeds_out,
    }


def smooth_spatial_arc(points_n3, *, strength=0.5, iterations=3, pin_endpoints=True):
    """Smooth 3D keyframe positions with volume-preserving Taubin (lambda/mu) fairing while pinning endpoints."""
    P = np.asarray(points_n3, dtype=np.float64).copy()
    n = len(P)
    if n < 3:
        return P
    lam = max(0.05, min(1.0, float(strength))) * 0.5
    # Taubin passband k_pb = 0.1 -> mu = -lam / (1 - k_pb * lam) cancels low-frequency arc shrinkage!
    mu = -lam / (1.0 - 0.1 * lam)

    def _laplacian_step(arr, factor):
        nxt = arr.copy()
        for i in range(1, n - 1):
            mid = 0.5 * (arr[i - 1] + arr[i + 1])
            nxt[i] = arr[i] + factor * (mid - arr[i])
        if not pin_endpoints:
            nxt[0] = arr[0] + 0.5 * factor * (arr[1] - arr[0])
            nxt[-1] = arr[-1] + 0.5 * factor * (arr[-2] - arr[-1])
        return nxt

    for _ in range(max(1, int(iterations))):
        P = _laplacian_step(P, lam)
        P = _laplacian_step(P, mu)
    return P


def even_arc_length_reparameterize(points_n3, frames):
    """Redistribute interior points along exact equal arc-length intervals (constant speed along the 3D path)."""
    P = np.asarray(points_n3, dtype=np.float64)
    F = np.asarray(frames, dtype=np.float64)
    n = len(P)
    if n < 3:
        return P.copy()
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    if total < 1e-8:
        return P.copy()
    t_norm = (F - F[0]) / max(1e-6, float(F[-1] - F[0]))
    target_s = t_norm * total
    out = np.empty_like(P)
    for ax in range(3):
        out[:, ax] = np.interp(target_s, cum, P[:, ax])
    out[0] = P[0]
    out[-1] = P[-1]
    return out


def even_arc_length_sample_dense(dense_points_m3, dense_frames, target_frames):
    """Reparameterize ``target_frames`` to constant arc-length speed along a densely-sampled curved Bezier path."""
    P = np.asarray(dense_points_m3, dtype=np.float64)
    F_tgt = np.asarray(target_frames, dtype=np.float64)
    if len(P) < 2 or len(F_tgt) < 2:
        return P.copy()
    seg = np.linalg.norm(np.diff(P, axis=0), axis=1)
    cum = np.concatenate([[0.0], np.cumsum(seg)])
    total = float(cum[-1])
    if total < 1e-8:
        return np.repeat(P[:1], len(F_tgt), axis=0)
    t_norm = np.clip((F_tgt - F_tgt[0]) / max(1e-6, float(F_tgt[-1] - F_tgt[0])), 0.0, 1.0)
    target_s = t_norm * total
    out = np.empty((len(F_tgt), 3), dtype=np.float64)
    for ax in range(3):
        out[:, ax] = np.interp(target_s, cum, P[:, ax])
    out[0] = P[0]
    out[-1] = P[-1]
    return out


def retime_frame_numbers(frames, *, curve="EASE_IN_OUT", new_start=None, new_end=None):
    """Map keyframe times through the INVERSE easing curve so position-vs-time obeys EASE_IN / EASE_OUT / EASE_IN_OUT.

    When distance progress ``u`` obeys ``u = ease(w)`` in normalized output time ``w``, a key at distance progress
    ``u`` must land at ``w = ease^{-1}(u)``:
      - ``EASE_IN`` (slow start -> fast end): ``u = w^2`` => ``w = sqrt(u)``
      - ``EASE_OUT`` (fast start -> slow end): ``u = 1 - (1-w)^2`` => ``w = 1 - sqrt(1-u)``
      - ``EASE_IN_OUT`` (slow -> fast middle -> slow): ``w = sqrt(u/2)`` (u<0.5), ``1 - sqrt((1-u)/2)`` (u>=0.5)
      - ``REVERSE``: ``w = 1 - u``
    """
    F = np.asarray(frames, dtype=np.float64)
    if len(F) < 2:
        return [float(f) for f in F]
    f0, f1 = float(F[0]), float(F[-1])
    dst0 = float(new_start) if new_start is not None else f0
    dst1 = float(new_end) if new_end is not None else f1
    span = max(1e-6, f1 - f0)
    u = np.clip((F - f0) / span, 0.0, 1.0)
    c = str(curve or "LINEAR").upper()
    if c == "EASE_IN":
        w = np.sqrt(u)
    elif c == "EASE_OUT":
        w = 1.0 - np.sqrt(1.0 - u)
    elif c == "EASE_IN_OUT":
        w = np.where(u < 0.5, np.sqrt(0.5 * u), 1.0 - np.sqrt(0.5 * (1.0 - u)))
    elif c == "REVERSE":
        w = 1.0 - u
    else:
        w = u
    return [round(float(dst0 + wi * (dst1 - dst0)), 4) for wi in w]


def normalize_3d_handle_times(frame, prev_frame, next_frame):
    """Return canonical shared ``(t_left, t_right)`` across X/Y/Z strictly inside ``(prev_frame, next_frame)``."""
    f = float(frame)
    if prev_frame is not None and f > float(prev_frame):
        gap_l = f - float(prev_frame)
        dl = max(1e-4, min(gap_l * 0.45, gap_l / 3.0))
    else:
        dl = 3.0
    if next_frame is not None and float(next_frame) > f:
        gap_r = float(next_frame) - f
        dr = max(1e-4, min(gap_r * 0.45, gap_r / 3.0))
    else:
        dr = 3.0
    return f - dl, f + dr
