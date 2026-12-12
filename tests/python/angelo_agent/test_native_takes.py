# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Takes & Render Overrides (no bpy, no numpy)."""

import suite_isolation  # noqa: F401

import sys
import types
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_kit as kit, takes_card, takes_spec, ui_text  # noqa: E402
from angelo_agent.action_catalog import action_capabilities, affected_references, validate_operation  # noqa: E402
from angelo_agent.action_schemas import ACTION_SCHEMAS  # noqa: E402
from angelo_agent.learn_routes import hand  # noqa: E402
from angelo_agent.scene_binding import SCENE_KINDS  # noqa: E402
from unittest import mock  # noqa: E402

from test_native_cloth_refit import VIEW  # noqa: E402


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class TakesSpecTests(unittest.TestCase):
    def test_sanitize_names_and_suffixes(self):
        self.assertEqual(takes_spec.sanitize_take_name("  Hero   Day  "), "Hero Day")
        with self.assertRaises(ValueError):
            takes_spec.sanitize_take_name("")
        with self.assertRaises(ValueError):
            takes_spec.sanitize_take_name("Base")
        self.assertEqual(takes_spec.sanitize_output_suffix("../Night Shot!"), "Night_Shot")
        self.assertEqual(takes_spec.sanitize_output_suffix("///", "Clay_01"), "Clay_01")

        # Output dir confinement (B14 + custom default_root)
        default_dir = takes_spec.confine_batch_output_dir("")
        self.assertTrue(default_dir.endswith("angelo-takes"))
        sub_ok = takes_spec.confine_batch_output_dir(str(takes_spec.default_batch_output_root() / "shot_01"))
        self.assertIn("shot_01", sub_ok)
        custom_root = Path("/tmp/angelo-private-scratch/angelo-takes")
        self.assertEqual(
            takes_spec.confine_batch_output_dir("", default_root=custom_root),
            str(custom_root.resolve()),
        )
        self.assertIn(
            "shot_02",
            takes_spec.confine_batch_output_dir("shot_02", default_root=custom_root),
        )
        with self.assertRaises(ValueError):
            takes_spec.confine_batch_output_dir("/etc")
        with self.assertRaises(ValueError):
            takes_spec.confine_batch_output_dir("../escape")

    def test_store_roundtrip_and_batch_plan(self):
        store = takes_spec.default_store()
        store["base"] = {
            "camera": "Cam_Main", "frame_start": 1, "frame_end": 120,
            "render_engine": "CYCLES", "samples": 64,
        }
        t1 = takes_spec.build_take_record(
            "Hero_Clay",
            {"camera": "Cam_Close", "override_material": "CLAY_OVERRIDE", "frame_start": 10, "frame_end": 30},
            marked=True,
        )
        t2 = takes_spec.build_take_record("Skipped_Draft", {"render_engine": "BLENDER_EEVEE"}, marked=False)
        t3 = takes_spec.build_take_record("Night_Look", {"samples": 128}, marked=True, output_suffix="night")
        store["takes"] = {t1["name"]: t1, t2["name"]: t2, t3["name"]: t3}
        store["order"] = [t1["name"], t2["name"], t3["name"]]
        store["active_take"] = "Hero_Clay"

        parsed = takes_spec.parse_store(takes_spec.serialize_store(store))
        self.assertEqual(parsed["active_take"], "Hero_Clay")
        self.assertEqual(parsed["order"], ["Hero_Clay", "Skipped_Draft", "Night_Look"])

        plan = takes_spec.plan_batch_render(parsed, base_stem="shot01")
        self.assertEqual([p["take"] for p in plan], ["Hero_Clay", "Night_Look"])
        self.assertEqual(plan[0]["output_stem"], "shot01_Hero_Clay")
        self.assertEqual(plan[0]["frame_count"], 21)
        self.assertEqual(plan[1]["output_stem"], "shot01_night")
        self.assertEqual(plan[1]["camera"], "Cam_Main")
        self.assertEqual(plan[1]["samples"], 128)

    def test_schema_registration_and_validation(self):
        self.assertIn("scene_take_manage", ACTION_SCHEMAS)
        self.assertIn("scene_take_manage", SCENE_KINDS)
        caps = action_capabilities()
        self.assertIn("scene_take_manage", caps.get("kinds") or caps.get("action_kinds") or ACTION_SCHEMAS)

        scn = "scn:" + "a" * 32 + ":1"
        op = validate_operation({
            "kind": "scene_take_manage",
            "target": scn,
            "parameters": {
                "operation": "CREATE",
                "take_name": "Clay_View",
                "camera": "o2",
                "exposure": 1.25,
                "override_material": "CLAY_OVERRIDE",
                "targets": ["o3"],
                "override_rules": [
                    {"pattern": "Prop_*", "object_type": "MESH", "rule_action": "HIDE"},
                    {"pattern": "Hero*", "object_type": "MESH", "rule_action": "MATERIAL", "material_name": "CLAY_OVERRIDE"},
                ],
                "frame_start": 1,
                "frame_end": 24,
                "render_engine": "BLENDER_EEVEE",
                "samples": 32,
                "activate": True,
            },
        })
        self.assertEqual(op["parameters"]["take_name"], "Clay_View")
        self.assertEqual(op["parameters"]["exposure"], 1.25)
        self.assertEqual(len(op["parameters"]["override_rules"]), 2)
        refs = affected_references(op)
        self.assertIn("o2", refs)
        self.assertIn("o3", refs)

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "scene_take_manage", "target": scn,
                "parameters": {"operation": "CREATE"},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "scene_take_manage", "target": scn,
                "parameters": {"operation": "CREATE", "take_name": "BadRange", "frame_start": 50, "frame_end": 10},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "scene_take_manage", "target": scn,
                "parameters": {"operation": "CREATE", "take_name": "MissingMat", "targets": ["o3"]},
            })

    def test_learn_route_resolves(self):
        res = hand({"kind": "scene_take_manage", "parameters": {"operation": "CREATE", "take_name": "Clay"}})
        self.assertTrue(res.routes)
        self.assertEqual(res.routes[0].angelo_path[0], "+")


class TakesCardTests(unittest.TestCase):
    def _make_card(self):
        calls = []
        snap = takes_card.Snapshot(
            active_take="Hero_Day",
            takes=(
                takes_card.TakeItem("Hero_Day", marked=True, active=True, summary="Cam_Main"),
                takes_card.TakeItem("Clay", marked=False, active=False, summary="Clay"),
            ),
            camera_name="Cam_Main",
            render_engine="CYCLES",
        )
        source = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "success", action, ""),
        )
        return takes_card.TakesCard(source), calls

    def test_card_layout_and_actions(self):
        card, calls = self._make_card()
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 560)
        card.act("toggle_quick", None, host)
        card.act("choice_open", "engine", host)
        card.act("engine", "CYCLES", host)
        self.assertEqual(card.engine_choice, "CYCLES")
        card.act("rule_preset", "HIDE_LIGHTS", host)
        card.act("add_rule_take", "HIDE_LIGHTS", host)
        card.act("capture_take", None, host)
        card.act("add_clay_take", None, host)
        card.act("activate_take", "Clay", host)
        card.act("toggle_mark", "Clay", host)
        card.act("delete_take", "Clay", host)
        card.act("restore_base", None, host)
        card.act("batch_render", None, host)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")
        self.assertEqual(len(calls), 8)


if __name__ == "__main__":
    unittest.main()
