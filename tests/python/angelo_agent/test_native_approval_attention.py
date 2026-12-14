# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card that waits while Angelo is in the background is said outside the window, once per card.

The person is usually in another application when a step asks, and a card has a deadline (``approval_wait.UNTIL``):
an ask nobody sees is a step that ends refused. Contract: doc/angelo/long_jobs.rst, "Away from the computer".

Policy only: ``approval_attention.check`` with its seams replaced, so no Blender, platform call or window.
"""

import suite_isolation  # noqa: F401  Keep real accounts and provider credentials outside this test.

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import approval_attention  # noqa: E402


class Chat:
    """A chat whose pending call (if any) is the one its card shows."""

    def __init__(self, identity="chat-a", call=None):
        self.state = {"id": identity}
        self.call = call


def card(identity="call-1"):
    return SimpleNamespace(id=identity, name="angelo_job_start", arguments={})


class CheckTests(unittest.TestCase):
    def setUp(self):
        approval_attention._alerts.clear()
        self.addCleanup(approval_attention._alerts.clear)
        self.posted = []

        def say(identifier, heading, body, **options):
            self.posted.append((identifier, heading))
            return self.status

        self.status = "flashed"
        self.say = say
        self.beeped = []
        self.chat = Chat(call=card())

    def check(self, now=0.0, platform="win32", beep=None, enabled=True, allowed=True):
        return approval_attention.check(
            [self.chat], now=now, platform=platform, say=self.say, enabled=enabled, allowed=allowed,
            beep=beep or (lambda platform=platform: self.beeped.append(platform) or "beeped"))

    def waiting(self, call=None):
        patcher = mock.patch.object(approval_attention.approval_wait, "awaiting", return_value=call)
        patcher.start()
        self.addCleanup(patcher.stop)
        title = mock.patch.object(approval_attention.approval_wait, "title", return_value="Export Alembic")
        title.start()
        self.addCleanup(title.stop)

    def test_a_waiting_card_is_said_once_and_again_after_the_gap(self):
        self.waiting(self.chat.call)
        self.assertEqual(self.check(now=0.0), 2, "one ask, plus the Windows beep")
        self.assertEqual(self.posted, [("angelo.approval.chat-a", "Angelo needs your approval: Export Alembic")])
        self.assertEqual(self.check(now=30.0), 0, "not again within the gap")
        self.assertEqual(self.check(now=approval_attention.GAP + 1), 2, "the wait is remembered, not nagged")

    def test_a_person_looking_at_the_card_is_never_said_to(self):
        self.waiting(self.chat.call)
        self.status = "foreground"
        self.assertEqual(self.check(now=0.0), 0, "the person sees the card: nothing to say, no beep")
        self.assertEqual(approval_attention._alerts, {}, "not remembered: a person who leaves is told next tick")
        self.status = "flashed"
        self.assertEqual(self.check(now=1.0), 2, "they walked away: said now")

    def test_a_resolved_card_is_forgotten_and_a_new_one_asks_at_once(self):
        self.waiting(card("call-1"))
        self.check(now=0.0)
        self.waiting(None)
        self.assertEqual(self.check(now=1.0), 0)
        self.assertEqual(approval_attention._alerts, {})
        self.waiting(card("call-2"))
        self.assertEqual(self.check(now=2.0), 2, "a new card in the same chat is a new ask")

    def test_the_preference_and_an_automation_run_silence_it(self):
        self.waiting(self.chat.call)
        self.assertEqual(self.check(now=0.0, enabled=False), 0)
        self.assertEqual(self.check(now=0.0, allowed=False), 0)
        self.assertEqual(self.posted, [])

    def test_a_platform_without_a_beep_says_it_once(self):
        self.waiting(self.chat.call)
        self.assertEqual(self.check(now=0.0, platform="darwin", beep=lambda platform: "unsupported"), 1)

    def test_a_call_that_could_not_ask_is_not_counted_as_said_and_not_retried_every_tick(self):
        self.waiting(self.chat.call)
        self.status = "unsupported"
        self.assertEqual(self.check(now=0.0, beep=lambda platform: "unsupported"), 0, "nothing was shown")
        self.assertEqual(self.check(now=1.0, beep=lambda platform: "unsupported"), 0,
                         "the same card is not asked again within the gap")
        self.assertEqual(self.check(now=approval_attention.GAP + 1, beep=lambda platform: "unsupported"), 0,
                         "and it is tried again after the gap")

    def test_default_notification_route_uses_the_native_desktop_module(self):
        from angelo_agent import desktop_say
        native = SimpleNamespace(desktop_notify=mock.Mock(return_value="posted"))
        with mock.patch.object(desktop_say, "native", return_value=native):
            result = desktop_say.say("test-approval", "Awaiting approval", "", platform="darwin")
        self.assertEqual(result, "posted")
        native.desktop_notify.assert_called_once_with("test-approval", "Awaiting approval", "")

    def test_a_waiting_card_also_shows_the_corner_toast(self):
        self.waiting(self.chat.call)
        shown = []
        def toast(heading, body):
            shown.append(heading)
            return "toast"
        approval_attention.check([self.chat], now=0.0, platform="win32", say=self.say, enabled=True,
                                 allowed=True, beep=lambda platform: "unsupported", toast=toast)
        self.assertEqual(shown, ["Angelo needs your approval: Export Alembic"])

    def test_the_foreground_needs_no_toast(self):
        self.waiting(self.chat.call)
        self.status = "foreground"
        shown = []
        approval_attention.check([self.chat], now=0.0, platform="win32", say=self.say, enabled=True,
                                 allowed=True, beep=lambda platform: "unsupported",
                                 toast=lambda heading, body: shown.append(heading) or "toast")
        self.assertEqual(shown, [])

    def test_the_toast_names_the_open_file(self):
        self.assertEqual(approval_attention.scene_label(), "Angelo", "no Blender here: the window alone")

    def test_toast_stays_hidden_and_does_not_bypass_execution_policy(self):
        with mock.patch.object(approval_attention.subprocess, "Popen") as spawn:
            self.assertEqual(approval_attention._toast("Awaiting approval", "", platform="win32"), "toast")
        command = spawn.call_args.args[0]
        self.assertNotIn("-ExecutionPolicy", command)
        self.assertNotIn("Bypass", command)
        self.assertIn("-NonInteractive", command)
        self.assertIn("Hidden", command)
        self.assertFalse(spawn.call_args.kwargs.get("shell", False))

    def test_notification_failures_never_escape_into_the_ui_timer(self):
        self.waiting(self.chat.call)
        failure = mock.Mock(side_effect=RuntimeError("notification test failure"))
        base = dict(now=0.0, platform="win32", say=self.say, enabled=True, allowed=True,
                    beep=lambda platform: "unsupported")
        for name in ("say", "beep", "toast"):
            with self.subTest(route=name):
                approval_attention._alerts.clear()
                options = dict(base, **{name: failure})
                with mock.patch("builtins.print"):
                    self.assertEqual(approval_attention.check([self.chat], **options), 0)
        approval_attention._alerts.clear()
        with mock.patch.object(approval_attention, "preference", side_effect=RuntimeError("test")), \
                mock.patch("builtins.print"):
            self.assertEqual(approval_attention.check([self.chat], **dict(base, enabled=None)), 0)
        with mock.patch.object(approval_attention.desktop_say, "allowed", side_effect=RuntimeError("test")), \
                mock.patch("builtins.print"):
            self.assertEqual(approval_attention.check([self.chat], **dict(base, allowed=None)), 0)
        approval_attention._alerts.clear()
        with mock.patch.object(approval_attention, "text", side_effect=RuntimeError("test")), \
                mock.patch("builtins.print"):
            self.assertEqual(approval_attention.check([self.chat], **base), 0)

    def test_a_chat_with_no_card_is_never_a_chat_to_say_anything_about(self):
        self.waiting(None)
        self.assertEqual(self.check(now=0.0), 0)
        self.assertEqual(self.posted, [])


if __name__ == "__main__":
    unittest.main()
