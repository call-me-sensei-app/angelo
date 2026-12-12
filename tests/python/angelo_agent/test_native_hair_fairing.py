# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""JSON authoring contract and geometry invariants for finished hair surfaces."""

import suite_isolation  # noqa: F401

import ast
import json
import math
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    hair_sculpt_spec_fairing as fairing,
    hair_sculpt_spec_facing as facing,
    hair_sculpt_spec_prongs as prongs,
    hair_sculpt_spec_runner as runner,
    hair_sculpt_spec_shader as shader,
    hair_sculpt_spec_sheets as sheets,
)
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402


def _spec(**fields):
    lock = dict(id="Wave", view="front", center_px=[[0, 1], [4, 10]], widths_px=[3, 0], **fields)
    return {"head_object": "Head", "cameras": {"front": "Cam"}, "layers": [{"name": "Fringe", "locks": [lock]}]}


def _operation(spec):
    return {
        "kind": "stylized_hair_spec", "target": None,
        "parameters": {
            "head_object": "scn:" + "a" * 32 + ":10", "cameras": ["scn:" + "a" * 32 + ":11"],
            "camera_views": ["front"], "spec_json": json.dumps(spec), "name": "Hair", "alias": "hair",
        },
    }


def _bent_lock():
    vertices, groups = [], []
    for i, y in enumerate((0, 0, 0.008, 0, 0, 0.009, 0)):
        first = len(vertices)
        groups.append(list(range(first, first + 6)))
        vertices.extend((x, y + depth, 0.01 * i) for depth in (-0.001, 0.001) for x in (-0.002, 0, 0.002))
    groups.append([len(vertices)])
    vertices.append((0, 0, 0.07))
    return vertices, fairing.lock_strip(groups)


class HairFairingContract(unittest.TestCase):
    def test_review_imports_do_not_require_a_package_context(self):
        # The documented -P file entry point has no __package__, even inside Angelo.
        script = Path(runner.__file__).with_name("hair_sculpt_spec_review.py")
        tree = ast.parse(script.read_text(encoding="utf-8"))
        relative = [node.lineno for node in ast.walk(tree) if isinstance(node, ast.ImportFrom) and node.level]
        self.assertEqual(relative, [], "Standalone review imports must be absolute")

    def test_scope_replaces_inherited_config_and_can_disable(self):
        self.assertIsNone(fairing.settings({}))
        spec = _spec(silhouette_fairing={"max_shift_mm": 3})
        spec["silhouette_fairing"] = {"max_shift_mm": 1, "target_turn_deg": 35, "range_v": [0.25, 0.8]}
        layer = spec["layers"][0]
        layer["silhouette_fairing"] = False
        saved = json.dumps(spec)
        self.assertEqual(fairing.settings(spec), (0.001, 35, (0.25, 0.8)))
        self.assertIsNone(fairing.settings(layer, fairing.settings(spec)))
        self.assertEqual(fairing.settings(layer["locks"][0], fairing.settings(spec)), (0.003, 25, (0, 1)))
        runner.validate_hair_spec(spec)
        self.assertEqual(validate_operation(_operation(spec))["parameters"]["spec_json"], saved)
        self.assertEqual(json.dumps(spec), saved)

    def test_refuse_bad_settings_before_scene_execution(self):
        invalid = [
            None, True, 0, {}, {"max_shift_mm": True}, {"max_shift_mm": -1}, {"max_shift_mm": 11},
            {"max_shift_mm": float("nan")}, {"max_shift_mm": 1, "typo": 2},
            {"max_shift_mm": 1, "target_turn_deg": 4}, {"max_shift_mm": 1, "target_turn_deg": "22"},
        ]
        for span in ([1, 0], [0.5, 0.5], [0, 1.1], [0], [0, False], "all"):
            invalid.append({"max_shift_mm": 2, "range_v": span})
        for value in invalid:
            with self.subTest(value=value):
                spec = _spec(silhouette_fairing=value)
                with self.assertRaisesRegex(RefusalError, "silhouette_fairing"):
                    runner.validate_hair_spec(spec)
                with self.assertRaisesRegex(ValueError, "silhouette_fairing"):
                    validate_operation(_operation(spec))

    def test_work_and_thickness_limits_are_opt_in(self):
        strand = {"points_xyz": [[0, 0, 0], [0, 0, 0.2]]}
        for opts in (dict(samples_v=65), dict(thickness_mm=0), dict(strands=[strand] * 2, subdiv_u=17),
                     dict(strands=[strand] * 64, samples_v=64, subdiv_u=16)):
            spec = _spec(**opts)
            runner.validate_hair_spec(spec)
            spec["layers"][0]["silhouette_fairing"] = {"max_shift_mm": 1}
            with self.assertRaisesRegex(RefusalError, "silhouette_fairing"):
                runner.validate_hair_spec(spec)

    def test_summary_ranks_and_bounds_results(self):
        self.assertIsNone(fairing.summarize([{"id": "without"}]))
        measurements = [{"strand": i, "turn_deg": i + 1} for i in range(8)]
        record = {"id": "Cap", "layer": "A", "fairing": {
            "before": measurements, "after": measurements, "max_shift_mm": 0, "limited_by": [],
        }}
        report = fairing.summarize([record])
        self.assertEqual((report["locks"], report["strands"], report["max_shift_mm"]), (1, 8, 0))
        self.assertEqual([r["strand"] for r in report["worst"]], [7, 6, 5, 4, 3, 2])


class HairFairingGeometry(unittest.TestCase):
    def test_budget_pins_width_pairs_and_determinism(self):
        original, strip = _bent_lock()
        saved = list(original)
        result = fairing.fair_strips(original, [strip], 0.003, 25)
        self.assertEqual(result, fairing.fair_strips(original, [strip], 0.003, 25))
        self.assertEqual(original, saved)
        self.assertEqual(result[:6], original[:6])
        self.assertEqual(result[-1], original[-1])
        self.assertLessEqual(max(map(math.dist, original, result)), 0.003000001)
        for row in strip:
            for a, b in row:
                self.assertAlmostEqual(math.dist(result[a], result[b]), math.dist(original[a], original[b]))
        self.assertLess(fairing.bends(result, [strip])[0]["turn_deg"],
                        fairing.bends(original, [strip])[0]["turn_deg"])

    def test_measure_only_straight_and_pinned_regions(self):
        points, strip = _bent_lock()
        self.assertEqual(fairing.fair_strips(points, [strip], 0, 20), points)
        result = fairing.fair_strips(points, [strip], 0.004, 20, (3 / 7, 6 / 7))
        self.assertEqual(result[:24], points[:24])
        self.assertEqual(result[36:], points[36:])
        self.assertNotEqual(result[30:36], points[30:36])
        straight = [(x, 0, z) for x, _, z in points]
        self.assertEqual(fairing.fair_strips(straight, [strip], 0.004, 25), straight)

    def test_includes_last_turn_before_collapsed_tip(self):
        points, strip = _bent_lock()
        points = [(x, 0, z) for x, _, z in points]
        points[-1] = (0.01, 0, 0.06)
        peak = fairing.bends(points, [strip])[0]
        self.assertEqual(peak["ring"], len(strip) - 2)
        self.assertAlmostEqual(peak["v"], 6 / 7, places=5)
        self.assertGreaterEqual(peak["turn_deg"], 90)

    def test_sheet_uses_actual_shared_seams_and_separate_tips(self):
        curves = [[(x, 0.08, 0.18), (x, 0.14, 0.11), (x + 0.02, 0.13, 0.04)] for x in (-0.03, 0, 0.03)]
        data = sheets.build_sculpted_sheet_data(curves, samples_v=11, subdiv_u=4, include_strips=True)
        strips, vertices = data["strips"], data["verts"]
        self.assertEqual(len(strips), 3)
        self.assertEqual({i for strip in strips for row in strip for pair in row for i in pair},
                         set(range(len(vertices))))
        for i in range(data["split_r"] + 1):
            self.assertEqual(strips[0][i][-1], strips[1][i][0])
        self.assertNotEqual(strips[0][-2][-1], strips[1][-2][0])
        result = fairing.fair_strips(vertices, strips, 0.004, 12)
        self.assertNotEqual(result, vertices)
        for strip in strips:
            tip = strip[-1][0][0]
            self.assertEqual(result[tip], vertices[tip])
        for i in data["root_vert_indices"]:
            self.assertEqual(result[i], vertices[i])


class HairDetailControls(unittest.TestCase):
    def test_prong_defaults_and_overrides_round_trip(self):
        strand = {"points_xyz": [[0, 0, 1], [0, 1, 0]]}
        default, custom = [21, 14, 0], [16, 9, 4, 0]
        spec = _spec(prong_widths_mm=default, strands=[
            strand, dict(strand, prong_widths_mm=False), dict(strand, prong_widths_mm=custom),
        ])
        saved = json.dumps(spec)
        lock = spec["layers"][0]["locks"][0]
        self.assertEqual(prongs.profiles(lock), [default, None, custom])
        runner.validate_hair_spec(spec)
        self.assertEqual(validate_operation(_operation(spec))["parameters"]["spec_json"], saved)
        self.assertEqual(json.dumps(spec), saved)

    def test_free_tip_width_is_independent_of_unequal_neighbors(self):
        def sheet(end, profiles=None):
            curves = [[(x, 0.1, 0.21), (x, 0.1, 0.14), (x, 0.1, z)]
                      for x, z in ((-0.03, end), (0.0, 0.07), (0.03, 0.10))]
            return sheets.build_sculpted_sheet_data(
                curves, samples_v=17, subdiv_u=4, split_v=0.5, tip_density_bias=0,
                include_strips=True, prong_profiles=profiles,
            )

        default = sheet(0.04)
        self.assertEqual(default, sheet(0.04, [None] * 3))
        profiles = [None, [24, 12, 0], None]
        built = sheet(0.04, profiles)
        moved = sheet(0.13, profiles)
        for key in ("face_uvs", "faces", "strips", "root_vert_indices", "ring_groups"):
            self.assertEqual(default[key], built[key])
        strip = built["strips"][1]
        for row in strip[:built["split_r"] + 1] + [strip[-1]]:
            for pair in row:
                for idx in pair:
                    self.assertEqual(default["verts"][idx], built["verts"][idx])
        for i in range(10, 16):
            row = strip[i]
            for pair in row:
                for idx in pair:
                    self.assertLess(math.dist(built["verts"][idx], moved["verts"][idx]), 1e-12)
            width = math.dist(built["verts"][row[0][0]], built["verts"][row[-1][0]])
            self.assertAlmostEqual(width * 1000, (16 - i) * 3, places=5)

    def test_bound_view_opens_an_edge_on_spline_and_preserves_root(self):
        pts = [(0.1, 0.0, 0.2 - i * 0.01) for i in range(16)]
        widths = [0.025] * 15 + [0.0]
        axis = (0, -1, 0)
        for nu in (3, 5):
            def rails(factor=None):
                return sheets.build_spline_3d_rails_nu(
                    pts, widths, cross_sections=nu, ref_center=(0, 0, 0.12),
                    face_axis=None if factor is None else (axis, factor),
                )
            before, after = rails(), rails(1)
            self.assertEqual(before, rails(0))
            self.assertEqual([r[0] for r in before], [r[0] for r in after])
            self.assertEqual([r[-1] for r in before], [r[-1] for r in after])
            self.assertAlmostEqual(abs(before[0][10][0] - before[-1][10][0]), 0.0)
            self.assertAlmostEqual(abs(after[0][10][0] - after[-1][10][0]), 0.025)

    def test_roll_stays_continuous_when_view_and_tangent_align(self):
        angles = [0, 35, 85, 89, 91, 92, 98, 110, 112, 113]
        sides = [(math.cos(math.radians(a)), math.sin(math.radians(a)), 0) for a in angles]
        outs = [(-y, x, 0) for x, y, _ in sides]
        sides[5], outs[5] = (0, 0, 1), (1, 0, 0)
        roll = facing.aimed_twists(sides, outs, [7] * len(angles), (0, -1, 0), 1)
        self.assertEqual(roll[0], 7)
        self.assertEqual(roll[5], roll[4])
        self.assertLessEqual(max(abs(a - b) for a, b in zip(roll, roll[1:])), 18)
        self.assertAlmostEqual(roll[-1], 7 - angles[-1])

    def test_detail_errors_are_refused_before_staging(self):
        strand = {"points_xyz": [[0, 0, 1], [0, 1, 0]]}
        invalid = []
        for bad in (None, True, 2, [], [1], [1, 1], [True, 0], [0, 0], [1, False],
                    [5, 0, 0], [float("nan"), 0], [251, 0], [1] * 32 + [0]):
            invalid.append(("prong_widths_mm", _spec(strands=[strand, dict(strand, prong_widths_mm=bad)])))
        invalid.append(("prong_widths_mm", _spec(prong_widths_mm=[10, 0])))
        for bad in (True, None, {}, {"view": "missing"}, {"view": "front", "strength": -1},
                    {"view": "front", "strength": True}, {"view": "front", "weight": 1}):
            invalid.append(("face_view", _spec(mode="spline_3d", face_view=bad)))
        invalid.append(("face_view", _spec(face_view={"view": "front"})))
        for params in (dict(edge_ink_width=0), dict(edge_ink_strength=True), dict(edge_ink_rgb=[1, 2])):
            spec = _spec()
            spec["material"] = dict(highlight_mode="anime_comb", **params)
            invalid.append(("edge_ink", spec))
        for key, spec in invalid:
            with self.subTest(key=key, spec=spec):
                with self.assertRaisesRegex(RefusalError, key):
                    runner.validate_hair_spec(spec)
                with self.assertRaisesRegex(ValueError, key):
                    validate_operation(_operation(spec))

    def test_ink_is_opt_in(self):
        cfg = shader.parse_anime_hair_shader_cfg({"highlight_mode": "anime_comb"})
        self.assertEqual(cfg["edge_ink_strength"], 0)
        ink = {"edge_ink_width": 0.06, "edge_ink_strength": 0.73, "edge_ink_rgb": (0.01, 0.02, 0.03)}
        parsed = shader.parse_anime_hair_shader_cfg(ink)
        for key, value in ink.items():
            self.assertEqual(parsed[key], value)


if __name__ == "__main__":
    unittest.main()
