# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``qa_plus_menu_shapes.blank_hits``, the + menu suites' check that every tile it offers shows something: a whole
tile needs its glyph in its leading icon area and its title. No Blender.

Review 7 of 556aedb8eaa: a group tile whose glyph was never drawn still passed, its trailing chevron's strokes
counting as the glyph. The icon area is the layout's columns before the title (``chat_add_layout.TITLE_X``), mirrored
with the tile in a right-to-left draw.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import qa_plus_menu_shapes as shapes  # noqa: E402

GROUND = (0.165, 0.165, 0.165, 1)
TEAL, MUTED, SOFT = (0.2, 0.7, 0.6, 1), (0.6, 0.6, 0.6, 1), (0.2, 0.35, 0.33, 1)
WIDTH = 200   # The tile, and in the mirrored case the draw's width.
TILE = (0, 0, WIDTH, 48)


class Draw:
    def __init__(self, box):
        self.box, self.inked = box, True

    def shown(self):
        return True


def flip(box, mirrored):
    """A frame-buffer box (x, y, w, h) as a mirrored draw puts it."""
    return (WIDTH - box[0] - box[2],) + tuple(box[1:]) if mirrored else box


def frame(mirrored, glyph=True, chevron=True, title=True, backing=False, inset=False):
    """One group tile's shapes and text draws: glyph (over a 32 px backing, with ``backing``) at the leading edge,
    chevron at the trailing one."""
    items = []
    if backing:
        items.append(("shape", flip((4, 8, 32, 32), mirrored), SOFT, 8, None))
    if inset:   # Review 9: a 28 x 28 backing inset in the slot, nothing on it.
        items.append(("shape", flip((6, 10, 28, 28), mirrored), TEAL, 6, None))
    if glyph:   # Its marks: a head and shoulders.
        items += [("shape", flip((15, 25, 10, 10), mirrored), TEAL, 5, None),
                  ("shape", flip((11, 13, 18, 7), mirrored), TEAL, 3, None)]
    if chevron:
        x = WIDTH - 10 if not mirrored else 10
        step = 3 if not mirrored else -3
        items += [("stroke", (x - step / 3, 27, x + step * 2 / 3, 24, 1.2), MUTED, 0, None),
                  ("stroke", (x + step * 2 / 3, 24, x - step / 3, 21, 1.2), MUTED, 0, None)]
    left = flip((42, 18, 90, 12), mirrored)
    draws = [Draw((left[0], left[1], left[0] + left[2], left[1] + left[3]))] if title else []
    return items, draws


class BlankHitsTests(unittest.TestCase):
    def blank(self, mirrored, **parts):
        items, draws = frame(mirrored, **parts)

        def to_fb(_matrix, _viewport, x, y):
            return (WIDTH - x if mirrored else x), y
        with mock.patch.object(shapes, "_framebuffer", to_fb):
            return shapes.blank_hits([(TILE, "group", "g")], items, GROUND, draws, tiles=[TILE])

    def test_a_whole_tile_with_its_glyph_and_title_shows(self):
        for mirrored in (False, True):
            with self.subTest(mirrored=mirrored):
                self.assertEqual(self.blank(mirrored), [])

    def test_a_group_tile_without_its_glyph_fails_though_its_chevron_draws(self):
        for mirrored in (False, True):
            with self.subTest(mirrored=mirrored):
                found = self.blank(mirrored, glyph=False)
                self.assertEqual(len(found), 1)
                self.assertEqual(found[0][3], {"shape": False, "glyph": True})

    def test_a_backing_without_its_glyph_fails(self):
        # Review 8: Base meshes' glyph without its head and shoulders keeps its 32 px backing, seen in the icon area.
        for mirrored in (False, True):
            with self.subTest(mirrored=mirrored):
                self.assertEqual(self.blank(mirrored, backing=True), [])
                found = self.blank(mirrored, backing=True, glyph=False)
                self.assertEqual(len(found), 1)
                self.assertFalse(found[0][3]["shape"])

    def test_an_inset_backing_alone_fails(self):
        for mirrored in (False, True):
            with self.subTest(mirrored=mirrored):
                found = self.blank(mirrored, glyph=False, inset=True)
                self.assertEqual(len(found), 1)
                self.assertFalse(found[0][3]["shape"])

    def test_a_tile_without_its_title_fails(self):
        self.assertEqual(len(self.blank(False, title=False)), 1)


if __name__ == "__main__":
    unittest.main()
