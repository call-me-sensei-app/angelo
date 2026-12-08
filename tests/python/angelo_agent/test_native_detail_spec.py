# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit's pure contract (``detail_spec``) without Blender: the catenary against its closed form (a cosh
curve through both ends with the asked sag, for small to very deep sags), the parabola it becomes as the sag goes to
0, parameters with their defaults and refusals, automatic sizes that scale with the input (never fixed metres), the
quadtree's panel estimate, the FACING choice, and the polyline measures the receipt uses.
Contract: doc/angelo/detail_kit.rst.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import math
import sys
import unittest
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import detail_spec as spec  # noqa: E402


class CatenaryTests(unittest.TestCase):
    RATIOS = (1e-4, 1e-3, 0.01, 0.05, 0.1, 0.3, 1.0, 3.0, 10.0)

    def test_the_shape_parameter_solves_the_sag_equation(self):
        for ratio in self.RATIOS:
            k = float(spec.catenary_k(ratio))
            self.assertAlmostEqual(math.sinh(k / 2) ** 2 / k / ratio, 1.0, delta=3e-4, msg=ratio)

    def test_the_drop_is_a_cosh_curve_with_the_asked_sag(self):
        t = np.linspace(0.0, 1.0, 101)
        for ratio in self.RATIOS[2:]:
            k = float(spec.catenary_k(ratio))
            exact = (math.cosh(k) - np.cosh((2 * t - 1) * k)) / (math.cosh(k) - 1.0)
            self.assertLess(float(np.abs(spec.catenary_drop(t, ratio) - exact).max()), 1e-9, ratio)
            self.assertAlmostEqual(float(spec.catenary_drop(0.5, ratio)), 1.0, places=12)
            self.assertAlmostEqual(float(spec.catenary_drop(0.0, ratio)), 0.0, places=12)

    def test_a_small_sag_is_a_parabola(self):
        t = np.linspace(0.0, 1.0, 51)
        self.assertLess(float(np.abs(spec.catenary_drop(t, 1e-4) - 4 * t * (1 - t)).max()), 1e-6)

    def test_points_hang_along_gravity_and_measure_back(self):
        points = spec.cable_points((0, 0, 3), (10, 0, 3), 0.1, 65)
        self.assertAlmostEqual(spec.mid_span_drop(points), 1.0, places=6)
        self.assertTrue(np.allclose(points[[0, -1]], [[0, 0, 3], [10, 0, 3]]))
        self.assertGreater(spec.polyline_length(points), 10.0)
        tilted = spec.cable_points((0, 0, 0), (10, 0, 5), 0.2, 33)
        self.assertAlmostEqual(spec.mid_span_drop(tilted), 0.2 * math.hypot(10, 5), places=6)


class PanelTests(unittest.TestCase):
    def test_defaults_fill_and_refusals_say_the_fix(self):
        checked = spec.check_panels({})
        self.assertEqual(checked["faces"], "ALL")
        self.assertEqual(checked["direction"], [0.0, 0.0, 1.0])
        for bad, words in (({"faces": "TOP"}, "faces is one of"), ({"angle": 200}, "angle is from"),
                           ({"raise_chance": 0.8, "recess_chance": 0.5}, "add up to at most 1"),
                           ({"greeble_size": [0.6, 0.2]}, "greeble_size"), ({"direction": [0, 0, 0]}, "zero"),
                           ({"faces": "ATTRIBUTE"}, "needs the attribute"), ({"seed": 1.5}, "whole number"),
                           ({"colour": 1}, "unknown parameter")):
            with self.assertRaises(spec.DetailError) as raised:
                spec.check_panels(bad)
            self.assertIn(words, str(raised.exception))
            self.assertEqual(raised.exception.code, "VALIDATION")

    def test_automatic_sizes_scale_with_the_faces(self):
        small = spec.resolve_panels(spec.check_panels({}), 4.0)
        large = spec.resolve_panels(spec.check_panels({}), 400.0)
        for key in ("panel_size", "gap", "depth"):
            self.assertAlmostEqual(large[key] / small[key], 10.0, places=9, msg=key)
        self.assertAlmostEqual(small["panel_size"], 2.0 / spec.AUTO_PANELS_ACROSS)

    def test_a_gap_that_leaves_no_panel_is_refused(self):
        with self.assertRaises(spec.DetailError):
            spec.resolve_panels(spec.check_panels({"panel_size": 1.0, "gap": 0.5}), 4.0)

    def test_the_estimate_follows_the_quadtree(self):
        self.assertEqual(spec.estimate_panels([16.0], 1.0), 16)
        self.assertEqual(spec.estimate_panels([16.0], 0.5), 64)
        self.assertEqual(spec.estimate_panels([0.5, 0.5], 1.0), 2)
        self.assertEqual(spec.estimate_panels([1e9], 1e-3), 4 ** spec.MAX_LEVELS)

    def test_the_estimate_counts_corners_and_variation(self):
        # A k-cornered face splits into k quads first (Subdivide Mesh), four each after that.
        # A 16 m2 triangle: 3 quads of 5.3, 12 of 1.3 (still over 1), 48 of 0.33.
        self.assertEqual(spec.estimate_panels([16.0], 1.0, corners=[3]), 48)
        self.assertEqual(spec.estimate_panels([1e9], 1e-3, corners=[512]), 512 * 4 ** (spec.MAX_LEVELS - 1))
        self.assertEqual(spec.estimate_panels([1e9], 1e-3, corners=[3]), 3 * 4 ** (spec.MAX_LEVELS - 1))
        # Variation lowers a face's threshold to 4^-variation of the square: never fewer panels estimated.
        self.assertGreaterEqual(spec.estimate_panels([15.0], 1.0, variation=1.0), spec.estimate_panels([15.0], 1.0))
        self.assertEqual(spec.estimate_panels([1.5], 1.0, variation=1.0), 16)   # 0.25 at both levels.

    def test_long_quads_become_strips(self):
        self.assertEqual(spec.strips([10.0, 1.0, 1.5, 10.0, 1e6], [1.0, 10.0, 1.0, 1.0, 1.0], [4, 4, 4, 3, 4]).tolist(),
                         [10, 10, 1, 1, spec.MAX_STRIPS])

    def test_quads_are_cut_along_their_own_edges(self):
        """quad_shape, strip_quads and quadtree_panels, as the node sorts, cuts and splits faces: a long rectangle from
        any starting corner and in either winding as before (equal strips, the old estimate's counts); a tapered
        quad's strips with their own areas and unequal children counted from their geometry; concave and degenerate
        quads bent (triangulated), never cut; the count stops at the limit."""
        def quads(*rings):
            points = np.array([[ring[k] for ring in rings] for k in range(4)], dtype=np.float64)
            return points, spec.quad_shape([4] * len(rings), points)

        def panels(points, shape, size):
            _owner, pieces = spec.strip_quads(points, shape["strips"], shape["along"])
            return int(spec.quadtree_panels([pieces], size)[0].sum()), pieces
        rect = [(0, 0, 0), (4, 0, 0), (4, 1, 0), (0, 1, 0)]
        for start in range(4):
            for order in (rect, rect[::-1]):
                ring = order[start:] + order[:start]
                points, shape = quads(ring)
                self.assertEqual((bool(shape["bent"][0]), int(shape["strips"][0])), (False, 4), ring)
                made, pieces = panels(points, shape, 0.5)
                self.assertTrue(np.allclose(spec.polygon_area(pieces), 1.0), ring)
                self.assertEqual(made, spec.estimate_panels([1.0] * 4, 0.5), ring)   # 16, as before.
        taper = [(0, 0, 0), (4, 0, 0), (4, 1.5, 0), (0, 0.5, 0)]
        for ring in (taper, taper[::-1], taper[2:] + taper[:2]):
            points, shape = quads(ring)
            self.assertEqual(int(shape["strips"][0]), 4)
            made, pieces = panels(points, shape, 1.0)
            self.assertEqual(sorted(np.round(spec.polygon_area(pieces), 9).tolist()), [0.625, 0.875, 1.125, 1.375])
            self.assertEqual(made, 10, ring)   # Each strip over 1 m2 splits: 2 x 4 + 2 x 1.
            # At 0.59 m the widest strip's children are 0.359 m2, over the 0.348 m2 threshold: 22, not the 16 an
            # equal split predicts (Codex round 3).
            self.assertEqual(panels(points, shape, 0.59)[0], 22, ring)
        points, shape = quads([(0, 0, 0), (8, 0, 0), (6, 0.025, 0), (0, 1, 0)],   # Concave at (6, 0.025).
                              [(0, 0, 0), (4, 0, 0), (4, 0, 0), (0, 1, 0)],       # A zero-length edge.
                              [(0, 0, 0), (2, 0, 0), (4, 0, 0), (0, 1.5, 0)])     # A straight corner.
        self.assertEqual(shape["bent"].tolist(), [True, True, True])
        self.assertEqual(shape["strips"].tolist(), [1, 1, 1])
        self.assertIsNone(spec.quadtree_panels([np.array([rect] * 8)], 1e-3, limit=1000))   # Stops at the limit.
        mirrored = [(-x, y, z) for x, y, z in rect]   # A mirrored object's corners: the winding turns, nothing bends.
        self.assertEqual((bool(quads(mirrored)[1]["bent"][0]), int(quads(mirrored)[1]["strips"][0])), (False, 4))

    def test_a_size_exactly_at_a_threshold_ignores_float_noise(self):
        """A 2:1 quad, a 2.5:1 quad and a face the panel size's square at Variation 0 count the same a hair either
        side, as float32 noise from a transform or Apply leaves them (the node uses the same SIZE_SLACK)."""
        for noise in (-3e-7, 0.0, 3e-7):
            k = 1.0 + noise
            self.assertEqual(spec.strips([2.0 * k, 2.5 * k], [1.0, 1.0], [4, 4]).tolist(), [2, 3])
            self.assertEqual(spec.estimate_panels([0.25 * k, 1.0 * k], 0.5), 1 + 4)

    def test_every_refusal_has_a_reason_for_the_card(self):
        for bad in ({"faces": "SOME"}, {"angle": 200}, {"gap": "x"}, {"colour": 1}):
            with self.assertRaises(spec.DetailError) as raised:
                spec.check_panels(bad)
            self.assertTrue(raised.exception.details.get("reason"), bad)
        with self.assertRaises(spec.DetailError) as raised:
            spec.check_cables({}, spec.MAX_ANCHORS + 1)
        self.assertEqual(raised.exception.details["reason"], "anchor_count")

    def test_facing_is_within_the_angle(self):
        normals = [(0, 0, 1), (0, math.sin(math.radians(20)), math.cos(math.radians(20))), (1, 0, 0), (0, 0, -1)]
        self.assertEqual(spec.facing(normals, (0, 0, 1), 30).tolist(), [True, True, False, False])
        self.assertEqual(spec.facing(normals, (0, 0, 1), 10).tolist(), [True, False, False, False])


class CableTests(unittest.TestCase):
    def test_anchor_counts_and_style_rules(self):
        for anchors in (0, 1, spec.MAX_ANCHORS + 1):
            with self.assertRaises(spec.DetailError):
                spec.check_cables({}, anchors)
        with self.assertRaises(spec.DetailError):
            spec.check_cables({"style": "PIPE", "rest": "DRAPE"}, 2)
        with self.assertRaises(spec.DetailError):
            spec.check_cables({"route": "BRIDGE"}, 2)
        self.assertEqual(spec.check_cables({"style": "PIPE", "route": "BRIDGE"}, 3)["route"], "BRIDGE")

    def test_automatic_radius_spread_and_rise_follow_the_spans(self):
        near = spec.resolve_cables(spec.check_cables({"count": 4, "style": "PIPE", "route": "BRIDGE"}, 2),
                                   [(0, 0, 0), (1, 0, 0)])
        far = spec.resolve_cables(spec.check_cables({"count": 4, "style": "PIPE", "route": "BRIDGE"}, 2),
                                  [(0, 0, 0), (100, 0, 0)])
        for key in ("radius", "spread", "bend_radius", "rise"):
            self.assertAlmostEqual(far[key] / near[key], 100.0, places=9, msg=key)
        one = spec.resolve_cables(spec.check_cables({}, 2), [(0, 0, 0), (1, 0, 0)])
        self.assertEqual(one["spread"], 0.0)

    def test_the_work_counts_every_face_and_coupling(self):
        cables = spec.resolve_cables(spec.check_cables({"count": 3, "resolution": 10}, 3), [(0, 0, 0), (5, 0, 0),
                                                                                             (5, 5, 0)])
        self.assertEqual(spec.cable_work(cables, [(0, 0, 0), (5, 0, 0), (5, 5, 0)]),
                         (2 * 3 * 11 * spec.CABLE_SIDES, 0))
        pipes = spec.resolve_cables(spec.check_cables({"style": "PIPE", "count": 2, "radius": 0.1,
                                                       "coupling_spacing": 1.0}, 2), [(0, 0, 0), (10, 0, 0)])
        faces, couplings = spec.cable_work(pipes, [(0, 0, 0), (10, 0, 0)])
        self.assertEqual(couplings, 2 * 11)
        self.assertEqual(faces, 2 * (4 + 2 * spec.FILLET_POINTS + 1) * spec.CABLE_SIDES + 22 * spec.RING_FACES)
        bridge = dict(pipes, route="BRIDGE", rise=2.0)
        self.assertEqual(spec.cable_work(bridge, [(0, 0, 0), (10, 0, 1)])[1], 2 * (int(10.05 + 6.0) + 1))

    def test_couplings_closer_than_two_radii_are_refused(self):
        with self.assertRaises(spec.DetailError) as raised:
            spec.resolve_cables(spec.check_cables({"style": "PIPE", "radius": 0.5, "coupling_spacing": 0.001}, 2),
                                [(0, 0, 0), (100, 0, 0)])
        self.assertEqual(raised.exception.details["reason"], "couplings_too_close")

    def test_two_anchors_at_one_place_are_refused(self):
        with self.assertRaises(spec.DetailError) as raised:
            spec.resolve_cables(spec.check_cables({}, 2), [(1, 2, 3), (1, 2, 3)])
        self.assertIn("same place", str(raised.exception))


if __name__ == "__main__":
    unittest.main()
