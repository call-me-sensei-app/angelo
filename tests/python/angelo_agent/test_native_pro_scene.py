# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Track L4: Groups, Live Primitives, Instanced Modifiers, Multi-Edit & Pro Splines (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_keep_clear, card_kit as kit, ui_text  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.pro_scene_card import ProSceneCard, Snapshot  # noqa: E402
from angelo_agent.pro_scene_spec import PRIMITIVE_TYPES  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

OBJ_A = "obj:" + "1" * 32 + ":0"
OBJ_B = "obj:" + "2" * 32 + ":0"
SCENE = "scn:" + "3" * 32 + ":0"


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakeProSceneSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return Snapshot(object_name="CogMesh", object_type="MESH", selected_count=2, keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, prim_type, _host=None, params=None):
        self.calls.append((action, prim_type))
        self.last_params = params
        return (True, "success", "Done", "")


class ProSceneHostTests(unittest.TestCase):
    def test_l4_schemas_and_validation(self):
        self.assertIn("GEAR", PRIMITIVE_TYPES)
        self.assertIn("STAIRS", PRIMITIVE_TYPES)
        validate_operation({
            "kind": "scene_group_object", "target": SCENE,
            "parameters": {"operation": "GROUP_SELECTION", "group_name": "PropGrp", "member_objects": [OBJ_A, OBJ_B]},
        })
        validate_operation({
            "kind": "live_primitive_update", "target": OBJ_A,
            "parameters": {"primitive_type": "GEAR", "radius": 0.9, "teeth": 16},
        })
        validate_operation({
            "kind": "instanced_modifier_sync", "target": SCENE,
            "parameters": {"operation": "LINK_MODIFIER", "source_object": OBJ_A, "target_objects": [OBJ_B]},
        })
        validate_operation({
            "kind": "multi_object_property_edit", "target": SCENE,
            "parameters": {"target_objects": [OBJ_A, OBJ_B], "property_name": "LOCATION",
                           "mode": "ADD_DELTA", "vector_value": [0.0, 0.0, 1.5]},
        })
        validate_operation({
            "kind": "spline_pro_ops", "target": OBJ_A,
            "parameters": {"operation": "BOOLEAN_2D", "boolean_op": "UNION", "second_spline_object": OBJ_B},
        })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "multi_object_property_edit", "target": SCENE,
                "parameters": {"target_objects": [OBJ_A], "property_name": "LOCATION"},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "spline_pro_ops", "target": OBJ_A,
                "parameters": {"operation": "BOOLEAN_2D"},
            })

    def test_pro_scene_card_layout_and_actions(self):
        src = FakeProSceneSource()
        card = ProSceneCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[2], 535)
        card.act("prim_type", "STAIRS", host)
        card.act("live_prim", None, host)
        self.assertEqual(src.calls[0], ("live_prim", "STAIRS"))
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")


if __name__ == "__main__":
    unittest.main()
