# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host regressions for cloth support and light-fabric bending in drape."""

import suite_isolation  # noqa: F401  First: isolate provider state.

import math
import unittest

from host_test_policy import required_skip
from angelo_agent import cloth_fabric_library as fabrics
from angelo_agent.cloth_fabric_settings import physical_overrides

try:
    import numpy as np
except ImportError:
    np = None


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class DrapeAnchorTests(unittest.TestCase):
    @staticmethod
    def body(points):
        nearest = points.copy()
        nearest[:, 1] = 0
        return nearest, np.tile([0., 1., 0.], (len(points), 1)), points[:, 1].copy()

    def prepare(self, region, pins=None, *, seams=(), mask=None, seed=0):
        from angelo_agent.cloth_multilayer_sim import ClothLayerInput, _prepare_layer_state

        # Upper corners are 25 mm and 50 mm from the body plane.
        layer = ClothLayerInput(
            "Panel", [(0, .050, .8), (.12, .025, .8), (.12, .025, 1), (0, .050, 1)],
            [(0, 1), (1, 2), (2, 3), (3, 0), (0, 2)], [(0, 2, 1), (0, 3, 2)],
            garment_region=region, pin_weights=pins, seam_pairs=seams, cloth_mask=mask,
        )

        return _prepare_layer_state(0, layer, self.body, seed, False)

    def test_fallback_keeps_clear_anchors_and_corrects_penetrating_targets(self):
        from angelo_agent.cloth_multilayer_sim import solve_multilayer_cloth

        layer = self.prepare("LOWER", [0., 0., 1., 1.])["layer"]
        for gap in (.05, -.002):
            layer.verts[3] = (0., gap, 1.)
            solved, _ = solve_multilayer_cloth(
                [layer], self.body, substeps=8, self_collision=False, use_native_solver=False,
            )
            np.testing.assert_array_equal(solved[0][2], layer.verts[2])
            if gap > 0.:
                np.testing.assert_array_equal(solved[0][3], layer.verts[3])
            else:
                self.assertGreater(solved[0][3, 1], 0.)

    def test_preserve_authored_anchors_with_and_without_seams(self):
        for region in ("LOWER", "SLEEVED_UPPER", None):
            for seams in ((), [(0, 1)]):
                with self.subTest(region=region, seams=seams):
                    pins = np.array([.45, 0., .95, 1.])
                    state = self.prepare(region, pins, seams=seams, seed=13)
                    np.testing.assert_array_equal(state["pin_w"], [.45, 0., .95, 1.])
                    np.testing.assert_array_equal(state["pin_targets"][3], [0., .050, 1.])
                    self.assertGreater(state["inv_mass"][3], 0)

    def test_fade_only_inferred_shoulder_anchors(self):
        for region in ("SLEEVED_UPPER", "SLEEVED_DRESS", "TORSO_TOP", "DRESS"):
            state = self.prepare(region)
            np.testing.assert_allclose(state["pin_w"], [0., 0., .325, 0.])
        for region in ("LOWER", None):
            state = self.prepare(region, np.zeros(4))
            np.testing.assert_allclose(state["pin_w"], [0., 0., .65, .65])

    def test_rigid_trim_does_not_suppress_automatic_support(self):
        state = self.prepare("LOWER", [1., 0., 0., 0.], mask=[False, True, True, True])
        np.testing.assert_allclose(state["pin_w"], [1., 0., .65, .65])

    def test_free_sewing_has_no_inferred_pins(self):
        state = self.prepare("LOWER", seams=[(0, 1)])
        np.testing.assert_array_equal(state["pin_w"], np.zeros(4))

    def test_invalid_weights_fail_before_solver(self):
        for pins in ([1., 1.], np.ones((4, 1)), [0., np.nan, 1., 1.]):
            with self.assertRaisesRegex(ValueError, "pin weight"):
                self.prepare("LOWER", pins)


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class PinProjectionTests(unittest.TestCase):
    def test_ridge_contact_preserves_clearance_and_order(self):
        from angelo_agent.cloth_pin_projection import regularize_pin_offsets

        # An open strip crosses a narrow ridge. The other component is already
        # ordered, and the unpinned tip must stay free to settle in the solver.
        rest = np.zeros((9, 3))
        rest[:, 0] = np.arange(9) * .005
        push = np.zeros_like(rest)
        push[1:5, 1] = .02
        push[2:4, 0] = [.006, -.006]
        push[5:, 1] = [.01, .025, .01, .015]
        edges = np.array([(i, i + 1) for i in range(8) if i != 5])
        pins = np.array([1., .6, 1., 1., .6, 0., 1., 1., 1.])
        for scale, axes in ((1., [0, 1, 2]), (.2, [1, 2, 0]), (3., [2, 0, 1])):
            start = scale * rest[:, axes]
            original = scale * (rest + push)[:, axes]
            projected = original.copy()
            regularize_pin_offsets(start, projected, edges, pins)
            along = axes.index(0)
            self.assertLess(original[3, along], original[2, along])
            self.assertTrue(np.all(np.diff(projected[:, along]) > 0))
            self.assertGreaterEqual(projected[3, along] - projected[2, along], .75 * .005 * scale)
            # Local collision half-spaces are preserved through smoothing.
            gain = np.sum((projected - original) * (original - start), axis=1)
            self.assertTrue(np.all(gain >= -1e-14))
            np.testing.assert_array_equal(projected[[0, 5, 6, 7, 8]], original[[0, 5, 6, 7, 8]])

    def test_ordered_support_and_free_reversals_are_unchanged(self):
        from angelo_agent.cloth_pin_projection import regularize_pin_offsets

        rest = np.array([[0., 0., 0.], [.01, 0., .01], [.02, 0., 0.]])
        edges = np.array([[0, 1], [1, 2]])
        for x, pins in ((.01, [1., 1., 1.]), (-.01, [1., 0., 1.])):
            original = rest.copy()
            original[1] = [x, .02, .01]
            projected = original.copy()
            regularize_pin_offsets(rest, projected, edges, np.array(pins))
            np.testing.assert_array_equal(projected, original)


class DrapeBendingTests(unittest.TestCase):
    def test_chiffon_bend_slider_continues_through_one_micronewton_metre(self):
        key = "SILK_CHIFFON"
        base = fabrics.resolve_fabric_physics(key)
        self.assertLess(base["flexural_rigidity_unm"], 1.)
        for scale in (.3, .5, 1., 1.5, 2.):
            overrides = physical_overrides(key, {"bend_scale": scale})
            actual = fabrics.resolve_fabric_physics(key, overrides=overrides)
            self.assertAlmostEqual(actual["bend_compliance"] * scale, base["bend_compliance"])
            self.assertEqual(actual["stretch_compliance"], base["stretch_compliance"])

    def test_lightweight_override_and_zero_rigidity(self):
        def compliance(length):
            overrides = {"gsm": 25., "bending_length_cm": length}
            return fabrics.resolve_fabric_physics("COTTON_POPLIN", overrides=overrides)["bend_compliance"]

        self.assertAlmostEqual(compliance(.7) / compliance(1.4), 8.)
        self.assertTrue(math.isfinite(compliance(0.)))


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class WaistbandTests(unittest.TestCase):
    def test_draft_centers_waist_and_keeps_seam_ends_mobile(self):
        from angelo_agent.cloth_refit_frame import infer_body_frame
        from angelo_agent.garment_patterns_2d import draft_parametric_garment
        from test_native_cloth_refit import _make_synthetic_humanoid_cloud

        frame = infer_body_frame(*_make_synthetic_humanoid_cloud(height=1.68, arm_angle_deg=42.0))
        frame.slice_cy = np.linspace(.08, -.11, len(frame.slice_z))
        for block in ("ALINE_SKIRT", "PLEATED_SKIRT"):
            draft = draft_parametric_garment(frame, block)
            waist = draft.verts_3d[draft.collar_verts]
            _, cy, _, _ = frame.sample_slice(waist[:1, 2])
            self.assertAlmostEqual(waist[:, 1].mean(), cy[0])
            pins = draft.pin_weights[draft.collar_verts].reshape(2, -1)
            self.assertTrue(np.all(pins[:, 1:-1] == 1.))
            self.assertTrue(np.all(pins[:, (0, -1)] < 1.))
            self.assertFalse(np.any(draft.pin_weights[draft.hem_verts]))


if __name__ == "__main__":
    unittest.main()
