# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests for Track L3: Universal Fields Stack, Cloner & Effectors, Voronoi, Tracer, 3D Motion Text (NO_NUMPY_OK)."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_keep_clear, card_kit as kit, ui_text  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.mograph_fields_card import MoGraphFieldsCard, Snapshot  # noqa: E402
from angelo_agent.mograph_fields_spec import FIELD_TYPES  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402

MESH = "obj:" + "d" * 32 + ":0"
SCENE = "scn:" + "e" * 32 + ":0"


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class FakeMoGraphSource:
    def __init__(self):
        self.calls = []

    def snapshot(self):
        return Snapshot(object_name="TileHex", field_count=2, keep_clear=card_keep_clear.NOTHING)

    def apply(self, action, mode, _host=None, params=None):
        self.calls.append((action, mode))
        self.last_params = params
        return (True, "success", "Updated", "")


class MoGraphFieldsHostTests(unittest.TestCase):
    def test_all_five_mograph_schemas_and_rules(self):
        self.assertEqual(len(FIELD_TYPES), 11)
        self.assertIn("OBJECT", FIELD_TYPES)
        op_f = validate_operation({
            "kind": "mograph_field_stack",
            "target": MESH,
            "parameters": {
                "operation": "SET_STACK",
                "fields": [
                    {"name": "Sphere", "field_type": "SPHERICAL", "mix_mode": "NORMAL", "outer_radius": 3.0},
                    {"name": "Noise", "field_type": "NOISE", "mix_mode": "MULTIPLY", "noise_scale": 4.0},
                ],
            },
        })
        self.assertEqual(len(op_f["parameters"]["fields"]), 2)

        op_c = validate_operation({
            "kind": "mograph_cloner_effector",
            "target": MESH,
            "parameters": {"mode": "HONEYCOMB", "count_x": 4, "count_y": 4, "effector": "RANDOM"},
        })
        self.assertEqual(op_c["parameters"]["mode"], "HONEYCOMB")

        op_v = validate_operation({
            "kind": "voronoi_fracture",
            "target": MESH,
            "parameters": {"cell_count": 10, "distribution": "RADIAL", "explode_gap": 0.05},
        })
        self.assertEqual(op_v["parameters"]["cell_count"], 10)

        op_t = validate_operation({
            "kind": "motion_text_3d",
            "target": MESH,
            "parameters": {"text": "V260", "font_size": 1.2, "extrude_depth": 0.3},
        })
        self.assertEqual(op_t["parameters"]["text"], "V260")

        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "mograph_tracer", "target": SCENE,
                "parameters": {"target_objects": [MESH], "frame_start": 20, "frame_end": 10},
            })
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "mograph_field_stack", "target": MESH,
                "parameters": {"operation": "REMOVE_FIELD"},
            })

    def test_mograph_card_layout_and_actions(self):
        src = FakeMoGraphSource()
        card = MoGraphFieldsCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with mock.patch.object(ui_text, "is_rtl", return_value=rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[2], 535)
        card.act("cloner_mode", "RADIAL", host)
        card.act("build_cloner", None, host)
        self.assertEqual(src.calls[0], ("build_cloner", "RADIAL"))
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")


if __name__ == "__main__":
    unittest.main()
