# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Deterministic procedural 16-tile (4x4) Brush Atlas generator (pure NumPy, cross-platform).

Generates a single shared 1024x1024 Non-Color RGBA image packed into the ``.blend`` and reused by
EEVEE 5.3, Cycles, and ``REALIZED_CARDS`` GLB export so viewport, render, and game engines share
identical brushstroke silhouettes and bristle marks:

- **R:** Signed/normalized distance to noise-broken ragged brush boundary (0 outside, 1 deep core).
- **G:** Stretched directional bristle streak height (dense solid core, dry-brush streaks toward u=1).
- **B:** Pigment load & wet-edge rim pooling (higher near boundary for watercolor/gouache edge darkening).
- **A:** Pre-thresholded binary crisp mask for instant glTF ``alphaMode: MASK`` export without baking.
"""

from __future__ import annotations

import math

try:
    import numpy as np
except ImportError:
    np = None

from .math_layout import splitmix64_u01
from .spec import ATLAS_GRID_SIZE, ATLAS_SIZE_PX, ATLAS_TILE_PX, PAINTERLY_ATLAS_IMAGE_NAME

_ATLAS_CACHE: dict[tuple[int, int], "np.ndarray"] = {}
_ATLAS_VERSION = 1


def _value_noise_2d(x, y, seed: int):
    """Fast deterministic bilinear value noise in [0, 1] using pure NumPy integer hashing."""
    ix = np.floor(x).astype(np.int64)
    iy = np.floor(y).astype(np.int64)
    fx = x - ix
    fy = y - iy
    ux = fx * fx * (3.0 - 2.0 * fx)
    uy = fy * fy * (3.0 - 2.0 * fy)

    def _hash(gx, gy):
        with np.errstate(over="ignore"):
            h = (
                (gx.astype(np.uint64) * np.uint64(0x9E3779B97F4A7C15))
                ^ (gy.astype(np.uint64) * np.uint64(0xBF58476D1CE4E5B9))
                ^ np.uint64(seed * 0x94D049BB133111EB & ((1 << 64) - 1))
            )
            h = (h ^ (h >> np.uint64(30))) * np.uint64(0xBF58476D1CE4E5B9)
            h = (h ^ (h >> np.uint64(27))) * np.uint64(0x94D049BB133111EB)
            h = h ^ (h >> np.uint64(31))
        return (h >> np.uint64(40)).astype(np.float32) * (1.0 / 16777216.0)

    n00 = _hash(ix, iy)
    n10 = _hash(ix + 1, iy)
    n01 = _hash(ix, iy + 1)
    n11 = _hash(ix + 1, iy + 1)
    nx0 = n00 + (n10 - n00) * ux
    nx1 = n01 + (n11 - n01) * ux
    return nx0 + (nx1 - nx0) * uy


def _fbm_2d(x, y, seed: int, octaves: int = 3):
    val = np.zeros_like(x, dtype=np.float32)
    amp = 0.55
    freq = 1.0
    norm = 0.0
    for oct_i in range(octaves):
        val += amp * _value_noise_2d(x * freq, y * freq, seed + oct_i * 131)
        norm += amp
        amp *= 0.5
        freq *= 2.03
    return val / max(norm, 1e-6)


def generate_brush_atlas_rgba(seed: int = 42, tile_px: int = ATLAS_TILE_PX):
    """Return deterministic float32 RGBA array ``(H, W, 4)`` in [0, 1] for the 4x4 brush atlas."""
    if np is None:
        raise RuntimeError("NumPy is required to synthesize the procedural brush atlas")
    key = (int(seed), int(tile_px))
    cached = _ATLAS_CACHE.get(key)
    if cached is not None:
        return cached

    grid = ATLAS_GRID_SIZE
    full = grid * int(tile_px)
    atlas = np.zeros((full, full, 4), dtype=np.float32)

    # Local tile UV: u in [0, 1] along stroke, v in [-1, 1] across stroke (with 4px bleed margin).
    lin_u = np.linspace(-0.04, 1.04, int(tile_px), dtype=np.float32)
    lin_v = np.linspace(-1.08, 1.08, int(tile_px), dtype=np.float32)
    uu, vv = np.meshgrid(lin_u, lin_v)  # shape (tile_px, tile_px)

    for ty in range(grid):
        for tx in range(grid):
            tile_idx = ty * grid + tx
            t_seed = int(seed) * 97 + tile_idx * 1013 + 17

            # Vary stroke silhouette slightly per tile: taper at entry/exit, roundness, bristle coarseness.
            taper_head = 0.16 + 0.12 * splitmix64_u01(t_seed, 1, tile_idx, 0)
            taper_tail = 0.20 + 0.18 * splitmix64_u01(t_seed, 1, tile_idx, 1)
            bristle_freq = 22.0 + 18.0 * splitmix64_u01(t_seed, 1, tile_idx, 2)
            edge_freq = 4.5 + 3.0 * splitmix64_u01(t_seed, 1, tile_idx, 3)
            # Tiles 0..7 = fuller flat/filbert brushes, 8..11 = rounder gouache/dab brushes, 12..15 = drier raked brushes.
            is_dab_tile = 8 <= tile_idx < 12
            is_dry_tile = tile_idx >= 12

            # Tapered width profile along u in [0, 1]
            head_env = np.clip(uu / max(taper_head, 0.05), 0.0, 1.0)
            head_env = head_env * head_env * (3.0 - 2.0 * head_env)
            tail_env = np.clip((1.0 - uu) / max(taper_tail, 0.05), 0.0, 1.0)
            tail_env = tail_env * tail_env * (3.0 - 2.0 * tail_env)
            width_env = np.minimum(head_env, tail_env)
            if is_dab_tile:
                # Softer elliptical profile for dabs & washes
                du = (uu - 0.5) * 2.0
                base_dist = 1.0 - np.sqrt(du * du * 0.92 + vv * vv * 0.96)
            else:
                # Classic flat-brush swept ribbon (Steps 4-5) with rounded brush tips
                side_dist = np.maximum(0.0, width_env) - np.abs(vv) * 0.94
                tip_dist = np.minimum(uu, 1.0 - uu) * 2.8
                base_dist = np.minimum(side_dist, tip_dist)

            # Step 6: Break up stroke boundary with organic multi-octave noise
            n_edge = _fbm_2d(uu * edge_freq + tile_idx * 3.1, vv * 2.4 + tile_idx * 1.7, t_seed + 11, octaves=3)
            rag_amp = 0.24 if is_dry_tile else (0.14 if is_dab_tile else 0.19)
            ragged_dist = np.clip(base_dist + (n_edge - 0.5) * rag_amp, 0.0, 1.0)

            # Step 7-8: Stretch finer noise along u into directional bristle streaks
            n_br_fine = _fbm_2d(uu * 2.2 + tile_idx * 5.3, vv * bristle_freq + n_edge * 1.1, t_seed + 37, octaves=2)
            n_br_coarse = _value_noise_2d(uu * 1.4 + tile_idx * 2.7, vv * (bristle_freq * 0.35), t_seed + 71)
            bristles = 0.65 * n_br_fine + 0.35 * n_br_coarse

            # Opus 5.6 solid-core + dry trailing tail profile:
            # Core stays cohesive; bristles split cleanly near edges and in trailing 30% of stroke.
            tail_dry = np.clip((uu - 0.62) / 0.38, 0.0, 1.0)
            tail_dry = tail_dry * tail_dry * (0.48 if is_dry_tile else 0.28)
            edge_fade = np.clip(ragged_dist / 0.22, 0.0, 1.0)
            bristle_height = np.clip(
                bristles * (0.55 + 0.45 * edge_fade) + 0.28 * edge_fade - tail_dry,
                0.0,
                1.0,
            )

            # B channel: pigment load with subtle wet-edge rim pooling (watercolor/gouache rim)
            rim_band = np.clip(1.0 - np.abs(ragged_dist - 0.14) / 0.14, 0.0, 1.0) * (ragged_dist > 0.02)
            pigment_load = np.clip(0.68 + 0.22 * bristles + 0.22 * rim_band, 0.0, 1.0)

            # A channel: clean crisp pre-thresholded mask for instant glTF MASK export
            # Hard zero on 2px outer gutter so mipmaps never bleed across atlas tiles!
            gutter = (uu >= 0.0) & (uu <= 1.0) & (np.abs(vv) <= 1.0)
            alpha_mask = ((ragged_dist > 0.08) & (bristle_height > (0.34 if is_dry_tile else 0.22)) & gutter).astype(np.float32)

            y0, y1 = ty * int(tile_px), (ty + 1) * int(tile_px)
            x0, x1 = tx * int(tile_px), (tx + 1) * int(tile_px)
            atlas[y0:y1, x0:x1, 0] = np.where(gutter, ragged_dist, 0.0)
            atlas[y0:y1, x0:x1, 1] = np.where(gutter, bristle_height, 0.0)
            atlas[y0:y1, x0:x1, 2] = np.where(gutter, pigment_load, 0.0)
            atlas[y0:y1, x0:x1, 3] = alpha_mask

    _ATLAS_CACHE[key] = atlas
    return atlas


def ensure_blender_brush_atlas(seed: int = 42, *, name: str | None = None):
    """Create or retrieve the packed 16-tile ``Angelo_Painterly_BrushAtlas_<seed>`` Blender Image (P2-6)."""
    import bpy

    img_name = str(name) if name else f"{PAINTERLY_ATLAS_IMAGE_NAME}_{int(seed)}"
    img = bpy.data.images.get(img_name)
    if (
        img is not None
        and img.size[0] == ATLAS_SIZE_PX
        and img.size[1] == ATLAS_SIZE_PX
        and int(img.get("angelo_painterly_atlas_ver", 0)) == _ATLAS_VERSION
        and int(img.get("angelo_painterly_atlas_seed", -1)) == int(seed)
    ):
        return img

    rgba = generate_brush_atlas_rgba(seed=seed, tile_px=ATLAS_TILE_PX)
    if img is None or img.size[0] != ATLAS_SIZE_PX or img.size[1] != ATLAS_SIZE_PX:
        if img is not None and img.users == 0:
            bpy.data.images.remove(img)
        img = bpy.data.images.new(img_name, width=ATLAS_SIZE_PX, height=ATLAS_SIZE_PX, alpha=True, float_buffer=False)

    try:
        img.colorspace_settings.name = "Non-Color"
    except Exception:
        pass
    img.alpha_mode = "STRAIGHT"
    img.pixels.foreach_set(rgba.ravel())
    img.update()
    try:
        img.pack()
    except Exception:
        pass
    img["angelo_painterly_atlas_ver"] = _ATLAS_VERSION
    img["angelo_painterly_atlas_seed"] = int(seed)
    return img


def tile_uv_bounds(tile_index: int, grid: int = ATLAS_GRID_SIZE):
    """Return ``(u0, v0, du, dv)`` atlas rect for tile ``tile_index`` in ``0 .. grid^2 - 1``."""
    idx = int(tile_index) % (grid * grid)
    tx = idx % grid
    ty = idx // grid
    inv = 1.0 / float(grid)
    pad = 0.004  # Inset slightly to prevent linear-filtering bleed across tiles
    return (tx * inv + pad, ty * inv + pad, inv - 2.0 * pad, inv - 2.0 * pad)
