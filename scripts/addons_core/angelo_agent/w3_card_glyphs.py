# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Vector 32 px + menu and card header glyphs for v2.3.0–v3.0.0 Angelo cards.

Kept separate from ``chat_add_menu`` so that module stays well under the 500-line limit. Pure
drawing primitives only (no Blender, no interface text).
"""

import math

from . import ui_tokens

_GLYPHS = frozenset({
    "anime_style", "hand_grab", "shape_keys", "stylized_hair", "cloth_refit",
    "helpers", "pixel_art", "layers",
    "garment_studio", "char_precision", "char_conform", "rig_transfer", "takes", "light_mixer",
    "animator_pack", "volume_array", "shelves_migrator",
    "blockout_video", "pbr_paint", "image_to_pbr", "char_studio", "fracture_damage", "openpbr_fx", "mograph_fields", "pro_scene", "skin_voxel",
    "v27_physics", "v27_char", "v30_fluids", "v30_pipeline", "jewelry_studio",
})


class ScaledView:
    """Scales 32-unit glyph drawing calls to ``size`` at ``(tx, ty)``, optionally omitting the 32x32 base tile."""

    __slots__ = ("_view", "_tx", "_ty", "_k", "_skip_tile")

    def __init__(self, view, tx, ty, size=32, tile=True):
        self._view, self._tx, self._ty, self._k = view, tx, ty, size / 32.0
        self._skip_tile = not tile

    def shape(self, x, y, w, h, color, r=0):
        if self._skip_tile and x == 0 and y == 0 and w == 32 and h == 32:
            self._skip_tile = False
            return
        k = self._k
        self._view.shape(self._tx + x * k, self._ty + y * k, w * k, h * k, color, r * k)

    def stroke(self, x0, y0, x1, y1, color=None, thickness=1.2):
        k = self._k
        self._view.stroke(
            self._tx + x0 * k, self._ty + y0 * k, self._tx + x1 * k, self._ty + y1 * k,
            color, thickness * k,
        )

    def icon(self, name, x, y, color=None):
        k = self._k
        self._view.icon(name, self._tx + x * k, self._ty + y * k, color)

    def __getattr__(self, name):
        return getattr(self._view, name)


def draw_tile(view, glyph, tx, ty, size=32, tile=True):
    """Draw the glyph scaled to ``size`` at ``(tx, ty)``; return True if handled, else False."""
    if glyph not in _GLYPHS:
        return False
    from .chat_add_menu import opening
    k = size / 32.0
    teal = ui_tokens.TEAL
    cut = opening() if tile else ui_tokens.over(ui_tokens.TEAL_SOFT, ui_tokens.CARD)

    def sh(x, y, w, h, col, r=0):
        view.shape(tx + x * k, ty + y * k, w * k, h * k, col, r * k)

    def st(x0, y0, x1, y1, col, w):
        view.stroke(tx + x0 * k, ty + y0 * k, tx + x1 * k, ty + y1 * k, col, w * k)

    if tile:
        view.shape(tx, ty, size, size, ui_tokens.TEAL_SOFT, 8 * k)
    if glyph == "anime_style":   # Cel-shaded sphere crescent beside a four-point sparkle.
        sh(6, 6, 15, 15, teal, 7.5)
        sh(10.5, 9.5, 9, 9, cut, 4.5)
        for dx, dy in ((0, 5), (5, 0), (0, -5), (-5, 0)):
            st(23, 23, 23 + dx, 23 + dy, teal, 1.8)
    elif glyph == "hand_grab":   # Curved fingers gripping a circular prop.
        sh(11, 11, 10, 10, teal, 5)
        sh(13.4, 13.4, 5.2, 5.2, cut, 2.6)
        for step in range(8):
            a0 = math.pi * (-0.35 + 1.05 * step / 8)
            a1 = math.pi * (-0.35 + 1.05 * (step + 1) / 8)
            st(16 + 9.5 * math.cos(a0), 16 + 9.5 * math.sin(a0),
               16 + 9.5 * math.cos(a1), 16 + 9.5 * math.sin(a1), teal, 2.0)
        st(6.5, 14.5, 8.5, 8.5, teal, 2.0)
    elif glyph == "helpers":   # A wheel: a hub and eight choices around it, the top one chosen: Quick Helpers.
        sh(13.5, 13.5, 5, 5, teal, 2.5)
        for step in range(1, 8):
            angle = math.pi / 2 - step * math.tau / 8
            sh(14.5 + 9.5 * math.cos(angle), 14.5 + 9.5 * math.sin(angle), 3, 3, teal, 1.5)
        sh(11, 22.5, 10, 4.5, teal, 2.25)
    elif glyph == "pixel_art":   # A small sprite of square texels (a heart), rows from the bottom: Pixel Art.
        for row, cells in enumerate(("0001000", "0011100", "0111110", "1111111", "1111111", "0110110")):
            for column, cell in enumerate(cells):
                if cell == "1":
                    sh(5.5 + 3 * column, 7 + 3 * row, 2.6, 2.6, teal, 0)
    elif glyph == "layers":   # Three sheets stacked and offset, the top one solid: Animation layers.
        for index, (x, y) in enumerate(((6, 7), (9, 11), (12, 15))):
            sh(x, y, 14, 10, teal, 2.5)
            if index < 2:
                sh(x + 1.4, y + 1.4, 11.2, 7.2, cut, 1.6)
    elif glyph == "stylized_hair":   # Flowing curved hair lock ribbons with an angel-ring luster arc.
        for offset, width in ((0.0, 2.2), (5.5, 1.8), (10.5, 1.5)):
            pts = [
                (7 + offset, 25 - offset * 0.25),
                (10.5 + offset * 0.85, 18),
                (9.0 + offset * 0.8, 11.5),
                (12.5 + offset * 0.55, 6.5),
            ]
            for (x0, y0), (x1, y1) in zip(pts, pts[1:]):
                st(x0, y0, x1, y1, teal, width)
        st(7, 18.5, 23.5, 16.5, cut, 2.2)
    elif glyph == "cloth_refit":   # Tunic/garment torso silhouette with collar notch and sleeves: Clothing Refit.
        sh(10.5, 6.5, 11, 17, teal, 2.2)
        st(10.5, 21.5, 6.2, 16.0, teal, 2.4)
        st(21.5, 21.5, 25.8, 16.0, teal, 2.4)
        sh(13.5, 19.5, 5, 2.6, cut, 1.3)
    elif glyph == "garment_studio":   # Tailored 2D pattern panels joined by stitch ticks: Garment Studio.
        sh(6, 7, 8.5, 18, teal, 2.0)
        sh(17.5, 7, 8.5, 18, teal, 2.0)
        sh(8.4, 11, 3.6, 8, cut, 1.2)
        sh(20.0, 11, 3.6, 8, cut, 1.2)
        for y in (10.5, 16.0, 21.5):
            st(14.5, y, 17.5, y, teal, 1.5)
    elif glyph == "char_precision":   # Precision caliper reticle around a clean quad diamond: Character Precision.
        sh(6.5, 6.5, 19, 19, teal, 9.5)
        sh(8.7, 8.7, 14.6, 14.6, cut, 7.3)
        for a, b in (((16, 11), (21, 16)), ((21, 16), (16, 21)), ((16, 21), (11, 16)), ((11, 16), (16, 11))):
            st(a[0], a[1], b[0], b[1], teal, 1.6)
        for a, b in (((16, 5), (16, 8.5)), ((16, 23.5), (16, 27)), ((5, 16), (8.5, 16)), ((23.5, 16), (27, 16))):
            st(a[0], a[1], b[0], b[1], teal, 1.5)
    elif glyph == "char_conform":   # Conforming character bust inside corner target-fit frame: Character Conform.
        sh(12.2, 16.8, 7.6, 8.6, teal, 3.8)
        sh(14.0, 18.8, 4.0, 4.6, cut, 2.0)
        sh(9.5, 7.5, 13.0, 7.4, teal, 3.7)
        sh(11.7, 9.3, 8.6, 3.8, cut, 1.9)
        for a, b in (
            ((6.0, 22.0), (6.0, 26.0)), ((6.0, 26.0), (10.0, 26.0)),
            ((26.0, 22.0), (26.0, 26.0)), ((26.0, 26.0), (22.0, 26.0)),
            ((6.0, 10.0), (6.0, 6.0)), ((6.0, 6.0), (10.0, 6.0)),
            ((26.0, 10.0), (26.0, 6.0)), ((26.0, 6.0), (22.0, 6.0)),
        ):
            st(a[0], a[1], b[0], b[1], teal, 1.7)
        st(6.5, 25.5, 10.5, 22.5, teal, 1.4)
        st(25.5, 25.5, 21.5, 22.5, teal, 1.4)
    elif glyph == "rig_transfer":   # Donor skeleton with arms & joint dots transferring to target silhouette.
        # Left: donor rigged skeleton (x=7.0) with head, arms, spine, legs, and highlighted joint pivots.
        sh(5.2, 22.4, 3.6, 3.6, teal, 1.8)
        st(7.0, 22.0, 7.0, 13.0, teal, 1.8)
        st(3.8, 19.4, 10.2, 19.4, teal, 1.6)
        st(7.0, 13.0, 4.6, 6.4, teal, 1.7)
        st(7.0, 13.0, 9.4, 6.4, teal, 1.7)
        sh(6.1, 18.5, 1.8, 1.8, cut, 0.9)
        sh(6.1, 12.1, 1.8, 1.8, cut, 0.9)
        # Center: crisp directional transfer arrow (x=12.4..19.2).
        st(12.4, 16.0, 19.0, 16.0, teal, 1.8)
        st(16.6, 18.6, 19.2, 16.0, teal, 1.8)
        st(16.6, 13.4, 19.2, 16.0, teal, 1.8)
        # Right: target humanoid body silhouette (x=25.0) receiving rig.
        sh(23.0, 22.2, 4.0, 4.0, teal, 2.0)
        sh(22.2, 13.4, 5.6, 8.0, teal, 2.2)
        sh(23.4, 14.8, 3.2, 5.2, cut, 1.2)
        st(23.8, 13.4, 22.8, 6.4, teal, 1.9)
        st(26.2, 13.4, 27.2, 6.4, teal, 1.9)
    elif glyph == "takes":   # Clapperboard slate with segmented top clapper bar: Takes & Overrides.
        sh(6, 6, 20, 13.5, teal, 2.2)
        sh(8.5, 8.5, 15, 8.5, cut, 1.2)
        st(6.5, 22.0, 11.5, 22.8, teal, 2.6)
        st(13.5, 23.1, 18.5, 23.9, teal, 2.6)
        st(20.5, 24.2, 25.5, 25.0, teal, 2.6)
    elif glyph == "light_mixer":   # Three vertical exposure fader tracks with offset knobs: Light Mixer & Gobos.
        for x, knob_y in ((9, 20), (16, 12), (23, 18)):
            st(x, 6.5, x, 25.5, teal, 1.6)
            sh(x - 2.6, knob_y - 2.0, 5.2, 4.0, teal, 1.6)
    elif glyph == "animator_pack":   # Parabolic 3D motion-trail arc with keyframe knots: Animator Pack.
        arc = ((6.5, 10), (10.5, 18), (16, 23), (21.5, 18.5), (25.5, 11))
        for a, b in zip(arc, arc[1:]):
            st(a[0], a[1], b[0], b[1], teal, 1.8)
        for kx, ky in ((6.5, 10), (16, 23), (25.5, 11)):
            sh(kx - 2.4, ky - 2.4, 4.8, 4.8, teal, 2.4)
        ghost = ((8, 7), (16, 13.5), (24, 7.5))
        for a, b in zip(ghost, ghost[1:]):
            st(a[0], a[1], b[0], b[1], teal, 1.2)
    elif glyph == "volume_array":   # Merged SDF metaball pair above a parametric 3-instance array: Volume & Array.
        sh(6, 14, 11.5, 11.5, teal, 5.75)
        sh(14.5, 14, 11.5, 11.5, teal, 5.75)
        for x in (6.5, 13.5, 20.5):
            sh(x, 6.5, 5.0, 5.0, teal, 1.4)
    elif glyph == "shelves_migrator":   # Docked tool shelf tray with three pinned blocks and guide arrow: Shelves.
        sh(5.5, 6.5, 21, 4.8, teal, 2.0)
        for x in (6.5, 13.5, 20.5):
            sh(x, 13.5, 5.0, 5.0, teal, 1.4)
        st(8, 23.5, 23, 23.5, teal, 1.7)
        st(19.5, 26.5, 23.5, 23.5, teal, 1.7)
        st(19.5, 20.5, 23.5, 23.5, teal, 1.7)
    elif glyph == "blockout_video":   # Layered film frame stack representing multi-pass video guides.
        sh(5.5, 6.5, 16, 13, teal, 1.8)
        sh(8.0, 9.0, 11, 8, cut, 1.0)
        sh(10.5, 12.5, 16, 13, teal, 1.8)
        sh(13.0, 15.0, 11, 8, cut, 1.0)
    elif glyph == "pbr_paint":   # Diagonal brush stroke across stacked PBR layer cards.
        sh(6, 7, 18, 12, teal, 2.0)
        sh(8.5, 9.5, 13, 7, cut, 1.2)
        st(9, 23, 24, 13, teal, 2.2)
        sh(7, 21, 5, 5, teal, 2.5)
    elif glyph == "image_to_pbr":   # Photo frame on the left splitting into stacked PBR map channels on the right.
        sh(4.5, 8.5, 11.5, 15.0, teal, 2.0)
        sh(6.5, 10.5, 7.5, 11.0, cut, 1.0)
        st(7.5, 12.0, 10.2, 16.5, teal, 1.4)
        st(10.2, 16.5, 13.0, 13.5, teal, 1.4)
        sh(18.5, 17.5, 9.0, 7.5, teal, 1.6)
        sh(18.5, 7.5, 9.0, 7.5, teal, 1.6)
        sh(20.5, 9.5, 5.0, 3.5, cut, 0.8)
    elif glyph == "char_studio":   # Stylized humanoid figure with horizontal anthropometric caliper lines.
        sh(13.0, 21.5, 6.0, 6.0, teal, 3.0)
        st(16.0, 21.0, 16.0, 11.5, teal, 2.2)
        st(10.0, 18.0, 22.0, 18.0, teal, 1.8)
        st(16.0, 11.8, 12.2, 5.2, teal, 2.0)
        st(16.0, 11.8, 19.8, 5.2, teal, 2.0)
        st(6.5, 14.5, 25.5, 14.5, cut, 1.4)
    elif glyph == "fracture_damage":   # Chipped stone block split by a jagged diagonal fracture crack.
        sh(6.0, 6.0, 20.0, 20.0, teal, 2.4)
        st(7.0, 23.0, 14.0, 17.0, cut, 2.2)
        st(14.0, 17.0, 18.0, 13.5, cut, 2.2)
        st(18.0, 13.5, 25.0, 8.0, cut, 2.2)
        sh(21.5, 21.5, 5.0, 5.0, cut, 1.0)
    elif glyph == "openpbr_fx":   # Shader sphere with glossy specular ring and POM relief layers.
        sh(7, 7, 18, 18, teal, 9.0)
        sh(10.5, 10.5, 11, 11, cut, 5.5)
        sh(12.5, 17.5, 4, 4, teal, 2.0)
    elif glyph == "mograph_fields":   # Concentric falloff field ripple with 2x2 cloner dots.
        sh(6, 6, 20, 20, teal, 10.0)
        sh(9, 9, 14, 14, cut, 7.0)
        for dx, dy in ((11, 11), (17, 11), (11, 17), (17, 17)):
            sh(dx, dy, 3.6, 3.6, teal, 1.8)
    elif glyph == "pro_scene":   # Nested group frame enclosing a Bezier spline handle & primitive cube.
        sh(6, 6, 20, 20, teal, 3.0)
        sh(8.5, 8.5, 15, 15, cut, 2.0)
        st(10, 18, 22, 12, teal, 1.8)
        sh(10, 10, 5, 5, teal, 1.0)
    elif glyph == "skin_voxel":   # Voxel grid cage enclosing a diamond bone & weight gradient bar.
        sh(6, 6, 12, 12, teal, 2.0)
        sh(14, 14, 12, 12, teal, 2.0)
        st(8, 24, 24, 8, teal, 2.2)
    elif glyph == "v27_physics":   # Fractured block & falling force trajectory arcs.
        sh(6, 6, 9, 9, teal, 1.5)
        sh(17, 8, 9, 8, teal, 1.5)
        sh(10, 17, 11, 8, teal, 1.5)
        st(15, 6, 17, 16, cut, 1.6)
    elif glyph == "v27_char":   # Articulated creature spine & leg limb segments.
        st(6, 16, 26, 16, teal, 2.4)
        for lx in (10, 16, 22):
            st(lx, 16, lx - 2, 8, teal, 1.8)
            st(lx, 16, lx + 2, 24, teal, 1.8)
    elif glyph == "v30_fluids":   # Rising flame plume & fluid droplet contour.
        sh(9, 7, 14, 14, teal, 7.0)
        sh(12, 10, 8, 8, cut, 4.0)
        sh(12, 20, 8, 6, teal, 3.0)
    elif glyph == "v30_pipeline":   # Layered USD / Deep EXR stacked stage frames.
        for sy in (7, 13.5, 20):
            sh(6, sy, 20, 4.2, teal, 1.5)
    elif glyph == "jewelry_studio":   # Faceted brilliant diamond crown above a ring band.
        # Ring band arc (bottom)
        sh(8.5, 5.0, 15.0, 13.0, teal, 6.5)
        sh(11.3, 7.8, 9.4, 7.4, cut, 3.7)
        # Faceted diamond crown (top)
        st(10.0, 21.5, 13.0, 25.5, teal, 1.8)
        st(13.0, 25.5, 19.0, 25.5, teal, 1.8)
        st(19.0, 25.5, 22.0, 21.5, teal, 1.8)
        st(10.0, 21.5, 22.0, 21.5, teal, 1.5)
        st(10.0, 21.5, 16.0, 15.5, teal, 1.8)
        st(22.0, 21.5, 16.0, 15.5, teal, 1.8)
        st(14.0, 25.5, 16.0, 15.5, teal, 1.3)
        st(18.0, 25.5, 16.0, 15.5, teal, 1.3)
    else:   # shape_keys: three morph-slider tracks with offset knobs.
        for y, knob in ((9, 12), (16, 20), (23, 15)):
            st(6, y, knob - 2.6, y, teal, 1.5)
            st(knob + 2.6, y, 26, y, teal, 1.5)
            sh(knob - 2.4, y - 2.4, 4.8, 4.8, teal, 2.4)
    return True
