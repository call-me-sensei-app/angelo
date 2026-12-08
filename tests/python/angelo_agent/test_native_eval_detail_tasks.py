# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's ``detail`` set without Blender (``eval_detail_tasks``): every task is graded by an outcome check,
its fixture and checks are registered with the shared harness, no prompt names a tool or an operator, the brief's
two requests and two held-out variants are present, and the piece finder joins a tube's vertices and keeps pieces
apart. Contract: doc/angelo/detail_kit.rst, "The agent".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import eval_detail_tasks as detail  # noqa: E402
import eval_live_tasks as live  # noqa: E402
import survey_checks  # noqa: E402
import survey_fixtures  # noqa: E402


class SetTests(unittest.TestCase):
    def test_the_set_is_registered_with_its_fixture_and_checks(self):
        self.assertIn("detail", live.TASK_SETS)
        tasks = live.tasks_for("detail")
        self.assertEqual([t["id"] for t in tasks],
                         ["panels_top", "cables_three", "greeble_tank", "power_lines", "inset_lid"])
        for task in tasks:
            self.assertEqual([f["kind"] for f in task["fixtures"]], ["detail_scene"])
            self.assertIn("detail_scene", survey_fixtures.FIXTURES)
            for check in task["result_checks"]:
                self.assertIs(survey_checks.KINDS[check["kind"]], detail.KINDS[check["kind"]])

    def test_no_prompt_names_a_tool(self):
        for task in detail.build_detail_tasks():
            words = task["prompt"].lower()
            for name in ("detail kit", "angelo.", "geometry nodes", "operator", "bpy", "modifier"):
                self.assertNotIn(name, words, task["id"])

    def test_pieces_split_by_connectivity(self):
        co = [(0, 0, 0), (1, 0, 0), (2, 0, 0), (5, 5, 5), (6, 5, 5)]
        pieces = detail._pieces(co, [(0, 1), (1, 2), (3, 4)])
        self.assertEqual(sorted(sorted(p) for p in pieces), [[0, 1, 2], [3, 4]])


if __name__ == "__main__":
    unittest.main()
