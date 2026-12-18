# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Per-message wall-clock timestamps (``message_time``): capture, validation, formatting, and non-overlapping layout."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import datetime
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ADDONS = Path(__file__).resolve().parents[3] / "scripts/addons_core"
sys.path.insert(0, str(ADDONS))
from angelo_agent import chat_pending, message_time, session_validation, ui_tokens  # noqa: E402


def _epoch(year, month, day, hour, minute):
    return datetime.datetime(year, month, day, hour, minute).timestamp()


class FakeView:
    def __init__(self, char_width=6.0):
        self.char_width = char_width
        self.tk = types.SimpleNamespace(MUTED=ui_tokens.MUTED)
        self.texts = []
        self._font = 0
        self._mono = 0
        self._scale = 1.0

    def measure(self, text, size=14, font=0):
        return len(text) * self.char_width * (size / 11.0)

    def elide(self, text, width, size=14):
        if self.measure(text, size) <= width:
            return text
        if width <= 0:
            return ""
        budget = max(1, int(width // (self.char_width * (size / 11.0))) - 1)
        return text[:budget] + "…"

    def text(self, value, x, y, size=14, color=None, **kwargs):
        self.texts.append((value, x, y, size, color))


class MessageTimeCaptureAndFormatTests(unittest.TestCase):
    def test_stamp_event_adds_wall_clock_for_user_assistant_and_complete_only(self):
        user_data = {"role": "user", "text": "hi"}
        stamped = message_time.stamp_event("message", user_data)
        self.assertNotIn("_sent_at", user_data, "caller dict is never mutated in place")
        self.assertTrue(message_time.valid(stamped["_sent_at"]))

        assistant = message_time.stamp_event("message", {"role": "assistant", "text": "hello"})
        self.assertTrue(message_time.valid(assistant["_sent_at"]))

        system = message_time.stamp_event("message", {"role": "system", "text": "notice"})
        self.assertNotIn("_sent_at", system)

        complete = message_time.stamp_event("message_complete", {"item": "i1", "text": "done"})
        self.assertTrue(message_time.valid(complete["_sent_at"]))

        empty_complete = message_time.stamp_event("message_complete", {"item": "i1", "text": ""})
        self.assertNotIn("_sent_at", empty_complete)

        preserved = message_time.stamp_event("message", {"role": "user", "text": "hi", "_sent_at": 1700000000.0})
        self.assertEqual(preserved["_sent_at"], 1700000000.0)

    def test_stamp_applies_to_user_and_assistant_rows_only(self):
        t = _epoch(2026, 12, 11, 14, 25)
        row = message_time.stamp({"role": "user", "text": "hi"}, {"_sent_at": t})
        self.assertEqual(row["sent_at"], t)
        sys_row = message_time.stamp({"role": "system", "text": "info"}, {"_sent_at": t})
        self.assertNotIn("sent_at", sys_row)

    def test_format_sent_today_and_earlier_and_invalid(self):
        now = _epoch(2026, 12, 11, 18, 0)
        today = _epoch(2026, 12, 11, 9, 5)
        earlier = _epoch(2026, 12, 7, 14, 20)
        self.assertEqual(message_time.format_sent({"role": "user", "sent_at": today}, now=now), "09:05")
        self.assertEqual(message_time.format_sent({"role": "assistant", "sent_at": earlier}, now=now),
                         "7 December 2026, 14:20")
        for bad in (None, 0, -5, True, False, "12:00", float("nan"), float("inf"), 2**54):
            self.assertEqual(message_time.format_sent({"role": "user", "sent_at": bad}, now=now), "")
        self.assertEqual(message_time.format_sent({"role": "user", "text": "legacy"}, now=now), "")

    def test_session_validation_accepts_valid_and_legacy_and_rejects_corrupt_sent_at(self):
        now = _epoch(2026, 12, 11, 15, 0)
        kept, verified = session_validation.messages([
            {"role": "user", "text": "legacy"},
            {"role": "user", "text": "timed", "sent_at": now},
            {"role": "assistant", "text": "reply", "sent_at": int(now)},
        ])
        self.assertTrue(verified)
        self.assertEqual(len(kept), 3)
        self.assertEqual(kept[1]["sent_at"], now)
        for bad in ("12:00", True, False, -1, float("nan"), float("inf"), 2**54):
            with self.subTest(bad=bad):
                kept, verified = session_validation.messages([{"role": "user", "text": "bad", "sent_at": bad}])
                self.assertFalse(verified)
                self.assertEqual(kept, [])

    def test_show_steer_stamps_sent_at(self):
        appended = []
        controller = types.SimpleNamespace(
            redact=lambda text: text,
            _append_row=lambda row: appended.append(row),
        )
        with mock.patch("angelo_agent.write_roots.on_person_message"):
            chat_pending.show_steer(controller, {"id": 1, "text": "make it taller"})
        self.assertEqual(len(appended), 1)
        self.assertTrue(message_time.valid(appended[0].get("sent_at")))


class UserFooterLayoutTests(unittest.TestCase):
    def test_plain_user_bubble_right_aligns_timestamp_on_footer_baseline(self):
        view = FakeView()
        now = _epoch(2026, 12, 11, 18, 0)
        shown = message_time.draw_user_clock(view, {"role": "user", "sent_at": _epoch(2026, 12, 11, 9, 5)},
                                             400, 100, now=now)
        self.assertEqual(shown, "09:05")
        self.assertEqual(len(view.texts), 1)
        value, x, y, size, _ = view.texts[0]
        self.assertEqual(value, "09:05")
        self.assertEqual(y, 115)
        self.assertEqual(size, 11)
        self.assertAlmostEqual(x + view.measure(value, 11), 400 - 16)

    def test_restore_and_clock_share_baseline_without_overlap_and_omit_when_too_narrow(self):
        view = FakeView()
        now = _epoch(2026, 12, 11, 18, 0)
        msg = {"role": "user", "sent_at": _epoch(2026, 12, 11, 9, 5), "checkpoint": "cp-1"}
        restore_x = 340.0
        shown = message_time.draw_user_clock(view, msg, 400, 100, right_edge=restore_x - 12, now=now)
        self.assertEqual(shown, "09:05")
        value, x, y, _, _ = view.texts[0]
        self.assertEqual(y, 115)
        self.assertAlmostEqual(x + view.measure(value, 11), restore_x - 12)
        self.assertLessEqual(x + view.measure(value, 11), restore_x - 12)
        # Too narrow to fit next to Restore: omitted rather than overlapping.
        narrow = FakeView()
        self.assertIsNone(message_time.draw_user_clock(narrow, msg, 120, 100, right_edge=40, now=now))
        self.assertEqual(narrow.texts, [])

    def test_steer_caption_joins_cleanly_with_timestamp_or_draws_alone_for_legacy(self):
        view = FakeView()
        now = _epoch(2026, 12, 11, 18, 0)
        shown = message_time.draw_user_clock(view, {"role": "user", "sent_at": _epoch(2026, 12, 11, 9, 5)},
                                             400, 100, steer_caption="Delivered while working", now=now)
        self.assertIn("09:05", shown)
        self.assertIn("Delivered while working", shown)
        self.assertEqual(view.texts[0][2], 115)

        legacy = FakeView()
        shown_legacy = message_time.draw_user_clock(legacy, {"role": "user"}, 400, 100,
                                                    steer_caption="Delivered while working", now=now)
        self.assertEqual(shown_legacy, "Delivered while working")


class AssistantReplyTimestampTests(unittest.TestCase):
    def test_reply_block_height_and_non_overlapping_draw_above_hover_copy(self):
        view = FakeView()
        fake_blf = types.SimpleNamespace(
            size=lambda *a: None,
            dimensions=lambda font, text: (len(text) * 7.0, 14.0),
        )
        now = _epoch(2026, 12, 11, 18, 0)
        legacy_msg = {"role": "assistant", "text": "Done."}
        timed_msg = {"role": "assistant", "text": "Done.", "sent_at": _epoch(2026, 12, 11, 9, 5)}

        with mock.patch.dict(sys.modules, {"blf": fake_blf}):
            from angelo_agent import canvas_wrap, chat_replies
            with mock.patch.object(canvas_wrap, "blf", fake_blf), \
                    mock.patch.object(chat_replies, "_view", lambda: view), \
                    mock.patch.object(message_time, "format_sent",
                                      side_effect=lambda m, n=None: message_time.ui_formats.format_clock(m["sent_at"], now)
                                      if m.get("sent_at") else ""):
                _, legacy_row, _, legacy_h, _, _ = chat_replies.block(legacy_msg, "k0", "Done.", 400, 14, 22)
                _, timed_row, _, timed_h, _, _ = chat_replies.block(timed_msg, "k1", "Done.", 400, 14, 22)
                self.assertEqual(timed_h - legacy_h, 18)
                self.assertEqual(timed_row["_message_time"], "09:05")
                self.assertEqual(legacy_row["_message_time"], "")

                state = {"hover_message": "k1", "hits": [], "transcript_runs": [], "transcript_documents": {}}
                with mock.patch("angelo_agent.chat_selection.draw_line"):
                    chat_replies.draw(state, timed_row, "k1", 200, 200 - timed_h, 400, 14, 22, (0, 500))
                clock_calls = [t for t in view.texts if t[0] == "09:05"]
                copy_calls = [t for t in view.texts if t[0] == "Copy"]
                self.assertEqual(len(clock_calls), 1)
                self.assertEqual(len(copy_calls), 1)
                clock_y = clock_calls[0][2]
                copy_y = copy_calls[0][2]
                copy_hit = next(rect for rect, kind, _ in state["hits"] if kind == "copy")
                # Clock sits clearly above Copy text and Copy's hit rect.
                self.assertGreaterEqual(clock_y, copy_hit[1] + copy_hit[3] + 5)
                self.assertGreaterEqual(clock_y - copy_y, 18)


class ControllerPumpTimestampTests(unittest.TestCase):
    def test_controller_emit_and_pump_stamps_user_and_assistant_messages(self):
        from angelo_agent.controller import Controller

        with tempfile.TemporaryDirectory() as tmp:
            ctrl = Controller(tmp)
            ctrl.emit("message", {"role": "user", "text": "hello"})
            ctrl.emit("delta", {"item": "a1", "text": "world"})
            ctrl.emit("message_complete", {"item": "a1", "text": "world!"})
            ctrl._pump_events()
            msgs = ctrl.state["messages"]
            self.assertEqual([m["role"] for m in msgs], ["user", "assistant"])
            self.assertTrue(message_time.valid(msgs[0].get("sent_at")))
            self.assertTrue(message_time.valid(msgs[1].get("sent_at")))
            self.assertEqual(msgs[1]["text"], "world!")
            # Verify round-trip through SessionStore + session_validation.
            ctrl.store.save(ctrl.state)
            reloaded = ctrl.store.load()
            self.assertEqual(len(reloaded["messages"]), 2)
            self.assertEqual(reloaded["messages"][0]["sent_at"], msgs[0]["sent_at"])
            self.assertEqual(reloaded["messages"][1]["sent_at"], msgs[1]["sent_at"])


if __name__ == "__main__":
    unittest.main()
