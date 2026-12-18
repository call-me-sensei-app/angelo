# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The + menu's 32 px tiles for Sky and Sun, Place Light, Lights, Camera Autofocus and Decals (``chat_add_menu.draw_glyph``
draws the rest). Moved here unchanged from ``chat_add_menu`` for its size. Shapes and strokes only: no icon font,
nothing mirrored."""

import math

from . import ui_tokens

GLYPHS = ("sky", "light_place", "light_list", "autofocus", "autofocus_bake", "decal", "foliage")


def draw_tile(view, glyph, tx, ty):
    """``glyph``'s tile at (tx, ty), or False when it is not one of these, so the caller draws its own."""
    if glyph not in GLYPHS:
        return False
    from .chat_add_menu import opening
    view.shape(tx, ty, 32, 32, ui_tokens.TEAL_SOFT, 8)
    teal = ui_tokens.TEAL
    if glyph == "sky":   # The sun half risen over the horizon, with its rays: Sky and Sun.
        view.stroke(tx + 4, ty + 9, tx + 28, ty + 9, teal, 1.5)
        view.shape(tx + 11, ty + 9, 10, 10, teal, 5)
        view.shape(tx + 9, ty + 4, 14, 5, opening(), 0)   # The horizon hides the sun's lower half.
        for angle in (20, 55, 90, 125, 160):
            cos, sin = math.cos(math.radians(angle)), math.sin(math.radians(angle))
            view.stroke(tx + 16 + 8 * cos, ty + 14 + 8 * sin, tx + 16 + 11.5 * cos, ty + 14 + 11.5 * sin, teal, 1.5)
    elif glyph == "light_place":   # A lamp above, its beam to a ring on the surface: Place Light.
        view.stroke(tx + 4, ty + 8, tx + 28, ty + 8, teal, 1.5)
        view.shape(tx + 19, ty + 21, 7, 7, teal, 3.5)
        view.stroke(tx + 21, ty + 22, tx + 13, ty + 11, teal, 1.4)
        view.shape(tx + 9, ty + 9, 8, 4, teal, 2)
    elif glyph == "light_list":   # Three lamps in a list, the middle one on: Lights.
        for row, y in enumerate((8, 15.5, 23)):
            view.shape(tx + 5, ty + y - 2.5, 5, 5, teal, 2.5)
            if row != 1:   # An off lamp: only its rim.
                view.shape(tx + 6.2, ty + y - 1.3, 2.6, 2.6, opening(), 1.3)
            view.stroke(tx + 13, ty + y, tx + 27, ty + y, teal, 1.5)
    elif glyph == "autofocus":   # A viewfinder's four corner brackets around its focus point: Camera Autofocus.
        for cx, cy, sx, sy in ((7, 7, 1, 1), (25, 7, -1, 1), (7, 25, 1, -1), (25, 25, -1, -1)):
            view.stroke(tx + cx, ty + cy, tx + cx + 5 * sx, ty + cy, teal, 1.6)
            view.stroke(tx + cx, ty + cy, tx + cx, ty + cy + 5 * sy, teal, 1.6)
        view.shape(tx + 13, ty + 13, 6, 6, teal, 3)
    elif glyph == "autofocus_bake":   # Viewfinder brackets with keyframe diamond: Bake Autofocus.
        for cx, cy, sx, sy in ((7, 7, 1, 1), (25, 7, -1, 1), (7, 25, 1, -1), (25, 25, -1, -1)):
            view.stroke(tx + cx, ty + cy, tx + cx + 5 * sx, ty + cy, teal, 1.6)
            view.stroke(tx + cx, ty + cy, tx + cx, ty + cy + 5 * sy, teal, 1.6)
        for (ax, ay), (bx, by) in (((16, 11), (21, 16)), ((21, 16), (16, 21)), ((16, 21), (11, 16)), ((11, 16), (16, 11))):
            view.stroke(tx + ax, ty + ay, tx + bx, ty + by, teal, 1.8)
    elif glyph == "decal":   # A sticker on a curved surface: an arc, a square resting on it, its corner peeling.
        for step in range(12):
            a0, a1 = math.pi * (0.15 + 0.7 * step / 12), math.pi * (0.15 + 0.7 * (step + 1) / 12)
            view.stroke(tx + 16 + 14 * math.cos(a0), ty - 4 + 14 * math.sin(a0), tx + 16 + 14 * math.cos(a1),
                        ty - 4 + 14 * math.sin(a1), teal, 1.5)
        view.shape(tx + 10, ty + 12, 12, 12, teal, 2)
        view.stroke(tx + 17, ty + 24, tx + 22, ty + 19, ui_tokens.TEXT, 1.4)
    elif glyph == "foliage":   # A curving botanical sprig with two leaves and a blossom bud: Foliage Studio.
        view.stroke(tx + 16, ty + 6, tx + 16, ty + 24, teal, 1.8)
        view.stroke(tx + 16, ty + 12, tx + 9, ty + 17, teal, 1.5)
        view.stroke(tx + 16, ty + 15, tx + 23, ty + 20, teal, 1.5)
        view.shape(tx + 6, ty + 14, 7, 5, teal, 2.5)
        view.shape(tx + 19, ty + 17, 7, 5, teal, 2.5)
        view.shape(tx + 13, ty + 22, 6, 6, teal, 3)
    return True
