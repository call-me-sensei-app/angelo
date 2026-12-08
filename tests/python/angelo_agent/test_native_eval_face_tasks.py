# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's ``face`` set (eval_face_tasks) without Blender: its tasks, its own ARKit list and spellings."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import eval_face_tasks as face  # noqa: E402
import eval_live_tasks as live  # noqa: E402
from angelo_agent import face_rig_spec as spec  # noqa: E402


class FaceTasks(unittest.TestCase):
    def test_the_grader_holds_arkit_s_names_on_its_own(self):
        self.assertEqual(sorted(face.ARKIT), sorted(spec.SHAPES))   # The same public list, kept apart.
        for text, want in (("eyeBlink_L", "eyeBlinkLeft"), ("JawOpen", "jawOpen"), ("mouthSmile.R", "mouthSmileRight"),
                           ("Basis", None), ("Key 1", None)):
            self.assertEqual(face.canonical(text), want, text)

    def test_tasks_never_name_a_tool_and_are_in_the_set(self):
        self.assertIn("face", live.TASK_SETS)
        tasks = live.tasks_for("face")
        self.assertEqual([t["id"] for t in tasks], ["arkit_head", "expressive_mask"])
        for task in tasks:
            self.assertNotIn("Face Expressions", task["prompt"])
            self.assertNotIn("angelo", task["prompt"].lower())
            self.assertEqual(task["fixtures"], [{"kind": "face_scene"}])
            self.assertEqual(task["result_checks"][0]["kind"], "face_shapes")


if __name__ == "__main__":
    unittest.main()
