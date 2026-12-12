# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Offline guide dynamics and declarative motion recipe contracts."""

import suite_isolation  # noqa: F401

import importlib.util
import json
from pathlib import Path
import sys
import unittest
from unittest import mock

import numpy as np


def _load(module):
    path = Path(__file__).resolve().parents[3] / "scripts/angelo/hair_motion" / (module + ".py")
    spec = importlib.util.spec_from_file_location("hair_motion_" + module, path)
    value = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(value)
    return value


physics = _load("dynamics")
recipe = _load("recipe")
SOFT = dict(pinned=.22, frequency_hz=3., damping_ratio=.31, drag_per_m=.8, max_bend_deg=30.)
Z = [0., 0., 0.]


def _scene():
    return dict(version=1, source_blend="Head.blend", head="Pivot", frames=96, substeps=6,
                gravity_m_s2=[0., 0., -9.81], wind_m_s=[[1, 0, 0, 0]], colliders=["Scalp"],
                clearance_mm=.5, profiles={"soft": SOFT.copy()}, locks={"Curl": {"profile": "soft"}})


class MotionRecipe(unittest.TestCase):
    def test_optional_continuous_contact(self):
        spec = _scene()
        settings = dict(start_arc=.5, gap_mm=.2, release_ms=60)
        spec["strand_contact"] = settings
        self.assertEqual(recipe.read_recipe(json.dumps(spec))[0], spec)
        for invalid in (None, [], {}, dict(settings, unknown=1), dict(settings, start_arc=1.),
                        dict(settings, start_arc=False), dict(settings, release_ms=-1.),
                        dict(settings, release_ms=np.nan), dict(settings, gap_mm=0.), dict(settings, gap_mm=10.)):
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                recipe.validate(dict(spec, strand_contact=invalid))

    def test_override_does_not_modify_other_locks(self):
        data = _scene()
        data["locks"]["Tail"] = dict(profile="soft", damping_ratio=.6)
        original, options = recipe.read_recipe(json.dumps(data).encode())
        self.assertEqual(original, data)
        self.assertEqual(options["Curl"], SOFT)
        self.assertEqual(options["Tail"]["damping_ratio"], .6)

    def test_starter_recipe_uses_spec_ids_and_filters_sheets(self):
        with mock.patch.object(sys, "path", sys.path.copy()):
            builder = _load("from_spec")
        layers = [{"locks": [{"id": "Under", "mode": "spline_3d"}, {"id": "Cap", "mode": "sculpted_sheet"}]},
                  {"locks": [{"id": "Outer", "mode": "spline_3d"}]}]
        spec = dict(layers=layers, head_object="Head", anatomy_colliders=["Head", "Ear"], output_blend="Built.blend")
        result = builder.template(spec)
        self.assertEqual(list(result["locks"]), ["Under", "Outer"])
        self.assertEqual(result["colliders"], ["Head", "Ear"])
        self.assertEqual(result["source_blend"], "Built.blend")
        self.assertEqual(list(builder.template(spec, ["Outer"])["locks"]), ["Outer"])
        with self.assertRaisesRegex(ValueError, "unsupported"):
            builder.template(spec, ["Cap"])

    def test_reject_ambiguous_or_unsafe_inputs(self):
        for field, bad in (("frames", True), ("frames", 601), ("substeps", 0), ("source_blend", "../Head.blend"),
                           ("source_blend", "c:\\A.blend"), ("wind_m_s", []), ("typo", []),
                           ("gravity_m_s2", [float("nan"), 0., 0.]), ("colliders", ["Curl"]),
                           ("wind_m_s", [[5, 0, 0, 0], [5, 1, 0, 0]]), ("wind_m_s", [[98, 0, 0, 0]])):
            with self.subTest(field=field, bad=bad), self.assertRaises(ValueError):
                recipe.validate(dict(_scene(), **{field: bad}))
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            recipe.read_recipe(b'{"a": 1, "a": 2}')

    def test_reject_unknown_options_and_incomplete_profiles(self):
        for key, item in (("pinned", 1), ("frequency_hz", -1), ("drag_per_m", float("inf")),
                          ("profile", "other"), ("dammping", 1)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                data = _scene()
                data["locks"]["Curl"][key] = item
                recipe.validate(data)
        data = _scene()
        del data["profiles"]["soft"]["pinned"]
        with self.assertRaisesRegex(ValueError, "pinned"):
            recipe.validate(data)


class Guides(unittest.TestCase):
    def setUp(self):
        self.down = np.column_stack([np.zeros((9, 2)), np.linspace(0., -.18, 9)])
        self.hook = np.array([[0, 0, 0], [.04, 0, 0], [.08, 0, 0],
                              [.12, 0, -.01], [.14, .015, -.01], [.15, .02, 0]])
        self.heads = np.tile(np.eye(4), (95 * 6 + 1, 1, 1))

    def run_guide(self, guide, gravity=Z, wind=None, heads=None, controls=None):
        bundle = physics.Bundle([guide], [controls or SOFT])
        sequence = physics.advance(bundle, self.heads if heads is None else heads, 24,
                                   wind or [[1, *Z]], gravity, 6)
        return np.array([physics.deform(bundle.rest, t)[0] for t in sequence])

    def test_gravity_sag_unloaded_rest_and_repeatability(self):
        rest = self.run_guide(self.hook)
        a = self.run_guide(self.hook, [0., 0., -9.81])
        b = self.run_guide(self.hook, [0., 0., -9.81])
        np.testing.assert_allclose(rest, np.broadcast_to(self.hook, rest.shape), atol=1e-12)
        np.testing.assert_array_equal(a, b)
        self.assertLess(a[-1, -1, 2], -.002)
        self.assertLess(np.linalg.norm(a[-1] - a[-10]), 1.e-6)

    def test_crosswind_direction_and_return(self):
        def gust(sign):
            return self.run_guide(self.down, wind=[[1, *Z], [8, sign*4, 0., 0.],
                                                    [19, sign*4, 0., 0.], [24, *Z]])
        left, right = gust(-1), gust(1)
        self.assertGreater(right[15, -1, 0], .005)
        np.testing.assert_allclose(left[..., 0], -right[..., 0], atol=1e-12)
        self.assertLess(np.linalg.norm(right[-1] - self.down), 1.e-6)

    def test_rigid_motion_lags_without_wind(self):
        self.heads[:, 0, 3] = np.minimum(.07, (np.arange(len(self.heads)) / 140.)**2)
        moved = self.run_guide(self.down, heads=self.heads)
        self.assertLess(moved[3, -1, 0], -.001)
        self.assertLess(np.linalg.norm(moved[-1] - self.down), 1.e-5)

    def test_mixed_lengths_pin_and_extreme_gust(self):
        bundle = physics.Bundle([self.down, self.hook], [SOFT, SOFT])
        for angles in physics.advance(bundle, self.heads[:61], 24, [[1, 40, -40, 40]], Z, 6):
            moved = physics.deform(bundle.rest, angles)
            np.testing.assert_allclose(moved[:, :2], bundle.rest[:, :2], atol=1.e-12)
            for curve, src in zip(moved, bundle.rest):
                np.testing.assert_allclose(physics.length(np.diff(curve, axis=0)),
                                           physics.length(np.diff(src, axis=0)), atol=1.e-12)
            self.assertLessEqual(float(physics.length(angles).max()), np.pi/6 + 1.e-12)

    def test_ring_clearance_and_width(self):
        row = np.repeat(np.arange(len(self.down)), 2)
        pts = self.down[row] + np.tile([[0., .007, 0.], [0., -.007, 0.]], (len(self.down), 1))
        guide = physics.Section(pts, row)
        bundle = physics.Bundle([guide.center], [SOFT])
        room = np.full((1, 9), .008)
        room[0, :2] = 0.
        bundle.protect(guide.radius[None], room, .001)
        for turn in physics.advance(bundle, self.heads[:43], 24, [[1, 11, 7, 0]], Z, 6):
            curve = physics.deform(bundle.rest, turn)
            out = guide.positions(curve[0], turn[0])
            self.assertLessEqual(physics.length(out - pts).max(), .007 + 1.e-12)
            np.testing.assert_allclose(physics.length(out[::2] - out[1::2]), .014, atol=1.e-12)

    def test_wall_rows_and_refusals(self):
        wall = dict(n_u=3, n_v=4, tip_collapsed=True, thickened=True)
        expected = [0]*3 + [1]*3 + [2]*3
        self.assertEqual(physics.wall_rows(wall, 19).tolist(), 2*expected + [3])
        self.assertEqual(physics.wall_rows(dict(wall, tip_collapsed=False), 24).tolist(),
                         2*(expected + [3]*3))
        with self.assertRaises(ValueError):
            physics.wall_rows(wall, 24)
        with self.assertRaises(ValueError):
            physics.Section(self.down, np.arange(9) + 1)
        with self.assertRaises(ValueError):
            physics.Section(np.zeros((9, 3)), np.arange(9))


class SecondaryResponse(unittest.TestCase):
    def setUp(self):
        self.guide = np.column_stack([np.zeros((20, 2)), np.linspace(0, -.18, 20)])
        self.settings = dict(tip_follow=.9, tip_frequency_hz=3., tip_damping_ratio=.41, neighbor_strength=.8)
        self.heads = np.tile(np.eye(4), (63*6 + 1, 1, 1))

    def test_response_is_optional_and_strict(self):
        data = _scene()
        self.assertEqual(recipe.validate(dict(data, response=self.settings)), recipe.validate(data))
        for bad in (False, -.01, .26):
            with self.subTest(invalid=bad), self.assertRaises(ValueError):
                recipe.validate(dict(data, max_section_compression=bad))
        for bad in (None, {}, [], dict(self.settings, tip_follow=True), dict(self.settings, tip_follow=1.1),
                    dict(self.settings, tip_frequency_hz=0), dict(self.settings, tip_damping_ratio=float('nan')),
                    dict(self.settings, neighbor_strength=-.3), dict(self.settings, typo=1)):
            with self.subTest(invalid=bad), self.assertRaises(ValueError):
                recipe.validate(dict(data, response=bad))

    def test_tip_lag_bounds_length_and_zero_follow_parity(self):
        def take(response):
            bundle = physics.Bundle([self.guide], [SOFT])
            data = physics.bend_sequence(bundle, self.heads, 24, [[1, 4, 0, 0], [6, *Z]], Z, 6, response)
            return np.array([bundle.turns(b) for b in data])
        original = take(None)
        np.testing.assert_array_equal(original, take(dict(self.settings, tip_follow=0)))
        response = take(self.settings)
        self.assertLess(abs(response[1, 0, -1, 1]), .5 * abs(original[1, 0, -1, 1]))
        self.assertLessEqual(physics.length(response).max(), np.pi/6 + 1.e-10)
        np.testing.assert_array_equal(response[:, 0, 0], 0.)
        self.assertLess(physics.length(response[-1]).max(), 1.e-6)
        for turns in response:
            positions = physics.deform(self.guide[None], turns)
            np.testing.assert_allclose(physics.length(np.diff(positions, axis=1)),
                                       physics.length(np.diff(self.guide[None], axis=1)), atol=1.e-12)

    def test_opposing_gust_closes_less_while_common_motion_is_preserved(self):
        peers = _load("neighbors")
        bundle = physics.Bundle([self.guide, self.guide + [.012, 0, 0]], [SOFT]*2)
        radius = np.full(bundle.rest.shape[:2], .006)
        modes = np.zeros((6, 2, 2, 3))
        # The rows touch at rest. A common swing in the YZ plane preserves
        # the gap exactly. A tilt into the XZ plane can close it diagonally.
        modes[1, :, :, 0] = -.08
        modes[4, :, :, 1] = -.08
        modes[5] = -modes[4]
        modes[2, 0, :, 1] = -.09
        modes[2, 1, :, 1] = .09
        modes[3] = -modes[2]
        original = modes.copy()
        report = peers.separate(bundle, modes, radius, .8)
        self.assertGreater(report["pairs"], 0)
        self.assertLess(report["after_mm"], report["before_mm"])
        np.testing.assert_allclose(modes[[0, 1, 3]], original[[0, 1, 3]], atol=1.e-12)
        np.testing.assert_allclose(modes[4], -modes[5, ::-1], atol=1.e-12)
        self.assertTrue(np.all(modes[4, :, :, 1] < 0.))
        after = physics.deform(bundle.rest, bundle.turns(modes[2]))
        self.assertLess(after[0, -1, 0], after[1, -1, 0])
        self.assertAlmostEqual(after[0, -1, 0], .012 - after[1, -1, 0])

    def test_mixed_guide_counts_zero_limits_and_isolation(self):
        peers = _load("neighbors")
        builder = physics.Bundle([self.guide, self.guide[::2]+[.01, 0, 0], self.guide+[1, 0, 0]],
                                 [SOFT, dict(SOFT, max_bend_deg=0.), SOFT])
        modes = np.zeros((2, 3, 1, 3))
        modes[1, [0, 2], 0, 1] = -.13
        peers.separate(builder, modes, np.full(builder.rest.shape[:2], .006), .7)
        self.assertLess(abs(modes[1, 0, 0, 1]), .13)
        self.assertEqual(modes[1, 2, 0, 1], -.13)
        np.testing.assert_array_equal(modes[:, 1], 0.)
        solo = physics.Bundle([self.guide], [SOFT])
        self.assertEqual(peers.separate(solo, modes[:, :1], np.zeros((1, 20)), .9)["pairs"], 0)


if __name__ == "__main__":
    unittest.main()
