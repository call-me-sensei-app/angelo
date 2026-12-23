# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic, seeded pure-Python procedural noise functions (NO_NUMPY_OK).

Shared by ``safe_math_ast`` for ``mesh_heightfield``, ``mesh_parametric``,
``repeat``, ``scene_assemble``, ``attribute_fill``, and ``keyframes_set``.
Zero Blender dependency; identical outputs across Python versions and hosts.
"""

import math

_MASK32 = 0xFFFFFFFF
_INV_U32 = 1.0 / 4294967296.0


def _mix32(v):
    """Murmur3-style 32-bit avalanche mix (deterministic across platforms)."""
    v = int(v) & _MASK32
    v ^= (v >> 16)
    v = (v * 0x85EBCA6B) & _MASK32
    v ^= (v >> 13)
    v = (v * 0xC2B2AE35) & _MASK32
    v ^= (v >> 16)
    return v & _MASK32


def hash1(x, seed=0):
    """Deterministic float in [0, 1) from integer/scalar x and seed."""
    xi = int(math.floor(float(x)))
    si = int(seed)
    return _mix32(xi * 0x9E3779B1 ^ _mix32(si + 0x7F4A7C15)) * _INV_U32


def hash2(x, y, seed=0):
    """Deterministic float in [0, 1) from 2D integer/lattice coordinates."""
    xi = int(math.floor(float(x)))
    yi = int(math.floor(float(y)))
    si = int(seed)
    h = _mix32(xi * 0x27D4EB2D ^ _mix32(yi * 0x165667B1 ^ _mix32(si + 0x9E3779B9)))
    return h * _INV_U32


def hash3(x, y, z, seed=0):
    """Deterministic float in [0, 1) from 3D integer/lattice coordinates."""
    xi = int(math.floor(float(x)))
    yi = int(math.floor(float(y)))
    zi = int(math.floor(float(z)))
    si = int(seed)
    h = _mix32(
        xi * 0x27D4EB2D
        ^ _mix32(yi * 0x165667B1 ^ _mix32(zi * 0x85EBCA6B ^ _mix32(si + 0x9E3779B9)))
    )
    return h * _INV_U32


def _fade(t):
    return t * t * t * (t * (t * 6.0 - 15.0) + 10.0)


def _lerp(a, b, t):
    return a + (b - a) * t


def _grad2(ix, iy, dx, dy, seed):
    h = _mix32(ix * 0x27D4EB2D ^ _mix32(iy * 0x165667B1 ^ _mix32(int(seed) + 0x517CC1B7)))
    ang = (h & 0xFFFF) * (2.0 * math.pi / 65536.0)
    return math.cos(ang) * dx + math.sin(ang) * dy


def _grad3(ix, iy, iz, dx, dy, dz, seed):
    h = _mix32(
        ix * 0x27D4EB2D
        ^ _mix32(iy * 0x165667B1 ^ _mix32(iz * 0x85EBCA6B ^ _mix32(int(seed) + 0x517CC1B7)))
    )
    case = h % 12
    if case == 0:
        return dx + dy
    if case == 1:
        return -dx + dy
    if case == 2:
        return dx - dy
    if case == 3:
        return -dx - dy
    if case == 4:
        return dx + dz
    if case == 5:
        return -dx + dz
    if case == 6:
        return dx - dz
    if case == 7:
        return -dx - dz
    if case == 8:
        return dy + dz
    if case == 9:
        return -dy + dz
    if case == 10:
        return dy - dz
    return -dy - dz


def noise2(x, y, seed=0):
    """Smooth 2D gradient noise approximately in [-1, 1]."""
    fx = float(x)
    fy = float(y)
    ix = math.floor(fx)
    iy = math.floor(fy)
    tx = fx - ix
    ty = fy - iy
    u = _fade(tx)
    v = _fade(ty)
    n00 = _grad2(ix, iy, tx, ty, seed)
    n10 = _grad2(ix + 1, iy, tx - 1.0, ty, seed)
    n01 = _grad2(ix, iy + 1, tx, ty - 1.0, seed)
    n11 = _grad2(ix + 1, iy + 1, tx - 1.0, ty - 1.0, seed)
    return _lerp(_lerp(n00, n10, u), _lerp(n01, n11, u), v)


def noise3(x, y, z, seed=0):
    """Smooth 3D gradient noise approximately in [-1, 1]."""
    fx, fy, fz = float(x), float(y), float(z)
    ix, iy, iz = math.floor(fx), math.floor(fy), math.floor(fz)
    tx, ty, tz = fx - ix, fy - iy, fz - iz
    u, v, w = _fade(tx), _fade(ty), _fade(tz)
    c000 = _grad3(ix, iy, iz, tx, ty, tz, seed)
    c100 = _grad3(ix + 1, iy, iz, tx - 1.0, ty, tz, seed)
    c010 = _grad3(ix, iy + 1, iz, tx, ty - 1.0, tz, seed)
    c110 = _grad3(ix + 1, iy + 1, iz, tx - 1.0, ty - 1.0, tz, seed)
    c001 = _grad3(ix, iy, iz + 1, tx, ty, tz - 1.0, seed)
    c101 = _grad3(ix + 1, iy, iz + 1, tx - 1.0, ty, tz - 1.0, seed)
    c011 = _grad3(ix, iy + 1, iz + 1, tx, ty - 1.0, tz - 1.0, seed)
    c111 = _grad3(ix + 1, iy + 1, iz + 1, tx - 1.0, ty - 1.0, tz - 1.0, seed)
    x00 = _lerp(c000, c100, u)
    x10 = _lerp(c010, c110, u)
    x01 = _lerp(c001, c101, u)
    x11 = _lerp(c011, c111, u)
    return _lerp(_lerp(x00, x10, v), _lerp(x01, x11, v), w)


def noise(x, y=0.0, z=None, seed=0):
    """Unified 2D/3D gradient noise helper."""
    if z is None:
        return noise2(x, y, seed)
    return noise3(x, y, z, seed)


def fbm(x, y, octaves=4, seed=0, lacunarity=2.0, gain=0.5):
    """Bounded fractal Brownian motion in roughly [-1, 1]."""
    oct_n = max(1, min(8, int(octaves)))
    lac = max(1.01, min(4.0, float(lacunarity)))
    gn = max(0.05, min(0.95, float(gain)))
    amp = 1.0
    freq = 1.0
    total = 0.0
    norm = 0.0
    s = int(seed)
    for idx in range(oct_n):
        total += amp * noise2(float(x) * freq, float(y) * freq, s + idx * 1013)
        norm += amp
        amp *= gn
        freq *= lac
    return total / norm if norm > 0.0 else 0.0


def ridged(x, y, octaves=4, seed=0, lacunarity=2.0, gain=0.5):
    """Bounded ridged multifractal noise in [0, 1]."""
    oct_n = max(1, min(8, int(octaves)))
    lac = max(1.01, min(4.0, float(lacunarity)))
    gn = max(0.05, min(0.95, float(gain)))
    amp = 1.0
    freq = 1.0
    total = 0.0
    norm = 0.0
    s = int(seed)
    for idx in range(oct_n):
        n = 1.0 - abs(noise2(float(x) * freq, float(y) * freq, s + idx * 1307))
        total += amp * (n * n)
        norm += amp
        amp *= gn
        freq *= lac
    return total / norm if norm > 0.0 else 0.0


def voronoi(x, y, seed=0, jitter=1.0):
    """2D cellular Voronoi nearest-feature distance (F1), deterministic."""
    fx, fy = float(x), float(y)
    ix, iy = math.floor(fx), math.floor(fy)
    jit = max(0.0, min(1.0, float(jitter)))
    s = int(seed)
    best = 1e9
    for dy in (-1, 0, 1):
        cy = iy + dy
        for dx in (-1, 0, 1):
            cx = ix + dx
            px = cx + 0.5 + (hash2(cx, cy, s + 17) - 0.5) * jit
            py = cy + 0.5 + (hash2(cx, cy, s + 997) - 0.5) * jit
            d2 = (fx - px) * (fx - px) + (fy - py) * (fy - py)
            if d2 < best:
                best = d2
    return math.sqrt(best)
