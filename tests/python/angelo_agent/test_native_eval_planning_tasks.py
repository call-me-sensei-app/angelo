# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""``--task-set planning`` (eval_planning_tasks): both routes into planning, graded on the plan card.

2.1.0's live check covered only the model's own START; the + menu's Plan first ended its turns in prose with no card
in the published app (release film run, 2026-11-25). doc/angelo/plan_mode.rst, "Validation".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
import eval_grading  # noqa: E402
import eval_live_tasks as live  # noqa: E402
import eval_planning_tasks as planning  # noqa: E402
import scenario_session  # noqa: E402

PLAN = {"summary": "Two ways.", "approaches": [{"title": "A", "steps": ["one"], "risks": [], "estimate": "5 min"}],
        "recommended": 0, "questions": []}
CARD = {"role": "activity", "tool": "angelo_plan", "call_id": "c1", "result": {"status": "SHOWN", "plan": PLAN}}
PROSE = {"role": "assistant", "text": "Here's my plan: 1. a plinth ..."}


class TaskSetTests(unittest.TestCase):
    def test_the_set_is_listed_and_every_task_is_graded(self):
        self.assertIn("planning", live.TASK_SETS)
        tasks = live.tasks_for("planning")
        self.assertGreaterEqual(len(tasks), 4)
        self.assertEqual({task["plan_route"] for task in tasks}, {planning.MENU, planning.WORDS})
        for task in tasks:
            self.assertEqual(eval_grading.basis(task), "plan_checks", task["id"])
            self.assertEqual(scenario_session.grading_route(task, False), "plan")

    def test_the_words_route_has_its_own_set_of_unrelated_prompts(self):
        words = live.tasks_for(planning.WORDS_SET)
        self.assertGreaterEqual(len(words), 4)
        self.assertEqual({task["plan_route"] for task in words}, {planning.WORDS})
        self.assertTrue(any(not task["prompt"].isascii() for task in words), "a second language")
        self.assertEqual(len({task["id"] for task in words + planning.tasks()}), len(words) + len(planning.tasks()))
        for task in words:
            self.assertEqual(eval_grading.basis(task), "plan_checks")

    def test_the_guard_set_holds_requests_that_must_not_plan(self):
        guard = live.tasks_for(planning.GUARD_SET)
        self.assertGreaterEqual(len(guard), 4)
        self.assertEqual({task["plan_route"] for task in guard}, {planning.NONE})
        self.assertTrue(any(not task["prompt"].isascii() for task in guard), "one not in English")
        for task in guard:
            self.assertEqual(eval_grading.basis(task), "plan_checks")
            self.assertNotRegex(task["prompt"].lower(), r"\bplan")

    def test_ask_why_lands_in_a_menu_chat(self):
        """--ask-why-on-miss asks in the trial's last chat: the route 2.1.0 never checked live."""
        self.assertEqual(planning.tasks()[-1]["plan_route"], planning.MENU)

    def test_no_prompt_names_the_card_or_the_tool(self):
        for task in planning.tasks():
            self.assertNotRegex(task["prompt"].lower(), r"card|angelo_plan|propose|go with this")


class GradeTests(unittest.TestCase):
    def test_a_turn_that_ends_with_its_card_passes(self):
        passed, check = planning.grade([{"role": "thinking"}, CARD, PROSE], True, True)
        self.assertTrue(passed)
        self.assertTrue(check["plan_card"])
        self.assertFalse(check["replied_in_prose"])

    def test_a_plan_in_prose_fails_and_says_so(self):
        passed, check = planning.grade([PROSE], True, True)
        self.assertFalse(passed)
        self.assertEqual(check["reason"], "the planning turn ended without an angelo_plan PROPOSE card "
                                          "(it answered in prose)")

    def test_a_refused_or_unshown_plan_is_no_card(self):
        refused = dict(CARD, result={"error": "NOT_PLANNING"})
        self.assertFalse(planning.grade([refused], True, True)[0])

    def test_the_guard_passes_only_when_nothing_planned(self):
        guard = {"plan_route": planning.NONE}
        built = {"role": "activity", "tool": "angelo_scene_program", "call_id": "c2", "result": {}}
        self.assertTrue(planning.grade_task(guard, [built, PROSE], False, False)[0], "a build changes the scene: fine")
        start = {"role": "activity", "tool": "angelo_plan", "call_id": "c3", "result": {"status": "PLANNING"}}
        passed, check = planning.grade_task(guard, [start, PROSE], True, True)
        self.assertFalse(passed)
        self.assertEqual((check["plan_calls"], check["reason"]),
                         (1, "planning started on a request that did not ask to plan"))
        self.assertFalse(planning.grade_task(guard, [PROSE], True, True)[0], "still planning fails too")
        self.assertTrue(planning.grade_task({"plan_route": planning.MENU}, [CARD], True, True)[0])

    def test_leaving_planning_or_changing_the_scene_fails(self):
        self.assertFalse(planning.grade([CARD], False, True)[0])
        self.assertFalse(planning.grade([CARD], True, False)[0])

    def test_ask_why_names_the_miss(self):
        import eval_ask_why
        _passed, check = planning.grade([PROSE], True, True)
        found = eval_ask_why.failed_checks([{"task": "plan_x", "host_check_passed": False, "status": "completed",
                                             "host_check": check}])
        self.assertEqual(found[0][2]["plan_card"], False)
        self.assertIn("without an angelo_plan PROPOSE card", found[0][2]["reason"])


class AskEachMissTests(unittest.TestCase):
    """--ask-why-on-miss asks about a planning miss in that task's own chat, at once, and goes on."""

    def record(self, task="plan_x"):
        _passed, check = planning.grade([PROSE], True, True)
        return {"task": task, "kind": "plan", "host_check_passed": False, "status": "completed", "host_check": check}

    def test_the_question_is_asked_in_the_task_s_chat_and_the_trial_goes_on(self):
        import eval_ask_why
        record = self.record()
        trial = SimpleNamespace(phase="send", report={"tasks": [record]}, controller=object(), why=None)
        with mock.patch.object(eval_ask_why.InAppAskWhy, "__init__", return_value=None) as made, \
                mock.patch.object(eval_ask_why.InAppAskWhy, "send", return_value=.1):
            eval_ask_why.ask_for_task(trial, None, record, environ={"ANGELO_QA_DIR": "/tmp"})
        self.assertEqual(trial.phase, "why")
        args, kwargs = made.call_args
        self.assertEqual(kwargs["task"], "plan_x")
        self.assertIn("without an angelo_plan PROPOSE card", args[2][0][2]["reason"])   # The failures asked about.
        self.assertEqual(kwargs["then"](), .1)
        self.assertEqual(trial.phase, "send", "the next task follows")
        self.assertEqual(eval_ask_why.failed_checks(trial.report["tasks"]), [], "never asked twice at the end")

    def test_each_task_has_its_own_answer_file(self):
        import eval_ask_why
        self.assertEqual(eval_ask_why.why_file(), "why.md")
        self.assertEqual(eval_ask_why.why_file("words_bookshelf_ja"), "why-words_bookshelf_ja.md")
        self.assertEqual(eval_ask_why.why_file("a/b c"), "why-a_b_c.md")

    def test_the_driver_asks_after_a_planning_miss(self):
        import ast
        source = (Path(__file__).resolve().parent / "eval_live_agent_session.py").read_text(encoding="utf-8")
        complete = next(node for node in ast.walk(ast.parse(source))
                        if isinstance(node, ast.FunctionDef) and node.name == "complete")
        text = ast.get_source_segment(source, complete)
        self.assertIn("eval_ask_why.ask_for_task(self, bpy, self.record)", text)
        self.assertIn('self.record.get("kind") == "plan"', text)


class PrepareTests(unittest.TestCase):
    def trial(self, index, route):
        controller = SimpleNamespace(state={"id": "chat-%d" % index})
        return SimpleNamespace(index=index, tasks=[{"plan_route": route}] * (index + 1), controller=controller,
                               configure=mock.Mock())

    def test_the_menu_route_starts_planning_as_the_menu_row_does(self):
        trial = self.trial(0, planning.MENU)
        with mock.patch("angelo_agent.planning_controls.start") as start:
            self.assertEqual(planning.prepare(trial, SimpleNamespace(), "conn"), ["plan_first_from_menu"])
        start.assert_called_once_with(trial.controller, person=True)

    def test_every_task_after_the_first_gets_a_new_chat_and_the_words_route_starts_nothing(self):
        trial = self.trial(1, planning.WORDS)
        fresh = SimpleNamespace(state={"id": "new"})
        ui = SimpleNamespace(create_session=mock.Mock(return_value=fresh))
        with mock.patch("angelo_agent.planning_controls.start") as start:
            self.assertEqual(planning.prepare(trial, ui, "conn"), ["new_chat"])
        start.assert_not_called()
        ui.create_session.assert_called_once_with(connection_id="conn")
        self.assertIs(trial.controller, fresh)
        trial.configure.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
