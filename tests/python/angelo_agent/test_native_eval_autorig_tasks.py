# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's auto-rig set (``eval_autorig_tasks``), no Blender: two turns in one chat, each with its fixture
and closed check registered where the driver finds them; the prompts never name a tool; the character is held out
from every background suite that builds characters."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
import eval_autorig_tasks  # noqa: E402
import eval_live_tasks  # noqa: E402
import rig_auto_shapes  # noqa: E402
import survey_checks  # noqa: E402
import survey_fixtures  # noqa: E402


class AutorigSet(unittest.TestCase):
    def test_the_set_is_listed_and_built(self):
        self.assertIn("autorig", eval_live_tasks.TASK_SETS)
        tasks = eval_live_tasks.tasks_for("autorig")
        self.assertEqual([t["id"] for t in tasks], ["autorig_propose", "autorig_retarget"])

    def test_fixtures_and_checks_are_registered(self):
        for task in eval_autorig_tasks.build_autorig_tasks():
            with self.subTest(task=task["id"]):
                for fixture in task["fixtures"]:
                    self.assertIn(fixture["kind"], survey_fixtures.FIXTURES)
                for check in task["result_checks"]:
                    self.assertIn(check["kind"], survey_checks.KINDS)

    def test_prompts_never_name_a_tool(self):
        for task in eval_autorig_tasks.build_autorig_tasks():
            with self.subTest(task=task["id"]):
                self.assertIsNone(re.search(r"angelo[._]|bpy|auto_rig|propose|retarget_animation", task["prompt"]),
                                  task["prompt"])

    def test_the_character_is_held_out_from_the_background_suites(self):
        self.assertIn(eval_autorig_tasks.SHAPE, rig_auto_shapes.LIVE_HELD_OUT)
        for group in (rig_auto_shapes.DEVELOPMENT, rig_auto_shapes.SEEN, rig_auto_shapes.HELD_OUT):
            self.assertNotIn(eval_autorig_tasks.SHAPE, group)   # No host test or suite iterates it.
        for suite in sorted(set(HERE.glob("test_*.py")) - {Path(__file__).resolve()}):
            with self.subTest(suite=suite.name):
                self.assertNotIn(eval_autorig_tasks.SHAPE, suite.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
