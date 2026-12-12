# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dependency-free host tests for Interactive Post-Render Light Mixer & Gobos/IES (no bpy, no numpy)."""

import suite_isolation  # noqa: F401

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import card_kit as kit, light_mixer_card, light_mixer_spec as spec, ui_text  # noqa: E402
from angelo_agent.action_catalog import validate_operation  # noqa: E402
from angelo_agent.action_schemas import ACTION_SCHEMAS  # noqa: E402
from angelo_agent.learn_routes import hand  # noqa: E402
from angelo_agent.scene_binding import SCENE_KINDS  # noqa: E402
from test_native_cloth_refit import VIEW  # noqa: E402


class FakeHost:
    def __init__(self):
        self.closed = None
        self.redraws = 0

    def close(self, reason):
        self.closed = reason

    def redraw(self):
        self.redraws += 1


class LightMixerSpecTests(unittest.TestCase):
    def test_linear_multipass_ev_tint_solo_mute_math(self):
        passes = {
            "LG_Key": [(0.5, 0.5, 0.5), (1.0, 0.2, 0.1)],
            "LG_Fill": [(0.2, 0.4, 0.6), (0.0, 0.5, 0.5)],
        }
        channels = {
            "LG_Key": {"ev": 1.0, "tint": [1.0, 0.5, 0.25, 1.0], "muted": False, "solo": False},
            "LG_Fill": {"ev": -1.0, "tint": [1.0, 1.0, 1.0, 1.0], "muted": False, "solo": False},
        }
        out = spec.combine_light_group_passes(passes, channels)
        # Pixel 0: Key=(0.5*2*1, 0.5*2*0.5, 0.5*2*0.25)=(1.0,0.5,0.25) + Fill=(0.1,0.2,0.3) = (1.1,0.7,0.55)
        self.assertAlmostEqual(out[0][0], 1.1, places=5)
        self.assertAlmostEqual(out[0][1], 0.7, places=5)
        self.assertAlmostEqual(out[0][2], 0.55, places=5)

        # Solo LG_Fill suppresses LG_Key completely
        channels["LG_Fill"]["solo"] = True
        solo_out = spec.combine_light_group_passes(passes, channels)
        self.assertAlmostEqual(solo_out[0][0], 0.1, places=5)
        self.assertAlmostEqual(solo_out[0][1], 0.2, places=5)
        self.assertAlmostEqual(solo_out[0][2], 0.3, places=5)

        # Muting soloed channel produces black
        channels["LG_Fill"]["muted"] = True
        muted_out = spec.combine_light_group_passes(passes, channels)
        self.assertEqual(muted_out[0], (0.0, 0.0, 0.0))

    def test_push_to_scene_light_params(self):
        e, c = spec.compute_pushed_light_params(250.0, (1.0, 0.8, 0.6), 1.0, (0.9, 1.0, 0.5, 1.0), True)
        self.assertAlmostEqual(e, 500.0, places=4)
        self.assertAlmostEqual(c[0], 0.9, places=4)
        self.assertAlmostEqual(c[1], 0.8, places=4)
        self.assertAlmostEqual(c[2], 0.3, places=4)
        e_off, _ = spec.compute_pushed_light_params(250.0, (1.0, 1.0, 1.0), 2.0, (1.0, 1.0, 1.0, 1.0), False)
        self.assertEqual(e_off, 0.0)

        store = spec.default_mixer_store()
        store["light_baselines"]["Key"] = {"group": "LG_Key", "energy": 200.0, "color": [1.0, 1.0, 1.0]}
        store["initial_baselines"]["Key"] = {"group": "LG_Key", "energy": 100.0, "color": [1.0, 1.0, 1.0]}
        roundtrip = spec.parse_mixer_store(spec.serialize_mixer_store(store))
        self.assertEqual(roundtrip["light_baselines"]["Key"]["energy"], 200.0)
        self.assertEqual(roundtrip["initial_baselines"]["Key"]["energy"], 100.0)

    def test_schemas_validation_and_learn_routes(self):
        self.assertIn("light_mixer_adjust", ACTION_SCHEMAS)
        self.assertIn("light_gobo_ies", ACTION_SCHEMAS)
        self.assertIn("light_mixer_adjust", SCENE_KINDS)

        scn = "scn:" + "b" * 32 + ":1"
        op1 = validate_operation({
            "kind": "light_mixer_adjust", "target": scn,
            "parameters": {"operation": "SET_CHANNEL", "group_name": "LG_Key", "ev": 1.5, "tint": [1.0, 0.9, 0.8, 1.0]},
        })
        self.assertEqual(op1["parameters"]["ev"], 1.5)
        op_mute = validate_operation({
            "kind": "light_mixer_adjust", "target": scn,
            "parameters": {"operation": "MUTE", "group_name": "LG_World", "muted": True},
        })
        self.assertEqual(op_mute["parameters"]["operation"], "MUTE")
        with self.assertRaises(ValueError):
            validate_operation({
                "kind": "light_mixer_adjust", "target": scn,
                "parameters": {"operation": "SET_CHANNEL"},
            })

        op2 = validate_operation({
            "kind": "light_gobo_ies", "target": "o4",
            "parameters": {"pattern": "WALL_WASH_IES", "ies_falloff": 3.0},
        })
        self.assertEqual(op2["parameters"]["pattern"], "WALL_WASH_IES")

        for k, p in (("light_mixer_adjust", {"operation": "SETUP_GROUPS"}), ("light_gobo_ies", {"pattern": "WINDOW_BLINDS"})):
            r = hand({"kind": k, "parameters": p})
            self.assertTrue(r.routes)
            self.assertEqual(r.routes[0].angelo_path[0], "+")


class LightMixerCardTests(unittest.TestCase):
    def test_card_ltr_rtl_and_actions(self):
        calls = []
        snap = light_mixer_card.Snapshot(
            channels=(
                light_mixer_card.MixerChannelItem("LG_Key", ev=0.5),
                light_mixer_card.MixerChannelItem("LG_Fill", ev=-0.5, muted=True),
            ),
            active_light="Key",
            active_gobo="LEAF_CANOPY",
        )
        src = types.SimpleNamespace(
            snapshot=lambda: snap,
            apply=lambda action, value, opts, host: (calls.append((action, value, opts)) or True, "success", action, ""),
        )
        card = light_mixer_card.LightMixerCard(src)
        host = FakeHost()
        for rtl in (False, True):
            with self.subTest(rtl=rtl), mock.patch.object(ui_text, "is_rtl", lambda: rtl):
                plan = card.layout(VIEW, 1280, 800, 1.0, kit.UiState())
                self.assertGreater(plan.card[2], 200)
                self.assertLessEqual(plan.card[3], 640)
        card.act("setup_groups", None, host)
        card.act("ev_up", "LG_Key", host)
        card.act("toggle_solo", "LG_Key", host)
        card.act("push_scene", None, host)
        card.act("toggle_gobo", None, host)
        card.act("gobo_pattern", "WALL_WASH_IES", host)
        card.act("apply_gobo", None, host)
        card.act("done", None, host)
        self.assertEqual(host.closed, "done")
        self.assertEqual(calls[-1][2]["gobo_pattern"], "WALL_WASH_IES")


if __name__ == "__main__":
    unittest.main()
