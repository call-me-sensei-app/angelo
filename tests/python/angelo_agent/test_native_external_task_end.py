# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How a task an app started ends: its own turn's result, or ``expired`` when no turn will ever finish it.

From the DSH/External sessions of 2026-12-04 (three times in a morning): ``angelo_send`` answered ``ok``, Angelo's
agent finished the work, and the app's next ``angelo_status`` calls answered the same thing forever - the turn was
over but the task had no ``result`` (the chat still counted a paused or queued message as live), or the task named a
conversation the app's chat had moved out of, so it read as unknown. An app waits for a new answer to mean "done", so
either case was an hour of waiting on work that finished. Contract: doc/angelo/external_mcp.rst, "Status".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import external_agent  # noqa: E402
from angelo_agent import external_status, steering  # noqa: E402
from angelo_agent.controller import Controller  # noqa: E402

CONVERSATION = "0d13e559-0d25-4bb4-9281-1418a8004a49"
APP = "deepseek-harness"


def request(text, row=0, **fields):
    return dict({"role": "user", "text": text}, **fields)


def reply(text):
    return {"role": "assistant", "text": text}


class FinishedTests(unittest.TestCase):
    """Whether the request at a row has ended: a later request follows it, and a steer is not one."""

    def test_a_later_request_ends_it(self):
        rows = [request("Build the railings"), reply("done"), request("Now the lamps")]
        self.assertTrue(external_status.finished(rows, 0))

    def test_no_later_request_leaves_it_open(self):
        self.assertFalse(external_status.finished([request("Build the railings"), reply("working")], 0))
        self.assertFalse(external_status.finished([], 0))

    def test_a_steer_is_part_of_the_request_it_joined(self):
        rows = [request("Build the railings"), reply("a"), request("also make them blue", steer=True), reply("b")]
        self.assertFalse(external_status.finished(rows, 0))

    def test_a_new_external_task_ends_it_but_internal_continuations_do_not(self):
        rows = [request("Make a cube"), request("Next task", request_kind="external_task")]
        self.assertTrue(external_status.finished(rows, 0))
        for kind in ("angelo_goal", "angelo_event", "angelo_continue", "native_preview_accept"):
            with self.subTest(kind=kind):
                rows = [request("Make a cube"), request("continuation", request_kind=kind)]
                self.assertFalse(external_status.finished(rows, 0),
                                 "goal rounds and host continuations belong to the running task")


class ResultBoundaryTests(unittest.TestCase):
    def test_a_steer_does_not_cut_the_result_short(self):
        from angelo_agent import external_result
        rows = [request("Build the railings"), reply("first"),
                {"role": "system", "host_summary": True, "text": "Added railings."},
                request("also blue", steer=True), reply("second"),
                {"role": "system", "host_summary": True, "text": "Painted blue."}]
        self.assertEqual(external_status.result(rows, 0)["summary"], "second")
        self.assertEqual(external_result.changes(rows, 0)["changes"], ["Added railings.", "Painted blue."])

    def test_the_next_task_does(self):
        rows = [request("Build the railings"), reply("first"), request("Now the lamps"), reply("second")]
        self.assertEqual(external_status.result(rows, 0)["summary"], "first")


class Chat:
    """A conversation as ``_task_status``/``_live`` read it: its rows, a turn, and its inbox."""

    def __init__(self, messages, *, live=False, pending=None, inbox=None):
        self.state = {"id": CONVERSATION, "messages": messages, "options": {}}
        self.pending = pending or {}
        self.inbox = inbox if inbox is not None else steering.Inbox()
        self.live = live
        self.version = 0

    def turn_running(self):
        return self.live


class Pending:
    """A message an app sent while a turn ran: waiting, being delivered, or paused ("Not sent")."""

    def __init__(self, phase, reason=""):
        self.phase, self.reason, self.row = phase, reason, None
        self.id = 1
        self.text = "the app's message"
        self.mode, self.references = steering.STEER, []


class Channels:
    """A bare ``AgentChannels``: only what ``_task_status`` and ``_task_conversation`` touch."""

    @staticmethod
    def build(tasks=None, held=None, owned=(), controllers=None):
        channels = object.__new__(external_agent.AgentChannels)
        channels._tasks = {APP: dict(tasks or {})}
        channels._held = {APP: dict(held or {})}
        channels._owned = {APP: set(owned)}
        channels.env = SimpleNamespace(controllers=lambda: dict(controllers or {}))
        return channels


def status_of(channels, chat, task=""):
    """``_task_status`` with the measured figures stubbed: this file is about how a task ends, not its cost."""
    figures = {"input": 1, "usd": 0.0, "models": [], "live": False}
    with mock.patch.object(external_status, "usage", return_value=figures), \
            mock.patch.object(external_status, "step", return_value=None), \
            mock.patch.object(external_status, "elapsed", return_value=None), \
            mock.patch("angelo_agent.external_result.cost", return_value=None), \
            mock.patch("angelo_agent.external_result.completed", return_value={"summary": "done"}) as completed:
        found = channels._task_status(chat, APP, task)
    return found, completed


class TaskEndTests(unittest.TestCase):
    """A task is followed to a result or to ``expired``, never to silence."""

    def test_a_finished_task_has_its_result_even_while_the_chat_works_on_another_message(self):
        # The app queued a second message behind its own first one: the second starts a turn as soon as the first ends.
        rows = [request("Build the railings"), reply("done"), request("Now the lamps")]
        task = "%s:0" % CONVERSATION
        inbox = steering.Inbox()
        inbox.load([{"text": "Now the lamps", "mode": "queue"}], "queued")
        found, completed = status_of(Channels.build(tasks={task: {"input": 0}}), Chat(rows, live=True, inbox=inbox))
        self.assertEqual(found["task"], task)
        self.assertEqual(found["result"], {"summary": "done"}, "its own turn ended: the result is final")
        completed.assert_called_once()

    def test_a_running_task_has_no_result_and_no_expiry(self):
        rows = [request("Build the railings")]
        task = "%s:0" % CONVERSATION
        found, completed = status_of(Channels.build(tasks={task: {}}), Chat(rows, live=True))
        self.assertNotIn("result", found)
        self.assertNotIn("expired", found, "a turn is still running: keep following it")
        completed.assert_not_called()

    def test_a_message_a_stop_left_unsent_expires_with_the_reason(self):
        rows = [request("Build the railings"), reply("done")]
        inbox = steering.Inbox()
        inbox.load([{"text": "Now the lamps", "mode": "steer"}], "stopped")   # Paused: "Not sent" in the tray.
        item = inbox.items()[0]
        task = "%s:h%d" % (CONVERSATION, item.id)
        channels = Channels.build(tasks={task: None}, held={task: (item, None)})
        found, completed = status_of(channels, Chat(rows, inbox=inbox), task)
        self.assertTrue(found["expired"], found)
        self.assertEqual(found["task"], task, "the task is named, never null")
        self.assertIn("stopped the turn", found["not_sent"]["why"])
        self.assertIn("angelo_send", found["not_sent"]["next"])
        self.assertNotIn("result", found)
        completed.assert_not_called()

    def test_a_task_angelo_no_longer_holds_expires_in_words(self):
        task = "%s:7" % CONVERSATION
        found, _completed = status_of(Channels.build(), Chat([request("Build the railings")]), task)
        self.assertTrue(found["expired"], found)
        self.assertEqual(found["task"], task, "never task: null, which reads as silence")
        self.assertIn("no longer follows this task", found["why"])

    def test_a_queued_message_that_is_still_waiting_does_not_expire(self):
        rows = [request("Build the railings")]
        inbox = steering.Inbox()
        inbox.load([{"text": "Now the lamps", "mode": "queue"}], "queued")
        inbox.resume(inbox.items()[0].id)   # Waiting, not paused: it will be sent.
        item = inbox.items()[0]
        task = "%s:h%d" % (CONVERSATION, item.id)
        channels = Channels.build(tasks={task: None}, held={task: (item, None)})
        found, _completed = status_of(channels, Chat(rows, live=True, inbox=inbox), task)
        self.assertNotIn("expired", found, "it waits to be sent: keep following it")

    def test_a_removed_held_message_and_default_paused_latest_task_expire(self):
        rows = [request("Build the railings")]
        inbox = steering.Inbox()
        item = inbox.hold("Now the lamps", steerable=False)
        task = "%s:h%d" % (CONVERSATION, item.id)
        channels = Channels.build(tasks={task: None}, held={task: (item, None)})
        inbox.take(item.id)   # Person clicked Remove in the tray.
        found, _completed = status_of(channels, Chat(rows, live=True, inbox=inbox), task)
        self.assertTrue(found["expired"], found)
        self.assertIn("removed from the queue", found["not_sent"]["why"])
        # Default (unnamed) status also reports expiry when the latest task is paused.
        paused_inbox = steering.Inbox()
        paused_inbox.load([{"text": "Later", "mode": "queue"}], "stopped")
        p_item = paused_inbox.items()[0]
        p_task = "%s:h%d" % (CONVERSATION, p_item.id)
        p_channels = Channels.build(tasks={p_task: None}, held={p_task: (p_item, None)})
        latest, _ = status_of(p_channels, Chat(rows, inbox=paused_inbox), "")
        self.assertTrue(latest["expired"], latest)
        self.assertEqual(latest["task"], p_task)

    def test_waiting_status_does_not_park_or_loop_on_finished_or_expired_task(self):
        from angelo_agent.external_mcp_agent import AgentTools
        rows = [request("Build the railings"), reply("done"), request("Now the lamps")]
        task = "%s:0" % CONVERSATION
        channels = Channels.build(tasks={task: {"input": 0}})
        chat = Chat(rows, live=True)
        self.assertTrue(channels._task_settled(chat, APP, task), "finished task must not park behind later turn")
        self.assertTrue(channels._task_settled(chat, APP, "%s:999" % CONVERSATION), "unknown task settles immediately")
        # Long-poll _gather exits at once when result or expired is present even if turn == "running".
        for payload in ({"turn": "running", "result": {"summary": "done"}, "cursor": "c:1:1", "rows": []},
                        {"turn": "running", "expired": True, "task": task, "cursor": "c:1:1", "rows": []}):
            calls = []
            tools = object.__new__(AgentTools)
            tools.agent_request = lambda args, wait=0.0, p=payload: (calls.append(args), {"code": "ok", "result": p})[1]
            tools._cancelled_request = lambda _i: False
            tools._progress = lambda *a: None
            out = tools._gather("1", {}, None, "c:0:0", 10.0, "brief", {"action": "status", "task": task})
            self.assertEqual(len(calls), 1, "must return immediately on finished/expired status")
            self.assertFalse(out["isError"])

    def test_status_for_task_with_no_open_conversation_returns_expired(self):
        channels = Channels.build()
        channels._named = lambda _label, _conv: None
        channels._state = lambda _ctrl, _label: {"turn": "idle", "conversation": None, "queued": 0}
        replied = []
        channels._reply = lambda work, ctrl, code, msg, result=None: replied.append((code, result))
        task = "%s:7" % CONVERSATION
        channels._read(object(), APP, {"action": "status", "task": task})
        self.assertEqual(replied[0][0], "ok")
        self.assertTrue(replied[0][1]["expired"])
        self.assertEqual(replied[0][1]["task"], task)


class LiveTests(unittest.TestCase):
    """What a parked read waits on: never a message that only the person can send."""

    def live(self, *, live=False, pending=None, items=()):
        inbox = steering.Inbox()
        for phase, reason in items:
            inbox.load([{"text": "x", "mode": "steer"}], reason)
            item = inbox.items()[-1]
            item.phase = phase
        return external_agent.AgentChannels._live(None, Chat([], live=live, pending=pending, inbox=inbox))

    def test_a_turn_or_a_card_waits(self):
        self.assertTrue(self.live(live=True))
        self.assertTrue(self.live(pending={"call": object()}))

    def test_a_message_waiting_to_be_sent_waits(self):
        self.assertTrue(self.live(items=[(steering.WAITING, "")]))

    def test_a_paused_message_does_not(self):
        """Failed in the DSH sessions: a paused message kept the chat live, so no status ever settled."""
        self.assertFalse(self.live(items=[(steering.PAUSED, "stopped")]))
        self.assertTrue(self.live(items=[(steering.PAUSED, "stopped"), (steering.WAITING, "")]))


class TaskConversationTests(unittest.TestCase):
    """A task names its conversation: an app that keeps following it across a move is still answered."""

    def test_a_task_of_another_of_this_apps_conversations_reads_that_one(self):
        other = Chat([], )
        other.state["id"] = "6823afa6-88a9-4d5d-9401-a11032d00689"
        said = Chat([])
        channels = Channels.build(owned={CONVERSATION, other.state["id"]}, controllers={other.state["id"]: other})
        task = "%s:12" % other.state["id"]
        self.assertIs(channels._task_conversation(APP, task, said), other)

    def test_its_own_or_an_unknown_conversation_keeps_the_one_asked(self):
        said = Chat([])
        channels = Channels.build(owned={CONVERSATION})
        self.assertIs(channels._task_conversation(APP, "%s:3" % CONVERSATION, said), said)
        self.assertIs(channels._task_conversation(APP, "someone-else:3", said), said)
        self.assertIs(channels._task_conversation(APP, "not-a-task", said), said)


class AccessEndingTests(unittest.TestCase):
    """A message the app queued when its access ended is said Not sent, never left waiting for a turn no one starts."""

    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.chat_ = Controller(temporary.name)
        self.addCleanup(self.chat_.close)
        self.chat_.external_client = APP

    def test_a_queued_message_is_said_not_sent_when_access_ends(self):
        from angelo_agent import chat_pending
        item = self.chat_.inbox.hold("Now the lamps", steerable=False)
        with mock.patch("angelo_agent.external_access.revoked", return_value=True):
            self.assertFalse(chat_pending.dispatch_due(self.chat_), "access ended: nothing it sent starts a turn")
        self.assertEqual((item.phase, item.reason), (steering.PAUSED, "revoked"), "the tray's Not sent, with why")
        state = external_agent.conversation_state(self.chat_)
        self.assertEqual((state["turn"], state["queued"]), ("idle", 0), state)
        self.assertIn("access for this app ended", state["not_sent"]["why"])


if __name__ == "__main__":
    unittest.main()