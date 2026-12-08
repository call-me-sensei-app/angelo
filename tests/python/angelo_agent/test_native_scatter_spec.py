# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Rule-based scattering's rules, layers and biome files (``scatter_spec``), without Blender.

Contract: doc/angelo/scatter.rst. Each rule is a factor from 0 to 1 on a layer's density, built as geometry nodes
(``scatter_nodes``) with the same Hermite smoothstep as the Map Range node's Smooth Step; the functions here are that
math in NumPy, which the rule audit and these tests use. A biome file (``angelo-biome/1``) holds layers whose assets are
Library items (an id or a search) or objects by name, never a scene handle.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import math
import sys
import unittest
from pathlib import Path

import numpy as np

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import read_only  # noqa: E402
from angelo_agent import scatter_spec as spec  # noqa: E402

H = "scn:" + "a" * 32 + ":1"


def layer(**overrides):
    base = {"name": "Pines", "assets": [{"object": H}], "density": 0.05}
    base.update(overrides)
    return base


class RuleMathTests(unittest.TestCase):
    def test_band_is_hard_without_softness_and_hermite_with_it(self):
        x = np.array([9.9, 10.0, 20.0, 30.0, 30.1])
        self.assertEqual(list(spec.band(x, 10.0, 30.0, 0.0)), [0.0, 1.0, 1.0, 1.0, 0.0])
        soft = spec.band(np.array([5.0, 7.5, 10.0, 32.5]), 10.0, 30.0, 5.0)
        self.assertAlmostEqual(soft[0], 0.0)
        self.assertAlmostEqual(soft[1], 0.5)   # Halfway up the soft edge.
        self.assertAlmostEqual(soft[2], 1.0)
        self.assertAlmostEqual(soft[3], 0.5)

    def test_slope_in_degrees_from_normals(self):
        normals = np.array([[0, 0, 1], [1, 0, 0], [0, -1, 1] / np.sqrt(2), [0, 0, -1]], dtype=np.float64)
        self.assertTrue(np.allclose(spec.slope_degrees(normals), [0.0, 90.0, 45.0, 180.0]))

    def test_slope_rule(self):
        normals = np.array([[0, 0, 1], [math.sin(math.radians(30)), 0, math.cos(math.radians(30))], [1, 0, 0]])
        factor = spec.factor({"slope": {"min": 0, "max": 35}}, normals=normals, positions=np.zeros((3, 3)))
        self.assertEqual(list(factor), [1.0, 1.0, 0.0])

    def test_height_rule_absolute_and_relative(self):
        positions = np.array([[0, 0, 0.0], [0, 0, 50.0], [0, 0, 100.0]])
        up = np.tile([0.0, 0.0, 1.0], (3, 1))
        self.assertEqual(list(spec.factor({"height": {"min": 40, "max": 200}}, normals=up, positions=positions)),
                         [0.0, 1.0, 1.0])
        relative = {"height": {"min": 0.0, "max": 0.6, "relative": True}}
        self.assertEqual(list(spec.factor(relative, normals=up, positions=positions)), [1.0, 1.0, 0.0])

    def test_distance_keep_away_and_near(self):
        distances = np.array([0.5, 2.0, 3.0, 10.0])
        keep = spec.distance_factor(distances, {"keep_away": 2.0, "falloff": 2.0})
        self.assertEqual(keep[0], 0.0)
        self.assertAlmostEqual(keep[2], 0.5)
        self.assertEqual(keep[3], 1.0)
        near = spec.distance_factor(distances, {"near": 2.0, "falloff": 0.0})
        self.assertEqual(list(near), [1.0, 1.0, 0.0, 0.0])

    def test_mask_with_invert(self):
        values = np.array([0.0, 0.25, 1.0])
        self.assertEqual(list(spec.mask_factor(values, {"name": "Paths"})), [0.0, 0.25, 1.0])
        self.assertEqual(list(spec.mask_factor(values, {"name": "Paths", "invert": True})), [1.0, 0.75, 0.0])

    def test_rules_multiply(self):
        normals = np.array([[0, 0, 1], [1, 0, 0]], dtype=np.float64)
        positions = np.array([[0, 0, 100.0], [0, 0, 100.0]])
        rules = {"slope": {"min": 0, "max": 35}, "height": {"min": 0, "max": 50}}
        self.assertEqual(list(spec.factor(rules, normals=normals, positions=positions)), [0.0, 0.0])


class LayerTests(unittest.TestCase):
    def test_defaults(self):
        checked = spec.check_layer(layer())
        self.assertEqual(checked["spacing"], spec.DEFAULT_SPACING)
        self.assertEqual(checked["transform"], read_only.thawed(spec.DEFAULT_TRANSFORM))
        self.assertEqual(checked["rules"], {})
        self.assertEqual(checked["assets"], [{"object": H, "weight": 1.0}])
        self.assertEqual(checked["wind"], spec.DEFAULT_WIND)   # Sways fully unless the layer says otherwise.

    def test_a_refusal_keeps_its_template_and_fields(self):
        error = spec.refusal("{asset} cannot be copied as it is scattered: {why}", code="UNSUPPORTED", asset="Rock",
                             why="it instances its children on its verts")
        self.assertEqual(str(error), "Rock cannot be copied as it is scattered: it instances its children on its verts")
        self.assertEqual(error.code, "UNSUPPORTED")
        self.assertEqual(error.display, ("{asset} cannot be copied as it is scattered: {why}",
                                         {"asset": "Rock", "why": "it instances its children on its verts"}))
        self.assertIsNone(spec.ScatterError("plain", code="VALIDATION").display)

    def test_wind_is_a_share_from_0_to_1(self):
        self.assertEqual(spec.check_layer(layer(wind=0))["wind"], 0.0)
        self.assertEqual(spec.check_layer(layer(wind=0.35))["wind"], 0.35)
        for bad in (-0.1, 1.5, True, "a lot", float("nan")):
            with self.subTest(bad=bad), self.assertRaisesRegex(spec.ScatterError, "wind"):
                spec.check_layer(layer(wind=bad))

    def test_presets_keep_stones_still_and_let_grass_sway(self):
        # Every preset says how each layer sways: some still (stones, shells, logs), some swaying (grasses).
        winds = [item["wind"] for path in sorted(spec.PRESET_DIR.glob("*.angelo-biome.json"))
                 for item in spec.load_biome(path.read_text(encoding="utf-8"))["layers"]]
        self.assertIn(0.0, winds)
        self.assertIn(1.0, winds)
        self.assertTrue(all(0.0 <= value <= 1.0 for value in winds))

    def test_refusals_name_the_field_and_the_fix(self):
        cases = [
            (layer(density=0), "density"),
            (layer(density=spec.MAX_DENSITY * 2), "density"),
            (layer(assets=[]), "assets"),
            (layer(assets=[{"object": H, "library_id": "x"}]), "exactly one of"),
            (layer(rules={"slope": {"min": 50, "max": 10}}), "slope"),
            (layer(rules={"wind": {}}), "rules take"),
            (layer(transform={"scale": [2.0, 1.0]}), "scale"),
            (layer(transform={"align": 1.5}), "align"),
            (layer(name=""), "name"),
        ]
        for value, words in cases:
            with self.subTest(words=words), self.assertRaisesRegex(spec.ScatterError, words):
                spec.check_layer(value)

    def test_origin_radius_reaches_the_farthest_corner_about_the_origin(self):
        centred = [(x, y, z) for x in (-0.5, 0.5) for y in (-0.5, 0.5) for z in (0.0, 2.0)]
        self.assertAlmostEqual(spec.origin_radius(centred, 1.0), math.hypot(0.5, 0.5))   # As the old half diagonal.
        self.assertAlmostEqual(spec.origin_radius(centred, 2.0, 0.5), math.hypot(0.5, 0.5))
        self.assertAlmostEqual(spec.origin_radius(centred, 1.0, planar=False), math.sqrt(0.5 + 4.0))
        off = [(x + 3.0, y, 0.0) for x in (-0.5, 0.5) for y in (-0.5, 0.5)]   # A mesh beside its origin.
        self.assertAlmostEqual(spec.origin_radius(off, 1.0), math.hypot(3.5, 0.5))
        self.assertEqual(spec.origin_radius(off, 1.0, 0.0), 0.0)

    def test_a_tilted_instance_reaches_by_its_height(self):
        # Two 4 m posts on a 0.1 m base: upright they reach 0.07 m; tilted 30 degrees on both axes the top leans by
        # arccos(cos^2 30), so the reach grows by 4 sin of that, and every rotation within it stays inside.
        post = [(x, y, z) for x in (-0.05, 0.05) for y in (-0.05, 0.05) for z in (0.0, 4.0)]
        self.assertAlmostEqual(spec.origin_radius(post, 1.0), math.hypot(0.05, 0.05))
        lean = spec.lean({"transform": {"tilt": 30.0, "align": 0.0}})
        self.assertAlmostEqual(lean, math.acos(math.cos(math.radians(30.0)) ** 2))
        reach = spec.origin_radius(post, 1.0, leaning=lean)
        self.assertAlmostEqual(reach, math.hypot(0.05, 0.05) + 4.0 * math.sin(lean))
        tilt = math.radians(30.0)
        for a in (-tilt, 0.0, tilt):
            for b in (-tilt, 0.0, tilt):
                ca, sa, cb, sb = math.cos(a), math.sin(a), math.cos(b), math.sin(b)
                for x, y, z in post:   # Rotate about X by a, then Y by b; the ground reach of each corner.
                    y1, z1 = y * ca - z * sa, y * sa + z * ca
                    x2 = x * cb + z1 * sb
                    self.assertLessEqual(math.hypot(x2, y1), reach + 1e-9)
        self.assertEqual(spec.lean({"transform": {"tilt": 0.0, "align": 0.0}}), 0.0)

    def test_alignment_leans_by_the_steepest_slope_it_stands_on(self):
        # Aligned fully to ground whose steepest reachable face is 30 degrees, an instance leans 30; half aligned,
        # half as far; the cap of 90 applies after alignment and tilt are added, so half aligned to a 150 degree
        # overhang leans 75 (not half of a slope first capped at 90).
        self.assertAlmostEqual(spec.lean({"transform": {"align": 1.0}}, 30.0), math.radians(30.0))
        self.assertAlmostEqual(spec.lean({"transform": {"align": 0.5}}, 30.0), math.radians(15.0))
        self.assertAlmostEqual(spec.lean({"transform": {"align": 0.5}}, 150.0), math.radians(75.0))
        self.assertAlmostEqual(spec.lean({"transform": {"align": 1.0, "tilt": 45.0}}, 60.0), math.pi / 2)
        self.assertAlmostEqual(spec.lean({"transform": {"align": 1.0}}), math.pi / 2)   # Unknown ground: any slope.
        # Two 4 m posts on faces leaning 30 degrees toward each other: their radius covers the lean.
        post = [(x, y, z) for x in (-0.05, 0.05) for y in (-0.05, 0.05) for z in (0.0, 4.0)]
        reach = spec.origin_radius(post, 1.0, leaning=spec.lean({"transform": {"align": 1.0}}, 30.0))
        self.assertGreaterEqual(reach, 4.0 * math.sin(math.radians(30.0)))

    def test_two_layers_never_share_a_random_stream(self):
        # Layer 0 with seed 0 and layer 1 with the seed that lines its offsets up with layer 0's (for the same choice:
        # L * MIX[0] = -16 * MIX[1] modulo 2^31) would draw the same numbers; refused, naming both.
        aligned = (-16 * spec.MIX[1] * pow(spec.MIX[0], -1, spec.SEED_RANGE)) % spec.SEED_RANGE
        with self.assertRaisesRegex(spec.ScatterError, "same random numbers"):
            spec.check_layers([layer(name="A", seed=0), layer(name="B", seed=aligned)])
        offsets = spec.stream_offsets(spec.check_layers([layer(name="A", seed=0), layer(name="B", seed=0)]))
        self.assertEqual(len(set(offsets.values())), len(offsets))
        for seed in (0, 1, 2 ** 31 - 1):   # One-to-one in the layer's seed for each choice.
            self.assertNotEqual(spec.offset(seed, 3), spec.offset(seed + 1 if seed < 2 ** 31 - 1 else 0, 3))

    def test_every_weight_can_be_drawn(self):
        with self.assertRaisesRegex(spec.ScatterError, "millionth"):
            spec.check_layer(layer(assets=[{"object": H, "weight": 1.0}, {"object": H, "weight": 1e-20},
                                           {"object": H, "weight": 1.0}]))
        spec.check_layer(layer(assets=[{"object": H, "weight": 1.0}, {"object": H, "weight": 1e-5}]))

    def test_collision_radius_from_footprint_scale_and_spacing(self):
        # A 4 x 2 footprint: half its diagonal in the ground plane, times the largest scale and the spacing.
        radius = spec.collision_radius((4.0, 2.0, 9.0), scale_max=1.5, spacing=1.0)
        self.assertAlmostEqual(radius, math.hypot(2.0, 1.0) * 1.5)

    def test_layers_are_capped(self):
        with self.assertRaisesRegex(spec.ScatterError, "layers"):
            spec.check_layers([layer(name="L%d" % i) for i in range(spec.MAX_LAYERS + 1)])
        with self.assertRaisesRegex(spec.ScatterError, "twice"):
            spec.check_layers([layer(), layer()])


class BiomeTests(unittest.TestCase):
    def biome(self):
        return {"schema": spec.BIOME_SCHEMA, "name": "Conifer slopes", "description": "Pines on steep ground",
                "layers": [layer(assets=[{"query": "pine tree", "kind": "model"}],
                                 rules={"slope": {"min": 10, "max": 40, "soft": 5}}),
                           layer(name="Rocks", assets=[{"library_id": "toonlab:rock-07"}], density=0.2)]}

    def test_round_trip(self):
        text = spec.dump_biome(self.biome())
        self.assertEqual(spec.load_biome(text), spec.load_biome(spec.dump_biome(spec.load_biome(text))))
        self.assertEqual(json.loads(text)["schema"], "angelo-biome/1")

    def test_a_file_never_holds_a_scene_handle(self):
        biome = self.biome()
        biome["layers"][0]["assets"] = [{"object": H}]
        with self.assertRaisesRegex(spec.ScatterError, "object_name"):
            spec.load_biome(json.dumps(biome))
        biome["layers"][0]["assets"] = [{"object_name": "My Pine"}]
        self.assertEqual(spec.load_biome(json.dumps(biome))["layers"][0]["assets"][0]["object_name"], "My Pine")

    def test_unknown_schema_and_size_are_refused(self):
        biome = self.biome()
        biome["schema"] = "angelo-biome/9"
        with self.assertRaisesRegex(spec.ScatterError, "angelo-biome/1"):
            spec.load_biome(json.dumps(biome))
        with self.assertRaisesRegex(spec.ScatterError, "KiB"):
            spec.load_biome(" " * (spec.MAX_BIOME_BYTES + 1))

    def test_shipped_presets_load_and_use_no_scene_objects(self):
        names = set()
        for path in sorted(spec.PRESET_DIR.glob("*.angelo-biome.json")):
            biome = spec.load_biome(path.read_text(encoding="utf-8"))
            names.add(biome["name"])
            for item in biome["layers"]:
                for asset in item["assets"]:
                    self.assertTrue({"query", "library_id"} & set(asset), path.name)
            self.assertLess(path.stat().st_size, spec.MAX_BIOME_BYTES)
        self.assertGreaterEqual(len(names), 6)


if __name__ == "__main__":
    unittest.main()
