# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host tests of the live eval's two motion sets (``motion``: in-betweens, eval_motion_tasks; ``motion-words``: Motion
from Words, eval_motion_words_tasks): each set builds through ``eval_live_tasks.tasks_for``, every fixture and check it
names is registered, the requests never name a tool, and the thresholds are the ones the modules document. The
fixtures and checks run in Blender (the live eval itself); here they are only looked up.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

from pathlib import Path
import re
import sys
import unittest

HERE = Path(__file__).resolve().parent
for _path in (str(HERE.parents[2] / "scripts/addons_core"), str(HERE)):
    if _path not in sys.path:
        sys.path.insert(0, _path)

import eval_live_tasks as live  # noqa: E402
import eval_motion_tasks as between  # noqa: E402
import eval_motion_words_tasks as words  # noqa: E402
import survey_checks  # noqa: E402
import survey_fixtures  # noqa: E402

# Words a request would use to point the agent at a route instead of describing the result.
TOOL_WORDS = re.compile(r"angelo_|\bjob\b|\bMOTION\b|[Kk]imodo|MotionBricks|[Mm]otionbricks|\b[Ss]cript\b|\b[Tt]ool\b")


class MotionEvalSets(unittest.TestCase):
    def test_both_sets_build_through_the_live_eval(self):
        self.assertIn("motion", live.TASK_SETS)
        self.assertIn("motion-words", live.TASK_SETS)
        self.assertEqual([t["id"] for t in live.tasks_for("motion")], ["inbetween_walk_gap", "inbetween_tall_turned"])
        self.assertEqual([t["id"] for t in live.tasks_for("motion-words")], ["words_walk_wave", "words_walk_to_door"])

    def test_every_fixture_and_check_is_registered(self):
        for name in ("motion", "motion-words"):
            for task in live.tasks_for(name):
                for fixture in task["fixtures"]:
                    self.assertIn(fixture["kind"], survey_fixtures.FIXTURES, task["id"])
                for check in task["result_checks"]:
                    self.assertIn(check["kind"], survey_checks.KINDS, task["id"])

    def test_requests_describe_the_result_never_a_tool(self):
        for name in ("motion", "motion-words"):
            for task in live.tasks_for(name):
                self.assertIsNone(TOOL_WORDS.search(task["prompt"]), task["id"])

    def test_each_set_has_a_held_out_layout(self):
        """One task on the standard rig, one on the taller turned rig with a root bone (a layout no fix was tuned on)."""
        for name, layouts in (("motion", ["STANDARD", "TALL_TURNED"]), ("motion-words", ["STANDARD", "TALL_TURNED"])):
            self.assertEqual([t["fixtures"][0]["layout"] for t in live.tasks_for(name)], layouts)
        for layout in ("STANDARD", "TALL_TURNED"):
            self.assertIn(layout, between.LAYOUTS)

    def test_words_checks_name_what_they_grade(self):
        wave, door = live.tasks_for("motion-words")
        self.assertEqual(wave["result_checks"][0]["hand"], "Right")
        self.assertNotIn("target", wave["result_checks"][0])
        self.assertEqual(door["result_checks"][0]["target"], words.TARGET)
        self.assertTrue(door["fixtures"][0]["target"])
        self.assertIn(words.TARGET, door["prompt"])

    def test_thresholds_are_the_documented_ones(self):
        self.assertEqual((words.TRAVEL_M, words.RAISED_SHARE, words.ARRIVE_M), (1.0, 0.1, 0.5))
        self.assertEqual((between.END_TOLERANCE, between.OUTSIDE_FRAMES, between.PLANT_SHARE), (0.01, 8, 0.15))
        for name in ("TRAVEL_M", "RAISED_SHARE", "ARRIVE_M"):
            self.assertIn("``%s``" % name, words.__doc__)

    def test_the_words_proof_is_an_opt_in_bench_step(self):
        """motion-opus-words runs only when named (never in a release campaign), as shipped: no add-on mismatch."""
        import final_runs_plan as plan
        for platform in ("windows", "macos", "linux"):
            self.assertNotIn("motion-opus-words", [s["id"] for s in plan.campaign(platform)])
            self.assertEqual(plan.steps_for(platform), plan.select(plan.campaign(platform)))
        steps = plan.steps_for("windows", ["motion-opus-*"])
        self.assertEqual([(s["id"], s["task_set"], s["trials"], s["model_key"]) for s in steps],
                         [("motion-opus-words", "motion-words", 1, "opus")])
        self.assertNotIn("--allow-addon-mismatch", steps[0]["args"])
        self.assertIn("--ask-why-on-miss", steps[0]["args"])


if __name__ == "__main__":
    unittest.main()
