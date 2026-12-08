# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rig from Markers' mesh helpers (``rig_auto_body``), no Blender:

* ``parts`` finds loose parts in time that grows with the mesh, not its length: a long tube with its vertices in
  random order (the fingers re-read of 2ec410c9e0b, N1: 160k vertices took 24 s).
* ``bone_pieces`` keeps every loose part of a voxel stand-in that a deform bone passes through and drops the specks
  none does (its S-D: keeping only the largest part dropped separate bone-bearing parts, a floating hand or a
  separate head, whose vertices then took weights from the wrong surface).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import rig_auto_body  # noqa: E402
import machine_clock  # noqa: E402
import rig_auto_shapes  # noqa: E402


def _shuffled(vertices, triangles, seed=0):
    order = np.random.default_rng(seed).permutation(len(vertices))
    inverse = np.empty_like(order)
    inverse[order] = np.arange(len(order))
    return vertices[order], inverse[triangles]


class Parts(unittest.TestCase):
    def test_a_long_tube_in_random_order_is_one_part_quickly(self):
        vertices, triangles = rig_auto_shapes.tube([0, 0, 0], [0, 0, 100.0], 1.0, 1.0, sides=16, rings=10000)
        vertices, triangles = _shuffled(vertices, triangles)
        window = machine_clock.start(self)
        pieces = rig_auto_body.parts(vertices, triangles)
        window.assert_within(3.0, "160k shuffled vertices split into parts")
        self.assertEqual(len(pieces), 1)
        self.assertEqual(len(pieces[0]), len(vertices))

    def test_separate_pieces_stay_separate(self):
        a = rig_auto_shapes.tube([0, 0, 0], [0, 0, 1], 0.1, 0.1)
        b = rig_auto_shapes.tube([1, 0, 0], [1, 0, 1], 0.1, 0.1)
        vertices = np.concatenate([a[0], b[0]])
        triangles = np.concatenate([a[1], b[1] + len(a[0])])
        vertices, triangles = _shuffled(vertices, triangles, seed=3)
        self.assertEqual(sorted(len(p) for p in rig_auto_body.parts(vertices, triangles)), [len(a[0]), len(b[0])])


class BonePieces(unittest.TestCase):
    def test_bone_bearing_pieces_are_kept_and_specks_dropped(self):
        body = rig_auto_shapes.tube([0, 0, 0], [0, 0, 1.0], 0.2, 0.2)
        hand = rig_auto_shapes.tube([0.6, 0, 0.5], [0.9, 0, 0.5], 0.05, 0.05)   # Apart from the body.
        speck = rig_auto_shapes.ellipsoid([0.0, 0.4, 1.2], [0.01, 0.01, 0.01], n=4)
        pieces = (body, hand, speck)
        vertices = np.concatenate([p[0] for p in pieces])
        offsets = np.cumsum([0] + [len(p[0]) for p in pieces])
        triangles = np.concatenate([p[1] + o for p, o in zip(pieces, offsets)])
        bones = [((0, 0, 0.1), (0, 0, 0.9)), ((0.55, 0, 0.5), (0.95, 0, 0.5))]
        keep = rig_auto_body.bone_pieces(vertices, triangles, bones)
        self.assertTrue(keep[offsets[0]:offsets[1]].all())
        self.assertTrue(keep[offsets[1]:offsets[2]].all())
        self.assertFalse(keep[offsets[2]:].any())

    def test_the_largest_piece_is_kept_even_without_a_bone(self):
        body = rig_auto_shapes.tube([0, 0, 0], [0, 0, 1.0], 0.2, 0.2)
        keep = rig_auto_body.bone_pieces(body[0], body[1], [((5, 5, 5), (6, 6, 6))])
        self.assertTrue(keep.all())


if __name__ == "__main__":
    unittest.main()
