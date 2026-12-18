# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Track L5: Geodesic Voxel Skin Binding, Weight Layers & Cached Playback (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_keep_clear, card_kit as kit, ui_text  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.skin_voxel_card import SkinVoxelCard, Snapshot  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

MESH = "obj:" + "5" * 32 + ":0"
ARM = "obj:" + "6" * 32 + ":0"
SCENE = "scn:" + "7" * 32 + ":0"


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakeSkinSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return Snapshot(mesh_name="HeroBody", armature_name="HeroRig", layer_count=2, keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, voxel_res, _host=None, params=None):
        self.calls.append((action, voxel_res))
        self.last_params = params
        return (True, "success", "Bound", "")


class SkinVoxelHostTests(unittest.TestCase):
    def test_skin_voxel_schemas_and_rules(self):
        op_b = validate_operation({
            "kind": "skin_voxel_bind", "target": MESH,
            "parameters": {"armature": ARM, "voxel_resolution": 32, "falloff": 4.5, "max_influences": 4},
        })
        self.assertEqual(op_b["parameters"]["voxel_resolution"], 32)
        validate_operation({
            "kind": "skin_weight_layer", "target": MESH,
            "parameters": {"operation": "ADD_LAYER", "layer_name": "ShoulderFix", "bone_name": "UpperArm.L",
                           "mix_mode": "ADD", "influence": 0.75, "weight_value": 0.4},
        })
        validate_operation({
            "kind": "playback_cache_manage", "target": SCENE,
            "parameters": {"operation": "ENABLE_AND_WARM", "frame_start": 1, "frame_end": 24, "step": 1},
        })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "skin_weight_layer", "target": MESH,
                "parameters": {"operation": "ADD_LAYER", "layer_name": "Bad"},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "playback_cache_manage", "target": SCENE,
                "parameters": {"operation": "ENABLE_AND_WARM", "frame_start": 30, "frame_end": 10},
            })

    def test_skin_voxel_card_layout_and_actions(self):
        src = FakeSkinSource()
        card = SkinVoxelCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[2], 535)
        card.act("voxel_res", "36", host)
        card.act("voxel_bind", None, host)
        self.assertEqual(src.calls[0], ("voxel_bind", 36))
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")


if __name__ == "__main__":
    unittest.main()
