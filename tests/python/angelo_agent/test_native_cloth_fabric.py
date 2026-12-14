# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host checks for selecting, remembering and tuning garment fabrics."""

import suite_isolation  # noqa: F401  First: isolate provider state.

import json
import unittest
from types import SimpleNamespace

from host_test_policy import required_skip
from angelo_agent import cloth_fabric_library as fabrics, cloth_fabric_settings as settings
from angelo_agent.garment_studio_spec import PATTERN_META_PROP

try:
    import numpy as np
except ImportError:
    np = None


@unittest.skipIf(np is None, required_skip("NumPy is not installed"))
class FabricMotionTests(unittest.TestCase):
    def test_prediction_and_contact(self):
        from angelo_agent.deformable_solver_utils import add_body_friction, cloth_prediction

        origin = np.zeros((2, 3))
        velocity = np.array([[1., 0., -0.5], [0., 0., 1.]])
        gravity = np.array([0., 0., -9.81])
        warm, target = cloth_prediction(origin, velocity, np.zeros(2), gravity, 0.3, 0.01, "ADAPTIVE", "CLOTH")
        np.testing.assert_allclose(target, velocity * 0.01 * np.exp(-0.024) + gravity * 1.e-4)
        np.testing.assert_allclose(warm[0], target[0])
        self.assertGreater(warm[1, 2], target[1, 2])

        normals = np.array([[0., 0., 1.]] * 2)
        contact = origin, normals, np.zeros(2)
        coords = np.array([[0.002, 0., 0.001], [0.002, 0., 0.012]])
        grad, diag = np.zeros_like(coords), np.zeros(2)
        add_body_friction(grad, diag, coords, origin, contact, 0.003, 0.55)
        self.assertLess(grad[0, 2], 0)
        self.assertAlmostEqual(grad[0, 0], -0.55 * grad[0, 2])
        np.testing.assert_array_equal(grad[1], origin[1])
        self.assertEqual(diag[1], 0)


class GarmentFabricTests(unittest.TestCase):
    def setUp(self):
        self.garment = SimpleNamespace(data={})

    def test_motion_defaults(self):
        self.assertEqual(settings.motion_fabric(self.garment, None), ("COTTON_POPLIN", {}))
        settings.save_settings(self.garment, "SILK_CHIFFON", {"damping": 0.19})
        key, raw = settings.motion_fabric(self.garment, "AUTO")
        self.assertEqual(key, "SILK_CHIFFON")
        self.assertEqual(raw["damping"], 0.19)
        spec = fabrics.get_fabric_spec(key)
        self.assertEqual(raw["friction_skin"], spec.friction_skin)
        self.assertEqual(raw["clearance_mm"], spec.clearance_mm)

    def test_motion_hem_uses_saved_bending_length_and_sensible_defaults(self):
        garment = self.garment
        self.assertEqual(settings.motion_hem(garment, "AUTO"), (0., 0.))
        key = "HEAVY_DENIM"
        length = fabrics.get_fabric_spec(key).bending_length_cm * .01
        self.assertEqual(settings.motion_hem(garment, key), (length, 1.))
        garment.data[PATTERN_META_PROP] = json.dumps({"fabric_preset": key})
        self.assertEqual(settings.motion_hem(garment, None), (length, 1.))
        # An existing version 1 file with no hem setting keeps its other adjustments.
        garment.data[settings.FABRIC_PROP] = json.dumps({
            "version": 1, "preset": key, "controls": {"bend_scale": .512},
        })
        baseline = settings.motion_fabric(garment, "AUTO")
        self.assertAlmostEqual(settings.motion_hem(garment, None)[0], length * .8)
        self.assertEqual(settings.motion_hem(garment, None)[1], 1.)
        for support in (0., 2.5, 4.):
            with self.subTest(support=support):
                settings.save_settings(garment, key, {"bend_scale": .512, "hem_support": support})
                self.assertEqual(settings.garment_controls(garment)[1]["hem_support"], support)
                self.assertEqual(settings.motion_hem(garment, "AUTO")[1], support)
                self.assertEqual(settings.motion_fabric(garment, "AUTO"), baseline)
                self.assertNotIn("hem_support", settings.resolve_garment_fabric(garment)[1])
                self.assertEqual(settings.motion_hem(garment, "RIB_KNIT")[1], 1.)
        settings.save_settings(garment, key, settings.defaults(key))
        self.assertEqual(json.loads(garment.data[settings.FABRIC_PROP])["controls"], {})

    def test_material_labels(self):
        for label, key in (
            ("This is a leather jacket.", "JACKET_LEATHER"),
            ("supple leather coat", "LEATHER_SOFT"),
            ("HEAVY LEATHER", "LEATHER_HEAVY"),
            ("soft faux-leather jacket", "FAUX_LEATHER"),
            ("PU leather", "FAUX_LEATHER"),
            ("cotton jersey", "COTTON_JERSEY"),
            ("cotton poplin", "COTTON_POPLIN"),
            ("denim jacket", "HEAVY_DENIM"),
            ("silk satin", "SATIN_WEAVE"),
            ("silk", "SATIN_WEAVE"),
            ("188 gsm satin", "SATIN_WEAVE"),
            ("lightweight silk satin", "SILK_SATIN_88"),
            ("lightweight silk", "SILK_SATIN_88"),
            ("88 gsm silk", "SILK_SATIN_88"),
            ("88 gsm satin", "SILK_SATIN_88"),
            ("Silk Satin (88 GSM)", "SILK_SATIN_88"),
            ("lightweight silk chiffon", "SILK_CHIFFON"),
            ("sheer silk", "SILK_CHIFFON"),
            ("silk chiffon", "SILK_CHIFFON"),
            ("wool gabardine", "WOOL_GABARDINE"),
        ):
            with self.subTest(label=label):
                self.assertEqual(settings.match_fabric(label), key)

    def test_silk_satin_fast_measurements(self):
        from angelo_agent.cloth_aniso_cage import get_fabric_grain_ratios

        key = "SILK_SATIN_88"
        self.assertEqual(fabrics.FABRIC_UI_CHOICES[-1], (key, "Silk Satin (88 GSM)"))
        silk = fabrics.resolve_fabric_physics(key)
        self.assertEqual((silk["gsm"], silk["thickness_mm"], silk["drape_coeff"]), (88, .223, .31))
        # S2 FAST warp/weft rigidity in µN·m and elongation at 100 gf/cm (98.0665 N/m).
        self.assertAlmostEqual(silk["flexural_rigidity_unm"], (4.622 + 1.684) / 2, places=2)
        self.assertEqual(silk["warp_stiffness_nm"], round(98.0665 / .038))
        self.assertEqual(silk["weft_stiffness_nm"], round(98.0665 / .05567))
        self.assertIn("Kuijpers", silk["citation"])
        self.assertEqual(get_fabric_grain_ratios(key), get_fabric_grain_ratios("SATIN_WEAVE"))
        satin = fabrics.resolve_fabric_physics("SATIN_WEAVE")
        for name in ("friction_skin", "friction_cloth", "damping", "clearance_mm", "recommended_layer"):
            self.assertEqual(silk[name], satin[name])

    def test_unknown_negated_and_mixed_labels_need_a_choice(self):
        for label in ("", "jacket", "cotton", "not leather", "leatherless", "soft and heavy leather",
                      "silk + leather", "cotton + leather", "denim and leather", "fleece or poplin",
                      "lightweight silk and wool", "88 gsm cotton satin", "not lightweight silk"):
            with self.subTest(label=label):
                self.assertIsNone(settings.match_fabric(label))

    def test_explicit_then_saved_then_sewn_then_fallback(self):
        garment = self.garment
        resolve = settings.resolve_garment_fabric
        self.assertEqual(resolve(garment), (None, {}))
        garment.data[PATTERN_META_PROP] = "bad metadata"
        self.assertEqual(resolve(garment, fallback="HEAVY_DENIM"), ("HEAVY_DENIM", {}))
        garment.data[PATTERN_META_PROP] = json.dumps({"fabric_preset": "COTTON_JERSEY"})
        self.assertEqual(resolve(garment, "AUTO", fallback="HEAVY_DENIM"), ("COTTON_JERSEY", {}))
        self.assertNotIn(settings.FABRIC_PROP, garment.data)
        settings.save_settings(garment, "JACKET_LEATHER", {"gsm": 590, "stretch_scale": 1.0})
        saved = json.loads(garment.data[settings.FABRIC_PROP])
        self.assertEqual(saved["controls"], {"gsm": 590})
        self.assertEqual(resolve(garment, "AUTO"), ("JACKET_LEATHER", {"gsm": 590}))
        self.assertEqual(resolve(garment, "LEATHER_SOFT"), ("LEATHER_SOFT", {}))
        self.assertEqual(resolve(garment), ("JACKET_LEATHER", {"gsm": 590}))
        settings.remember_fabric(garment, "JACKET_LEATHER")
        self.assertEqual(resolve(garment), ("JACKET_LEATHER", {"gsm": 590}))
        settings.remember_fabric(garment, "LEATHER_SOFT")
        self.assertEqual(resolve(garment), ("LEATHER_SOFT", {}))

    def test_controls_reach_solver_and_preserve_warp_weft_ratio(self):
        key = "JACKET_LEATHER"
        base = fabrics.resolve_fabric_physics(key)
        settings.save_settings(self.garment, key, {
            "stretch_scale": 1.25, "bend_scale": 0.5, "thickness_mm": 1.2,
            "friction_skin": 0.41, "friction_cloth": 0.29, "damping": 0.2,
        })
        _, changes = settings.resolve_garment_fabric(self.garment)
        tuned = fabrics.resolve_fabric_physics(key, overrides=changes)
        for axis in ("warp_stiffness_nm", "weft_stiffness_nm"):
            self.assertAlmostEqual(tuned[axis], base[axis] * 1.25)
        self.assertAlmostEqual(tuned["stretch_compliance"], base["stretch_compliance"] / 1.25)
        self.assertAlmostEqual(tuned["bend_compliance"], base["bend_compliance"] * 2)
        self.assertAlmostEqual(tuned["thickness_m"], 0.0012)
        self.assertEqual(tuned["friction_skin"], 0.41)
        self.assertEqual(tuned["friction_cloth"], 0.29)
        self.assertEqual(tuned["damping"], 0.2)

    def test_refit_sliders_compose_with_saved_settings_for_one_solve(self):
        key = "JACKET_LEATHER"
        settings.save_settings(self.garment, key, {"stretch_scale": 1.2, "bend_scale": 1.4})
        _, saved = settings.resolve_garment_fabric(self.garment)
        self.assertEqual(settings.refit_overrides(key, saved, 0.82, 0.35), saved)
        changed = settings.refit_overrides(key, saved, 0.41, 0.70)
        for axis in ("warp_stiffness_nm", "weft_stiffness_nm"):
            self.assertAlmostEqual(changed[axis], saved[axis] / 2)
        self.assertAlmostEqual(changed["bending_length_cm"] ** 3, 2 * saved["bending_length_cm"] ** 3)
        self.assertEqual(settings.resolve_garment_fabric(self.garment), (key, saved))

    def test_invalid_changes_leave_previous_selection_intact(self):
        settings.remember_fabric(self.garment, "WOOL_GABARDINE")
        for invalid in ({"missing": 0}, {"bend_scale": 0.29}, {"stretch_scale": 2.1},
                        {"hem_support": -.01}, {"hem_support": 4.01}, {"hem_support": False},
                        {"friction_skin": True}, {"gsm": "500"}, {"thickness_mm": -1},
                        {"damping": float("nan")}, {"friction_cloth": float("inf")}):
            with self.subTest(controls=invalid), self.assertRaises(ValueError):
                settings.save_settings(self.garment, "JACKET_LEATHER", invalid)
        self.assertEqual(settings.resolve_garment_fabric(self.garment), ("WOOL_GABARDINE", {}))

    def test_damaged_saved_settings_raise_instead_of_silently_using_fallback(self):
        valid = {"version": 1, "preset": "LEATHER_HEAVY", "controls": {}}
        for raw in ("{", "[]", "{}", json.dumps(dict(valid, version=2)),
                    json.dumps(dict(valid, preset="UNKNOWN")), json.dumps(dict(valid, controls={"gsm": 0}))):
            self.garment.data[settings.FABRIC_PROP] = raw
            with self.subTest(raw=raw), self.assertRaisesRegex(ValueError, "Fabric Physics"):
                settings.resolve_garment_fabric(self.garment, fallback="COTTON_JERSEY")


if __name__ == "__main__":
    unittest.main()
