# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Animator Tactile Pack (no bpy, no numpy)."""

import suite_isolation  # noqa: F401

import math
import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import animator_pack_card, animator_pack_spec as spec, card_kit as kit, ui_text  # noqa: E402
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


class AnimatorPackSpecTests(unittest.TestCase):
    def test_region_keywords_is_immutable(self):
        self.assertIsInstance(spec._REGION_KEYWORDS, types.MappingProxyType)
        with self.assertRaises(TypeError):
            spec._REGION_KEYWORDS["NEW"] = ("x",)

    def test_bone_mask_presets(self):
        bones = ["Root", "Pelvis", "Spine", "Head", "UpperArm.L", "Hand.L", "Hand.R", "Thigh.L", "Foot.L"]
        upper = spec.filter_bones_by_mask(bones, "UPPER_BODY")
        self.assertIn("Head", upper)
        self.assertIn("Hand.L", upper)
        self.assertNotIn("Foot.L", upper)

        lower = spec.filter_bones_by_mask(bones, "LOWER_BODY")
        self.assertIn("Foot.L", lower)
        self.assertIn("Pelvis", lower)
        self.assertNotIn("Head", lower)

        hands = spec.filter_bones_by_mask(bones, "HANDS_ONLY")
        self.assertEqual(hands, ["Hand.L", "Hand.R"])

        # Explicitly empty BoneCollection must admit 0 bones rather than falling through to preset.
        self.assertEqual(spec.filter_bones_by_mask(bones, "ALL", collection_bones=[]), [])
        self.assertEqual(spec.filter_bones_by_mask(bones, "UPPER_BODY", collection_bones=set()), [])

    def test_2d_rig_picker_projection_and_deoverlap(self):
        heads = [
            ("Head", (0.0, 0.0, 1.65)),
            ("Chest", (0.0, 0.0, 1.25)),
            ("Spine", (0.0, 0.0, 1.25)),  # deliberate overlap to test de-overlap relaxation
            ("Hand.L", (0.55, 0.0, 0.95)),
            ("Hand.R", (-0.55, 0.0, 0.95)),
            ("Foot.L", (0.14, 0.0, 0.05)),
            ("Foot.R", (-0.14, 0.0, 0.05)),
        ]
        buttons = spec.project_rig_picker_layout(heads)
        self.assertEqual(len(buttons), len(heads))
        by_name = {b["bone"]: b for b in buttons}
        for b in buttons:
            self.assertGreaterEqual(b["u"], 0.06)
            self.assertLessEqual(b["u"], 0.94)
            self.assertGreaterEqual(b["v"], 0.06)
            self.assertLessEqual(b["v"], 0.94)
        self.assertLess(by_name["Head"]["v"], by_name["Foot.L"]["v"])
        dist_overlap = math.hypot(
            by_name["Chest"]["u"] - by_name["Spine"]["u"],
            by_name["Chest"]["v"] - by_name["Spine"]["v"],
        )
        self.assertGreaterEqual(dist_overlap, 0.045)

    def test_cubic_motion_trail_and_knot_nudge(self):
        frames = [1, 5, 10]
        pts = [(0.0, 0.0, 0.0), (1.0, 0.0, 1.0), (2.0, 0.0, 0.0)]
        arc = spec.sample_cubic_trail(frames, pts, 1, 10)
        self.assertEqual(len(arc), 10)
        self.assertEqual(arc[0][1], (0.0, 0.0, 0.0))
        self.assertEqual(arc[4][1], (1.0, 0.0, 1.0))
        nudged = spec.nudge_trail_knot(pts, 1, (0.0, 0.5, 0.25))
        self.assertEqual(nudged[1], (1.0, 0.5, 1.25))

    def test_schemas_validation_and_learn_routes(self):
        self.assertIn("anim_space_switch", ACTION_SCHEMAS)
        self.assertIn("anim_rig_picker_build", ACTION_SCHEMAS)

        op = validate_operation({
            "kind": "anim_space_switch",
            "target": "o1",
            "parameters": {
                "bone_name": "Hand.L",
                "space_type": "OBJECT",
                "target": "o2",
                "frame_start": 1,
                "frame_end": 12,
            },
        })
        self.assertIn("o2", affected_references(op))

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_space_switch", "target": "o1",
                "parameters": {"bone_name": "Hand.L", "space_type": "BONE"},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "anim_space_switch", "target": "o1",
                "parameters": {"bone_name": "Hand.L", "space_type": "OBJECT"},
            })

        for k, p in (
            ("anim_space_switch", {"bone_name": "Hand.L", "space_type": "WORLD"}),
            ("anim_rig_picker_build", {"mask_preset": "ALL"}),
        ):
            r = hand({"kind": k, "parameters": p})
            self.assertTrue(r.routes)
            self.assertEqual(r.routes[0].angelo_path[0], "+")


class AnimatorPackCardTests(unittest.TestCase):
    def test_card_ltr_rtl_and_actions(self):
        calls = []
        snap = animator_pack_card.Snapshot(
            armature_name="HeroRig",
            active_bone="Hand.L",
            mesh_name="HeroMesh",
            picker_bones=("Head", "Chest", "Hand.L", "Foot.L"),
            action_layers=("Base", "UpperOverride"),
            bone_collections=("Arms", "Legs"),
            overlay_active=True,
        )
        src = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "success", action, ""),
        )
        card = animator_pack_card.AnimatorPackCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 535.0)
        card.act("space_type", "BONE", host)
        card.act("space_switch", None, host)
        card.act("mask_preset", "ARMS_ONLY", host)
        card.act("mask_layer", "UpperOverride", host)
        card.act("mask_collection", "Arms", host)
        card.act("apply_mask", None, host)
        self.assertEqual(calls[-1][2]["mask_layer"], "UpperOverride")
        self.assertEqual(calls[-1][2]["mask_collection"], "Arms")
        card.act("toggle_trail", None, host)
        card.act("show_trail", None, host)
        card.act("edit_trail_knots", None, host)
        card.act("capture_ghosts", None, host)
        card.act("clear_overlay", None, host)
        card.act("toggle_picker", None, host)
        card.act("build_picker", None, host)
        card.act("pick_bone", "Head", host)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")
        self.assertEqual(len(calls), 8)


if __name__ == "__main__":
    unittest.main()
