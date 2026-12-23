# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural textile PBR map baker, striped hem, strain-reactive sheer & fit-map math (NO_NUMPY_OK).

Pure-Python module (lazy NumPy inside functions) generating seamless, game-engine-exportable PBR
textures (Base Color RGBA, Tangent-Space Normal, Roughness, AO, Opacity, and packed ORM) for 8
fabric microstructures, plus anti-aliased striped hems, strain-reactive sheer hosiery coverage,
per-panel garment fit-map colors, and chord-compensated post-subdivision clearance margins.

Optimized in float32 with 1D separable trigonometric broadcasting and algebraic Chebyshev floral
SDFs so 2048x2048 bakes stay fast and low-memory on CPU.
"""

import math

from .char_studio_spec import WEAVE_PRESET_SPECS


def _smoothstep(edge0, edge1, x):
    import numpy as np

    denom = float(edge1 - edge0)
    if abs(denom) < 1e-12:
        return np.where(x >= edge1, np.float32(1.0), np.float32(0.0))
    t = np.clip((x - np.float32(edge0)) * np.float32(1.0 / denom), np.float32(0.0), np.float32(1.0))
    return t * t * (np.float32(3.0) - np.float32(2.0) * t)


def _hash_noise_tile(res, freq, seed):
    """Seamless periodic 2D float32 value noise on ``[0, 1)^2`` with integer period ``freq``."""
    import numpy as np

    f = max(2, int(freq))
    rng = np.random.default_rng(int(seed))
    grid = rng.random((f, f), dtype=np.float32)
    u = np.linspace(0.0, f, res, endpoint=False, dtype=np.float32)
    iu = np.floor(u).astype(np.int32)
    fu = u - iu
    su = fu * fu * (np.float32(3.0) - np.float32(2.0) * fu)
    i0 = iu % f
    i1 = (iu + 1) % f
    # Separable bilinear interpolation: horizontal pass (f x res) then vertical pass (res x res).
    row_interp = grid[:, i0] * (np.float32(1.0) - su[None, :]) + grid[:, i1] * su[None, :]
    out = row_interp[i0, :] * (np.float32(1.0) - su[:, None])
    out += row_interp[i1, :] * su[:, None]
    return out


def _weave_height_and_alpha(weave_type, res, repeats_u, repeats_v, *, sheer_coverage=0.68,
                            lace_density=0.55, unit_coverage_alpha=False, seed=17):
    """Evaluate seamless float32 height in ``[-1.25, 1.25]``, alpha in ``[0, 1]``, and roughness delta."""
    import numpy as np

    wtype = str(weave_type).upper()
    ru = max(2, int(round(repeats_u)))
    rv = max(2, int(round(repeats_v)))
    u = np.linspace(0.0, 1.0, res, endpoint=False, dtype=np.float32)
    v = np.linspace(0.0, 1.0, res, endpoint=False, dtype=np.float32)
    two_pi = np.float32(2.0 * math.pi)
    ax = u * (two_pi * np.float32(ru))
    ay = v * (two_pi * np.float32(rv))
    cos_ax, sin_ax = np.cos(ax)[None, :], np.sin(ax)[None, :]
    cos_ay, sin_ay = np.cos(ay)[:, None], np.sin(ay)[:, None]

    slub = (_hash_noise_tile(res, max(4, ru // 2), seed) - np.float32(0.5)) * np.float32(0.22)
    fine = (_hash_noise_tile(res, max(8, ru), seed + 31) - np.float32(0.5)) * np.float32(0.14)
    alpha = None
    rough_delta = None

    if wtype == "RIB_KNIT":
        h = (np.float32(0.64) * cos_ax + np.float32(0.36) * np.sin(np.float32(2.0) * ax)[None, :]
             + np.float32(0.16) * cos_ay) + slub
        rough_delta = np.float32(-0.05) * cos_ax + np.float32(0.08) * fine
    elif wtype == "TWILL_DENIM":
        ch_ay, sh_ay = np.cos(np.float32(0.5) * ay)[:, None], np.sin(np.float32(0.5) * ay)[:, None]
        sin_diag = sin_ax * ch_ay - cos_ax * sh_ay
        cos_sum = cos_ax * cos_ay - sin_ax * sin_ay
        h = np.float32(0.78) * sin_diag + np.float32(0.22) * cos_sum + np.float32(1.4) * slub
        rough_delta = np.float32(-0.06) * h + np.float32(0.10) * fine
    elif wtype == "SATIN":
        h = np.float32(0.80) * sin_ay + np.float32(0.20) * np.cos(np.float32(0.25) * ax)[None, :] + np.float32(0.35) * slub
        rough_delta = np.float32(0.04) * np.abs(cos_ay) + np.float32(0.03) * fine
    elif wtype in ("JERSEY_KNIT", "HOSIERY_SHEER"):
        arch = (np.float32(0.19) + np.float32(0.61) * cos_ax).ravel()
        ca, sa = np.cos(arch)[None, :], np.sin(arch)[None, :]
        cos_plus = cos_ay * ca - sin_ay * sa
        sin_minus = sin_ay * ca - cos_ay * sa
        h = (np.float32(0.53) * cos_plus + np.float32(0.31) * sin_ax * sin_minus
             + np.float32(0.16) * np.cos(np.float32(2.0) * ax)[None, :] + np.float32(0.5) * slub)
        if wtype == "HOSIERY_SHEER":
            cov = np.float32(1.0 if unit_coverage_alpha else max(0.05, min(1.0, float(sheer_coverage))))
            yarn_mask = _smoothstep(-0.35, 0.55, h)
            alpha = np.clip(cov * (np.float32(0.58) + np.float32(0.42) * yarn_mask), np.float32(0.04), np.float32(1.0))
            rough_delta = np.float32(-0.08) * yarn_mask
        else:
            rough_delta = np.float32(-0.04) * h + np.float32(0.06) * fine
    elif wtype == "LACE_FLORAL":
        # 6-petal polar floral SDF via Chebyshev cos(6t) = 32c^6 - 48c^4 + 18c^2 - 1 (zero 2D atan2/cos).
        cells = max(2, int(round(max(2, ru // 3))))
        lx = (((u * np.float32(cells)) % np.float32(1.0)) - np.float32(0.5))[None, :]
        ly = (((v * np.float32(cells)) % np.float32(1.0)) - np.float32(0.5))[:, None]
        rad2 = lx * lx + ly * ly
        rad = np.sqrt(rad2)
        c2 = (lx * lx) / np.maximum(rad2, np.float32(1e-12))
        cos6 = ((np.float32(32.0) * c2 - np.float32(48.0)) * c2 + np.float32(18.0)) * c2 - np.float32(1.0)
        d_petal = np.abs(rad - (np.float32(0.282) + np.float32(0.10) * cos6))
        d_core = np.maximum(np.float32(0.0), rad - np.float32(0.105))
        d_diag = np.minimum(np.abs(lx + ly), np.abs(lx - ly)) * np.float32(0.70710678)
        dens = float(max(0.10, min(1.0, float(lace_density))))
        stroke_w = 0.032 + 0.036 * dens
        net_w = 0.014 + 0.016 * dens
        px_aa = max(0.006, 1.5 * cells / res)
        motif = np.maximum(
            np.float32(1.0) - _smoothstep(stroke_w - px_aa, stroke_w + px_aa, d_petal),
            np.float32(1.0) - _smoothstep(0.025 - px_aa, 0.025 + px_aa, d_core),
        )
        net = np.float32(1.0) - _smoothstep(net_w - px_aa, net_w + px_aa, d_diag)
        cov = np.clip(np.maximum(motif, np.float32(0.65) * net), np.float32(0.0), np.float32(1.0))
        h = (cov * np.float32(1.4) - np.float32(0.5)) + np.float32(0.25) * (cos_ax * cos_ay) * cov + np.float32(0.3) * fine
        alpha = np.clip(np.float32(0.19) + np.float32(0.71 * dens) * cov, np.float32(0.0), np.float32(1.0)) * _smoothstep(0.05, 0.28, cov)
        rough_delta = np.float32(-0.06) * motif
    elif wtype == "WOOL_LOOPS":
        curl = _hash_noise_tile(res, max(6, ru), seed + 7)
        curl *= two_pi
        sc, cc = np.sin(curl), np.cos(curl)
        del curl
        h = np.float32(0.8) * sc
        term_x = cos_ax * np.cos(h) - sin_ax * np.sin(h)
        np.multiply(cc, np.float32(0.8), out=h)
        term_y = cos_ay * np.cos(h) - sin_ay * np.sin(h)
        np.multiply(term_x, term_y, out=h)
        del term_x, term_y
        h *= np.float32(0.52)
        sin_2ax, cos_2ax = np.sin(np.float32(2.0) * ax)[None, :], np.cos(np.float32(2.0) * ax)[None, :]
        h += np.float32(0.38) * (sin_2ax * cc + cos_2ax * sc)
        del sc, cc
        h += np.float32(1.4) * slub
        rough_delta = np.float32(0.06) * np.abs(slub) + np.float32(0.04) * fine
    else:  # PLAIN_WEAVE
        h = np.float32(0.58) * (cos_ax * cos_ay) + np.float32(0.24) * sin_ay + np.float32(0.75) * slub
        rough_delta = np.float32(-0.05) * h + np.float32(0.06) * fine

    np.clip(h, np.float32(-1.25), np.float32(1.25), out=h)
    return h, alpha, rough_delta


def _apply_hem_stripes_inplace(base_rgba, res, *, hem_stripes=0, stripe_width_mm=8.0, stripe_offset_mm=18.0,
                               stripe_color=(0.95, 0.95, 0.96, 1.0), tile_size_mm=120.0):
    """Composite anti-aliased horizontal hem stripes near UV bottom ``v = 0`` in-place (float32)."""
    import numpy as np

    count = int(hem_stripes)
    if count <= 0:
        return
    v_mm = np.linspace(0.0, float(tile_size_mm), res, endpoint=False, dtype=np.float32)
    px_mm = max(0.05, float(tile_size_mm) / res)
    w_mm = max(0.5, float(stripe_width_mm))
    off_mm = max(0.0, float(stripe_offset_mm))
    gap_mm = w_mm * 0.85
    sc = np.asarray(stripe_color, dtype=np.float32)

    mask = np.zeros(res, dtype=np.float32)
    for idx in range(count):
        center = off_mm + idx * (w_mm + gap_mm) + 0.5 * w_mm
        dist = np.abs(v_mm - np.float32(center)) - np.float32(0.5 * w_mm)
        stripe = np.float32(1.0) - _smoothstep(-0.5 * px_mm, 0.5 * px_mm, dist)
        np.maximum(mask, stripe, out=mask)
    m = (mask * sc[3])[:, None, None]
    base_rgba[:, :, :3] *= (np.float32(1.0) - m)
    base_rgba[:, :, :3] += sc[None, None, :3] * m
    # Porter-Duff source-over alpha so opaque hem stripes cover transparent lace/hosiery cleanly.
    sa = (mask * sc[3])[:, None]
    base_rgba[:, :, 3] = np.clip(sa + base_rgba[:, :, 3] * (np.float32(1.0) - sa), np.float32(0.0), np.float32(1.0))


def _bake_normal_map_f32(h, sx, sy, *, directx=False):
    """Periodic central-difference tangent-space normal map in float32 without ``np.roll`` copies."""
    import numpy as np

    res = h.shape[0]
    normal = np.empty((res, res, 3), dtype=np.float32)
    dx = normal[:, :, 0]
    dy = normal[:, :, 1]
    inv = normal[:, :, 2]

    # Periodic horizontal central difference -> nx = -dx.
    dx[:, 1:-1] = h[:, 2:] - h[:, :-2]
    dx[:, 0] = h[:, 1] - h[:, -1]
    dx[:, -1] = h[:, 0] - h[:, -2]
    dx *= np.float32(-sx)

    # Periodic vertical central difference -> ny = +dy (DirectX) or -dy (OpenGL).
    dy[1:-1, :] = h[2:, :] - h[:-2, :]
    dy[0, :] = h[1, :] - h[-1, :]
    dy[-1, :] = h[0, :] - h[-2, :]
    dy *= np.float32(sy if directx else -sy)

    np.multiply(dx, dx, out=inv)
    inv += dy * dy
    inv += np.float32(1.0)
    np.sqrt(inv, out=inv)
    np.reciprocal(inv, out=inv)

    dx *= inv
    dx *= np.float32(0.5)
    dx += np.float32(0.5)
    dy *= inv
    dy *= np.float32(0.5)
    dy += np.float32(0.5)
    inv *= np.float32(0.5)
    inv += np.float32(0.5)
    return normal


def bake_textile_pbr_maps(params):
    """Bake seamless float32 PBR texture maps (+ optional packed ORM) for a procedural textile preset."""
    import numpy as np

    wtype = str(params.get("weave_type", "PLAIN_WEAVE")).upper()
    preset = WEAVE_PRESET_SPECS.get(wtype, WEAVE_PRESET_SPECS["PLAIN_WEAVE"])
    res = max(64, min(2048, int(params.get("resolution", 512))))
    raw_pitch = params.get("yarn_pitch_mm")
    raw_relief = params.get("relief")
    raw_rough = params.get("roughness_base")
    pitch_mm = max(0.15, float(preset["pitch_mm"] if raw_pitch is None else raw_pitch))
    relief = max(0.0, float(preset["relief"] if raw_relief is None else raw_relief))
    contrast = max(0.0, min(1.0, float(params.get("contrast", 0.28))))
    rough_base = max(0.06, min(0.98, float(preset["roughness"] if raw_rough is None else raw_rough)))
    normal_fmt = str(params.get("normal_format", "OPENGL")).upper()
    seed = int(params.get("seed", 17))
    want_orm = bool(params.get("pack_orm", True))

    tile_mm = 120.0
    repeats_u = max(4, min(res // 4, int(round(tile_mm / (pitch_mm * 3.0)))))
    repeats_v = max(4, min(res // 4, int(round(repeats_u * (1.22 if wtype in ("JERSEY_KNIT", "HOSIERY_SHEER") else 1.0)))))
    # Enforce exact periodic parity so half-cycle TWILL (0.5*ay) and quarter-cycle SATIN (0.25*ax) tile seamlessly.
    if wtype == "TWILL_DENIM":
        repeats_v = max(4, min(res // 4, (repeats_v // 2) * 2))
    elif wtype == "SATIN":
        repeats_u = max(4, min(res // 4, (repeats_u // 4) * 4))

    h, alpha, rough_delta = _weave_height_and_alpha(
        wtype, res, repeats_u, repeats_v,
        sheer_coverage=float(params.get("sheer_coverage", 0.68)),
        lace_density=float(params.get("lace_density", 0.55)),
        unit_coverage_alpha=bool(params.get("unit_coverage_alpha", False)),
        seed=seed,
    )

    # Scale finite-difference slopes by res/512 so tangent normal relief stays resolution-invariant from 128..2048px.
    res_scale = float(res) / 512.0
    normal = _bake_normal_map_f32(
        h, 0.5 * relief * (repeats_u / 8.0) * res_scale, 0.5 * relief * (repeats_v / 8.0) * res_scale,
        directx=(normal_fmt == "DIRECTX"),
    )

    c0 = np.asarray(params.get("base_color", [0.76, 0.72, 0.68, 1.0]), dtype=np.float32)
    c1 = params.get("secondary_color")
    shade = np.clip(np.float32(1.0) + h * np.float32(contrast * 0.45), np.float32(0.15), np.float32(1.35))
    base_rgba = np.empty((res, res, 4), dtype=np.float32)
    if c1 is not None:
        c1_arr = np.asarray(c1, dtype=np.float32)
        mix_w = _smoothstep(-0.4, 0.4, h)
        inv_w = np.float32(1.0) - mix_w
        for ch in range(3):
            base_rgba[:, :, ch] = (c0[ch] * mix_w + c1_arr[ch] * inv_w) * shade
    else:
        for ch in range(3):
            base_rgba[:, :, ch] = c0[ch] * shade
    np.clip(base_rgba[:, :, :3], np.float32(0.0), np.float32(1.0), out=base_rgba[:, :, :3])
    if alpha is None:
        base_rgba[:, :, 3] = c0[3]
    else:
        np.multiply(alpha, c0[3], out=base_rgba[:, :, 3])

    if int(params.get("hem_stripes", 0)) > 0:
        _apply_hem_stripes_inplace(
            base_rgba, res,
            hem_stripes=int(params["hem_stripes"]),
            stripe_width_mm=float(params.get("hem_stripe_width_mm", 8.0)),
            stripe_offset_mm=float(params.get("hem_stripe_offset_mm", 18.0)),
            stripe_color=params.get("hem_stripe_color", [0.95, 0.95, 0.96, 1.0]),
            tile_size_mm=tile_mm,
        )

    roughness = rough_delta
    roughness += np.float32(rough_base)
    np.clip(roughness, np.float32(0.06), np.float32(0.99), out=roughness)

    ao = h
    ao *= np.float32(0.16 / 1.25)
    ao += np.float32(0.84)
    np.clip(ao, np.float32(0.35), np.float32(1.0), out=ao)

    opacity = np.clip(base_rgba[:, :, 3], np.float32(0.0), np.float32(1.0))
    out = {
        "BASE_COLOR": base_rgba,
        "NORMAL": normal,
        "ROUGHNESS": roughness,
        "AO": ao,
        "OPACITY": opacity,
        "meta": {
            "weave_type": wtype,
            "resolution": res,
            "repeats_u": repeats_u,
            "repeats_v": repeats_v,
            "tile_size_mm": tile_mm,
            "uses_alpha": bool(preset["alpha"] or float(np.min(opacity)) < 0.995),
            "mean_alpha": round(float(np.mean(opacity)), 4),
            "mean_roughness": round(float(np.mean(roughness)), 4),
        },
    }
    if want_orm:
        orm = np.empty((res, res, 4), dtype=np.float32)
        orm[:, :, 0] = ao
        orm[:, :, 1] = roughness
        orm[:, :, 2] = np.float32(0.0)
        orm[:, :, 3] = np.float32(1.0)
        out["ORM"] = orm
    return out


def compute_sheer_strain_coverage(vertex_strain, *, coverage=0.68, clarity=0.55):
    """Compute normal-incidence sheer hosiery opacity per vertex reacting to tensile/compressive strain."""
    import numpy as np

    s = np.asarray(vertex_strain, dtype=np.float64)
    cov = max(0.05, min(1.0, float(coverage)))
    clr = max(0.0, min(1.0, float(clarity)))
    comp_boost = 1.0 + 0.32 * _smoothstep(0.003, 0.155, -s).astype(np.float64)
    stretch_thin = 1.0 + 1.6 * clr * np.maximum(0.0, s)
    return np.clip(cov * comp_boost / stretch_thin, 0.04, 1.0)


def compute_vertex_edge_strain(verts, edges, rest_verts=None):
    """Return signed per-vertex edge strain (peak-magnitude incident edge relative change from rest)."""
    import numpy as np

    v = np.asarray(verts, dtype=np.float64)
    e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
    n = len(v)
    if n == 0 or len(e) == 0:
        return np.zeros(n, dtype=np.float64)
    cur_len = np.linalg.norm(v[e[:, 1]] - v[e[:, 0]], axis=1)
    if rest_verts is not None and len(rest_verts) == n:
        rv = np.asarray(rest_verts, dtype=np.float64)
        ref_len = np.linalg.norm(rv[e[:, 1]] - rv[e[:, 0]], axis=1)
    else:
        med = float(np.median(cur_len)) if len(cur_len) else 1.0
        ref_len = np.full_like(cur_len, max(1e-9, med))
    e_strain = (cur_len - ref_len) / np.maximum(ref_len, 1e-9)

    # Single vectorized peak-magnitude scatter across both endpoints (ascending |strain| guarantees max wins).
    order = np.argsort(np.abs(e_strain), kind="stable")
    v_strain = np.zeros(n, dtype=np.float64)
    v_strain[e[order].ravel()] = np.repeat(e_strain[order], 2)
    return v_strain


def compute_contact_proximity(distances_m, near_mm=5.0, far_mm=10.0):
    """Map unsigned distances (m) to ``[0, 1]`` proximity: ``1`` at ``<= near_mm``, ``0`` at ``>= far_mm``."""
    import numpy as np

    d_mm = np.asarray(distances_m, dtype=np.float64) * 1000.0
    span = max(1e-6, float(far_mm) - float(near_mm))
    return np.clip((float(far_mm) - d_mm) / span, 0.0, 1.0)


def compute_fit_map_colors(strain, proximity, mode="STRAIN"):
    """Map per-vertex signed strain and proximity ``[0, 1]`` to ``(N, 4)`` linear RGBA diagnostic heatmap."""
    import numpy as np

    m = str(mode).upper()
    s = np.asarray(strain, dtype=np.float32)
    p = np.asarray(proximity, dtype=np.float32)
    n = len(s)
    rgba = np.ones((n, 4), dtype=np.float32)

    if m == "CONTACT":
        rgba[:, 0] = np.clip(np.float32(0.14) + np.float32(0.82) * _smoothstep(0.30, 0.95, p), 0.0, 1.0)
        rgba[:, 1] = np.clip(np.float32(0.24) + np.float32(0.56) * np.sin(p * np.float32(math.pi * 0.85)), 0.0, 1.0)
        rgba[:, 2] = np.clip(
            np.float32(0.45) * (np.float32(1.0) - _smoothstep(0.45, 0.95, p)) + np.float32(0.35) * _smoothstep(0.75, 1.0, p),
            0.0, 1.0,
        )
        return rgba

    t = np.clip(s * np.float32(1.0 / 0.18), np.float32(-1.0), np.float32(1.0))
    neg = np.maximum(np.float32(0.0), -t)
    pos = np.maximum(np.float32(0.0), t)
    rgba[:, 0] = np.clip(np.float32(0.18) + np.float32(0.80) * _smoothstep(0.05, 0.65, pos) - np.float32(0.12) * neg, 0.0, 1.0)
    rgba[:, 1] = np.clip(np.float32(0.68) - np.float32(0.52) * _smoothstep(0.45, 1.0, pos) - np.float32(0.38) * neg, 0.0, 1.0)
    rgba[:, 2] = np.clip(np.float32(0.28) + np.float32(0.68) * neg - np.float32(0.24) * _smoothstep(0.0, 0.45, pos), 0.0, 1.0)
    if m == "COMBINED":
        c_hi = _smoothstep(0.60, 1.0, p)[:, None]
        rgba[:, :3] = rgba[:, :3] * (np.float32(1.0) - np.float32(0.45) * c_hi) + np.array([0.96, 0.22, 0.72], dtype=np.float32) * (np.float32(0.45) * c_hi)
    return rgba


def chord_compensated_margin(thickness_mm, edge_length_m):
    """Exact chord-compensated post-subdivision clearance margin (metres)."""
    t_m = max(0.0, float(thickness_mm)) * 0.001
    el = max(0.0, float(edge_length_m))
    return t_m + min(0.005, 1.1 * el * el)
