# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Weight transitions on known creases, independently of Blender's automatic weights."""

import suite_isolation  # noqa: F401  First, isolated provider profile.

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

import numpy as np

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from rig_motion_contact import rigid_contact, separation  # noqa: E402
from angelo_agent import rig_auto_landmarks, rig_auto_transitions, rig_auto_weights  # noqa: E402


def segment(start, end):
    return SimpleNamespace(head_local=start, tail_local=end, matrix_local=np.eye(4))


def apply(points, edges, bones, weights, into):
    dirty = set()
    rig_auto_transitions.blend(points @ into[:3, :3].T + into[:3, 3], np.asarray(edges), into, bones,
                               bones, weights, dirty, rig_auto_weights._spatial_average)
    return dirty


class Contacts(unittest.TestCase):
    def test_a_crossing_is_distinct_from_a_rigid_turn_at_contact(self):
        triangles = np.array([[[0., 0., 0.], [2., 0., 0.], [0., 2., 0.]],
                              [[.25, .25, 0.], [.5, .25, .5], [.5, .75, .5]]])
        rotation = np.array([[0., 0., 1.], [1., 0., 0.], [0., 1., 0.]])
        turned = triangles @ rotation + np.array([2., 3., 4.])
        self.assertIsNotNone(rigid_contact(triangles, triangles, turned, 1e-6))
        # Move only the far corner, keeping contact but breaking rigidity.
        bent = turned.copy()
        bent[1, 2, 2] += 1e-3
        self.assertIsNone(rigid_contact(triangles, triangles, bent, 1e-6))
        # A genuine cut through the first face must register a penetration.
        cut = triangles.copy()
        cut[1, 0, 2] = -.01
        self.assertLess(separation(cut), -.001)
        self.assertIsNone(rigid_contact(triangles, triangles, cut, 1e-6))
        self.assertIsNone(rigid_contact(cut, triangles, triangles, 1e-6))


class Creases(unittest.TestCase):
    def strip(self, arm, side, into):
        base = "DEF-" + ("shoulder." if arm else "pelvis.") + side
        limb = "DEF-" + ("upper_arm." if arm else "thigh.") + side
        twist = limb + ".001"
        bones = {limb: segment((0, 0, 0), (0, .5, 0)), twist: segment((0, .5, 0), (0, 1, 0)),
                 base: segment((0, -1, 0), (0, 0, 0))}
        points = np.zeros((41, 3))
        points[:, 1] = np.linspace(-1, 1, len(points))
        edges = [(i, i + 1) for i in range(len(points) - 1)]
        weights = [({limb: .6, twist: .2} if y > 0 else {base: .8}) | {"other": .2} for y in points[:, 1]]
        dirty = apply(points, edges, bones, weights, into)
        self.assertIn(20, dirty)
        self.assertFalse(dirty & {0, 40})
        for row in weights:
            self.assertAlmostEqual(1., sum(row.values()))
            self.assertEqual(.2, row["other"])
            if twist in row:
                self.assertAlmostEqual(3., row[limb] / row[twist])
        carried = np.array([d.get(limb, 0.) + d.get(twist, 0.) for d in weights])
        self.assertLess(np.abs(np.diff(carried)).max(), .4)
        return carried

    def test_scaled_turned_and_mirrored_limbs(self):
        for arm in (True, False):
            original = self.strip(arm, "L", np.eye(4))
            for scale in (.01, 100.):
                into = np.eye(4)
                into[:3, :3] = np.array([[0., 0., -1.], [1., 0., 0.], [0., 1., 0.]]) * scale
                into[:3, 3] = (-1., 5., 3.)
                np.testing.assert_allclose(original, self.strip(arm, "R", into), atol=1e-8)

    def test_coincident_legs_and_unrelated_bones(self):
        bones = {"DEF-thigh.L": segment((0, 0, 0), (0, 0, -1)), "DEF-spine": segment((0, 0, 0), (0, 0, 1))}
        points = np.zeros((30, 3))
        points[:, 2] = np.tile(np.linspace(-.2, .2, 10), 3)
        edges = [(i, i + 1) for i in range(30) if i % 10 != 9]
        weights = [{name: 1.} for name in (*bones, "DEF-thigh.R") for _ in range(10)]
        self.assertFalse(apply(points, edges, bones, weights, np.eye(4)))
        self.assertFalse(apply(points, [], bones, weights, np.eye(4)))

    def test_jaw_stays_at_the_chin_and_releases_the_collar(self):
        bones = {f"DEF-spine.{i:03d}": segment((0, 0, i - 4), (0, 0, i - 3)) for i in range(3, 7)}
        bones["DEF-jaw"] = segment((0, 0, 2), (0, -1, 2))
        points = np.zeros((21, 3))
        points[:, 2] = np.linspace(0., 2., len(points))
        edges = [(i, i + 1) for i in range(len(points) - 1)]
        weights = [{"DEF-jaw": .4, "DEF-spine.005": .6} for _ in points]
        apply(points, edges, bones, weights, np.eye(4))
        self.assertNotIn("DEF-jaw", weights[0])
        self.assertAlmostEqual(.4, weights[-1]["DEF-jaw"])
        self.assertTrue(np.all(np.diff([w.get("DEF-jaw", 0.) for w in weights]) >= 0.))
        np.testing.assert_allclose([sum(w.values()) for w in weights], 1.)

    def test_dense_mouth_does_not_set_the_neck_centre(self):
        angle = np.arange(80) * np.pi / 40.
        ring = np.column_stack((np.cos(angle), np.sin(angle), np.zeros_like(angle)))
        # A densely sampled mouth interior in front of a circular neck.
        mouth = np.tile([0., -2., 0.], (120, 1))
        body = SimpleNamespace(height=20., points=np.vstack((ring, mouth)))
        self.assertAlmostEqual(rig_auto_landmarks._centre_y(body, 0., 1., 0., neck=True), 0., delta=.15)
        self.assertEqual(rig_auto_landmarks._centre_y(body, 3., 1., .3, neck=True), .3)


if __name__ == "__main__":
    unittest.main()
