# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Geometric contracts for cuff placement, armhole sewing and avatar orientation."""

import suite_isolation  # noqa: F401  First: isolate provider state.

import math
import unittest

from host_test_policy import required_skip
from test_native_cloth_refit import _make_synthetic_humanoid_cloud
from angelo_agent.cloth_refit_frame import infer_body_frame
from angelo_agent.cloth_refit_orient import AvatarOrient
from angelo_agent.garment_patterns_2d import draft_parametric_garment

try:
    import numpy as np
except ImportError:
    np = None


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class SleeveDraftTests(unittest.TestCase):
    def setUp(self):
        cloud, bones = _make_synthetic_humanoid_cloud(height=1.68, arm_angle_deg=42.0)
        self.frame = infer_body_frame(cloud, bones)
        # Unequal arm lengths, wrist depth and elbow bend on each side.
        self.frame.arm_paths = {
            "l": np.array([[0.16, 0.01, 1.34], [0.34, 0.03, 1.16], [0.49, -0.09, 1.01]]),
            "r": np.array([[-0.17, -0.01, 1.35], [-0.41, -0.01, 1.24], [-0.61, -0.05, 1.13]]),
        }
        self.frame.arm_radii = {"l": np.array([0.055, 0.042, 0.029]), "r": np.array([0.050, 0.038, 0.026])}

    def _cuffs(self, garment):
        # The two ends of each panel are separate vertices before sewing.
        for side, ids in zip(("l", "r"), np.split(np.asarray(garment.cuff_verts), 2)):
            ring = garment.verts_3d[ids]
            np.testing.assert_allclose(ring[0], ring[-1], atol=1e-9)
            yield side, ring[:-1]

    def test_long_cuff_encircles_wrist_perpendicular_to_each_forearm(self):
        for block in ("COLLARED_SHIRT", "HOODIE", "TAILORED_BLAZER"):
            for hem in (-120.0, 90.0):
                with self.subTest(block=block, hem=hem):
                    garment = draft_parametric_garment(self.frame, block, hem_offset_mm=hem)
                    pins = garment.pin_weights[garment.cuff_verts]
                    self.assertTrue(np.all((pins > 0.0) & (pins < 1.0)))
                    for side, ring in self._cuffs(garment):
                        _, elbow, wrist = self.frame.arm_paths[side]
                        np.testing.assert_allclose(ring.mean(axis=0), wrist, atol=1e-9)
                        np.testing.assert_allclose((ring - wrist) @ (wrist - elbow), 0.0, atol=1e-9)
                        clearance = np.linalg.norm(ring - wrist, axis=1) - self.frame.arm_radii[side][-1]
                        self.assertGreater(clearance.min(), 0.0)
                        self.assertLess(clearance.max(), self.frame.arm_radii[side][-1])

    def test_long_sleeve_taper_flattens_at_the_cuff_without_flaring(self):
        for block in ("COLLARED_SHIRT", "TAILORED_BLAZER"):
            with self.subTest(block=block):
                g = draft_parametric_garment(self.frame, block)
                for name in ("Sleeve_Left", "Sleeve_Right"):
                    ids = np.unique(g.quads[g.panel_ids == g.panel_names.index(name)])
                    rings = g.verts_3d[ids].reshape(-1, len(g.cuff_verts) // 2, 3)[:, :-1]
                    radii = np.linalg.norm(rings - rings.mean(axis=1, keepdims=True), axis=2).mean(axis=1)
                    forearm = radii[:len(rings) // 2]
                    self.assertTrue(np.all(np.diff(forearm) > 0.0))
                    self.assertGreater(forearm[0], 0.75 * forearm[-1])
                    self.assertLess(forearm[1] - forearm[0], forearm[2] - forearm[1])

    def test_cuff_ease_is_bounded_on_slender_wrists(self):
        self.frame.arm_radii["l"][2] = 0.015
        fitted = draft_parametric_garment(self.frame, "COLLARED_SHIRT", ease_mm=0.0)
        loose = draft_parametric_garment(self.frame, "COLLARED_SHIRT", ease_mm=20.0)
        for (side, ring), (_, wider) in zip(self._cuffs(fitted), self._cuffs(loose)):
            wrist = self.frame.arm_paths[side][-1]
            self.assertGreater(np.linalg.norm(wider - wrist, axis=1).min(), np.linalg.norm(ring - wrist, axis=1).max())
            self.assertLess(np.linalg.norm(wider - wrist, axis=1).max(), 2.0 * self.frame.arm_radii[side][-1])

    def test_short_sleeve_ends_above_elbow_and_respects_ease(self):
        fitted = draft_parametric_garment(self.frame, "FITTED_TEE")
        loose = draft_parametric_garment(self.frame, "OVERSIZED_TEE")
        self.assertFalse(np.any(fitted.pin_weights[fitted.cuff_verts]))
        for (side, ring), (_, wider) in zip(self._cuffs(fitted), self._cuffs(loose)):
            shoulder, elbow, _ = self.frame.arm_paths[side]
            axis = elbow - shoulder
            center = ring.mean(axis=0)
            pos = (center - shoulder) @ axis / (axis @ axis)
            self.assertGreater(pos, 0.5)
            self.assertLess(pos, 1.0)
            np.testing.assert_allclose(shoulder + pos * axis, center, atol=1e-9)
            self.assertGreater(np.linalg.norm(wider - center, axis=1).min(), np.linalg.norm(ring - center, axis=1).max())

    def test_every_cap_edge_has_a_matching_bodice_edge(self):
        for block in ("FITTED_TEE", "TAILORED_BLAZER"):
            for density in (1.2, 2.8, 6.0):
                with self.subTest(block=block, density=density):
                    g = draft_parametric_garment(self.frame, block, quad_density_cm=density)
                    for side in ("Sleeve_Left", "Sleeve_Right"):
                        panel = g.panel_ids == g.panel_names.index(side)
                        sleeve = np.unique(g.quads[panel])
                        pairs = g.seam_pairs[np.isin(g.seam_pairs, sleeve).sum(axis=1) == 1]
                        self.assertEqual(len(pairs), len(g.cuff_verts) // 2 - 1)
                        np.testing.assert_allclose(g.verts_3d[pairs[:, 0]], g.verts_3d[pairs[:, 1]], atol=1e-9)
                        # Winding must face out around both cuffs, including the mirrored side.
                        quads = g.quads[panel]
                        rim = np.isin(quads, g.cuff_verts).sum(axis=1) == 2
                        pts = g.verts_3d[quads[rim]]
                        normals = np.cross(pts[:, 1] - pts[:, 0], pts[:, 3] - pts[:, 0])
                        radial = pts[:, 0] - pts[:, 0].mean(axis=0)
                        self.assertTrue(np.all(np.sum(normals * radial, axis=1) > 0.0))

    def test_loose_bodice_on_narrow_shoulders_does_not_invert_quads(self):
        for side, sign in (("l", 1.0), ("r", -1.0)):
            self.frame.arm_paths[side][:, 0] -= 0.035 * sign
        for block in ("FITTED_TEE", "TAILORED_BLAZER"):
            with self.subTest(block=block):
                g = draft_parametric_garment(self.frame, block, ease_mm=60.0)
                p = g.verts_3d[g.quads]
                # Each pair of triangles forming a quad must face the same way.
                a = np.cross(p[:, 1] - p[:, 0], p[:, 2] - p[:, 0])
                b = np.cross(p[:, 2] - p[:, 0], p[:, 3] - p[:, 0])
                self.assertTrue(np.all(np.sum(a * b, axis=1) > 0.0))

    def test_yaw_maps_positions_to_world_and_keeps_pattern_coordinates(self):
        base = draft_parametric_garment(self.frame, "COLLARED_SHIRT")
        yaw = math.radians(77.0)
        orient = AvatarOrient((0.55, -0.34), math.cos(yaw), math.sin(yaw), 77.0, False)
        self.frame.orient = orient
        rotated = draft_parametric_garment(self.frame, "COLLARED_SHIRT")
        np.testing.assert_allclose(orient.to_canonical(rotated.verts_3d), base.verts_3d, atol=1e-9)
        np.testing.assert_array_equal(rotated.uv_2d_metric, base.uv_2d_metric)
        np.testing.assert_array_equal(rotated.seam_pairs, base.seam_pairs)

    def test_fallback_uses_shoulder_axis_independent_of_hem(self):
        self.frame.arm_paths = self.frame.arm_radii = {}
        a = draft_parametric_garment(self.frame, "TAILORED_BLAZER", hem_offset_mm=-80.0)
        b = draft_parametric_garment(self.frame, "TAILORED_BLAZER", hem_offset_mm=120.0)
        for (side, ring), (_, other) in zip(self._cuffs(a), self._cuffs(b)):
            center = ring.mean(axis=0)
            np.testing.assert_allclose(center, other.mean(axis=0), atol=1e-9)
            angle = getattr(self.frame, "arm_angle_" + side)
            outward = abs(center[0] - self.frame.center_x) - self.frame.shoulder_half_x
            self.assertAlmostEqual(math.atan2(self.frame.z_shoulder - center[2], outward), angle)

    def test_loose_and_kimono_sleeves_pin_only_cap_and_use_length_proportional_rows(self):
        from angelo_agent.garment_sleeves import compute_sleeve_row_count, draft_kimono_jacket, measure_sleeves

        long_slv = measure_sleeves(self.frame, False, 0.045, 0.008, style="LOOSE")[0]
        self.assertFalse(long_slv.is_cuffed)
        long_slv.length = 0.75
        rows_std = compute_sleeve_row_count(long_slv, 14, 0.028)
        rows_fine = compute_sleeve_row_count(long_slv, 18, 0.014)
        self.assertGreater(rows_std, 14, "Cramped 14-row cap must be removed for long sleeves")
        self.assertGreater(rows_fine, 26, "Cramped 26-row cap must be removed for fine long sleeves")

        loose_g = draft_parametric_garment(self.frame, "TAILORED_BLAZER", ease_mm=40.0)
        self.assertEqual(float(loose_g.pin_weights[loose_g.cuff_verts].max()), 0.0)

        kimono = draft_kimono_jacket(self.frame)
        self.assertEqual(kimono.block, "KIMONO_JACKET")
        self.assertIn("Kimono_Sleeve_Left", kimono.panel_names)
        self.assertIn("Kimono_Sleeve_Right", kimono.panel_names)
        self.assertEqual(float(kimono.pin_weights[kimono.cuff_verts].max()), 0.0)
        self.assertGreaterEqual(len(getattr(kimono, "vent_verts", ())), 8)


if __name__ == "__main__":
    unittest.main()
