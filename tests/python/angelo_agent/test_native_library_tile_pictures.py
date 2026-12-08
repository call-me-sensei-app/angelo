# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``library_pictures_qa.in_tile``, the Library suite's judgement that a tile shows its picture where its whole tile
lays it out, wherever that place keeps a visible pixel in the grid. No Blender.

Review 7 of 556aedb8eaa: a last row cut by the grid was judged by its picture's overlap with its hit, so a row showing
only its top pixel (its border, none of the inset picture) still demanded a picture, and a cut tile's picture moved
24 px up onto the row above's title still passed.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import library_pictures_qa as qa  # noqa: E402

TITLE_H = 22
WIDTH = 120
FULL = WIDTH + TITLE_H   # A tile: a square image well above its title.
GRID = (0, 100, 400, 300)   # Layout pixels: the grid's clip, bottom at y = 100.
TEXTURE = 1


def at(tile):
    return qa.expected(tile, TEXTURE, TITLE_H)[0]   # Not chosen: inset one pixel.


class InTileTests(unittest.TestCase):
    def setUp(self):
        qa.SIZES[TEXTURE] = (1.0, 64, 64)
        self.addCleanup(qa.SIZES.pop, TEXTURE, None)

    def test_a_whole_tile_needs_its_picture_where_it_is_laid_out(self):
        tile = (0, 200, WIDTH, FULL)
        self.assertTrue(qa.in_tile(at(tile), tile, FULL, GRID, TEXTURE, TITLE_H))
        moved = (at(tile)[0], at(tile)[1] + 24) + at(tile)[2:]
        self.assertFalse(qa.in_tile(moved, tile, FULL, GRID, TEXTURE, TITLE_H))
        self.assertFalse(qa.in_tile(None, tile, FULL, GRID, TEXTURE, TITLE_H))

    def test_a_row_showing_only_its_top_pixel_needs_no_picture_and_shows_none_elsewhere(self):
        hit = (0, GRID[1], WIDTH, 1)   # Its top pixel: the border, none of the inset picture.
        self.assertTrue(qa.in_tile(None, hit, FULL, GRID, TEXTURE, TITLE_H))
        place = at(qa.full_tile(hit, FULL, GRID))
        self.assertTrue(qa.in_tile(place, hit, FULL, GRID, TEXTURE, TITLE_H))   # Drawn where laid out, clipped away.
        moved = (place[0], place[1] + 24) + place[2:]   # Review 8: up 24 px, over the row above's title.
        self.assertFalse(qa.in_tile(moved, hit, FULL, GRID, TEXTURE, TITLE_H))

    def test_a_cut_row_showing_part_of_its_picture_needs_it_at_its_full_place(self):
        hit = (0, GRID[1], WIDTH, 40)   # The grid cut its lower part.
        whole = qa.full_tile(hit, FULL, GRID)
        self.assertEqual(whole, (0, GRID[1] + 40 - FULL, WIDTH, FULL))
        self.assertTrue(qa.in_tile(at(whole), hit, FULL, GRID, TEXTURE, TITLE_H))
        self.assertFalse(qa.in_tile(None, hit, FULL, GRID, TEXTURE, TITLE_H))
        up = (at(whole)[0], at(whole)[1] + 24) + at(whole)[2:]   # Onto the row above's title, still on its hit.
        self.assertFalse(qa.in_tile(up, hit, FULL, GRID, TEXTURE, TITLE_H))

    def test_a_row_cut_at_the_top_keeps_its_bottom(self):
        top = GRID[1] + GRID[3]
        hit = (0, top - 30, WIDTH, 30)
        self.assertEqual(qa.full_tile(hit, FULL, GRID), (0, top - 30, WIDTH, FULL))

    def test_every_submission_is_judged_not_the_last_alone(self):
        # Review 9: the picture drawn 24 px too high (over the row above's title), then again where it belongs.
        tile = (0, 200, WIDTH, FULL)
        wrong = (at(tile)[0], at(tile)[1] + 24) + at(tile)[2:]
        self.assertTrue(qa.in_tile([at(tile)], tile, FULL, GRID, TEXTURE, TITLE_H))
        self.assertFalse(qa.in_tile([wrong, at(tile)], tile, FULL, GRID, TEXTURE, TITLE_H))
        self.assertFalse(qa.in_tile([], tile, FULL, GRID, TEXTURE, TITLE_H))

    def test_an_unknown_size_is_never_accepted(self):
        qa.SIZES.pop(TEXTURE)
        tile = (0, 200, WIDTH, FULL)
        self.assertFalse(qa.in_tile((0, 0, 1, 1), tile, FULL, GRID, TEXTURE, TITLE_H))


if __name__ == "__main__":
    unittest.main()
