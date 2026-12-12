# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Check sleeve transfer and contact recovery independently of the drape solver."""

import suite_isolation  # noqa: F401  First: isolate provider state.

import math
import unittest

from host_test_policy import required_skip
from test_native_cloth_refit import _make_synthetic_humanoid_cloud
from angelo_agent.cloth_arm_profile import measure_arms
from angelo_agent.cloth_fit_metrics import restore_lining_shell_offset
from angelo_agent.cloth_refit_align import align_garment_profile_free, infer_body_frame
from angelo_agent.cloth_refit_orient import AvatarOrient
from angelo_agent.cloth_refit_query import resolve_trapped_contacts
from angelo_agent.garment_patterns_2d import draft_parametric_garment

try:
    import numpy as np
except ImportError:
    np = None


def _frame(height, angle):
    return infer_body_frame(*_make_synthetic_humanoid_cloud(height, arm_angle_deg=angle))


def _mesh(g):
    # UV panel edges are coincident but unwelded.
    q = g.quads
    edges = np.column_stack((q.ravel(), np.roll(q, -1, axis=1).ravel()))
    tris = np.concatenate((q[:, [0, 1, 2]], q[:, [2, 3, 0]]))
    return g.verts_3d, edges, tris


def _rings(g, fitted):
    for side, ids in zip(("l", "r"), np.split(np.asarray(g.cuff_verts), 2)):
        yield side, fitted[ids[:-1]]


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class SleeveTransferTests(unittest.TestCase):
    def test_split_uv_cuffs_follow_unnamed_joints_after_yaw_and_bend(self):
        source = _frame(1.59, 24)
        target = _frame(1.88, 53)
        yaw = math.radians(-84)
        target.orient = AvatarOrient((0.0, 0.0), math.cos(yaw), math.sin(yaw), -84.0, False)
        path = target.arm_paths["l"]
        path[2] = path[1] + [0.0, -0.235, 0.0]  # Forearm parallel to the forward axis.
        g = draft_parametric_garment(source, "COLLARED_SHIRT")
        world, info, *_ = align_garment_profile_free(*_mesh(g), target, source)
        self.assertEqual(info["detected_region"], "SLEEVED_UPPER")
        for side, ring in _rings(g, target.orient.to_canonical(world)):
            _, elbow, wrist = target.arm_paths[side]
            np.testing.assert_allclose(ring.mean(axis=0), wrist, atol=1e-5)
            np.testing.assert_allclose((ring - wrist) @ (wrist - elbow), 0.0, atol=1e-5)
            self.assertGreater(np.linalg.norm(ring - wrist, axis=1).min(), 0.02)

    def test_auto_without_source_ignores_hood_and_keeps_short_sleeves(self):
        target = _frame(1.82, 47)
        for angle in (10, 35, 65):
            source = _frame(1.61, angle)
            for block in ("HOODIE", "TAILORED_BLAZER", "OVERSIZED_TEE"):
                with self.subTest(block=block, angle=angle):
                    g = draft_parametric_garment(source, block)
                    fitted, info, *_ = align_garment_profile_free(*_mesh(g), target)
                    self.assertIn(info["region"], ("SLEEVED_UPPER", "SLEEVED_DRESS"))
                    for side, ring in _rings(g, fitted):
                        shoulder, elbow, wrist = target.arm_paths[side]
                        center = ring.mean(axis=0)
                        if block == "OVERSIZED_TEE":
                            reach = np.linalg.norm(center - shoulder) / np.linalg.norm(elbow - shoulder)
                            self.assertTrue(0.5 < reach < 1.1, reach)
                        else:
                            np.testing.assert_allclose(center, wrist, atol=0.005)

    def test_flared_jacket_hem_is_outside_the_sleeve_transfer(self):
        source, target = _frame(1.64, 59), _frame(1.75, 25)
        target.arm_paths["l"][2, 1] -= 0.09
        g = draft_parametric_garment(source, "TAILORED_BLAZER")
        vertices, edges, tris = _mesh(g)
        # Weld the panel seams, then give the hip as much reach as a cuff.
        remap = np.arange(len(vertices))
        for a, b in g.seam_pairs:
            remap[remap == remap[b]] = remap[a]
        vertices, remap = np.unique(remap, return_inverse=True)
        points = g.verts_3d[vertices].copy()
        hem = np.unique(remap[g.hem_verts])
        points[hem, 0] *= 2.5
        args = (points, remap[edges], remap[tris], target, source)
        result, *_ = align_garment_profile_free(*args)
        cuffs = np.unique(remap[g.cuff_verts])
        left = cuffs[points[cuffs, 0] > 0]
        np.testing.assert_allclose(result[left].mean(axis=0), target.arm_paths["l"][2], atol=0.001)
        target.arm_paths = {}
        coarse, *_ = align_garment_profile_free(*args)
        np.testing.assert_allclose(result[hem], coarse[hem], atol=1e-8)

    def test_no_alignment_and_rest_pose_opt_out(self):
        source, target = _frame(1.57, 60), _frame(1.81, 18)
        g = draft_parametric_garment(source, "TAILORED_BLAZER")
        args = _mesh(g)
        original = g.verts_3d.copy()
        same, *_ = align_garment_profile_free(*args, target, source, align_mode="NONE")
        np.testing.assert_array_equal(same, original)
        coarse, *_ = align_garment_profile_free(*args, target, source, match_rest_pose=False)
        target.arm_paths = {}
        fallback, *_ = align_garment_profile_free(*args, target, source, match_rest_pose=False)
        np.testing.assert_array_equal(coarse, fallback)
        np.testing.assert_array_equal(g.verts_3d, original)

    def test_no_rig_requires_a_distinct_palm_after_the_wrist(self):
        frame = _frame(1.70, 30)
        frame.arm_angle_l = 0.0
        origin = np.array([frame.center_x + frame.shoulder_half_x, frame.arm_y_l, frame.z_shoulder])
        d = np.linspace(0.1, 0.365, 100)
        theta = np.arange(20) * math.tau / 20

        def arm(radius):
            x = d[:, None] + 0.0 * theta
            y, z = radius[:, None] * np.cos(theta), radius[:, None] * np.sin(theta)
            return origin + frame.height * np.column_stack((x.ravel(), y.ravel(), z.ravel()))

        uniform = arm(np.full(len(d), 0.018))
        self.assertFalse(measure_arms(frame, uniform, {})[0])
        tapered = arm(np.interp(d, [0.1, 0.285, 0.325, 0.365], [0.029, 0.013, 0.023, 0.022]))
        paths, _ = measure_arms(frame, tapered, {})
        expected = origin + [0.285 * frame.height, 0.0, 0.0]
        np.testing.assert_allclose(paths["l"][2], expected, atol=0.012 * frame.height)
        self.assertNotIn("r", paths)

    def test_lining_offset_cannot_push_a_rim_through_the_opposite_surface(self):
        # A 6 mm channel, with a second, wider one away from the joint.
        def channel(points):
            gap = np.where(points[:, 1] > 0, 0.020, 0.006)
            normal = np.zeros_like(points)
            normal[:, 0] = np.where(points[:, 0] <= gap / 2, 1, -1)
            sd = np.minimum(points[:, 0], gap - points[:, 0])
            return points - sd[:, None] * normal, normal, sd

        x = np.array([[0.001, 0, 0], [0.002, 0, 0], [0.001, 1, 0], [0.002, 1, 0]])
        restore_lining_shell_offset(
            x, np.array([True, False, True, False]), np.array([1, -1, 3, -1]),
            np.array([0.007, 0, 0.007, 0]), channel,
        )
        self.assertTrue(np.all(channel(x)[2] > 0.0))
        self.assertAlmostEqual(x[3, 0] - x[2, 0], 0.007)

    def test_trapped_vertex_escapes_only_along_connected_cloth(self):
        # Two intersecting cylinders. The local closest-surface normal
        # switches sides at the intersection of the two disks.
        def query(pts):
            offset = pts[:, None, :] - np.array([[-0.045, 0, 0], [0.045, 0, 0]])
            offset[:, :, 2] = 0
            radius = np.linalg.norm(offset, axis=2)
            nearest = np.argmin(radius, axis=1)
            ix = np.arange(len(pts)), nearest
            normal = offset[ix] / radius[ix][:, None]
            sd = radius[ix] - 0.05
            return pts - sd[:, None] * normal, normal, sd

        x = np.array([[0, 0.020, 0], [0, 0.060, 0], [0, 0.020, 0]])
        before = x.copy()
        resolve_trapped_contacts(x, np.array([[0, 1]]), [0, 2], query, 0.003)
        self.assertGreater(query(x)[2][0], 0.00299)
        np.testing.assert_array_equal(x[1:], before[1:])


if __name__ == "__main__":
    unittest.main()
