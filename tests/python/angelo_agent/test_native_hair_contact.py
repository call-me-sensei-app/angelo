# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Moving polygon queries, contact response and isolation of unrelated guides."""

import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

import numpy as np

with patch.object(sys, "path", [str(Path(__file__).resolve().parents[3] / "scripts/angelo"), *sys.path]):
    from hair_motion import contact, dynamics, swept


class SweptPolygons(unittest.TestCase):
    def setUp(self):
        self.face = np.array([[-1., -1., 0.], [1., -1., 0.], [1., 1., 0.], [-1., 1., 0.]])
        self.a, self.b = np.arange(8).reshape(2, 1, 4)

    def test_clear_endpoints_but_a_crossing_inside_the_step(self):
        start = np.vstack([self.face, self.face + [0., 0., .113]])
        end = np.vstack([self.face + [0., 0., .7], self.face - [0., 0., .187]])
        for key in [start, end]:
            self.assertIsNone(swept.advance(key, key, self.a, self.b, 1.e-8))
        for a, b in ((self.a, self.b), (self.b, self.a)):
            hits = swept.advance(start, end, a, b, 1.e-8)
            self.assertAlmostEqual(hits[2][0], .113, places=6)
            self.assertAlmostEqual(abs(hits[3][0, 2]), 1.)
            self.assertLess(hits[4][0], 0.)

    def test_sliding_and_common_motion(self):
        points = np.vstack([self.face, self.face + [0., 0., .1]])
        end = points + [0., .1, 2.]
        end[4:, 0] += 4.
        self.assertIsNone(swept.advance(points, end, self.a, self.b, .01))

    def test_coplanar_edge_hit_and_unequal_arrival_times(self):
        points = np.vstack([self.face, self.face + [-4., 0., 0.]])
        end = np.vstack([self.face, self.face + [4., 0., 0.]])
        result = swept.advance(points, end, self.a, self.b, 1.e-7)
        self.assertAlmostEqual(result[2][0], .25, places=6)
        # The second panel moves above the first before they could overlap.
        end[4:, 2] += 3.
        self.assertIsNone(swept.advance(points, end, self.a, self.b, 1.e-7))

    def test_moving_triangle_hits_only_on_an_edge(self):
        vertical = self.face[:, [2, 0, 1]] * [.5, .25, 2.]
        start = np.vstack([self.face + [0., 0., .1], vertical + [-3., 0., 0.]])
        end = start.copy()
        end[4:, 0] += 6.
        # Repeat the last corner for the triangular face.
        b = np.array([[4, 5, 6, 6]])
        hits = swept.advance(start, end, self.a, b, 1.e-7)
        self.assertAlmostEqual(hits[2][0], 1./3., places=6)


def ribbon(x, rows=8):
    vertices = [[x, y, z] for z in np.linspace(0, -.12, rows) for y in (-.012, .012)]
    section = dynamics.Section(np.array(vertices), np.repeat(np.arange(rows), 2))
    faces = [(i, i+1, i+3, i+2) for i in range(0, len(vertices)-2, 2)]
    return section, faces


class AngularContact(unittest.TestCase):
    def solve(self, positions, moves, fixed=(), modes=1, start=.6):
        sections, faces = zip(*(ribbon(x, 8+i) for i, x in enumerate(positions)))
        settings = [dict(pinned=.2, frequency_hz=3., drag_per_m=.4, damping_ratio=.3,
                         max_bend_deg=0. if i in fixed else 60.) for i in range(len(positions))]
        bundle = dynamics.Bundle([s.center for s in sections], settings)
        bends = np.zeros((6, len(positions), modes, 3))
        bends[1:4, :, :, 1] = np.asarray(moves)[:, None]
        original = bends.copy()
        config = dict(start_arc=start, release_ms=60, gap_mm=.12)
        surface, audit = contact.solve(bundle, bends, sections, faces, config, 24.)
        previous = None
        for bend in bends:
            turn = bundle.turns(bend)
            center = dynamics.deform(bundle.rest, turn)
            np.testing.assert_allclose(dynamics.length(np.diff(center, axis=1)),
                                       dynamics.length(np.diff(bundle.rest, axis=1)), atol=1.e-12)
            points = contact._positions(surface, center, turn)
            if previous is not None:
                self.assertFalse(contact.check_interval(surface, previous, points))
            previous = points
        return original, bends, audit

    def test_dynamic_neighbour_and_untouched_remote_lock(self):
        for modes in (1, 2):
            old, new, report = self.solve([-.007, .007, .5], [-.7, 0., .2], fixed=[1], modes=modes)
            self.assertTrue(report["projection"])
            self.assertEqual(report["excluded_rest_pairs"], [])
            self.assertGreater(new[1, 0, 0, 1], old[1, 0, 0, 1])
            np.testing.assert_array_equal(old[:, 1:], new[:, 1:])
            np.testing.assert_array_equal(new[0], 0.)
            self.assertLessEqual(np.abs(new).max(), np.deg2rad(60))
            np.testing.assert_array_equal(new, self.solve([-.007, .007, .5], [-.7, 0., .2],
                                                        fixed=[1], modes=modes)[1])

    def test_rest_layers_are_explicit_and_moving_pairs_share_the_load(self):
        old, new, report = self.solve([-.007, .007, .4, .4], [-.4, 0., 0., 0.], start=0.)
        self.assertEqual(report["excluded_rest_pairs"], [[2, 3]])
        self.assertTrue(report["projection"])
        self.assertGreater(new[1, 0, 0, 1], old[1, 0, 0, 1])
        self.assertLess(new[1, 1, 0, 1], 0.)
        np.testing.assert_array_equal(old[:, 2:], new[:, 2:])

    def test_body_retry_holds_motion_and_discards_a_stalled_trial(self):
        sections, faces = zip(ribbon(-.008), ribbon(.008), ribbon(.5))
        settings = dict(pinned=.2, frequency_hz=3., drag_per_m=.4, damping_ratio=.3, max_bend_deg=60.)
        bundle = dynamics.Bundle([s.center for s in sections], [settings] * 3)
        config = dict(start_arc=.6, release_ms=60, gap_mm=.12)
        for modes in (1, 2):
            bends = np.zeros((5, 3, modes, 3))
            bends[1:, :, :, 1] = np.array([-.55, -.55, .1])[:, None]
            surface, audit = contact.solve(bundle, bends, sections, faces, config, 24.)
            self.assertFalse(audit["projection"])
            # Simulate a collider retry that halves the leading ribbon's motion.
            bends[:, 1] *= .5
            original = bends.copy()
            report = contact.reconcile(surface, bundle, bends, sections, [1], config, 24.)
            self.assertTrue(report["projection"])
            np.testing.assert_array_equal(bends[:, 1:], original[:, 1:])
            previous = None
            for bend in bends:
                turn = bundle.turns(bend)
                points = contact._positions(surface, dynamics.deform(bundle.rest, turn), turn)
                if previous is not None:
                    self.assertFalse(contact.check_interval(surface, previous, points))
                previous = points
            saved = original.copy()
            report = contact.reconcile(surface, bundle, original, sections, [0, 1], config, 24.)
            self.assertIn("stalled", report)
            np.testing.assert_array_equal(original, saved)

    def test_single_guide_and_no_complete_face(self):
        old, new, report = self.solve([0.], [.2])
        np.testing.assert_array_equal(old, new)
        self.assertFalse(report["projection"])
        with self.assertRaisesRegex(ValueError, "start_arc"):
            self.solve([0.], [.2], start=.99)


if __name__ == "__main__":
    unittest.main()
