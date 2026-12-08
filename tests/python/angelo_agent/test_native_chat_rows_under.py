# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a step row says under its title (chat_rows_under; 2.2.0 UI/UX audit RA-2..RA-4). No Blender: the view's
wrap is a stand-in, and the chat has no records, so a picture's thumbnail is None here (the GUI suite draws it)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import activity_text, attachment_refusal, chat_rows_under as under  # noqa: E402
from angelo_agent.script_confinement import PRIVATE  # noqa: E402

TOOL = "angelo_attachment_file"
VIEW = SimpleNamespace(wrap=lambda text, width, size, font: [(text, width)], _font=None)


def step(tool=TOOL, status="completed", **result):
    return {"role": "activity", "tool": tool, "status": status, "arguments": {"reference": "a" * 8}, "result": result}


class LineTests(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.object(under, "_view", return_value=VIEW)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_picture_says_where_it_went(self):
        line = under.line(step(image="front", name="front.png", scene_changed=True), 400, 14)
        self.assertEqual(line["text"], "Packed in this file as image “front”")
        self.assertNotIn("show", line)   # A picture adds no object to select.
        self.assertEqual(under.line_size(line, 20), under.LINE)

    def test_a_model_names_its_collection_and_can_be_shown(self):
        line = under.line(step(objects=["Part", "Part.001"], collection="bracket", scene_changed=True), 400, 14)
        self.assertEqual(line["text"], "In the new collection “bracket”")
        self.assertEqual(line["show"], ("Part", "Part.001"))
        many = under.line(step(objects=["o%d" % i for i in range(200)], collection="c"), 400, 14)
        self.assertEqual(len(many["show"]), under.MAX_SHOWN)

    def test_nothing_is_said_of_a_step_that_did_not_bring_anything_in(self):
        for message in (step(status="running"), step(status="approval"), step(status="failed", error="gone"),
                        step(error="That attachment's file is no longer there", image="front"),
                        step(tool="angelo_read_reference", image="front"), dict(step(image="x"), role="assistant")):
            with self.subTest(message=message):
                self.assertIsNone(under.line(message, 400, 14))
        self.assertEqual(under.line_size(None, 20), 0)

    def test_a_refused_step_says_why_in_the_persons_words(self):
        refused = step("angelo_execute_python", "failed", error="ScriptConfined: %s (line 2)"
                       % attachment_refusal.FILE.format(id="r"))
        line = under.line(refused, 400, 14)
        self.assertEqual(line["reason"], ((attachment_refusal.PERSON, 400 - 72 - 18),))   # The view's wrapped rows.
        self.assertEqual(under.line_size(line, 20), 24)
        private = under.line(step("angelo_execute_python", "failed", error="ScriptConfined: %s (/x)" % PRIVATE), 400, 14)
        self.assertEqual(private["reason"][0][0], PRIVATE)
        for error in ("KeyError: 'Scale' (line 3)", "RuntimeError: " + "x" * 10, "Not applied: " + PRIVATE):
            with self.subTest(error=error):   # Only a refusal: any other failure keeps its row as it was.
                self.assertIsNone(under.line(step("angelo_execute_python", "failed", error=error), 400, 14))

    def test_the_line_and_the_headline_say_the_same(self):
        error = "ScriptConfined: %s (/state/keys/x)" % PRIVATE
        self.assertEqual(activity_text.refusal(error), activity_text.friendly_error(error))
        self.assertIsNone(activity_text.refusal("IndexError: list index out of range (line 7)"))


if __name__ == "__main__":
    unittest.main()
