# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the engine export puts on screen before anyone uses it: its + menu row's words and glyph. No Blender
dependency, and nothing else imported, so Angelo's start-up and the + menu load only this; the export, its card and
the read-back load on first use (doc/angelo/engine_export.rst).
"""

from .ui_text import n_

GLYPH = "engine_export"
MENU_TITLE = n_("Export for a Game Engine")   # A menu entry: Title Case, as Blender labels its controls.
MENU_WHY = n_("Export FBX, glTF or a procedural motion player for Unity, Unreal, Godot or Roblox Studio")


def draw_glyph(view, x, y, size, color):
    """A crate with an arrow leaving it to the right: the + menu tile's and the card's mark (y up)."""
    s = size / 32
    for (ax, ay), (bx, by) in (((6, 9), (18, 9)), ((18, 9), (18, 21)), ((18, 21), (6, 21)), ((6, 21), (6, 9)),
                               ((6, 21), (10, 25)), ((18, 21), (22, 25)), ((10, 25), (22, 25)), ((22, 25), (22, 17))):
        view.stroke(x + ax * s, y + ay * s, x + bx * s, y + by * s, color, 1.6 * s)
    view.stroke(x + 14 * s, y + 13 * s, x + 27 * s, y + 13 * s, color, 1.8 * s)
    for dy in (4, -4):
        view.stroke(x + 27 * s, y + 13 * s, x + 23 * s, y + (13 + dy) * s, color, 1.8 * s)
