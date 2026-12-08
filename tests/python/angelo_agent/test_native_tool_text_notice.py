# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A reply that is only a tool call written as text gets a card for the person (tool_text_notice.py).

Covers the shape test across the ways models write a call (a name with arguments or parameters, a list, a
function object, a code fence, a <tool_call> tag, a template marker) and the replies that are answers (prose,
JSON that names no call, a call inside prose); the card added under the turn's last reply only, never after a
newer request, never for a worker's mirrored chat; the card is the person's alone (no model reads it); and the
turn end and the chat's card style both use it. Made-up tool names; no model or server.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import json
import sys
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from angelo_agent import document_offer, tool_text_notice  # noqa: E402

AGENT = ROOT / "scripts/addons_core/angelo_agent"


class ShapeTests(unittest.TestCase):
    CALLS = (
        {"name": "make_widget", "arguments": {"size": 2}},
        {"name": "make_widget", "parameters": {"size": "2"}},
        {"name": "make_widget", "arguments": "{\"size\": 2}"},
        {"type": "function", "function": {"name": "make_widget", "arguments": "{}"}},
        [{"name": "a_tool", "arguments": {}}, {"name": "b_tool", "parameters": {"x": 1}}],
    )

    def test_a_written_call_in_any_usual_shape(self):
        for call in self.CALLS:
            body = json.dumps(call)
            for text in (body, "  %s\n" % body, "```json\n%s\n```" % body, "```\n%s```" % body,
                         "<tool_call>%s</tool_call>" % body, "<|python_tag|>%s" % body):
                self.assertTrue(tool_text_notice.written_call(text), text)

    def test_an_answer_is_not_one(self):
        for text in ("The scene has two meshes: Cube and Marker.",
                     "MESHES: Cube, Marker",
                     '{"name": "Cube", "location": [0, 0, 0]}',            # Names something, calls nothing.
                     '{"arguments": {"size": 2}}',                          # Arguments for no tool.
                     '{"name": "  ", "arguments": {}}',
                     '[]', '{}', '[1, 2]', '"text"',
                     'I will call it: {"name": "make_widget", "arguments": {}}',   # A call inside prose.
                     '{"name": "make_widget", "arguments": {}} and then I stop.',
                     '{"name": "make_widget", "arguments": {}',                    # Not JSON.
                     "", None, 42, '{"name": "t", "arguments": "%s"}' % ("x" * tool_text_notice.LONGEST)):
            self.assertFalse(tool_text_notice.written_call(text), text)


class Chat:
    def __init__(self, *messages, hosted=False):
        self.lock = threading.RLock()
        self.state = {"messages": list(messages)}
        self.hosted_in_worker = hosted


CALL = json.dumps({"name": "make_widget", "parameters": {"size": "2"}})


class NoteTests(unittest.TestCase):
    def test_the_card_goes_under_a_written_call(self):
        chat = Chat({"role": "user", "text": "Make a widget"}, {"role": "assistant", "text": CALL})
        self.assertTrue(tool_text_notice.note(chat))
        card = chat.state["messages"][-1]
        self.assertEqual((card["role"], card["notice"], card["person_only"]), ("system", True, True))
        self.assertEqual(card["i18n"][0], tool_text_notice.WROTE_CALL)
        self.assertTrue(document_offer.person_only(card))   # No handoff, external app or model reads it.
        self.assertNotIn("model_text", card)

    def test_no_card_for_an_answer_a_newer_request_or_a_workers_mirror(self):
        for chat in (Chat({"role": "user", "text": "Q"}, {"role": "assistant", "text": "An answer."}),
                     Chat({"role": "assistant", "text": CALL}, {"role": "user", "text": "Q again"}),
                     Chat({"role": "user", "text": "Q"}, {"role": "assistant", "text": CALL}, hosted=True),
                     Chat()):
            before = list(chat.state["messages"])
            self.assertFalse(tool_text_notice.note(chat))
            self.assertEqual(chat.state["messages"], before)

    def test_a_later_end_of_the_same_turn_adds_no_second_card(self):
        chat = Chat({"role": "user", "text": "Make a widget"}, {"role": "assistant", "text": CALL})
        self.assertTrue(tool_text_notice.note(chat))
        chat.state["messages"].append({"role": "system", "notice": True, "text": "another card"})
        for _ in range(2):   # A restore or a reconnect ends the turn again, with or without other cards after it.
            self.assertFalse(tool_text_notice.note(chat))
        self.assertEqual(sum(map(tool_text_notice.is_card, chat.state["messages"])), 1)
        chat.state["messages"] += [{"role": "user", "text": "Again"}, {"role": "assistant", "text": CALL}]
        self.assertTrue(tool_text_notice.note(chat))   # A new turn's written call gets its own.

    def test_the_turns_last_reply_is_the_one_read(self):
        chat = Chat({"role": "user", "text": "Q"}, {"role": "assistant", "text": CALL},
                    {"role": "system", "notice": True, "text": "a card"}, {"role": "assistant", "text": "Done."})
        self.assertFalse(tool_text_notice.note(chat))


class WiringTests(unittest.TestCase):
    def test_the_turn_end_and_the_card_style_use_it(self):
        turn_end = (AGENT / "turn_end.py").read_text(encoding="utf-8")
        self.assertIn("tool_text_notice.note(host)", turn_end)
        self.assertLess(turn_end.index("if not stopped(host)"), turn_end.index("tool_text_notice.note(host)"))
        notices = (AGENT / "chat_notices.py").read_text(encoding="utf-8")
        self.assertIn('tool_text_notice.WROTE_CALL: ("warn", (), None)', notices)


if __name__ == "__main__":
    unittest.main()
