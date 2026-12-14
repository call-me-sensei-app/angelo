# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each request tells the model the chat's approval mode where it changed (``approval_note``, a ``TurnBlocks`` block).

The 2.0.1 acceptance rerun (3b2b492bb4a): right after the person switched a conversation from Read only to Ask, the
agent's first reply still acted as Read only. The mode was enforced right (at each tool's dispatch), but nothing in
the request said it changed: the model had only its earlier refusals. Contract: doc/angelo/agent_integration.rst.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import approval_note, context_ledger, planning_spec  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402


class RequestContextTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.c = Controller(folder.name)
        self.addCleanup(self.c.close)
        self.c.set_document(("approval-note", 1))

    def message(self):
        return self.c._context_blocks(self.c.runtime_context(), "Make a cube", None, None, None)

    def test_the_request_after_the_person_s_switch_says_the_mode_now(self):
        """Failed on e528acda14d: no request said the approval mode."""
        self.c.set_options(approval="READ_ONLY")
        self.assertIn("Approval mode now: Read only", self.message())
        self.c.set_options(approval="ASK")   # The person's switch in Angelo.
        text = self.message()
        self.assertIn("Approval mode now: Ask before changes", text)
        self.assertIn("An earlier Read only no longer applies", text)
        self.assertNotIn("Approval mode now: Read only", text)


    def test_a_chat_the_person_put_into_planning_is_told_how_a_planning_turn_ends(self):
        """Failed on v2.1.0 (6b957252bd4): Plan first from the + menu starts planning in the host, and the request said
        only "Approval mode now: Read only ... observe, explain and plan only". Nothing the model read without a
        lookup named angelo_plan PROPOSE (only its own START's result did), so Opus answered two planning turns with
        prose plans and no card or Go appeared (2.1.0 release film run, 2026-11-25)."""
        self.c.set_options(approval="READ_ONLY", planning=True, plan_return="ASK")   # planning_controls.start's route.
        text = self.message()
        self.assertIn("Approval mode now: Planning", text)
        self.assertIn(planning_spec.PLANNING_NOTE, text)
        self.assertIn("angelo_plan PROPOSE", text)
        self.assertNotIn("Approval mode now: Read only", text)

    def test_the_planning_line_is_one_text_on_every_runtime(self):
        """Coordinator's review point 1: one wording for every route and runtime, said once per request."""
        lines = {}
        for provider in ("claude_subscription", "codex_subscription", "gemini_api"):
            self.c.state["provider"] = provider
            self.c._runtime_context = None
            self.c.set_options(approval="READ_ONLY", planning=True, plan_return="ASK")
            text = self.message()
            self.assertEqual(text.count(planning_spec.PLANNING_NOTE), 1, provider)
            lines[provider] = [line for line in text.splitlines() if line.startswith("[Angelo] Approval mode now")]
        self.assertEqual(len({tuple(found) for found in lines.values()}), 1, lines)
        self.assertEqual(lines["claude_subscription"], ["[Angelo] " + approval_note.NOTES[approval_note.PLANNING]])

    def test_a_start_of_the_model_s_own_is_said_once_after_its_result(self):
        """Coordinator's review point 2: the route 2.1.0's live check covered (the model's START) is unchanged: its
        result carries the sentence, and the next request says the mode once (where it changed), never twice."""
        from angelo_agent import planning_controls
        import inspect
        source = inspect.getsource(planning_controls.execute)
        self.assertEqual(source.count("PLANNING_NOTE"), 1)
        self.c.set_options(approval="READ_ONLY", planning=True, plan_return="AUTO_BOUNDED")   # As start() sets it.
        self.assertEqual(self.message().count(planning_spec.PLANNING_NOTE), 1)

    def test_leaving_planning_says_the_mode_the_person_chose(self):
        self.c.set_options(approval="READ_ONLY", planning=True, plan_return="ASK")
        planning = self.message()
        self.assertIn("Approval mode now: Planning", planning)
        self.c.set_options(approval="ASK", planning=False)   # Go · Ask, as planning_controls.go sets it.
        self.assertIn("Approval mode now: Ask before changes", self.message())

    def test_plain_read_only_is_not_planning(self):
        self.c.set_options(approval="READ_ONLY")
        text = self.message()
        self.assertIn("Approval mode now: Read only", text)
        self.assertNotIn("angelo_plan", text)

    def test_coach_mode_note_reaches_every_runtime_only_while_coaching(self):
        from angelo_agent import coach_controls, learn_option
        self.addCleanup(learn_option.reset)
        learn_option.reset()
        self.assertNotIn("Guided Coach", self.message())
        learn_option.set_mode(self.c, learn_option.MODE_WATCH, persist=False)
        self.assertNotIn("Guided Coach", self.message())
        learn_option.set_mode(self.c, learn_option.MODE_COACH, persist=False)
        lines = {}
        for provider in ("claude_subscription", "codex_subscription", "gemini_api"):
            self.c.state["provider"] = provider
            self.c._runtime_context = None
            text = self.message()
            self.assertEqual(text.count(coach_controls.COACH_NOTE), 1, provider)
            self.assertIn("angelo_coach_guide", text)
            self.assertIn("measure_fit", text)
            lines[provider] = [line for line in text.splitlines() if line.startswith("[Angelo] Approval mode now")]
        self.assertEqual(len({tuple(found) for found in lines.values()}), 1, lines)
        self.assertEqual(lines["claude_subscription"], ["[Angelo] " + approval_note.NOTES[approval_note.COACH]])
        learn_option.set_mode(self.c, learn_option.MODE_OFF, persist=False)
        self.assertNotIn("Guided Coach", self.message())


class DeltaTests(unittest.TestCase):
    def blocks(self, received=None):
        return context_ledger.TurnBlocks(received)

    def test_said_only_where_it_changed_for_this_context(self):
        first = self.blocks()
        self.assertIn("Read only", approval_note.block(first, "READ_ONLY"))
        received = dict(first.after, native_id="n1")
        self.assertEqual(approval_note.block(self.blocks(received), "READ_ONLY"), "", "unchanged: not repeated")
        self.assertIn("Ask before changes", approval_note.block(self.blocks(received), "ASK"), "changed: said")

    def test_planning_is_its_own_mode_for_the_delta(self):
        first = self.blocks()
        approval_note.block(first, "READ_ONLY")
        received = dict(first.after, native_id="n1")
        self.assertIn(planning_spec.PLANNING_NOTE, approval_note.block(self.blocks(received), approval_note.PLANNING),
                      "Read only to planning: said")

    def test_the_tool_s_start_result_and_the_request_say_the_same_contract(self):
        from angelo_agent import planning_controls
        import inspect
        self.assertIn("PLANNING_NOTE", inspect.getsource(planning_controls.execute))

    def test_a_fresh_context_in_the_default_mode_gets_no_line_but_a_later_change_does(self):
        fresh = self.blocks()
        self.assertEqual(approval_note.block(fresh, "AUTO_BOUNDED"), "", "the default needs no words")
        received = dict(fresh.after, native_id="n1")
        self.assertIn("Read only", approval_note.block(self.blocks(received), "READ_ONLY"))

    def test_the_ledger_keeps_what_the_context_received(self):
        blocks = self.blocks()
        approval_note.block(blocks, "ASK")
        kept = context_ledger.clean(dict(blocks.after, native_id="n1"))
        self.assertEqual(kept["approval"], blocks.after["approval"], "persisted with the context's ledger")


if __name__ == "__main__":
    unittest.main()
