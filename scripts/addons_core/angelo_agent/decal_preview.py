# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How a library decal looks before it is placed: the card's thumbnails and the hand tool's preview under the pointer.

``pixels`` is the picture a person recognises (no Blender): a sign as drawn, a relief lit from the upper left (its
normal map would read as purple), a wear mask filled with its preset's colour. ``texture`` uploads it for drawing
(GPU, main thread); ``painter`` draws it fitted into a rectangle, for ``ui_kit_rows.draw_picture_tile``.
"""

import numpy as np

from . import decal_art

LIGHT = np.array([-0.45, 0.45, 0.77])


def pixels(item, size=96):
    """RGBA float pixels (Blender's row order) of ``item`` as a person sees it, ``size`` on its longer side."""
    from . import decal_material
    if item.image:   # A person's own picture (decal_images).
        from . import decal_images
        return decal_images.preview_pixels(item, size)
    width, height = (size, max(8, round(size / item.aspect))) if item.aspect >= 1 else \
        (max(8, round(size * item.aspect)), size)
    rgba = decal_art.draw(item.id, width, height)
    if item.kind == "NORMAL":
        normal = rgba[..., :3] * 2.0 - 1.0
        light = np.clip(normal @ LIGHT, 0.0, 1.0)[..., None]
        rgba = np.concatenate((0.25 + 0.6 * light.repeat(3, axis=-1), rgba[..., 3:]), axis=-1)
    elif item.kind == "MATERIAL":
        colour = np.array(decal_material.PRESETS[item.preset][0]) ** (1 / 2.2)
        rgba = np.concatenate((np.broadcast_to(colour, rgba.shape[:2] + (3,)), rgba[..., 3:]), axis=-1)
    return rgba.astype(np.float32)


def texture(item, size=96):
    """A GPU texture of ``pixels``; (texture, width, height)."""
    import gpu
    rgba = pixels(item, size)
    height, width = rgba.shape[:2]
    buffer = gpu.types.Buffer('FLOAT', width * height * 4, rgba.ravel().tolist())
    return gpu.types.GPUTexture((width, height), format='RGBA16F', data=buffer), width, height


def painter(item, size=96):
    """``paint(rect)``: the picture fitted and centred in a region-pixel rectangle."""
    import gpu
    from gpu_extras.presets import draw_texture_2d
    tex, width, height = texture(item, size)

    def paint(rect):
        x, y, w, h = rect
        fit = min(w / width, h / height)
        gpu.state.blend_set('ALPHA')
        draw_texture_2d(tex, (x + (w - width * fit) / 2, y + (h - height * fit) / 2), width * fit, height * fit)
        gpu.state.blend_set('NONE')
    return paint
