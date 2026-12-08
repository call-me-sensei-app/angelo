# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``--task-set discovery`` (eval_discovery_tasks): a feature the request doesn't name, found and run.

The A/B of the capability lookup's ``see`` (capability_where) runs it on every launch model; the features are other
than the ones whose misses exposed the class (Pose Body, displacement, baking).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import eval_discovery_tasks as discovery  # noqa: E402
import eval_grading  # noqa: E402
import eval_live_tasks as live  # noqa: E402
import scenario_session  # noqa: E402
from angelo_agent.feature_guide import GUIDES  # noqa: E402


def script(code, status="completed"):
    return {"role": "activity", "tool": "angelo_execute_python", "status": status,
            "arguments": {"description": "d", "code": code}}


class TaskSetTests(unittest.TestCase):
    def test_the_set_is_listed_and_every_task_is_graded_on_its_feature(self):
        self.assertIn("discovery", live.TASK_SETS)
        tasks = live.tasks_for("discovery")
        self.assertGreaterEqual(len(tasks), 4)
        for task in tasks:
            self.assertEqual(eval_grading.basis(task), "feature_checks", task["id"])
            self.assertEqual(scenario_session.grading_route(task, False), "discovery")

    def test_each_feature_is_one_the_guide_teaches_and_no_request_names_it(self):
        # The operators a guide tells the agent to run, however it writes them (a call or a bare name).
        taught = {operator for guide in GUIDES for operator in re.findall(r"bpy\.ops\.angelo\.([a-z0-9_]+)", guide.agent)}
        for task in live.tasks_for("discovery"):
            operator = task["feature_operator"]
            self.assertIn(operator, taught, task["id"])
            prompt = task["prompt"].lower()
            for spelling in (operator, operator.replace("_", " "), operator.replace("_", "")):
                self.assertNotIn(spelling, prompt, task["id"])   # Its words may appear, never its name.
            self.assertNotIn("angelo", prompt)
        # Held out: none of the features whose misses exposed the class.
        self.assertFalse({"pose_body", "bake_maps"} & {t["feature_operator"] for t in live.tasks_for("discovery")})


class GradeTests(unittest.TestCase):
    TASK = {"id": "t", "feature_operator": "camera_look"}

    def test_a_completed_script_running_the_operator_and_a_changed_scene_pass(self):
        for code in ("bpy.ops.angelo.camera_look(preset='VINTAGE')", "ops = bpy.ops\nops.angelo . camera_look()"):
            passed, check = discovery.grade(self.TASK, [script(code)], True)
            self.assertTrue(passed, code)
            self.assertEqual((check["feature_ran"], check["scene_changed"]), (True, True))

    def test_a_failed_script_another_operator_or_an_unchanged_scene_fail(self):
        for rows, changed in (([script("bpy.ops.angelo.camera_look()", "failed")], True),
                              ([script("bpy.ops.object.camera_add()")], True),
                              ([script("bpy.ops.angelo.camera_look_x()")], True),
                              ([script("bpy.ops.angelo.camera_look()")], False), ([], True)):
            passed, check = discovery.grade(self.TASK, rows, changed)
            self.assertFalse(passed, rows)
            self.assertTrue(check["reason"])

    def test_the_record_counts_lookups_unknown_names_and_pointers(self):
        rows = [{"role": "activity", "tool": "angelo_agent_capabilities", "status": "completed",
                 "result": repr({"tools": [], "unknown_names": ["angelo_film_look"],
                                 "see": {"angelo_film_look": ["FEATURES camera_look"]}})},
                {"role": "activity", "tool": "angelo_agent_capabilities", "result": {"features": []}},
                script("bpy.ops.angelo.camera_look()")]
        _passed, check = discovery.grade(self.TASK, rows, True)
        self.assertEqual((check["lookups"], check["unknown_names"], check["see"], check["scripts"]),
                         (2, ["angelo_film_look"], {"angelo_film_look": ["FEATURES camera_look"]}, 1))


if __name__ == "__main__":
    unittest.main()
