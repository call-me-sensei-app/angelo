# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every approval card names what it does (approval_families): a card that changes the scene says "Scene changes",
and any other names its own kind (a file export, a file write or delete, a setting, a paid generation), never
"Scene changes". Every tool that can ask is in exactly one of the two, so a new tool can't fall through to the scene's
chip unnoticed; at run time a name in neither shows no kind chip at all. The scene's chip is checked against what the
controller does: every tool that says "Scene changes" takes a mutation checkpoint (mutation_checkpoints). The web
export's card said "Scene changes" for the file it writes (2.1.0); the 2.2.0 review found the file tools' "Chat files"
(a saved document's file tools work in the person's project folder) and a Media Studio import said to change the scene.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import approval_families as families  # noqa: E402
from angelo_agent import tool_specs  # noqa: E402

SCENE = "Scene changes"


def asking_tools():
    """Every tool any launch may declare whose call can stop on a card: those that write, and the read-only tools the
    controller still asks about (tool_specs.ASKS_THOUGH_READ_ONLY)."""
    names = {tool["name"] for tool in tool_specs._EVERY}
    return {name for name in names if name not in tool_specs.READ_ONLY_TOOLS} | set(tool_specs.ASKS_THOUGH_READ_ONLY)


class ApprovalKindTests(unittest.TestCase):
    def test_every_tool_that_asks_says_what_it_does(self):
        unclassified, both = [], []
        for name in sorted(asking_tools()):
            scene = name in families.SCENE_CHANGES
            own = name in families.KINDS or name in families.ARG_KINDS
            if not scene and not own:
                unclassified.append(name)
            if scene and own:
                both.append(name)
        self.assertEqual(unclassified, [], "a card would show no kind")
        self.assertEqual(both, [])

    def test_scene_changes_only_where_the_controller_checkpoints_the_scene(self):
        from angelo_agent.mutation_checkpoints import takes_checkpoint
        self.assertEqual(sorted(name for name in families.SCENE_CHANGES if not takes_checkpoint(name)), [])
        for name in sorted(families.SCENE_CHANGES):
            self.assertEqual(families.approval_kind(name, {}), SCENE, name)
        source = (ROOT / "scripts/addons_core/angelo_agent/controller.py").read_text(encoding="utf-8")
        self.assertIn("return takes_checkpoint(name)", source)   # The controller decides with the same function.

    def test_what_the_review_found(self):
        self.assertEqual(families.approval_kind("angelo_write_file", {}), "File write")
        self.assertEqual(families.approval_kind("angelo_delete_file", {}), "File delete")
        self.assertNotIn("Chat files", set(families.KINDS.values()))
        self.assertEqual(families.approval_kind("angelo_studio_import_image", {}), "Media Studio")
        self.assertEqual(families.approval_kind("angelo_discard_preview", {}), "Preview")
        self.assertEqual(families.approval_kind("angelo_team_library_save", {}), "Team upload")
        self.assertEqual(families.approval_kind("angelo_web_export", {}), "File export")
        self.assertEqual(families.approval_kind("angelo_studio_export", {}), "File export")

    def test_a_chip_keyed_on_a_validated_argument(self):
        team = "angelo_team_library_import"
        self.assertEqual(families.approval_kind(team, {"item_id": "x", "into": "STUDIO"}), "Media Studio")
        self.assertEqual(families.approval_kind(team, {"item_id": "x", "into": "SCENE"}), SCENE)
        self.assertEqual(families.approval_kind(team, {"item_id": "x"}), SCENE)   # SCENE is the default.
        feature = "angelo_app_feature"
        for action in ("ON", "OFF", "ADD_TO_PROJECT"):
            self.assertEqual(families.approval_kind(feature, {"feature": "ENGINE_LINK", "action": action}),
                             "Engine link")
        self.assertEqual(families.approval_kind(feature, {"feature": "MARKUP", "action": "OPEN"}), "Markup")
        from angelo_agent.app_feature_spec import ACTIONS
        for value in ACTIONS:
            self.assertTrue(families.approval_kind(feature, {"feature": value}), value)

    def test_a_name_in_neither_shows_no_kind(self):
        self.assertIsNone(families.approval_kind("angelo_not_a_tool", {}))
        self.assertIsNone(families.approval_kind("angelo_app_feature", {"feature": "SOMETHING_NEW"}))
        source = (ROOT / "scripts/addons_core/angelo_agent/chat_card_draw.py").read_text(encoding="utf-8")
        self.assertNotIn('else iface_("Scene changes")', source)   # Never the scene's chip by default.
        self.assertIn("approval_kind(pending.name, pending.arguments)", source)

    def test_every_billed_tool_shows_the_paid_chip(self):
        from angelo_agent.chat_titles import BILLED_TOOLS
        self.assertTrue(BILLED_TOOLS)
        self.assertTrue(BILLED_TOOLS <= families.PAID_TOOLS)
        self.assertIn("angelo_studio_enhance", families.PAID_TOOLS)
        self.assertIn("angelo_flow_run", families.PAID_TOOLS)
        source = (ROOT / "scripts/addons_core/angelo_agent/chat_card_draw.py").read_text(encoding="utf-8")
        self.assertIn("from .approval_families import PAID_TOOLS", source)

    def test_the_controller_and_this_test_read_one_consent_set(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/controller.py").read_text(encoding="utf-8")
        self.assertIn("name in ASKS_THOUGH_READ_ONLY", source)
        self.assertNotIn('or name == "angelo_delegate"', source)

    def test_every_listed_name_is_a_tool(self):
        names = {tool["name"] for tool in tool_specs._EVERY}
        self.assertEqual(sorted(families.SCENE_CHANGES - names), [])
        self.assertEqual(sorted(set(families.KINDS) - names), [])
        self.assertEqual(sorted(set(families.ARG_KINDS) - names), [])

    def test_every_chip_is_marked_for_translation(self):
        template = (ROOT / "locale/angelo/angelo.pot").read_text(encoding="utf-8")
        chips = set(families.KINDS.values()) | {SCENE}
        chips |= {chip for _field, by_value, default in families.ARG_KINDS.values()
                  for chip in list(by_value.values()) + [default] if chip}
        for chip in sorted(chips):
            with self.subTest(chip):
                self.assertIn('\nmsgid "%s"\n' % chip, template)


if __name__ == "__main__":
    unittest.main()
