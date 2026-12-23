# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic procedural hair fibers, toon-safe soft lighting bake, face blush,
angel-ring specular mask, and gradient-map colorway engine (lazy NumPy, NO_NUMPY_OK at import).

Preserves ``angelo_hair_texture_v1`` completely untouched; all v2 outputs are typed channels
(Base Color, Height, Tangent Normal, Occlusion, Specular Mask, Color Index) with bounded ranges.
"""

import colorsys
import math

from .hair_texture_v2_math_helpers import (  # noqa: F401
    _fibonacci_hemisphere_dirs,
    compute_face_blush_weights,
    compute_vertex_normals,
    compute_vertex_soft_bake,
)

TEXTURE_V2_PROP = "angelo_hair_texture_v2"
SHADER_ADAPTERS = ("PRINCIPLED", "ANIME_HIGHLIGHT", "VRM_MTOON")

# Curated multi-stop gradient-map colorways (inspired by anime/VRChat production palettes).
# Stops are linear-friendly display sRGB tuples [(t in [0,1], (r, g, b)), ...] from deep crevice to highlight.
COLORWAY_PRESETS = {
    "RAINY_BLUE": {
        "label": "Rainy Blue",
        "stops": [
            (0.00, (0.36, 0.44, 0.68)),
            (0.42, (0.64, 0.76, 0.94)),
            (0.78, (0.82, 0.89, 0.98)),
            (1.00, (0.94, 0.96, 1.00)),
        ],
        "shadow_hsv_shift": (-0.04, 0.18, -0.24),
        "rim_rgb": (0.86, 0.93, 1.00),
    },
    "SAKURA_PINK": {
        "label": "Sakura Pink",
        "stops": [
            (0.00, (0.58, 0.30, 0.44)),
            (0.45, (0.88, 0.62, 0.74)),
            (0.80, (0.96, 0.80, 0.87)),
            (1.00, (1.00, 0.93, 0.96)),
        ],
        "shadow_hsv_shift": (-0.05, 0.22, -0.22),
        "rim_rgb": (1.00, 0.88, 0.92),
    },
    "SAGE_MINT": {
        "label": "Sage Mint",
        "stops": [
            (0.00, (0.28, 0.46, 0.40)),
            (0.45, (0.58, 0.76, 0.68)),
            (0.80, (0.78, 0.90, 0.84)),
            (1.00, (0.92, 0.97, 0.94)),
        ],
        "shadow_hsv_shift": (0.04, 0.16, -0.24),
        "rim_rgb": (0.88, 0.98, 0.92),
    },
    "MIDNIGHT_INDIGO": {
        "label": "Midnight Indigo",
        "stops": [
            (0.00, (0.05, 0.06, 0.14)),
            (0.45, (0.13, 0.16, 0.30)),
            (0.82, (0.26, 0.32, 0.52)),
            (1.00, (0.48, 0.56, 0.78)),
        ],
        "shadow_hsv_shift": (-0.03, 0.14, -0.28),
        "rim_rgb": (0.58, 0.68, 0.95),
    },
    "WARM_CHESTNUT": {
        "label": "Warm Chestnut",
        "stops": [
            (0.00, (0.20, 0.10, 0.08)),
            (0.45, (0.44, 0.26, 0.18)),
            (0.80, (0.64, 0.42, 0.30)),
            (1.00, (0.82, 0.64, 0.50)),
        ],
        "shadow_hsv_shift": (-0.05, 0.18, -0.28),
        "rim_rgb": (0.94, 0.78, 0.64),
    },
    "HONEY_BLONDE": {
        "label": "Honey Blonde",
        "stops": [
            (0.00, (0.54, 0.36, 0.18)),
            (0.45, (0.86, 0.70, 0.40)),
            (0.80, (0.96, 0.86, 0.62)),
            (1.00, (1.00, 0.96, 0.84)),
        ],
        "shadow_hsv_shift": (-0.06, 0.24, -0.24),
        "rim_rgb": (1.00, 0.94, 0.78),
    },
    "SILVER_LILAC": {
        "label": "Silver Lilac",
        "stops": [
            (0.00, (0.42, 0.40, 0.54)),
            (0.45, (0.74, 0.72, 0.84)),
            (0.82, (0.88, 0.88, 0.95)),
            (1.00, (0.97, 0.97, 1.00)),
        ],
        "shadow_hsv_shift": (-0.03, 0.16, -0.22),
        "rim_rgb": (0.94, 0.92, 1.00),
    },
    "CRIMSON_RUBY": {
        "label": "Crimson Ruby",
        "stops": [
            (0.00, (0.26, 0.05, 0.10)),
            (0.45, (0.62, 0.14, 0.22)),
            (0.80, (0.84, 0.30, 0.38)),
            (1.00, (0.96, 0.58, 0.62)),
        ],
        "shadow_hsv_shift": (-0.04, 0.18, -0.28),
        "rim_rgb": (1.00, 0.64, 0.70),
    },
}


def _np():
    import numpy as np
    return np


def compute_harmonized_shadow_rgb(mid_rgb, hsv_shift=(-0.05, 0.16, -0.25)):
    """Compute an anime/lilToon harmonized shadow color shifted in hue, saturation, and value."""
    r, g, b = (max(0.0, min(1.0, float(c))) for c in mid_rgb[:3])
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    h2 = (h + float(hsv_shift[0])) % 1.0
    s2 = max(0.0, min(1.0, s + float(hsv_shift[1])))
    v2 = max(0.04, min(0.95, v + float(hsv_shift[2])))
    sr, sg, sb = colorsys.hsv_to_rgb(h2, s2, v2)
    return (round(sr, 4), round(sg, 4), round(sb, 4))


def _value_noise_1d(np, coords, seed):
    """Deterministic smooth 1D periodic/interpolated value noise in [0, 1]."""
    i0 = np.floor(coords).astype(np.int64)
    f = coords - i0
    f = f * f * (3.0 - 2.0 * f)
    h0 = ((i0 * 374761393 + int(seed) * 668265263) ^ ((i0 * 374761393) >> 13)) * 1274126177
    h1 = (((i0 + 1) * 374761393 + int(seed) * 668265263) ^ (((i0 + 1) * 374761393) >> 13)) * 1274126177
    v0 = ((h0 ^ (h0 >> 16)) & 0xFFFF).astype(np.float32) / 65535.0
    v1 = ((h1 ^ (h1 >> 16)) & 0xFFFF).astype(np.float32) / 65535.0
    return v0 * (1.0 - f) + v1 * f


def _anisotropic_2d(np, u, v, freq_u, freq_v, seed):
    """Deterministic stretched vertical anisotropic fiber noise in [0, 1]."""
    iu = np.floor(u * freq_u).astype(np.int64)
    iv = np.floor(v * freq_v).astype(np.int64)
    fu = (u * freq_u) - iu
    fv = (v * freq_v) - iv
    fu = fu * fu * (3.0 - 2.0 * fu)
    fv = fv * fv * (3.0 - 2.0 * fv)

    def _h(x, y):
        n = (x * 374761393 + y * 668265263 + int(seed) * 1442695041) & 0x7FFFFFFF
        n = ((n ^ (n >> 13)) * 1274126177) & 0x7FFFFFFF
        return ((n ^ (n >> 16)) & 0xFFFF).astype(np.float32) / 65535.0

    c00 = _h(iu, iv)
    c10 = _h(iu + 1, iv)
    c01 = _h(iu, iv + 1)
    c11 = _h(iu + 1, iv + 1)
    return (c00 * (1.0 - fu) + c10 * fu) * (1.0 - fv) + (c01 * (1.0 - fu) + c11 * fu) * fv


def height_to_tangent_normal(height_map, *, strength=1.5, strand_mask=None):
    """Convert a float32 ``[0, 1]`` height map to normalized tangent-space RGB ``[0, 1]`` normal map.

    Clamps gradients cleanly at borders/chart edges so zero seams appear across strip gutters,
    and guarantees decoded unit-normal length error ``<= 1e-4``.
    """
    np = _np()
    h = np.asarray(height_map, dtype=np.float32)
    # Central finite differences with edge clamping
    dx = np.empty_like(h)
    dy = np.empty_like(h)
    dx[:, 1:-1] = 0.5 * (h[:, 2:] - h[:, :-2])
    dx[:, 0] = h[:, 1] - h[:, 0]
    dx[:, -1] = h[:, -1] - h[:, -2]
    dy[1:-1, :] = 0.5 * (h[2:, :] - h[:-2, :])
    dy[0, :] = h[1, :] - h[0, :]
    dy[-1, :] = h[-1, :] - h[-2, :]

    if strand_mask is not None:
        # Zero gradients right on empty gutter pixels
        m = np.asarray(strand_mask, dtype=np.float32)
        dx *= m
        dy *= m

    # Scale compensation for texture resolution so relief looks consistent from 512 to 4096
    res_scale = float(h.shape[1]) / 512.0
    s = float(strength) * res_scale
    nx = -dx * s
    ny = -dy * s
    nz = np.ones_like(h, dtype=np.float32)
    inv_len = 1.0 / np.sqrt(nx * nx + ny * ny + nz * nz + 1e-12)
    nx *= inv_len
    ny *= inv_len
    nz *= inv_len

    out = np.empty((h.shape[0], h.shape[1], 3), dtype=np.float32)
    out[..., 0] = np.clip(nx * 0.5 + 0.5, 0.0, 1.0)
    out[..., 1] = np.clip(ny * 0.5 + 0.5, 0.0, 1.0)
    out[..., 2] = np.clip(nz * 0.5 + 0.5, 0.0, 1.0)
    return out


def generate_anisotropic_fibers(
    width,
    height,
    *,
    seed=7,
    coarse_freq=22.0,
    fine_freq=88.0,
    contrast=0.28,
    edge_ink=0.22,
    relief=0.35,
    root_tip_grad=0.18,
    strand_boxes=None,
):
    """Generate deterministic multi-scale hair fiber ``color_index``, ``height``, and ``normal`` maps.

    When ``strand_boxes`` (dict ``strand_id -> (u0, v0, u1, v1)``) is supplied, each strip gets its
    own chart-local ``[0, 1]^2`` coordinates so strand edge ink hugs every individual lock cleanly
    and never bleeds across gutters.
    """
    np = _np()
    w, h = int(width), int(height)
    u_grid = np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :]
    v_grid = np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None]

    # Chart-local U and V coordinates
    local_u = np.broadcast_to(u_grid, (h, w)).copy()
    local_v = np.broadcast_to(v_grid, (h, w)).copy()
    chart_mask = np.ones((h, w), dtype=np.float32)
    strand_seed_offset = np.zeros((h, w), dtype=np.float32)

    if strand_boxes:
        chart_mask.fill(0.0)
        for idx, (_sid, (u0, v0, u1, v1)) in enumerate(strand_boxes.items()):
            x0 = max(0, min(w - 1, int(math.floor(u0 * w))))
            x1 = max(x0 + 1, min(w, int(math.ceil(u1 * w))))
            y0 = max(0, min(h - 1, int(math.floor(v0 * h))))
            y1 = max(y0 + 1, min(h, int(math.ceil(v1 * h))))
            lu = np.linspace(0.0, 1.0, x1 - x0, dtype=np.float32)[None, :]
            lv = np.linspace(0.0, 1.0, y1 - y0, dtype=np.float32)[:, None]
            local_u[y0:y1, x0:x1] = lu
            local_v[y0:y1, x0:x1] = lv
            chart_mask[y0:y1, x0:x1] = 1.0
            strand_seed_offset[y0:y1, x0:x1] = float(idx * 13.37)

    # Multi-scale vertical anisotropic streaks (like Substance AnisotropicNoise + Fur stacked)
    u_shifted = local_u + strand_seed_offset * 0.17
    coarse = _anisotropic_2d(np, u_shifted, local_v, float(coarse_freq), 2.5, int(seed) + 11)
    mid = _anisotropic_2d(np, u_shifted, local_v, float(coarse_freq) * 2.1, 4.0, int(seed) + 29)
    fine = _anisotropic_2d(np, u_shifted, local_v, float(fine_freq), 6.0, int(seed) + 53)
    fibers = 0.45 * coarse + 0.35 * mid + 0.20 * fine

    # Subtle root-to-tip tonal progression (darker roots -> airier tips)
    v_grad = (1.0 - float(root_tip_grad)) + float(root_tip_grad) * local_v

    # Strand edge ink darkening near U=0 and U=1 (fades gently at the very tip)
    edge_dist = np.minimum(local_u, 1.0 - local_u)
    edge_band = np.clip(1.0 - edge_dist / 0.08, 0.0, 1.0)
    edge_band = edge_band * edge_band * (1.0 - 0.35 * local_v)

    base_val = 0.56 * v_grad + (fibers - 0.5) * float(contrast) * 1.4 - edge_band * float(edge_ink)
    color_index = np.clip(base_val, 0.0, 1.0).astype(np.float32)

    # Height channel combines broad dome curve across strand width + fine fiber grooves
    dome = np.sin(np.clip(local_u, 0.0, 1.0) * math.pi).astype(np.float32)
    height_map = np.clip(0.5 + (fibers - 0.5) * float(relief) + (dome - 0.5) * 0.22 - edge_band * 0.15, 0.0, 1.0)
    height_map = height_map.astype(np.float32)
    normal_map = height_to_tangent_normal(height_map, strength=max(0.2, float(relief) * 3.0), strand_mask=chart_mask)
    return color_index, height_map, normal_map


def generate_angel_ring_spec_mask(
    width,
    height,
    *,
    band_v=0.38,
    band_width=0.16,
    comb_freq=20.0,
    base_sheen=0.18,
    seed=7,
    strand_boxes=None,
):
    """Generate procedural comb-broken angel-ring reflection/Matcap mask in ``[0, 1]``."""
    np = _np()
    w, h = int(width), int(height)
    local_u = np.broadcast_to(np.linspace(0.0, 1.0, w, dtype=np.float32)[None, :], (h, w)).copy()
    local_v = np.broadcast_to(np.linspace(0.0, 1.0, h, dtype=np.float32)[:, None], (h, w)).copy()
    if strand_boxes:
        for idx, (_sid, (u0, v0, u1, v1)) in enumerate(strand_boxes.items()):
            x0 = max(0, min(w - 1, int(math.floor(u0 * w))))
            x1 = max(x0 + 1, min(w, int(math.ceil(u1 * w))))
            y0 = max(0, min(h - 1, int(math.floor(v0 * h))))
            y1 = max(y0 + 1, min(h, int(math.ceil(v1 * h))))
            local_u[y0:y1, x0:x1] = np.linspace(0.0, 1.0, x1 - x0, dtype=np.float32)[None, :]
            local_v[y0:y1, x0:x1] = np.linspace(0.0, 1.0, y1 - y0, dtype=np.float32)[:, None]

    # Comb-broken jagged vertical jitter along U for crisp anime angel-ring streaks
    jitter = (_value_noise_1d(np, local_u * float(comb_freq), int(seed) + 71) - 0.5) * float(band_width) * 0.65
    dist_v = np.abs(local_v - (float(band_v) + jitter))
    ring_core = np.exp(-((dist_v / max(0.02, float(band_width) * 0.48)) ** 2))
    comb_teeth = 0.55 + 0.45 * _value_noise_1d(np, local_u * float(comb_freq) * 1.9, int(seed) + 97)
    edge_taper = np.maximum(0.0, np.sin(np.clip(local_u, 0.0, 1.0) * math.pi)) ** 0.35
    mask = float(base_sheen) + (1.0 - float(base_sheen)) * ring_core * comb_teeth * edge_taper
    return np.clip(mask, 0.0, 1.0).astype(np.float32)


def rasterize_vertex_scalar_to_uv(resolution, faces, face_uvs, vert_values, *, default_val=1.0, pad_iters=2):
    """Rasterize per-vertex scalar field into a ``(res, res)`` float32 UV map with gutter dilation."""
    np = _np()
    res = int(resolution)
    canvas = np.full((res, res), float(default_val), dtype=np.float32)
    written = np.zeros((res, res), dtype=np.bool_)

    for fi, f in enumerate(faces):
        if fi >= len(face_uvs) or len(f) < 3:
            continue
        uvs = face_uvs[fi]
        v0 = float(vert_values[f[0]])
        p0 = uvs[0]
        for k in range(1, len(f) - 1):
            p1, p2 = uvs[k], uvs[k + 1]
            v1, v2 = float(vert_values[f[k]]), float(vert_values[f[k + 1]])
            x0, y0 = p0[0] * (res - 1), p0[1] * (res - 1)
            x1, y1 = p1[0] * (res - 1), p1[1] * (res - 1)
            x2, y2 = p2[0] * (res - 1), p2[1] * (res - 1)
            min_x = max(0, int(math.floor(min(x0, x1, x2))))
            max_x = min(res - 1, int(math.ceil(max(x0, x1, x2))))
            min_y = max(0, int(math.floor(min(y0, y1, y2))))
            max_y = min(res - 1, int(math.ceil(max(y0, y1, y2))))
            if max_x < min_x or max_y < min_y:
                continue
            denom = (y1 - y2) * (x0 - x2) + (x2 - x1) * (y0 - y2)
            if abs(denom) < 1e-10:
                continue
            inv_d = 1.0 / denom
            xs = np.arange(min_x, max_x + 1, dtype=np.float32)[None, :]
            ys = np.arange(min_y, max_y + 1, dtype=np.float32)[:, None]
            w0 = ((y1 - y2) * (xs - x2) + (x2 - x1) * (ys - y2)) * inv_d
            w1 = ((y2 - y0) * (xs - x2) + (x0 - x2) * (ys - y2)) * inv_d
            w2 = 1.0 - w0 - w1
            inside = (w0 >= -1e-3) & (w1 >= -1e-3) & (w2 >= -1e-3)
            if not inside.any():
                continue
            vals = np.clip(w0 * v0 + w1 * v1 + w2 * v2, 0.0, 1.0)
            sub_c = canvas[min_y:max_y + 1, min_x:max_x + 1]
            sub_w = written[min_y:max_y + 1, min_x:max_x + 1]
            sub_c[inside] = vals[inside]
            sub_w[inside] = True

    # Gutter dilation so mipmap filtering never pulls default background across strip borders
    for _ in range(int(pad_iters)):
        if written.all() or not written.any():
            break
        acc = np.zeros_like(canvas)
        cnt = np.zeros_like(canvas)
        for dy, dx in ((-1, 0), (1, 0), (0, -1), (0, 1)):
            src_y0, src_y1 = max(0, -dy), res - max(0, dy)
            dst_y0, dst_y1 = max(0, dy), res - max(0, -dy)
            src_x0, src_x1 = max(0, -dx), res - max(0, dx)
            dst_x0, dst_x1 = max(0, dx), res - max(0, -dx)
            m = written[src_y0:src_y1, src_x0:src_x1]
            acc[dst_y0:dst_y1, dst_x0:dst_x1] += np.where(m, canvas[src_y0:src_y1, src_x0:src_x1], 0.0)
            cnt[dst_y0:dst_y1, dst_x0:dst_x1] += m.astype(np.float32)
        fill = (~written) & (cnt > 0.0)
        canvas[fill] = acc[fill] / cnt[fill]
        written[fill] = True
    return canvas


def apply_gradient_map_colorway(
    color_index,
    stops,
    *,
    ao_map=None,
    dir_light_map=None,
    crown_map=None,
    blush_map=None,
    blush_rgb=(1.0, 0.62, 0.56),
    shadow_hsv_shift=(-0.05, 0.16, -0.25),
):
    """Apply a multi-stop Gradient Map LUT to ``color_index`` plus soft lighting & warm blush.

    Returns ``(rgba_float32, shadow_rgb, mid_rgb)`` with zero NaNs and values strictly in ``[0, 1]``.
    """
    np = _np()
    idx = np.clip(np.asarray(color_index, dtype=np.float32), 0.0, 1.0)
    ordered = sorted(((float(t), tuple(float(c) for c in rgb[:3])) for t, rgb in stops), key=lambda x: x[0])
    ts = np.array([s[0] for s in ordered], dtype=np.float32)
    cols = np.array([s[1] for s in ordered], dtype=np.float32)

    # Evaluate 256-entry RGB LUT once for fast, deterministic mapping
    lut_t = np.linspace(0.0, 1.0, 256, dtype=np.float32)
    lut_rgb = np.stack([np.interp(lut_t, ts, cols[:, c]) for c in range(3)], axis=-1).astype(np.float32)
    q = np.clip(np.round(idx * 255.0).astype(np.int32), 0, 255)
    rgb = lut_rgb[q].copy()

    # Apply toon-safe soft lighting (AO, directional light, crown position)
    light_mul = np.ones_like(idx, dtype=np.float32)
    if ao_map is not None:
        light_mul *= np.clip(np.asarray(ao_map, dtype=np.float32), 0.0, 1.0)
    if dir_light_map is not None:
        light_mul *= np.clip(np.asarray(dir_light_map, dtype=np.float32), 0.0, 1.0)
    if crown_map is not None:
        light_mul *= np.clip(np.asarray(crown_map, dtype=np.float32), 0.0, 1.0)
    rgb *= light_mul[..., None]

    # Blend warm face-proximity blush on bang/side tips
    if blush_map is not None:
        bm = np.clip(np.asarray(blush_map, dtype=np.float32), 0.0, 1.0)[..., None]
        bcol = np.array([float(blush_rgb[0]), float(blush_rgb[1]), float(blush_rgb[2])], dtype=np.float32)
        rgb = rgb * (1.0 - bm) + (rgb * 0.45 + bcol * 0.55) * bm

    rgb = np.clip(rgb, 0.0, 1.0)
    rgba = np.empty((idx.shape[0], idx.shape[1], 4), dtype=np.float32)
    rgba[..., :3] = rgb
    rgba[..., 3] = 1.0

    mid_rgb = tuple(float(c) for c in lut_rgb[128])
    shadow_rgb = compute_harmonized_shadow_rgb(mid_rgb, shadow_hsv_shift)
    return rgba, shadow_rgb, tuple(round(c, 4) for c in mid_rgb)
