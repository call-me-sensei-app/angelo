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
from types import SimpleNamespace

import numpy as np

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import rig_auto_body, rig_auto_foot, rig_auto_weights  # noqa: E402
import machine_clock  # noqa: E402
import rig_auto_shapes  # noqa: E402


def _shuffled(vertices, triangles, seed=0):
    order = np.random.default_rng(seed).permutation(len(vertices))
    inverse = np.empty_like(order)
    inverse[order] = np.arange(len(order))
    return vertices[order], inverse[triangles]


class Bends(unittest.TestCase):
    def test_toe_axis_follows_the_forefoot_past_a_long_big_toe(self):
        for sign in (-1, 1):
            ankle = np.array([0., 0., .08])
            ball = np.array([sign * .03, -.12, .024])
            # The long big toe is medial. The centre of the toes is on the
            # forefoot's own line, 60 mm in front of the ball.
            depth = np.linspace(.002, .06, 20)
            centre = np.column_stack((ball[0] + sign * depth / 4, ball[1] - depth, depth * 0 + .014))
            foot = np.vstack((centre, [[0., -.21, .012]] * 12))
            tip = rig_auto_foot.toe_endpoint(foot, ankle, ball, -.21)
            np.testing.assert_allclose(tip, centre[-1], atol=.002)
            self.assertTrue(np.isfinite(rig_auto_foot.toe_endpoint(foot[-2:], ankle, ball, -.21)).all())

    def test_arch_loses_toe_influence_without_disturbing_the_shin(self):
        foot, toe = "DEF-foot.L", "DEF-toe.L"
        bones = {foot: SimpleNamespace(head_local=(0., 0., .08)),
                 toe: SimpleNamespace(head_local=(0., -.13, .02), tail_local=(0., -.18, .01))}
        pts = np.array([[0., -.03, .0], [.015, -.13, .02], [0., -.17, .01]])
        weights = [{foot: .83, toe: .07, "shin": .1}, {foot: .85, toe: .15}, {foot: .95, toe: .05}]
        dirty = set()
        rig_auto_foot.blend_forefoot(pts, np.eye(4), bones, bones.keys(), weights, dirty)
        self.assertNotIn(toe, weights[0])
        self.assertAlmostEqual(weights[0][foot], .9)
        self.assertEqual(weights[0]["shin"], .1)
        self.assertAlmostEqual(weights[1][toe], .5)
        self.assertAlmostEqual(weights[2][toe], 1.)
        self.assertEqual(dirty, {0, 1, 2})

    def test_thickness_spreads_the_bend_without_reaching_the_arch_or_tip(self):
        foot, toe = "DEF-foot.R", "DEF-toe.R"
        bones = {foot: SimpleNamespace(head_local=(0., 0., .08)),
                 toe: SimpleNamespace(head_local=(0., -.16, .03), tail_local=(0., -.22, .03))}

        def band(depth):
            coords = [(x, -.16, .03 + z) for x in np.linspace(-.02, .02, 7) for z in (-depth, depth)]
            coords.extend([(0., y, .03) for y in (-.12, -.15, -.16, -.17, -.21)])
            weights = [{foot: 1.} for _ in coords]
            # Another surface passes right through this band.
            coords.extend([(0., -.16, z) for z in np.linspace(-.09, .09, 15)])
            weights.extend([{"other": 1.} for _ in range(15)])
            rig_auto_foot.blend_forefoot(np.array(coords), np.eye(4), bones, bones.keys(), weights, set())
            self.assertTrue(all(d == {"other": 1.} for d in weights[-15:]))
            return [d.get(toe, 0.) for d in weights[-20:-15]]

        thin, thick = band(.01), band(.03)
        self.assertLess(thin[1], thick[1])
        self.assertGreater(thin[3], thick[3])
        for profile in (thin, thick):
            np.testing.assert_allclose(profile[::2], [0., .5, 1.])

    def test_shared_toe_weights_follow_the_foot_on_rotated_scaled_rigs(self):
        foot, toe = "DEF-foot.R", "DEF-toe.R"
        bones = {foot: SimpleNamespace(head_local=(0., 0., 0.06)),
                 toe: SimpleNamespace(head_local=(0., -0.12, 0.02), tail_local=(-0.02, -0.20, 0.02))}
        pts = np.array([(-0.05, -0.15, 0.), (0.05, -0.15, 0.02), (0., -0.12, 0.01),
                        (0., -0.04, 0.), (0., -0.17, 0.01)])
        for scale in (0.01, 1., 100.):
            into = np.eye(4)
            into[:3, :3] = scale * np.array([[0., 0., 1.], [-1., 0., 0.], [0., -1., 0.]])
            into[:3, 3] = (8., -2., 7.)
            weights = [{foot: 0.85, toe: 0.15}, {foot: 0.30, toe: 0.70}, {foot: 1.},
                       {foot: 1.}, {"DEF-hand.R": 1.}]
            dirty = set()
            rig_auto_foot.blend_forefoot(pts @ into[:3, :3].T + into[:3, 3], into,
                                         bones, bones.keys(), weights, dirty)
            self.assertEqual(dirty, {0, 1, 2})
            self.assertEqual([weights[i][toe] for i in (0, 1)], [1., 1.])
            self.assertTrue(0 < weights[2][toe] < 1)
            np.testing.assert_allclose([sum(w.values()) for w in weights], 1.)

    def test_shallow_hinge_keeps_depth_and_station_at_different_scales(self):
        for scale in (0.01, 1.0, 50.0):
            for x in (-0.4, 0.0, 0.6):
                base = np.array([2., -5., 3.])
                chord = scale * np.array([x, 0.1, -1.])
                side = np.array([1., 0., x])
                joint = base + 0.46 * chord + scale * (0.009 * side + [0., -0.021, 0.])
                pivot = rig_auto_body.bend_pivot(np.empty((0, 3)), base, base + chord, joint, 8)
                self.assertAlmostEqual(pivot[1], joint[1])
                self.assertAlmostEqual((pivot - base) @ side, 0.)
                self.assertAlmostEqual((pivot - joint) @ chord, 0.)

    def test_clear_side_bend_and_foreshortened_limb_keep_the_plane(self):
        for end, joint in (([0., 0., -1.], [.11, .02, -.42]), ([.03, 1., -.1], [.02, .55, -.04])):
            placed = np.array(joint)
            pivot = rig_auto_body.bend_pivot(np.empty((0, 3)), np.zeros(3), np.array(end), placed, 8)
            np.testing.assert_allclose(pivot, placed, atol=1e-10)

    def test_nearby_sides_of_a_crease_share_a_normalized_average(self):
        coords = np.array([(-0.01, 1., 0.), (0.01, 1., 0.), (4., 1., 0.)])
        mass = np.array([[0.3, 0.2], [0.1, 0.9], [1., 0.]])
        mixed = rig_auto_weights._spatial_average(coords, mass)
        np.testing.assert_allclose(mixed.sum(axis=1), 1.)
        np.testing.assert_allclose(mixed[:2, 0], 0.4 / 1.5, atol=0.005)
        np.testing.assert_allclose(mixed[2], [1., 0.])
        shifted = rig_auto_weights._spatial_average(coords + [18., 0., -22.], mass)
        np.testing.assert_allclose(mixed, shifted)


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
