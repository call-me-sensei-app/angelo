# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host unit tests for ``stage_time_map.animated_settings`` (tweak storage, legacy fcurves, meta strips, drivers)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

from pathlib import Path
import sys
from types import SimpleNamespace as NS
import unittest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import stage_time_map  # noqa: E402


def _slot(handle, ident="SCScene"):
    return NS(handle=handle, identifier=ident)


def _layered_action(slot, paths):
    bag = NS(fcurves=[NS(data_path=p) for p in paths])
    strip = NS(channelbag=lambda s: bag if s is slot else None)
    layer = NS(strips=[strip])
    return NS(layers=[layer], slots=[slot])


class StageTimeMapAnimatedSettingsTests(unittest.TestCase):
    def test_detects_simplify_in_action_tweak_storage_by_handle(self):
        slot = _slot(42)
        tweak_act = _layered_action(slot, ["render.use_simplify", "render.simplify_subdivision"])
        scene = NS(animation_data=NS(
            drivers=[],
            action=None,
            action_slot=None,
            action_tweak_storage=tweak_act,
            action_slot_handle_tweak_storage=42,
            nla_tracks=[],
        ))
        self.assertEqual(
            stage_time_map.animated_settings(scene),
            ["render.simplify_subdivision", "render.use_simplify"],
        )
        # Wrong/zero tweak slot handle does not match foreign slot.
        scene.animation_data.action_slot_handle_tweak_storage = 99
        self.assertEqual(stage_time_map.animated_settings(scene), [])

    def test_detects_simplify_in_legacy_unslotted_action_and_tweak_and_nla_meta_strip(self):
        legacy_act = NS(layers=[], fcurves=[NS(data_path="render.simplify_subdivision_render")])
        legacy_tweak = NS(layers=[], fcurves=[NS(data_path="render.simplify_child_particles")])
        legacy_strip_act = NS(layers=[], fcurves=[NS(data_path="render.use_simplify")])
        inner_strip = NS(action=legacy_strip_act, action_slot=None, strips=[])
        meta_strip = NS(action=None, action_slot=None, strips=[inner_strip])
        scene = NS(animation_data=NS(
            drivers=[NS(data_path="render.simplify_gpencil")],
            action=legacy_act,
            action_slot=None,
            action_tweak_storage=legacy_tweak,
            action_slot_handle_tweak_storage=0,
            nla_tracks=[NS(strips=[meta_strip])],
        ))
        self.assertEqual(
            stage_time_map.animated_settings(scene),
            [
                "render.simplify_child_particles",
                "render.simplify_gpencil",
                "render.simplify_subdivision_render",
                "render.use_simplify",
            ],
        )


if __name__ == "__main__":
    unittest.main()
