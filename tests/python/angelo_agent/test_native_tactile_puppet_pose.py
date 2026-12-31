# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Tactile Hand Feel & Full-Body Puppet Posing (no bpy, no numpy)."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import (  # noqa: E402
    animator_pack_card as card_mod,
    card_kit as kit,
    puppet_pose_spec as spec,
    shelves_migrator_spec as shelves,
)
from angelo_agent.action_catalog import affected_references, validate_operation  # noqa: E402
from angelo_agent.action_schemas import ACTION_SCHEMAS  # noqa: E402
from angelo_agent.learn_routes import hand  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class PuppetPoseSpecTests(unittest.TestCase):
    def test_no_numpy_import_for_spec_and_card(self):
        with mock.patch.dict(sys.modules, {"numpy": None}):
            self.assertIn("tactile_hand_feel", spec.PUPPET_POSE_SCHEMAS)
            self.assertIn("puppet_body_pose", spec.PUPPET_POSE_SCHEMAS)
            self.assertEqual(card_mod.KIND, "animator_pack")

    def test_mirror_bone_name_conventions(self):
        self.assertEqual(spec.mirror_bone_name("Hand.L"), "Hand.R")
        self.assertEqual(spec.mirror_bone_name("Hand.R"), "Hand.L")
        self.assertEqual(spec.mirror_bone_name("arm_l"), "arm_r")
        self.assertEqual(spec.mirror_bone_name("LeftUpperArm"), "RightUpperArm")
        self.assertEqual(spec.mirror_bone_name("RightIndexProximal"), "LeftIndexProximal")
        self.assertEqual(spec.mirror_bone_name("Spine"), "Spine")
        self.assertEqual(spec.mirror_bone_name("Head"), "Head")

    def test_constraint_slot_budget_and_look_at_validation(self):
        ok_items = [
            {"role": "RightHand", "kind": "POSITION", "target_xyz": [0.3, -0.2, 1.1]},
            {"role": "Head", "kind": "LOOK_AT", "target_xyz": [0.0, -2.0, 1.5]},
            {"role": "LeftHand", "kind": "ROTATION"},
            {"role": "LeftFoot", "kind": "FREEZE"},
        ]
        self.assertEqual(spec.validate_constraint_slots(ok_items), 5)

        # Exceeding 16 slots (9 ROTATION constraints = 18 slots) must fail.
        too_many = [{"role": "Hips", "kind": "ROTATION"} for _ in range(9)]
        with self.assertRaises(ValueError):
            spec.validate_constraint_slots(too_many)

        # LOOK_AT only allowed on Hips / Chest / Head.
        with self.assertRaises(ValueError):
            spec.validate_constraint_slots([{"role": "LeftFoot", "kind": "LOOK_AT", "target_xyz": [0, 0, 0]}])

    def test_tween_modes_and_overshoot(self):
        self.assertAlmostEqual(spec.evaluate_tween_scalar(0.0, 2.0, 10.0, "BREAKDOWN", 0.5), 5.0)
        self.assertAlmostEqual(spec.evaluate_tween_scalar(0.0, 2.0, 10.0, "BREAKDOWN", 1.25), 12.5)
        self.assertAlmostEqual(spec.evaluate_tween_scalar(0.0, 2.0, 10.0, "BREAKDOWN", -0.2), -2.0)
        # Push away from midpoint (5.0): cur=2.0 pushed to t=1.0 => 5 + (2-5)*2 = -1.0
        self.assertAlmostEqual(spec.evaluate_tween_scalar(0.0, 2.0, 10.0, "PUSH", 1.0), -1.0)
        # Relax toward midpoint (5.0): cur=2.0 relaxed by 0.5 => 3.5
        self.assertAlmostEqual(spec.evaluate_tween_scalar(0.0, 2.0, 10.0, "RELAX", 0.5), 3.5)
        # Blend neighbor: t=0.0 => prev (0.0), t=1.0 => next (10.0), t=0.5 => cur (2.0)
        self.assertAlmostEqual(spec.evaluate_tween_scalar(0.0, 2.0, 10.0, "BLEND_NEIGHBOR", 0.0), 0.0)
        self.assertAlmostEqual(spec.evaluate_tween_scalar(0.0, 2.0, 10.0, "BLEND_NEIGHBOR", 0.5), 2.0)
        self.assertAlmostEqual(spec.evaluate_tween_scalar(0.0, 2.0, 10.0, "BLEND_NEIGHBOR", 1.0), 10.0)

    def test_work_counts_and_immutable_tables(self):
        from types import MappingProxyType
        self.assertIsInstance(spec.SLOT_COST, MappingProxyType)
        self.assertIsInstance(spec.PHALANX_FLEX_LIMITS_DEG, MappingProxyType)
        self.assertEqual(spec.puppet_pose_work_counts("puppet_body_pose", {"frame_start": 1, "frame_end": 10}, (100, 200, 100)), (100, 200, 100))
        self.assertEqual(spec.puppet_pose_work_counts("tactile_hand_feel", {}, (10, 20, 10)), (10, 20, 10))
        op_rot = validate_operation({
            "kind": "puppet_body_pose",
            "target": "arm1",
            "parameters": {
                "operation": "SOLVE_POSE",
                "constraints": [{"role": "RightHand", "kind": "ROTATION", "target_euler_deg": [15.0, -10.0, 25.0]}],
            },
        })
        self.assertEqual(op_rot["parameters"]["constraints"][0]["target_euler_deg"], [15.0, -10.0, 25.0])

    def test_schemas_routes_shelves_and_card_height(self):
        self.assertIn("tactile_hand_feel", ACTION_SCHEMAS)
        self.assertIn("puppet_body_pose", ACTION_SCHEMAS)

        op1 = validate_operation({
            "kind": "tactile_hand_feel",
            "target": "arm1",
            "parameters": {"side": "RIGHT", "mode": "SURFACE_DRAPE", "props": ["p1"], "mesh": "m1"},
        })
        self.assertIn("p1", affected_references(op1))
        self.assertIn("m1", affected_references(op1))

        op2 = validate_operation({
            "kind": "puppet_body_pose",
            "target": "arm1",
            "parameters": {
                "operation": "SOLVE_POSE",
                "constraints": [{"role": "RightHand", "kind": "POSITION", "target_xyz": [0.2, -0.3, 1.0]}],
            },
        })
        self.assertEqual(op2["parameters"]["operation"], "SOLVE_POSE")

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "puppet_body_pose",
                "target": "arm1",
                "parameters": {"operation": "PLANT_FEET", "frame_start": 10, "frame_end": 5},
            })

        for k, p in (
            ("tactile_hand_feel", {"side": "RIGHT", "mode": "SURFACE_DRAPE"}),
            ("puppet_body_pose", {"operation": "PASTE_MIRRORED"}),
        ):
            r = hand({"kind": k, "parameters": p})
            self.assertTrue(r.routes)

        for op_id in ("angelo.tactile_hand_feel", "angelo.puppet_pose_modal", "angelo.pose_tween_slider"):
            self.assertIn(op_id, shelves.SAFE_ANGELO_OPERATORS)

        class _Src:
            def __init__(self):
                self.calls = []

            def snapshot(self):
                return card_mod.Snapshot(armature_name="HeroRig", active_bone="Hand.R")

            def apply(self, action, value, opts, host=None):
                self.calls.append((action, value))
                return True, "success", "OK", ""

        src = _Src()
        card = card_mod.AnimatorPackCard(src)
        host = FakeHost()
        self.assertTrue(card.puppet_open)
        lo = card.layout(VIEW, 1280, 720, 1.0, kit.UiState())
        self.assertLessEqual(lo.card[3], 625.0)   # Kit rhythm (4.1.0): groups breathe; still inside the 720 view.
        actions = {h[1] for h in lo.hits}
        for needed in ("live_puppet", "live_hand_feel", "tween_slider", "plant_feet", "mirror_pose"):
            self.assertIn(needed, actions)
        card.act("toggle_puppet", None, host)
        self.assertFalse(card.puppet_open)
        card.act("toggle_puppet", None, host)
        self.assertTrue(card.puppet_open)
        card.act("mirror_pose", None, host)
        self.assertEqual(src.calls[-1][0], "mirror_pose")


if __name__ == "__main__":
    unittest.main()
