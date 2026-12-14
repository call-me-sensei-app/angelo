# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Corrective interpolation and visible-body contact measurement."""

import suite_isolation  # noqa: F401  First: never sees a real provider login.

import math
import unittest
from unittest import mock

from angelo_agent import cloth_pose_eval as pe, cloth_refit_correctives as corr
from host_test_policy import required_skip

try:
    import numpy as np
except ImportError:
    np = None


class CorrectiveDriverTests(unittest.TestCase):
    def test_distinct_flexion_and_extension(self):
        angles = [("flex", -0.7), ("bend", -1.1), ("extend", 0.5)]
        hats = corr.compute_progression_hat_points(angles)
        for key, points in hats.items():
            self.assertEqual(corr.eval_hat_curve(points, 0.0), 0.0)
            for other, angle in angles:
                self.assertAlmostEqual(corr.eval_hat_curve(points, angle), float(key == other))
        self.assertAlmostEqual(corr.eval_hat_curve(hats["bend"], -0.9), 0.5)
        self.assertAlmostEqual(corr.eval_hat_curve(hats["flex"], -0.9), 0.5)

    def test_indistinguishable_angles_do_not_zero_the_peak(self):
        angles = [("a", 0.9), ("b", 0.9), ("c", 0.9 + math.radians(0.1)), ("d", 1.6)]
        hats = corr.compute_progression_hat_points(angles)
        for key, angle in angles:
            points = hats[key]
            self.assertEqual(len({x for x, _ in points}), len(points))
            self.assertAlmostEqual(corr.eval_hat_curve(points, angle), 1.0)
        self.assertEqual(hats["a"], hats["b"])
        self.assertGreater(corr.eval_hat_curve(hats["c"], 0.89), 0.95)

    def test_shared_secondary_bone_and_clean_pose_are_anchors(self):
        class Rotation:
            def __init__(self, angle):
                self.angle = angle

            def to_euler(self, order):
                assert order == "XYZ"
                return (0.0, self.angle, 0.0)

        rows = [
            {"role_quats": {}},
            {"role_quats": {"upper_arm_l": ("a", Rotation(1.2)), "clavicle_l": ("b", Rotation(0.25))}},
            {"role_quats": {"clavicle_l": ("b", Rotation(0.34)), "clavicle_r": ("c", Rotation(0.33))}},
            {"role_quats": {"upper_arm_l": ("a", Rotation(2.0)), "clavicle_l": ("b", Rotation(0.42))}},
        ]
        samples = corr.sample_driver_angles(rows)
        self.assertEqual(corr._hat_at_angle(0.34, samples["b", 1]), [(0.25, 0.0), (0.34, 1.0), (0.42, 0.0)])
        self.assertEqual(corr._hat_at_angle(0.33, samples["c", 1]), [(0.0, 0.0), (0.33, 1.0)])


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class VisibleContactTests(unittest.TestCase):
    def test_local_finish_only_moves_contacts_without_amplifying_the_push(self):
        depth = np.array([0., .001, .004, .0005])
        push = np.array([[.01, 0., 0.], [.003, 0., .004], [0., -.002, 0.], [0., 0., 0.]])
        fraction = corr.contact_fractions(depth, push)
        moved = push * fraction[:, None]
        np.testing.assert_allclose(np.linalg.norm(moved, axis=1), [0., .0013, .002, 0.])
        # Mapping a direction to rest space must not change the world-space limit.
        inv_scale = np.array([.01, 3., 2.])
        local = (push * inv_scale) * fraction[:, None]
        np.testing.assert_allclose(local / inv_scale, moved)

    def test_mask_edge_does_not_turn_clearance_into_penetration(self):
        # Three hits are nearest a masked face. Only the first is both
        # outside the closed surface and laterally clear of visible skin.
        points = np.array([[0.005, 0.0, -0.001], [0.005, 0.0, -0.001], [0.0, 0.0, -0.001]])
        loc = np.zeros_like(points)
        nrm = np.tile([0.0, 0.0, 1.0], (3, 1))
        sd = np.array([0.0005, -0.0005, 0.0005])
        ti = np.zeros(3, dtype=int)
        surf = {"hidden_tris": {0}, "vis_nbvh": object(), "vis_bvh": None, "vis_tri_map": [1]}
        visible = loc.copy(), nrm.copy(), -np.linalg.norm(points, axis=1), np.ones(3, dtype=int)
        with mock.patch.object(pe, "_query_surface_batch", return_value=visible):
            ignore = pe._resolve_masked_hits(points, loc, nrm, sd, ti, surf, 0.003)
        self.assertEqual(ignore.tolist(), [True, False, False])
        self.assertEqual(ti.tolist(), [0, 1, 1])
        self.assertAlmostEqual(sd[0], 0.0005)
        self.assertLess(sd[1], -0.005)
        self.assertAlmostEqual(sd[2], -0.001)


if __name__ == "__main__":
    unittest.main()
