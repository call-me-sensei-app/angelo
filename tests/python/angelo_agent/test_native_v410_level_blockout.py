# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Native pure-Python verification suite for Entry #8 (Game Level Design & Greybox Blockout Toolkit)."""

import json
import math
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts" / "addons_core"))

from angelo_agent import measure_tool_spec
from angelo_agent.studios.level_blockout import (
    LD_SHAPES,
    booleans,
    card_section,
    shapes,
    spec,
    traversal,
)


class TestLevelBlockoutToolkit(unittest.TestCase):
    def test_traversal_all_verdicts_and_measure_contract(self):
        # 1. WALKABLE gentle ramp (continuous_surface=True, 26.6° < 42°)
        w = traversal.evaluate_traversal([0, 0, 0], [4.0, 0, 2.0], "FPS_STANDARD", continuous_surface=True)
        self.assertEqual(w["verdict"], "WALKABLE")
        self.assertTrue(w["reachable"])

        # 2. STEP_UP short ledge (0.30m <= step_height 0.35m)
        s = traversal.evaluate_traversal([0, 0, 0], [0.5, 0, 0.30], "FPS_STANDARD")
        self.assertEqual(s["verdict"], "STEP_UP")

        # 3. JUMPABLE gap (3.2m flat < 3.8m jump_distance)
        j = traversal.evaluate_traversal([0, 0, 0], [3.2, 0, 0.0], "FPS_STANDARD")
        self.assertEqual(j["verdict"], "JUMPABLE")
        self.assertEqual(len(j["arc_points"]), 17)

        # 4. Sprinting extends jump reach from 3.8m to 5.4m
        j_walk = traversal.evaluate_traversal([0, 0, 0], [4.8, 0, 0.0], "FPS_STANDARD", sprinting=False)
        j_sprint = traversal.evaluate_traversal([0, 0, 0], [4.8, 0, 0.0], "FPS_STANDARD", sprinting=True)
        self.assertEqual(j_walk["verdict"], "UNREACHABLE")
        self.assertEqual(j_sprint["verdict"], "JUMPABLE")

        # 5. MANTLE ledge (1.8m > jump_height 1.2m, <= mantle_height 2.2m)
        m = traversal.evaluate_traversal([0, 0, 0], [0.8, 0, 1.8], "FPS_STANDARD")
        self.assertEqual(m["verdict"], "MANTLE")

        # 6. TOO_STEEP continuous slope (60° > 42°)
        st = traversal.evaluate_traversal([0, 0, 0], [1.5, 0, 2.8], "FPS_STANDARD", continuous_surface=True)
        self.assertEqual(st["verdict"], "TOO_STEEP")

        # 7. Headroom ceiling blocks jump/passage
        blocked = traversal.evaluate_traversal([0, 0, 0], [2.0, 0, 0.0], "FPS_STANDARD", ceiling_z=0.9)
        self.assertEqual(blocked["verdict"], "UNREACHABLE")
        self.assertFalse(blocked["headroom_ok"])

        # 8. angelo_measure TRAVERSAL contract validation
        checked = measure_tool_spec.validate_measure("angelo_measure", {
            "measurements": [{
                "kind": "TRAVERSAL",
                "origin": [0.0, 0.0, 0.0],
                "destination": [3.0, 0.0, 0.5],
                "player_profile": "THIRD_PERSON",
                "sprinting": True,
            }],
        })
        self.assertEqual(checked["measurements"][0]["kind"], "TRAVERSAL")

    def test_all_12_parametric_ld_shapes_and_ramp_collision(self):
        metrics = traversal.resolve_player_metrics("FPS_STANDARD")
        for shape_name in LD_SHAPES:
            recipe = {
                "shape": shape_name,
                "width": 3.0,
                "depth": 4.0,
                "height": 2.4,
                "thickness": 0.3,
                "radius": 3.0,
                "inner_radius": 1.0,
                "arc_deg": 180.0,
                "segments": 12,
                "lock_to_max_slope": True,
                "path_points": [[0.0, 0.0], [0.0, 6.0], [6.0, 6.0]],
            }
            verts, faces, uvs, info = shapes.generate_ld_shape_geometry(recipe, metrics=metrics)
            self.assertGreater(len(verts), 3, f"{shape_name} produced too few verts")
            self.assertGreater(len(faces), 1, f"{shape_name} produced too few faces")
            self.assertEqual(len(faces), len(uvs), f"{shape_name} UV/face mismatch")
            if shape_name == "RAMP":
                # Slope-locked ramp must never exceed active max_slope_deg!
                self.assertLessEqual(info["slope_deg"], metrics["max_slope_deg"] + 0.05)
            if shape_name.startswith("STAIRS"):
                self.assertIn("ramp_collision", info)
                cv, cf, _ = info["ramp_collision"]
                self.assertGreater(len(cv), 3)
                self.assertGreater(len(cf), 0)
            if shape_name == "LADDER":
                self.assertTrue(info["climbable"])
                self.assertGreaterEqual(info["rungs"], 6)

    def test_spatial_aabb_auto_healing_booleans(self):
        idx = booleans.SpatialAABBIndex(cell_size=2.0)
        idx.upsert("Wall_A", "SOLID", (0, 0, 0), (6, 1, 3))
        idx.upsert("Wall_B", "SOLID", (10, 0, 0), (16, 1, 3))
        idx.upsert("Door_Cut", "CUTTER", (2, -0.5, 0), (3.4, 1.5, 2.4))

        changed, full = idx.compute_boolean_diff()
        self.assertEqual(full["Wall_A"], ["Door_Cut"])
        self.assertEqual(full["Wall_B"], [])
        self.assertIn("Wall_A", changed)

        # No-op second pass -> zero diff churn!
        changed2, _ = idx.compute_boolean_diff()
        self.assertEqual(changed2, {})

        # Move cutter from Wall_A to Wall_B -> Wall_A auto-heals to [], Wall_B gains Door_Cut!
        idx.upsert("Door_Cut", "CUTTER", (12, -0.5, 0), (13.4, 1.5, 2.4))
        changed3, full3 = idx.compute_boolean_diff()
        self.assertEqual(full3["Wall_A"], [])
        self.assertEqual(full3["Wall_B"], ["Door_Cut"])
        self.assertEqual(set(changed3.keys()), {"Wall_A", "Wall_B"})

        # Delete cutter -> Wall_B heals cleanly!
        idx.remove("Door_Cut")
        changed4, full4 = idx.compute_boolean_diff()
        self.assertEqual(full4["Wall_B"], [])
        self.assertEqual(changed4, {"Wall_B": []})

    def test_spec_validation_and_gltf_marker_hook(self):
        # Contract validation
        spec.validate_blockout_params({"action": "CREATE_SHAPE", "shape": "STAIRS_SPIRAL", "height": 3.0})
        with self.assertRaises(ValueError):
            spec.validate_blockout_params({"action": "CHECK_TRAVERSAL"})
        with self.assertRaises(ValueError):
            spec.validate_blockout_params({"action": "CALIBRATE_FLOORPLAN", "target": "obj_1"})
        self.assertEqual(len(card_section.BLOCKOUT_SHAPE_ITEMS), 12)

        # Verify WebExportExtension.gather_node_hook logic stamps angelo_ld_marker regardless of export_extras
        import ast
        src = (ROOT / "scripts/addons_core/angelo_agent/web_export.py").read_text()
        self.assertIn("def gather_node_hook", src)
        self.assertIn("angelo_ld_marker", src)
        # Execute gather_node_hook directly on lightweight dummy node/object
        class _DummyNode:
            extras = None
        class _DummyObj(dict):
            pass
        tree = ast.parse(src)
        cls_node = next(n for n in tree.body if isinstance(n, ast.ClassDef) and n.name == "WebExportExtension")
        fn_node = next(n for n in cls_node.body if isinstance(n, ast.FunctionDef) and n.name == "gather_node_hook")
        ns = {}
        exec(compile(ast.Module(body=[fn_node], type_ignores=[]), "<hook>", "exec"), ns)
        node = _DummyNode()
        obj = _DummyObj(angelo_ld_marker=json.dumps({"schema": "angelo_ld_marker_v1", "type": "PLAYER_SPAWN", "tag": "start"}))
        ns["gather_node_hook"](None, node, obj, {"export_extras": False, "gltf_export_id": "angelo_link"})
        self.assertIsInstance(node.extras, dict)
        self.assertEqual(node.extras["angelo_ld_marker"]["type"], "PLAYER_SPAWN")


if __name__ == "__main__":
    unittest.main()
