# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Shoulder binding and tensile relief across a sleeve seam."""

import suite_isolation  # noqa: F401  First: isolate provider state.

import unittest
from types import SimpleNamespace

from angelo_agent import cloth_shoulder_drape as drape, cloth_shoulder_weights as shoulder
from host_test_policy import required_skip

try:
    import numpy as np
except ImportError:
    np = None


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ShoulderTransferTests(unittest.TestCase):
    def test_weight_jump_across_seam_is_scale_independent(self):
        for scale in (0.65, 1.0, 1.9):
            with self.subTest(scale=scale):
                path = scale * np.array([[.21, 0, 1.4], [.45, 0, 1.26], [.65, 0, 1.13]])
                frame = SimpleNamespace(
                    arm_paths={"l": path}, center_x=0.0,
                    bone_roles={"upper_arm_l": "upper", "chest": "body"},
                )
                ctx = SimpleNamespace(
                    body_frame=frame, chains={"trunk": {0}, "arm_l": {1}, "arm_r": {2}},
                    bone_names=["body", "upper", "other"],
                )
                points = scale * np.array([[.14, 0, 1.27], [.18, 0, 1.28], [.182, 0, 1.28],
                                           [.23, 0, 1.26], [.179, 0, 1.27], [.180, 0, 1.27]])
                idx = np.array([[0, -1], [0, -1], [1, -1], [1, -1], [0, -1], [0, -1]])
                val = np.array([[1., 0.]] * 6)
                # Last two points are a detached panel and rigid trim.
                edges = np.array([[0, 1], [2, 3], [2, 5], [1, 2]])
                mask = np.array([True] * 5 + [False])
                shoulder.blend_armholes(idx, val, points, edges, mask, ctx, edges[-1:])
                arm = np.where(idx == 1, val, 0.0).sum(axis=1)
                self.assertAlmostEqual(arm[1], arm[2], places=4)
                self.assertGreater(arm[1], 0)
                self.assertLess(arm[1], 1)
                np.testing.assert_array_equal(arm[-2:], [0., 0.])
                np.testing.assert_allclose(val.sum(axis=1), 1.)
                self.assertFalse(np.any(idx == 2))

    def test_new_arm_support_does_not_amplify_twist_helper(self):
        idx = np.array([0, 2, 3, -1])
        val = np.array([.70, .28, .02, 0.])
        shoulder._assign_chain_fraction(idx, val, {1, 3}, 0, 1, .48)
        self.assertAlmostEqual(val[idx == 3].sum(), .02)
        self.assertAlmostEqual(val[idx == 1].sum(), .46)
        self.assertAlmostEqual(val.sum(), 1.)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class ShoulderTensionTests(unittest.TestCase):
    def test_relaxes_local_tension_without_pulling_through_skin_or_moving_pins(self):
        rest = np.column_stack((np.arange(12) * .018, np.zeros((12, 2))))
        pose = rest.copy()
        pose[6:, 0] += .080
        edges = np.column_stack((np.arange(11), np.arange(1, 12)))
        mobility = np.ones(12)
        mobility[[0, -1]] = 0
        normals = np.tile([0., 0., 1.], (12, 1))
        gap = np.full(12, .007)
        aim = pose - [0., 0., .08]
        def solve(positions):
            return drape.relax_tension(positions, rest, edges, mobility, aim, normals, gap, .004, .24)
        self.assertIsNone(solve(rest))
        delta = solve(pose)
        np.testing.assert_allclose(delta[[0, -1]], 0.)
        self.assertTrue(np.all(gap + delta[:, 2] >= .004 - 1e-9))
        self.assertLess(np.linalg.norm(np.diff(pose + delta, axis=0), axis=1).max(), .040)
        np.testing.assert_allclose(solve(pose), delta)


if __name__ == "__main__":
    unittest.main()
