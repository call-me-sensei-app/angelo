# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vector 32 px + menu and card header glyphs for the v2.3.0 Anime, Hand Grab and Shape Key cards.

Kept separate from ``chat_add_menu`` so that module stays well under the 500-line limit. Pure
drawing primitives only (no Blender, no interface text).
"""

import math

from . import ui_tokens


def draw_tile(view, glyph, tx, ty):
    """Draw the 32 px tile for ``glyph``; return True if handled, else False."""
    if glyph not in ("anime_style", "hand_grab", "shape_keys", "stylized_hair", "cloth_refit", "helpers", "pixel_art", "layers"):
        return False
    from .chat_add_menu import opening
    teal = ui_tokens.TEAL
    view.shape(tx, ty, 32, 32, ui_tokens.TEAL_SOFT, 8)
    if glyph == "anime_style":   # Cel-shaded sphere crescent beside a four-point sparkle.
        view.shape(tx + 6, ty + 6, 15, 15, teal, 7.5)
        view.shape(tx + 10.5, ty + 9.5, 9, 9, opening(), 4.5)
        for dx, dy in ((0, 5), (5, 0), (0, -5), (-5, 0)):
            view.stroke(tx + 23, ty + 23, tx + 23 + dx, ty + 23 + dy, teal, 1.8)
    elif glyph == "hand_grab":   # Curved fingers gripping a circular prop.
        view.shape(tx + 11, ty + 11, 10, 10, teal, 5)
        view.shape(tx + 13.4, ty + 13.4, 5.2, 5.2, opening(), 2.6)
        for step in range(8):
            a0 = math.pi * (-0.35 + 1.05 * step / 8)
            a1 = math.pi * (-0.35 + 1.05 * (step + 1) / 8)
            view.stroke(tx + 16 + 9.5 * math.cos(a0), ty + 16 + 9.5 * math.sin(a0),
                        tx + 16 + 9.5 * math.cos(a1), ty + 16 + 9.5 * math.sin(a1), teal, 2.0)
        view.stroke(tx + 6.5, ty + 14.5, tx + 8.5, ty + 8.5, teal, 2.0)
    elif glyph == "helpers":   # A wheel: a hub and eight choices around it, the top one chosen: Quick Helpers.
        view.shape(tx + 13.5, ty + 13.5, 5, 5, teal, 2.5)
        for step in range(1, 8):
            angle = math.pi / 2 - step * math.tau / 8
            view.shape(tx + 14.5 + 9.5 * math.cos(angle), ty + 14.5 + 9.5 * math.sin(angle), 3, 3, teal, 1.5)
        view.shape(tx + 11, ty + 22.5, 10, 4.5, teal, 2.25)
    elif glyph == "pixel_art":   # A small sprite of square texels (a heart), rows from the bottom: Pixel Art.
        for row, cells in enumerate(("0001000", "0011100", "0111110", "1111111", "1111111", "0110110")):
            for column, cell in enumerate(cells):
                if cell == "1":
                    view.shape(tx + 5.5 + 3 * column, ty + 7 + 3 * row, 2.6, 2.6, teal, 0)
    elif glyph == "layers":   # Three sheets stacked and offset, the top one solid: Animation layers.
        for index, (x, y) in enumerate(((6, 7), (9, 11), (12, 15))):
            view.shape(tx + x, ty + y, 14, 10, teal, 2.5)
            if index < 2:
                view.shape(tx + x + 1.4, ty + y + 1.4, 11.2, 7.2, opening(), 1.6)
    elif glyph == "stylized_hair":   # Flowing curved hair lock ribbons with an angel-ring luster arc.
        for offset, width in ((0.0, 2.2), (5.5, 1.8), (10.5, 1.5)):
            pts = [
                (tx + 7 + offset, ty + 25 - offset * 0.25),
                (tx + 10.5 + offset * 0.85, ty + 18),
                (tx + 9.0 + offset * 0.8, ty + 11.5),
                (tx + 12.5 + offset * 0.55, ty + 6.5),
            ]
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                view.stroke(x0, y0, x1, y1, teal, width)
        view.stroke(tx + 7, ty + 18.5, tx + 23.5, ty + 16.5, opening(), 2.2)
    elif glyph == "cloth_refit":   # Tunic/garment torso silhouette with collar notch and sleeves: Clothing Refit.
        view.shape(tx + 10.5, ty + 6.5, 11, 17, teal, 2.2)
        view.stroke(tx + 10.5, ty + 21.5, tx + 6.2, ty + 16.0, teal, 2.4)
        view.stroke(tx + 21.5, ty + 21.5, tx + 25.8, ty + 16.0, teal, 2.4)
        view.shape(tx + 13.5, ty + 19.5, 5, 2.6, opening(), 1.3)
    else:   # shape_keys: three morph-slider tracks with offset knobs.
        for y, knob in ((9, 12), (16, 20), (23, 15)):
            view.stroke(tx + 6, ty + y, tx + knob - 2.6, ty + y, teal, 1.5)
            view.stroke(tx + knob + 2.6, ty + y, tx + 26, ty + y, teal, 1.5)
            view.shape(tx + knob - 2.4, ty + y - 2.4, 4.8, 4.8, teal, 2.4)
    return True
