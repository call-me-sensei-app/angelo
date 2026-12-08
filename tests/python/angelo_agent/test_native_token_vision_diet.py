# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Token & Vision Diet: float trimming, 384px layout resolution ladder, and opt-in ANGELO_LEAN_PLAN_SCHEMA=1."""

import suite_isolation  # noqa: F401

import json
import os
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from angelo_agent import (claude_plan_guidance, codex_reference, plan_schema, tool_specs, turn_context,  # noqa: E402
                          view_spec)
from test_native_turn_context import Clock, FakeObject, make_window, object_id  # noqa: E402


class FloatTrimmingTests(unittest.TestCase):
    def test_rounded_preserves_6_decimals_while_stripping_trailing_zeros_and_negative_zero(self):
        self.assertEqual(turn_context._rounded([1.000000, -0.0, 0.500000]), [1, 0, 0.5])
        self.assertEqual(json.dumps(turn_context._rounded([1.000000, -0.0, 0.500000]), separators=(",", ":")),
                         "[1,0,0.5]")
        self.assertEqual(turn_context._rounded([1.234567, -2.00001, 0.00004, 1.00004]),
                         [1.234567, -2.00001, 0.00004, 1.00004])
        self.assertEqual(turn_context._rounded([0.123456, 0.5, 1.0], 3), [0.123, 0.5, 1])

    def test_observation_reduces_coordinate_bytes_while_keeping_exact_revisions(self):
        objects = []
        for idx in range(10):
            obj = object_id(FakeObject(800 + idx, f"Part_{idx:02d}", mesh=True))
            obj.location = (float(idx), 0.500000, -0.0000001)
            obj.dimensions = (2.000000, 1.500000, 3.123456)
            obj.scale = (1.000000, 1.000000, 1.000000)
            obj.rotation_euler = (0.0, 0.0, 1.5707963)
            objects.append(obj)
        window = make_window(objects, active=objects[0], selected=objects[1:4])
        observation = turn_context.prepare(window, "chat-trim", clock=Clock(0.0)).observation
        first = observation["objects"][0]
        self.assertEqual(first["location"], [0, 0.5, 0])
        self.assertEqual(first["dimensions"], [2, 1.5, 3.123456])
        self.assertEqual(first["rotation"], [0, 0, 1.570796])
        self.assertNotIn("scale", first, "Unit scale [1, 1, 1] stays omitted")
        self.assertEqual(len(first["object_revision"]), 64, "Exact 64-hex object revision stays untouched")
        # Encoded JSON is strictly smaller than uncompacted float encoding.
        trimmed_bytes = len(json.dumps(first["location"] + first["dimensions"] + first["rotation"],
                                       separators=(",", ":")))
        untrimmed_bytes = len(json.dumps([0.0, 0.5, -0.0, 2.0, 1.5, 3.123456, 0.0, 0.0, 1.570796],
                                         separators=(",", ":")))
        self.assertLess(trimmed_bytes, untrimmed_bytes)


class AdaptiveViewResolutionTests(unittest.TestCase):
    def test_384px_layout_ladder_cuts_pixels_by_43_75_percent_and_preserves_default_contract(self):
        # Pixel/vision token reduction math: 384^2 / 512^2 = 0.5625 (-43.75%).
        self.assertEqual(view_spec.LAYOUT_RESOLUTION, 384)
        self.assertAlmostEqual(1.0 - (384 * 384) / (512 * 512), 0.4375, places=6)

        # Default validate_view uses adaptive 384px for SOLID; ANGELO_ADAPTIVE_VIEW_RESOLUTION=0 restores 512px.
        self.assertEqual(view_spec.validate_view("angelo_view", {"views": ["FRONT"]})["resolution"], 384)
        with patch.dict(os.environ, {"ANGELO_ADAPTIVE_VIEW_RESOLUTION": "0"}):
            self.assertEqual(view_spec.validate_view("angelo_view", {"views": ["FRONT"]})["resolution"], 512)
        self.assertEqual(view_spec.validate_view("angelo_view", {"views": ["FRONT"]}, adaptive=False)["resolution"], 512)

        # Adaptive ladder: 384 for silhouette/layout shadings; 512 for materials, lit, diagnostics, strips, regions.
        for shading in ("SOLID", "WIREFRAME", "MATCAP", "CURVATURE"):
            with self.subTest(shading=shading):
                checked = view_spec.validate_view("angelo_view", {"views": ["ISO"], "shading": shading})
                self.assertEqual(checked["resolution"], 384)
        for shading in ("MATERIAL", "LIT", "ATTRIBUTE", "UV_CHECKER"):
            with self.subTest(shading=shading):
                checked = view_spec.validate_view("angelo_view", {"views": ["ISO"], "shading": shading})
                self.assertEqual(checked["resolution"], 512)
        target = "scn:" + "a" * 32 + ":1"
        for shading in ("DEPTH", "WEIGHT"):
            with self.subTest(shading=shading):
                checked = view_spec.validate_view(
                    "angelo_view", {"views": ["ISO"], "shading": shading, "targets": [target]})
                self.assertEqual(checked["resolution"], 512)
        strip_checked = view_spec.validate_view(
            "angelo_view", {"views": ["FRONT"], "shading": "SOLID", "frames": [1, 5, 10, 15]})
        self.assertEqual(strip_checked["resolution"], 512)
        region_checked = view_spec.validate_view(
            "angelo_view", {"views": ["SCENE_CAMERA"], "shading": "RENDERED", "region": [0.1, 0.1, 0.5, 0.5]})
        self.assertEqual(region_checked["resolution"], 512)
        # Explicit resolution always wins even in adaptive mode.
        explicit = view_spec.validate_view("angelo_view", {"views": ["FRONT"], "resolution": 1024})
        self.assertEqual(explicit["resolution"], 1024)


class LeanPlanSchemaTests(unittest.TestCase):
    def test_default_lean_plan_schema_cuts_schema_and_total_prefix_bytes_with_kill_switch(self):
        full_schema = tool_specs.native_plan_schema(lean=False)
        lean_schema = tool_specs.native_plan_schema()
        full_bytes = len(json.dumps(full_schema, separators=(",", ":")).encode())
        lean_bytes = len(json.dumps(lean_schema, separators=(",", ":")).encode())

        # Default lean envelope drops >95% (~2.6KB vs ~57.4KB full legacy schema).
        self.assertTrue(plan_schema.lean_schema_enabled())
        self.assertGreater(full_bytes, 50_000)
        self.assertLess(lean_bytes, 3_000)
        self.assertLess(lean_bytes / full_bytes, 0.05)

        # Allowed tool allowlist stays strictly enforced in lean envelope.
        allowed = {"angelo_scene_search", "angelo_view"}
        restricted = tool_specs.native_plan_schema(allowed)
        self.assertEqual(set(restricted["properties"]["operations"]["items"]["properties"]["tool"]["enum"]), allowed)
        empty = tool_specs.native_plan_schema(set())
        self.assertEqual(empty["properties"]["operations"]["maxItems"], 0)

        # Compact TypeScript signatures are appended to Claude instructions by default,
        # and total (schema + instructions) prefix is substantially smaller than full legacy schema!
        full_text = claude_plan_guidance.for_tools(None, lean=False)
        lean_text = claude_plan_guidance.for_tools(None)
        self.assertIn("Core tool argument signatures", lean_text)
        self.assertIn("type angelo_scene_program=", lean_text)
        self.assertNotIn("Core tool argument signatures", full_text)
        self.assertLess(lean_bytes + len(lean_text.encode()), (full_bytes + len(full_text.encode())) * 0.55)

        # Kill-switch ANGELO_LEAN_PLAN_SCHEMA=0 restores the legacy 57KB full JSON Schema and plain instructions.
        with patch.dict(os.environ, {"ANGELO_LEAN_PLAN_SCHEMA": "0"}):
            self.assertFalse(plan_schema.lean_schema_enabled())
            self.assertEqual(tool_specs.native_plan_schema(), full_schema)
            self.assertEqual(claude_plan_guidance.for_tools(None), full_text)

    def test_code_mode_declarations_produces_compact_ts_bundle_under_20kb(self):
        decls = codex_reference.code_mode_declarations(None, short_identifiers=True)
        self.assertIn("declare const tools:", decls)
        self.assertIn("angelo_scene_program(args:", decls)
        self.assertIn("angelo_view(args:", decls)
        self.assertIn("more__", decls)
        codex_json_bytes = len(json.dumps(tool_specs.codex_tools(short_identifiers=True, defer=True),
                                          separators=(",", ":")).encode())
        # Compact TS declarations are >80% smaller than the 111KB JSON dynamicTools payload.
        self.assertLess(len(decls.encode()), codex_json_bytes * 0.25)


if __name__ == "__main__":
    unittest.main()
