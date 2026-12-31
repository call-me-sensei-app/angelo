# SPDX-FileCopyrightText: 2026 David Xu (dxu/wobble-fx, MIT reference math)
# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vectorized pure-NumPy Aeolian snowdrifts, sastrugi ledges & obstacle/tree-well hollows.

Ports ``drifts.mjs`` from ``dxu/wobble-fx`` (MIT) into Blender Z-up XY terrain coordinates so
both ``snow_env_ops`` and ``terrain_erosion_sim`` produce wind-aligned asymmetric leaning drifts,
wind-scoured sastrugi steps, and windward moats + leeward snow tails around trees/rocks.
"""

import math
import numpy as np


def _ss(a, b, x):
    t = np.clip((x - a) / (b - a), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def _hash2(ix, iy):
    h = (ix.astype(np.uint32) * np.uint32(374761393)) + (iy.astype(np.uint32) * np.uint32(668265263))
    h = (h ^ (h >> np.uint32(13))) * np.uint32(1274126177)
    return ((h ^ (h >> np.uint32(16))) & np.uint32(0x00FFFFFF)).astype(np.float32) / np.float32(16777216.0)


def _wave(px, py):
    ix = np.floor(px).astype(np.int32)
    iy = np.floor(py).astype(np.int32)
    fx = px - ix
    fy = py - iy
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)
    a = _hash2(ix, iy)
    b = _hash2(ix + 1, iy)
    c = _hash2(ix, iy + 1)
    d = _hash2(ix + 1, iy + 1)
    ab = a + (b - a) * ux
    cd = c + (d - c) * ux
    return (ab + (cd - ab) * uy) * 2.0 - 1.0


def _layered(px, py, octaves=2):
    total = np.zeros_like(px, dtype=np.float32)
    amp = np.float32(0.5)
    freq = np.float32(1.0)
    for i in range(int(octaves)):
        total += amp * _wave(px * freq + 17.3 * i, py * freq + 31.7 * i)
        freq *= np.float32(2.03)
        amp *= np.float32(0.5)
    return total


def evaluate_aeolian_drifts(
    xy,
    *,
    wind_angle_deg=22.0,
    amplitude_m=0.50,
    sastrugi_strength=1.0,
    obstacles=(),
    seed=7,
):
    """Evaluate Aeolian snowdrift height delta (meters) at N world XY points ``xy`` (shape ``(N, 2)``).

    ``obstacles``: optional iterable of ``(cx, cy, radius_m)`` tree trunks / rocks creating a
    windward horseshoe moat with raised rim plus an elongated leeward drift tail.
    """
    pts = np.asarray(xy, dtype=np.float32)
    if pts.ndim != 2 or pts.shape[1] < 2:
        raise ValueError("xy must be shape (N, 2)")
    px, py = pts[:, 0], pts[:, 1]
    rad = math.radians(float(wind_angle_deg))
    wx, wy = np.float32(math.cos(rad)), np.float32(math.sin(rad))
    seed_off = np.float32(float(seed) * 1.37)

    def _windward(x, y):
        return x * wx + y * wy, -x * wy + y * wx

    def _leaning(x, y, size, lean, s_off):
        ux, uy = _windward(x, y)
        qx = (ux / size) * 0.72 + s_off
        qy = (uy / size) + s_off
        h0 = _layered(qx, qy, 2)
        return _layered(qx - lean * h0, qy, 2)

    ux, uy = _windward(px, py)
    carved = _ss(0.0, 0.6, _layered(px * 0.19 + 40.0 + seed_off, py * 0.19 + 40.0, 2) + 0.35)
    h = 0.62 * _leaning(px, py, 6.4, 0.55, seed_off) + 0.17 * _leaning(px, py, 2.3, 0.60, seed_off + 20.0) * (0.4 + 0.6 * carved)

    # Sastrugi wind-scoured ledges: long shallow scoops ending in rounded steps.
    if float(sastrugi_strength) > 1e-4:
        bx = _layered(ux * 0.6 + 9.0 + seed_off, uy * 0.6 + 9.0, 2)
        by = _layered(ux * 0.6 + 31.0 + seed_off, uy * 0.6 + 31.0, 2)
        level = h * 5.0 + 2.0 * _layered(ux * 0.26 + 0.9 * bx, uy * 0.95 + 0.9 * by, 2) + 0.30 * _wave(ux * 0.9 + 5.0, uy * 2.6 + 5.0)
        frac = level - np.floor(level)
        sheet = np.floor(level)
        here = _ss(-0.1, 0.5, _wave(ux * 0.4 + sheet * 3.3, uy * 0.7 + sheet * 3.3))
        ledges = (_ss(0.62, 1.0, frac) - _ss(0.0, 0.68, frac)) * here
        h = h + np.float32(0.060 * float(sastrugi_strength)) * ledges * _ss(0.20, 0.85, carved)

    h = h + 0.010 * _leaning(px, py, 0.75, 0.50, seed_off + 60.0) + 0.010 * _layered(px * 1.3 + 7.0, py * 1.3 + 7.0, 2)

    # Obstacle / tree-well windward hollow + leeward snow tail.
    for obs in obstacles or ():
        ox, oy, orad = float(obs[0]), float(obs[1]), max(0.08, float(obs[2]))
        ax, ay = _windward(px - ox, py - oy)
        dist = np.sqrt(ax * ax + ay * ay)
        d = dist / orad
        mask = d < 9.0
        if not mask.any():
            continue
        ax_m, ay_m, d_m, dist_m = ax[mask], ay[mask], d[mask], dist[mask]
        front = _ss(0.6, -0.9, ax_m / (dist_m + 0.01))
        delta = -0.14 * np.exp(-((np.maximum(0.0, d_m - 0.95) / 0.55) ** 2)) * (0.15 + 0.95 * front)
        delta += 0.084 * np.exp(-(((d_m - 2.0) / 0.55) ** 2)) * front
        delta += 0.077 * np.exp(-(((d_m - 0.85) / 0.38) ** 2)) * (1.0 - front)
        lee = _ss(-0.2, 0.9, ax_m / orad)
        along = ax_m / orad - 0.4
        past = 0.5 * (along + np.sqrt(along * along + 0.3))
        delta += 0.147 * lee * np.exp(-past * 0.42) * np.exp(-((ay_m / orad / (0.95 + 0.10 * past)) ** 2)) * _ss(9.0, 4.0, d_m)
        h[mask] += delta

    return (h * np.float32(float(amplitude_m))).astype(np.float32)
