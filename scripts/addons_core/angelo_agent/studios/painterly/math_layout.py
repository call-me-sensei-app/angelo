# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pure-Python + optional NumPy math core for Angelo v4.0.0 3D Painterly Studio (NO_NUMPY_OK).

Provides bit-identical cross-platform SplitMix64 counter hashing, OKLab/sRGB color transforms,
Cycles-matched toon band math, stratification lift & chordal subdivision bounds, RoSy (e^{2i theta})
sign-free tangent flow smoothing, camera-projected stroke sizing, and quantized determinism hashing.
"""

from __future__ import annotations

import hashlib
import math
import struct

try:
    import numpy as np
except ImportError:  # Host tests run under NO_NUMPY_OK.
    np = None

_MASK64 = (1 << 64) - 1
_INV_2_53 = 1.0 / float(1 << 53)


# ---------------------------------------------------------------------------
# 1. Cross-platform bit-identical SplitMix64 counter RNG (Pure Python + NumPy)
# ---------------------------------------------------------------------------

def splitmix64_int(x: int) -> int:
    """Single 64-bit SplitMix64 mix step (exact unsigned 64-bit arithmetic)."""
    z = (int(x) + 0x9E3779B97F4A7C15) & _MASK64
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _MASK64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _MASK64
    return (z ^ (z >> 31)) & _MASK64


def splitmix64_key(seed: int, pass_id: int, index: int, channel: int = 0) -> int:
    """Combine (seed, pass_id, index, channel) into an order-independent uint64 hash."""
    h = splitmix64_int(int(seed) & _MASK64)
    h = splitmix64_int(h ^ ((int(pass_id) & _MASK64) * 0xD6E8FEB86659FD93 & _MASK64))
    h = splitmix64_int(h ^ ((int(index) & _MASK64) * 0xA5A3564E27F8862D & _MASK64))
    h = splitmix64_int(h ^ ((int(channel) & _MASK64) * 0x9E3779B97F4A7C15 & _MASK64))
    return h


def splitmix64_u01(seed: int, pass_id: int, index: int, channel: int = 0) -> float:
    """Deterministic float in [0.0, 1.0) using the top 53 bits of SplitMix64."""
    return float(splitmix64_key(seed, pass_id, index, channel) >> 11) * _INV_2_53


def splitmix64_u01_vec(seed: int, pass_id: int, indices, channel: int = 0):
    """Vectorized NumPy SplitMix64 producing bit-identical values to ``splitmix64_u01``."""
    if np is None:
        return [splitmix64_u01(seed, pass_id, int(i), channel) for i in indices]

    def _sm(arr):
        z = arr + np.uint64(0x9E3779B97F4A7C15)
        z = (z ^ (z >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
        z = (z ^ (z >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
        return z ^ (z >> np.uint64(31))

    idx = np.asarray(indices, dtype=np.uint64)
    h0 = np.uint64(splitmix64_int(int(seed) & _MASK64))
    h1 = np.uint64(splitmix64_int(int(h0) ^ ((int(pass_id) & _MASK64) * 0xD6E8FEB86659FD93 & _MASK64)))
    with np.errstate(over="ignore"):
        h2 = _sm(h1 ^ (idx * np.uint64(0xA5A3564E27F8862D)))
        c_mix = np.uint64((int(channel) & _MASK64) * 0x9E3779B97F4A7C15 & _MASK64)
        h3 = _sm(h2 ^ c_mix)
    return (h3 >> np.uint64(11)).astype(np.float64) * _INV_2_53


# ---------------------------------------------------------------------------
# 2. Exact sRGB <-> Linear <-> OKLab color transforms (Pure Python + NumPy)
# ---------------------------------------------------------------------------

def srgb_to_linear_scalar(c: float) -> float:
    x = max(0.0, min(1.0, float(c)))
    return x / 12.92 if x <= 0.04045 else ((x + 0.055) / 1.055) ** 2.4


def linear_to_srgb_scalar(c: float) -> float:
    x = max(0.0, min(1.0, float(c)))
    return 12.92 * x if x <= 0.0031308 else 1.055 * (x ** (1.0 / 2.4)) - 0.055


def srgb_to_linear(rgb):
    return (srgb_to_linear_scalar(rgb[0]), srgb_to_linear_scalar(rgb[1]), srgb_to_linear_scalar(rgb[2]))


def linear_to_srgb(rgb):
    return (linear_to_srgb_scalar(rgb[0]), linear_to_srgb_scalar(rgb[1]), linear_to_srgb_scalar(rgb[2]))


def linear_to_oklab(rgb):
    """Convert scene-linear Rec.709 RGB to OKLab (L, a, b)."""
    r = max(0.0, float(rgb[0]))
    g = max(0.0, float(rgb[1]))
    b = max(0.0, float(rgb[2]))
    l = 0.4122214708 * r + 0.5363325363 * g + 0.0514459929 * b
    m = 0.2119034982 * r + 0.6806995451 * g + 0.1073969566 * b
    s = 0.0883024619 * r + 0.2817188376 * g + 0.6299787005 * b
    l_ = math.copysign(abs(l) ** (1.0 / 3.0), l)
    m_ = math.copysign(abs(m) ** (1.0 / 3.0), m)
    s_ = math.copysign(abs(s) ** (1.0 / 3.0), s)
    L = 0.2104542553 * l_ + 0.7936177850 * m_ - 0.0040720468 * s_
    A = 1.9779984951 * l_ - 2.4285922050 * m_ + 0.4505937099 * s_
    B = 0.0259040371 * l_ + 0.7827717662 * m_ - 0.8086757660 * s_
    return (L, A, B)


def oklab_to_linear(lab):
    """Convert OKLab (L, a, b) to clamped scene-linear Rec.709 RGB."""
    L, A, B = float(lab[0]), float(lab[1]), float(lab[2])
    l_ = L + 0.3963377774 * A + 0.2158037573 * B
    m_ = L - 0.1055613458 * A - 0.0638541728 * B
    s_ = L - 0.0894841775 * A - 1.2914855480 * B
    l, m, s = l_ * l_ * l_, m_ * m_ * m_, s_ * s_ * s_
    r = +4.0767416621 * l - 3.3077115913 * m + 0.2309699292 * s
    g = -1.2684380046 * l + 2.6097574011 * m - 0.3413193965 * s
    b = -0.0041960863 * l - 0.7034186147 * m + 1.7076147010 * s
    return (max(0.0, min(1.0, r)), max(0.0, min(1.0, g)), max(0.0, min(1.0, b)))


def shift_oklab_lch(rgb_linear, *, delta_l: float = 0.0, chroma_scale: float = 1.0, delta_hue_deg: float = 0.0):
    """Perceptually uniform OKLab lightness, chroma, and hue shift on scene-linear RGB."""
    L, A, B = linear_to_oklab(rgb_linear)
    rad = math.radians(float(delta_hue_deg))
    ca, sa = math.cos(rad), math.sin(rad)
    A2 = (A * ca - B * sa) * float(chroma_scale)
    B2 = (A * sa + B * ca) * float(chroma_scale)
    L2 = max(0.0, min(1.0, L + float(delta_l)))
    return oklab_to_linear((L2, A2, B2))


def kelvin_to_linear_rgb(kelvin: float):
    """Approximate blackbody tint in scene-linear RGB for sun/paper relighting (2000K..10000K)."""
    t = max(1500.0, min(15000.0, float(kelvin))) / 100.0
    if t <= 66.0:
        r = 1.0
        g = max(0.0, min(1.0, (99.4708025861 * math.log(max(t, 1.0)) - 161.1195681661) / 255.0))
        b = 0.0 if t <= 19.0 else max(0.0, min(1.0, (138.5177312231 * math.log(t - 10.0) - 305.0447927307) / 255.0))
    else:
        r = max(0.0, min(1.0, (329.698727446 * ((t - 60.0) ** -0.1332047592)) / 255.0))
        g = max(0.0, min(1.0, (288.1221695283 * ((t - 60.0) ** -0.0755148492)) / 255.0))
        b = 1.0
    return srgb_to_linear((r, g, b))


# ---------------------------------------------------------------------------
# 3. Cycles-matched Toon band & Time-of-Day lighting curves
# ---------------------------------------------------------------------------

def toon_band_intensity(cos_theta: float, size: float, smooth: float) -> float:
    """Exact Cycles ``bsdf_toon_get_intensity``: 1 inside ``theta_max``, linear falloff over ``theta_s``."""
    c = max(-1.0, min(1.0, float(cos_theta)))
    if c <= 0.0:
        return 0.0
    theta = math.acos(c)
    max_angle = max(0.0, min(1.0, float(size))) * (math.pi * 0.5)
    smooth_angle = max(0.0, min(1.0, float(smooth))) * (math.pi * 0.5)
    if theta < max_angle:
        return 1.0
    if smooth_angle <= 1e-6:
        return 0.0
    return max(0.0, 1.0 - (theta - max_angle) / smooth_angle)


def toon_band_normalization(size: float, smooth: float) -> float:
    """Normalized Cycles Toon BSDF plateau relative to Lambert ``1/pi`` (cancels pi cleanly)."""
    theta_s = min((max(0.0, float(size)) + max(0.0, float(smooth))) * (math.pi * 0.5), math.pi * 0.5)
    denom = max(2.0 * (1.0 - math.cos(theta_s)), 1e-5)
    return 1.0 / denom


def tod_lighting_params(tod: float) -> dict:
    """Deterministic sun/ambient/sky lighting parameters for ``time_of_day`` in [0, 1] (0=Noon, 1=Sunset)."""
    t = max(0.0, min(1.0, float(tod)))
    s = t * t * (3.0 - 2.0 * t)  # smoothstep
    elev_deg = 62.0 + (18.0 - 62.0) * s
    azim_deg = 32.0 + (-44.0 - 32.0) * s
    temp_k = 5800.0 + (2350.0 - 5800.0) * s
    energy = 2.8 + (2.2 - 2.8) * s
    # Lit warm tint & shadow cool tint in scene-linear RGB
    lit_noon = srgb_to_linear((1.00, 0.98, 0.92))
    lit_sunset = srgb_to_linear((1.00, 0.72, 0.48))
    sh_noon = srgb_to_linear((0.40, 0.48, 0.64))
    sh_sunset = srgb_to_linear((0.36, 0.28, 0.50))
    sky_noon = srgb_to_linear((0.72, 0.86, 0.98))
    sky_sunset = srgb_to_linear((0.98, 0.66, 0.52))
    lit_tint = tuple(lit_noon[i] + (lit_sunset[i] - lit_noon[i]) * s for i in range(3))
    shadow_tint = tuple(sh_noon[i] + (sh_sunset[i] - sh_noon[i]) * s for i in range(3))
    sky_tint = tuple(sky_noon[i] + (sky_sunset[i] - sky_noon[i]) * s for i in range(3))
    return {
        "tod": t,
        "elevation_deg": elev_deg,
        "azimuth_deg": azim_deg,
        "temperature_k": temp_k,
        "sun_energy": energy,
        "sun_elev_factor": math.sin(math.radians(elev_deg)),
        "lit_tint": lit_tint,
        "shadow_tint": shadow_tint,
        "sky_tint": sky_tint,
    }


# ---------------------------------------------------------------------------
# 4. Stratification lift, chordal K, camera-pixel sizing & determinism hash
# ---------------------------------------------------------------------------

def adaptive_stroke_rows(length: float, kappa_max: float, eps_chord: float, *, k_min: int = 3, k_max: int = 12) -> int:
    """Compute adaptive centerline row count ``K`` so chord sagitta ``s^2 * kappa / 8 <= eps_chord``."""
    L = max(1e-6, float(length))
    k = max(0.0, float(kappa_max))
    eps = max(1e-7, float(eps_chord))
    if k <= 1e-6:
        return int(k_min)
    s_max = math.sqrt(8.0 * eps / k)
    if s_max <= 1e-7:
        return int(k_max)
    est = int(math.ceil(L / s_max)) + 1
    return max(int(k_min), min(int(k_max), est))


def compute_lift_budget(
    diag: float,
    *,
    near: float = 0.1,
    z_far: float = 5.0,
    num_passes: int = 6,
    min_radius: float = 0.01,
) -> dict:
    """Compute Z-fighting-proof stratification lift spacing ``h0``, ``pass_step``, and ``h_max``."""
    D = max(1e-4, float(diag))
    eps_c = 1.5e-5 * D
    z_prec = 4.0 * (float(z_far) ** 2) / (max(1e-4, float(near)) * float(1 << 24))
    delta = max(z_prec, 2.5 * eps_c)
    h0 = max(2.0 * eps_c, 1.5e-4 * D)
    pass_span = max(3.0 * delta, 6.0e-4 * D)
    total = h0 + max(1, int(num_passes)) * pass_span
    cap = max(h0 + 1e-4 * D, min(0.12 * max(1e-4, float(min_radius)), 0.008 * D))
    if total > cap and num_passes > 0:
        pass_span = max(delta, (cap - h0) / float(num_passes))
        total = h0 + num_passes * pass_span
    return {
        "eps_c": eps_c,
        "delta": delta,
        "h0": h0,
        "pass_span": pass_span,
        "h_max": total,
    }


def unique_stroke_lift(pass_rank: int, stroke_rank: int, pass_count: int, budget: dict, crown: float = 0.0) -> float:
    """Unique strictly-ordered normal lift per stroke (zero overlap-graph Z-fighting, O(1))."""
    n = max(1, int(pass_count))
    frac = (float(stroke_rank) + 0.5) / float(n)
    return float(budget["h0"]) + (float(pass_rank) + frac) * float(budget["pass_span"]) + float(crown)


def projected_stroke_width_px(
    world_width: float,
    distance: float,
    fov_y_rad: float = 0.69115,
    res_y: int = 1080,
) -> float:
    """Projected screen-space width in pixels for a world-space stroke ribbon."""
    d = max(1e-4, float(distance))
    half_h = d * math.tan(max(0.05, float(fov_y_rad)) * 0.5)
    return float(world_width) * (float(res_y) / max(2.0 * half_h, 1e-5))


def quantized_layout_hash(positions_flat, diag: float) -> str:
    """OS-independent SHA-256 over positions quantized to ``1e-5 * D`` (immune to libm ULP drift)."""
    q = max(1e-8, float(diag) * 1e-5)
    inv_q = 1.0 / q
    h = hashlib.sha256()
    if np is not None and isinstance(positions_flat, np.ndarray):
        qvals = np.rint(positions_flat.astype(np.float64) * inv_q).astype("<i8")
        h.update(qvals.tobytes())
    else:
        buf = bytearray()
        for v in positions_flat:
            buf.extend(struct.pack("<q", int(round(float(v) * inv_q))))
        h.update(buf)
    return h.hexdigest()[:32]


# ---------------------------------------------------------------------------
# 5. Pure-stdlib 2-RoSy tangent line-field smoothing & blue-noise MIS filter
# ---------------------------------------------------------------------------

def _dot3(a, b):
    return a[0] * b[0] + a[1] * b[1] + a[2] * b[2]


def _cross3(a, b):
    return (
        a[1] * b[2] - a[2] * b[1],
        a[2] * b[0] - a[0] * b[2],
        a[0] * b[1] - a[1] * b[0],
    )


def _norm3(v):
    ln = math.sqrt(v[0] * v[0] + v[1] * v[1] + v[2] * v[2])
    return (v[0] / ln, v[1] / ln, v[2] / ln) if ln > 1e-12 else (1.0, 0.0, 0.0)


def tangent_frame_from_normal(n):
    """Build deterministic orthonormal tangent basis ``(t0, b0)`` for normal ``n``."""
    nn = _norm3(n)
    ref = (0.0, 1.0, 0.0) if abs(nn[2]) > 0.9 else (0.0, 0.0, 1.0)
    t0 = _norm3(_cross3(ref, nn))
    b0 = _cross3(nn, t0)
    return t0, b0


def smooth_rosy_field_pure(normals, init_dirs, neighbors, iterations: int = 8):
    """Sign-free 2-RoSy (``z = e^{2i theta}``) smoothing so opposite stroke directions never cancel.

    Returns ``(smoothed_dirs, magnitudes)`` where low magnitude (< 0.2) signals a flow singularity.
    """
    n_verts = len(normals)
    frames = [tangent_frame_from_normal(normals[i]) for i in range(n_verts)]
    z = []
    for i in range(n_verts):
        t0, b0 = frames[i]
        d = init_dirs[i]
        x, y = _dot3(d, t0), _dot3(d, b0)
        ln = math.hypot(x, y)
        if ln < 1e-10:
            z.append((0.0, 0.0))
        else:
            nx, ny = x / ln, y / ln
            # e^{2i theta} = (cos^2 - sin^2, 2 sin cos)
            z.append((nx * nx - ny * ny, 2.0 * nx * ny))

    for _ in range(max(0, int(iterations))):
        nxt = list(z)
        for i in range(n_verts):
            nbs = neighbors[i]
            if not nbs:
                continue
            t0, b0 = frames[i]
            sx, sy = z[i][0] * 0.5, z[i][1] * 0.5
            wsum = 0.5
            for j in nbs:
                zx, zy = z[j]
                mag = math.hypot(zx, zy)
                if mag < 1e-10:
                    continue
                half_ang = 0.5 * math.atan2(zy, zx)
                tj, bj = frames[j]
                c, s = math.cos(half_ang), math.sin(half_ang)
                dj = (tj[0] * c + bj[0] * s, tj[1] * c + bj[1] * s, tj[2] * c + bj[2] * s)
                px, py = _dot3(dj, t0), _dot3(dj, b0)
                pln = math.hypot(px, py)
                if pln < 1e-10:
                    continue
                px /= pln
                py /= pln
                sx += mag * (px * px - py * py)
                sy += mag * (2.0 * px * py)
                wsum += 1.0
            nxt[i] = (sx / wsum, sy / wsum)
        z = nxt

    out_dirs = []
    out_mags = []
    for i in range(n_verts):
        zx, zy = z[i]
        mag = min(1.0, math.hypot(zx, zy))
        t0, b0 = frames[i]
        if mag < 1e-8:
            out_dirs.append(t0)
            out_mags.append(0.0)
        else:
            ang = 0.5 * math.atan2(zy, zx)
            c, s = math.cos(ang), math.sin(ang)
            out_dirs.append(_norm3((t0[0] * c + b0[0] * s, t0[1] * c + b0[1] * s, t0[2] * c + b0[2] * s)))
            out_mags.append(mag)
    return out_dirs, out_mags


def blue_noise_hash_select(positions, min_dist: float, seed: int, pass_id: int, max_count: int):
    """Deterministic spatial-hash blue-noise selection using SplitMix64 integer priorities.

    Works on both pure Python sequence of 3-tuples and NumPy ``(N, 3)`` arrays.
    Returns a list of selected candidate indices with minimum spacing ``>= min_dist``.
    """
    n = len(positions)
    if n == 0 or max_count <= 0:
        return []
    r = max(1e-6, float(min_dist))
    r2 = r * r
    inv_cell = 1.0 / r

    # Deterministic priority order from SplitMix64 (independent of input order if hashed by index)
    if np is not None and isinstance(positions, np.ndarray):
        priorities = splitmix64_u01_vec(seed, pass_id, np.arange(n, dtype=np.uint64), channel=91)
        order = np.argsort(priorities, kind="mergesort")
        pts = positions.astype(np.float64, copy=False)
        cells = np.floor(pts * inv_cell).astype(np.int64)
        grid = {}
        selected = []
        for idx_np in order:
            idx = int(idx_np)
            cx, cy, cz = int(cells[idx, 0]), int(cells[idx, 1]), int(cells[idx, 2])
            px, py, pz = float(pts[idx, 0]), float(pts[idx, 1]), float(pts[idx, 2])
            conflict = False
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for dz in (-1, 0, 1):
                        bucket = grid.get((cx + dx, cy + dy, cz + dz))
                        if not bucket:
                            continue
                        for qx, qy, qz in bucket:
                            ddx = px - qx
                            ddy = py - qy
                            ddz = pz - qz
                            if ddx * ddx + ddy * ddy + ddz * ddz < r2:
                                conflict = True
                                break
                        if conflict:
                            break
                    if conflict:
                        break
                if conflict:
                    break
            if not conflict:
                grid.setdefault((cx, cy, cz), []).append((px, py, pz))
                selected.append(idx)
                if len(selected) >= max_count:
                    break
        return selected

    order = sorted(range(n), key=lambda i: (splitmix64_key(seed, pass_id, i, 91), i))
    grid = {}
    selected = []
    for idx in order:
        px, py, pz = float(positions[idx][0]), float(positions[idx][1]), float(positions[idx][2])
        cx, cy, cz = int(math.floor(px * inv_cell)), int(math.floor(py * inv_cell)), int(math.floor(pz * inv_cell))
        conflict = False
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for dz in (-1, 0, 1):
                    bucket = grid.get((cx + dx, cy + dy, cz + dz))
                    if not bucket:
                        continue
                    for qx, qy, qz in bucket:
                        if (px - qx) ** 2 + (py - qy) ** 2 + (pz - qz) ** 2 < r2:
                            conflict = True
                            break
                    if conflict:
                        break
                if conflict:
                    break
            if conflict:
                break
        if not conflict:
            grid.setdefault((cx, cy, cz), []).append((px, py, pz))
            selected.append(idx)
            if len(selected) >= max_count:
                break
    return selected


def catmull_rom_3pt(c0, c1, c2, u: float):
    """Smooth quadratic/Catmull-Rom interpolation through 3 anchored surface points ``c0, c1, c2`` for ``u in [0,1]``."""
    t = max(0.0, min(1.0, float(u)))
    # Lagrange quadratic passing exactly through c0 (t=0), c1 (t=0.5), c2 (t=1.0).
    w0 = (1.0 - t) * (1.0 - 2.0 * t)
    w1 = 4.0 * t * (1.0 - t)
    w2 = t * (2.0 * t - 1.0)
    return (
        w0 * c0[0] + w1 * c1[0] + w2 * c2[0],
        w0 * c0[1] + w1 * c1[1] + w2 * c2[1],
        w0 * c0[2] + w1 * c1[2] + w2 * c2[2],
    )


def estimate_stroke_budget(
    surface_area: float,
    diag: float,
    style: str,
    passes,
    density: float = 1.0,
    brush_scale: float = 1.0,
    max_strokes: int = 18000,
    underpaint_verts: int = 0,
) -> dict:
    """Fast pure-stdlib stroke & shell vertex count estimator for ``ESTIMATE`` and preflight guards."""
    from .spec import MAX_SHELL_VERTS, get_style_preset

    preset = get_style_preset(style)
    D = max(1e-4, float(diag))
    area = max(1e-6, float(surface_area))
    dens = max(0.15, min(3.0, float(density)))
    bscale = max(0.25, min(3.0, float(brush_scale)))
    rb = preset["width_frac_base"] * D * bscale
    rf = preset["width_frac_fill"] * D * bscale
    rd = preset["width_frac_dab"] * D * bscale
    ar = preset["aspect_ratio"]

    per_pass = {}
    pass_set = {str(p).upper() for p in (passes or ())}
    if "BASE" in pass_set:
        per_pass["BASE"] = int(max(24, min(max_strokes, (area / max(rb * rb * ar * 0.9, 1e-8)) * preset["mean_layers_base"] * dens)))
    if "FILL" in pass_set:
        per_pass["FILL"] = int(max(16, min(max_strokes, (area / max(rf * rf * ar * 1.1, 1e-8)) * preset["mean_layers_fill"] * dens)))
    if "LICHEN" in pass_set:
        per_pass["LICHEN"] = int(max(0, min(max_strokes // 4, per_pass.get("BASE", 200) * 0.22 * dens)))
    if "MOSS" in pass_set:
        per_pass["MOSS"] = int(max(0, min(max_strokes // 4, per_pass.get("BASE", 200) * 0.28 * dens)))
    if "DABS" in pass_set:
        per_pass["DABS"] = int(max(8, min(max_strokes // 3, (area / max(rd * rd * 1.6, 1e-8)) * preset["mean_layers_dab"] * dens * 0.35)))
    if "FLECKS" in pass_set:
        per_pass["FLECKS"] = int(max(8, min(max_strokes // 3, per_pass.get("BASE", 200) * 0.45 * dens)))
    if "FOLIAGE" in pass_set:
        per_pass["FOLIAGE"] = int(max(0, min(max_strokes // 3, per_pass.get("BASE", 200) * 0.35 * dens)))

    total_raw = sum(per_pass.values())
    scale_down = min(1.0, float(max_strokes) / max(1, total_raw))
    if scale_down < 1.0:
        for k in list(per_pass):
            per_pass[k] = max(1 if per_pass[k] > 0 else 0, int(round(per_pass[k] * scale_down)))

    total_strokes = sum(per_pass.values())
    # Avg vertices per stroke: BASE/FILL ~ 18 verts (6x3), DABS ~ 9 (3x3), FLECKS ~ 4 (2x2), FOLIAGE ~ 8 (4x2)
    up_v = max(0, int(underpaint_verts))
    effective_up_v = up_v if up_v <= MAX_SHELL_VERTS // 2 else 0
    est_verts = effective_up_v + (
        per_pass.get("BASE", 0) * 18
        + per_pass.get("FILL", 0) * 15
        + per_pass.get("LICHEN", 0) * 12
        + per_pass.get("MOSS", 0) * 12
        + per_pass.get("DABS", 0) * 9
        + per_pass.get("FLECKS", 0) * 4
        + per_pass.get("FOLIAGE", 0) * 8
    )
    return {
        "per_pass": per_pass,
        "total_strokes": int(total_strokes),
        "estimated_shell_verts": int(est_verts),
        "underpaint_verts": int(effective_up_v),
        "underpaint_skipped_budget": bool(up_v > MAX_SHELL_VERTS // 2),
        "within_budget": est_verts <= MAX_SHELL_VERTS and total_strokes <= max_strokes,
        "base_radius": rb,
        "fill_radius": rf,
        "dab_radius": rd,
    }
