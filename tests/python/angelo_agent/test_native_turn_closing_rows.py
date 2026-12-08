# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A request never ends without a closing row, whichever way it ends (deferred audit #101).

A typed plan that ended with nothing to say while a step waited at its card, the card then answered (Decline) before
the turn's end ran, ended silent (review of 018b3d5b61c): the provider had left the closing row to the waiting step's
account, which the answered card no longer gets. The turn's end now decides the one row (``turn_end.ending`` /
``end_turn_calls``), and no ender adds a second (``turn_end.closed``). A request a connection change ends
(``invalidate_runtime``) is as on R3 and 2.2.0: no row of its own (a known limit, gpt_launch.rst; the release owner,
after six review rounds whose every finding came from posting one there). Dependency-free: the controller's own rows, no Blender or provider.
"""

import suite_isolation  # noqa: F401  Standalone provider isolation.

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import plan_notice, turn_end  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402
from angelo_agent.pending_delivery import ToolCall  # noqa: E402


class ClosingRowTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.controller = Controller(self.directory.name)
        self.controller.set_document(("closing-rows", 1))
        self.controller.busy, self.controller.cancelled = True, False

    def tearDown(self):
        self.controller.close()
        self.directory.cleanup()

    def waiting(self, call_id="card"):
        """A call waiting at its approval card: admitted, never started."""
        call = ToolCall(id=call_id, name="angelo_create_cube", arguments={}, document=self.controller.document,
                        callbacks=[])
        self.controller.pending[call_id] = call
        return call

    def end(self, blank):
        """The request's ``finished`` as Controller emits it, after a provider that did (or not) mark a blank end."""
        context = SimpleNamespace(**({"blank_ending": True} if blank else {}))
        start = len(self.controller.state["messages"])
        self.controller.emit("finished", dict({"status": "completed"}, **turn_end.ending(context)))
        self.controller.pump_events()
        self.assertFalse(vars(context), "the mark is read once")
        return [row.get("text") for row in self.controller.state["messages"][start:] if row.get("role") == "system"]

    def test_a_blank_ending_closes_with_one_neutral_row(self):
        self.assertEqual(self.end(blank=True), [plan_notice.FINISHED])

    def test_a_step_still_waiting_gets_the_ends_account_instead(self):
        self.waiting()
        rows = self.end(blank=True)
        self.assertEqual(len(rows), 1, "never two closing rows")
        self.assertNotIn(plan_notice.FINISHED, rows)

    def test_a_card_declined_before_the_end_still_leaves_a_closing_row(self):
        call = self.waiting()
        self.controller.decline_tool(call.id)   # The person answers the card after the plan, before the turn's end.
        self.assertNotIn(call.id, self.controller.pending)
        self.assertEqual(self.end(blank=True), [plan_notice.FINISHED])

    def test_no_mark_no_row_and_a_stop_keeps_its_own_notice(self):
        self.assertEqual(self.end(blank=False), [])
        self.controller.busy, self.controller.cancelled = True, True   # The person's Stop wrote its own notice.
        self.assertEqual(self.end(blank=True), [])

    def test_a_connection_change_ends_a_busy_request_as_on_r3(self):
        """A connection removed (or signed in again) mid-request: stopped with no row of its own, as R3 and 2.2.0
        (``Controller.invalidate_runtime``); the person's Stop after it still writes its one notice."""
        from angelo_agent.stop_notice import person_stop
        for connection_id in (None, "conn-a"):
            with self.subTest(connection_id=connection_id):
                self.controller.state["connection_id"] = "conn-a"
                self.controller.busy, self.controller.cancelled = True, False
                self.controller._request_generation += 1   # A new request.
                stops = getattr(self.controller, "stops", 0)
                start = len(self.controller.state["messages"])
                self.controller.invalidate_runtime(connection_id)
                self.controller.pump_events()
                self.assertEqual([r for r in self.controller.state["messages"][start:] if r.get("role") == "system"], [])
                self.assertFalse(self.controller.busy)
                self.assertEqual(self.controller.stops, stops + 1, "stopped once, by the change")
                self.assertIsNotNone(person_stop(self.controller), "a Stop after it still has its notice")
        source = (ROOT / "scripts/addons_core/angelo_agent/controller.py").read_text(encoding="utf-8")
        body = source.split("def invalidate_runtime(", 1)[1].split("\n    def ", 1)[0]
        self.assertNotIn("turn_end", body, "the change posts no row: R3's invalidate_runtime")

    def test_a_hosted_worker_chat_ends_as_on_r3(self):
        """Reviews of c2c309bd38c and e559d2b16a2 (hosted worker): the neutral row would race the lead's Stop notice,
        so a worker-hosted chat (``chat_host``) gets none and ends as on R3; its waiting-step account is unchanged."""
        self.controller.chat_host = object()
        self.assertEqual(self.end(blank=True), [])
        self.controller.busy = True
        self.controller._request_generation += 1
        self.waiting()
        rows = self.end(blank=True)
        self.assertEqual(len(rows), 1, "the waiting-step account, as on R3")
        self.assertNotIn(plan_notice.FINISHED, rows)

    def test_a_replayed_finished_adds_no_second_row(self):
        self.waiting()
        first = self.end(blank=True)
        self.controller.busy = True
        self.assertEqual(len(first) + len(self.end(blank=True)), 1, "the account once, nothing more")


class HandoffSourceTests(unittest.TestCase):
    """The production path carries the mark: Controller's ``finished`` takes ``turn_end.ending(context)`` and the
    turn's end reads it (review of c5263671f8d: the fixtures build the event themselves)."""

    def test_the_controller_hands_the_mark_to_the_turns_end(self):
        source = (ROOT / "scripts/addons_core/angelo_agent/controller.py").read_text(encoding="utf-8")
        emitted = [line for line in source.splitlines() if 'context.emit("finished", dict({"status": result}' in line]
        self.assertEqual(len(emitted), 1)
        self.assertIn("**turn_end.ending(context)", emitted[0])
        self.assertIn("turn_end.end_turn_calls(self, data)", source)
        plan = (ROOT / "scripts/addons_core/angelo_agent/codex_plan.py").read_text(encoding="utf-8")
        self.assertIn("context.blank_ending = True", plan)


if __name__ == "__main__":
    unittest.main()
