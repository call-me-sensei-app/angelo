# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A person's picture as its decal shows (doc/angelo/decals.rst, "Your own pictures"): the tiles of the Decals card
and the hand tool's preview, from the same reading of the picture its material samples (``decal_images``), and the
mask that material computes (``mask_values``). Main thread only."""

import numpy as np

from . import decal_sources

PREVIEWS = 64   # Picture previews kept (the card's tiles, the hand tool's): newest last.
_previews = {}


def preview_pixels(item, size=96):
    """The picture as a person recognises its decal (Blender's row order): shown where its mask shows it, a relief
    or normal map lit from the upper left, a material mask in its preset's colour. Kept for the last ``PREVIEWS``
    asks (and while the picture's pixels stay as they are), so the card opens again without scaling every picture."""
    from . import decal_images   # Here: decal_images re-exports this module's functions.
    image = decal_images.image_of(item)
    key = (item.image_key, decal_images._revisions(image), decal_images._signature(image), item.use, item.mask,
           item.levels,
           item.preset, size)
    found = _previews.pop(key, None)
    if found is None:
        found = _preview(item, image, size)
        while len(_previews) >= PREVIEWS:
            _previews.pop(next(iter(_previews)))
    _previews[key] = found
    return found


def _preview(item, image, size):
    from . import decal_images, decal_material, decal_preview
    stored = decal_images._small(image, size)
    colour = decal_images.as_scene(image, stored, alpha_used=item.mask != "NONE")   # As its material links Alpha.
    if item.use in ("RELIEF", "NORMAL_MAP"):
        signed = item.use == "NORMAL_MAP" and image[decal_images.SOURCE].get("signed")
        normals = decal_sources.relief_normals(decal_images.as_scene(image, stored)) if item.use == "RELIEF" else \
            (np.concatenate((stored[..., :3] * 0.5 + 0.5, stored[..., 3:]), axis=-1) if signed else stored)
        light = np.clip((normals[..., :3] * 2.0 - 1.0) @ decal_preview.LIGHT, 0.0, 1.0)[..., None]
        alpha = stored[..., 3] if item.mask == "ALPHA" else np.ones(stored.shape[:2], dtype=np.float32)
        return np.concatenate((0.25 + 0.6 * light.repeat(3, axis=-1), alpha[..., None]), axis=-1).astype(np.float32)
    alpha = mask_values(colour, item)
    if item.use == "MASK":
        rgb = np.broadcast_to(np.array(decal_material.PRESETS[item.preset][0]) ** (1 / 2.2), colour.shape[:2] + (3,))
    else:
        rgb = np.clip(colour[..., :3], 0.0, 1.0) ** (1 / 2.2)   # Display tone, as the tiles draw sRGB-encoded colour.
    return np.concatenate((rgb, alpha[..., None]), axis=-1).astype(np.float32)


def mask_values(colour, item):
    """Where a picture decal shows, 0-1 per pixel, from scene-linear RGBA, as its material computes it
    (``decal_material._shown``: the same tone, levels and alpha)."""
    alpha = np.clip(colour[..., 3], 0.0, 1.0)
    if item.mask == "NONE":
        return np.ones_like(alpha)
    if item.mask == "ALPHA":
        return alpha
    tone = decal_sources.tone(colour[..., :3])
    low, high = item.levels
    span = max(high - low, 1e-6)
    shown = (tone - low) / span if item.mask == "LUMINANCE" else (high - tone) / span
    return np.clip(shown, 0.0, 1.0) * alpha
