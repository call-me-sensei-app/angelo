# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Pixel Art card's thumbnail of its result (``pixel_art_ui.CardActions.painter``; split from ``pixel_art_ui``,
500-line rule)."""

import numpy as np

from . import pixel_art_math as pam


class Thumbnail:
    """The texture drawn texel for texel: whole-texel nearest copies (never filtered), at most 512 texels a side,
    cropped to the texels its islands use (``pixel_art_math.used_bounds``), so the result fills the preview instead
    of sitting beside the texture's unused, transparent part (2.2.0 UI/UX audit PX-10)."""

    LIMIT = 512

    def __init__(self, image):
        import gpu
        width, height = image.size
        pixels = np.empty(width * height * 4, dtype=np.float32)
        image.pixels.foreach_get(pixels)
        pixels = pixels.reshape(height, width, 4)
        top, bottom, left, right = pam.used_bounds(pixels[:, :, 3])
        pixels = pixels[top:bottom, left:right]
        step = -(-max(pixels.shape[:2]) // self.LIMIT)
        pixels = np.ascontiguousarray(pixels[::step, ::step])
        rows, columns = pixels.shape[:2]
        self.size = (columns, rows)
        self.texture = gpu.types.GPUTexture((columns, rows), format="RGBA16F",
                                            data=gpu.types.Buffer("FLOAT", pixels.size, pixels.ravel()))
        self.texture.filter_mode(False)

    def paint(self, rect, opacity=1.0):
        import gpu
        from gpu_extras.batch import batch_for_shader
        from . import canvas_rtl
        x, y, w, h = rect
        fit = min(w / self.size[0], h / self.size[1])
        dw, dh = self.size[0] * fit, self.size[1] * fit
        shader = gpu.shader.from_builtin("IMAGE_COLOR")
        with canvas_rtl.upright(x + (w - dw) / 2, dw) as left:
            y0 = y + (h - dh) / 2
            batch = batch_for_shader(shader, "TRIS", {
                "pos": [(left, y0), (left + dw, y0), (left + dw, y0 + dh), (left, y0 + dh)],
                "texCoord": [(0, 0), (1, 0), (1, 1), (0, 1)]}, indices=[(0, 1, 2), (0, 2, 3)])
            gpu.state.blend_set("ALPHA")
            shader.bind()
            shader.uniform_sampler("image", self.texture)
            shader.uniform_float("color", (1.0, 1.0, 1.0, opacity))
            batch.draw(shader)
