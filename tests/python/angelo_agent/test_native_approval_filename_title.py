# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Owned attachment filename fields at the measured cuts of the Ask header."""

import suite_isolation  # noqa: F401  First: never expose real provider logins.

import ast
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import approval_review, attachment_approvals, canvas_rtl, chat_card_draw, rtl_text, ui_text  # noqa: E402


def shipped(code):
    message = attachment_approvals.TITLE_NAMED
    if code == "en":
        return message
    catalogue = (ROOT / "locale" / "angelo" / "po" / (code + ".po")).read_text(encoding="utf-8")
    return ast.literal_eval(catalogue.split(f'msgid "{message}"\nmsgstr ', 1)[1].splitlines()[0])


def measure(text):
    # Use a proportional stand-in. Widths below are at the break and at the measured closing shell.
    return sum(4 if char == " " else 9 if char in "«»“”„" else 7 for char in text)


class FilenameTitleTests(unittest.TestCase):
    def setUp(self):
        self.view = SimpleNamespace(_font=0, _scale=1.0, canvas_rtl=canvas_rtl,
                                    measure=lambda value, _, font=None, *, shaped=True:
                                    measure(canvas_rtl.visual(value) if shaped else value))
        draw = patch.object(chat_card_draw, "_view", return_value=self.view)
        draw.start()
        self.addCleanup(draw.stop)

    def title(self, language, name):
        call = SimpleNamespace(name="angelo_attachment_file")
        translation = shipped(language)
        with patch.dict(ui_text._pgettext, iface=lambda message, *_:
                        translation if message == attachment_approvals.TITLE_NAMED else message):
            _, title = approval_review._approval_message_with_title(call, {"reference": "file"}, {"file": name})
        logical, _ = title.source
        field = title.filename
        self.assertEqual(name, logical[field.start:field.end])
        return title

    def rows(self, title, room, *, reserve=0):
        width = 72 + room + reserve
        self.assertEqual(room, chat_card_draw.title_room(width, reserve))
        rows = title.rows(self.view, width, 14, reserve)
        self.assertTrue(all(measure(row) <= room for row in rows), rows)
        self.assertTrue(all(rtl_text.strip_isolates(row) == row for row in rows), rows)
        return rows

    def test_literal_quotes_cannot_end_the_field_early(self):
        for language, opening, closing in (("en", "“", "”"), ("ar", "«", "»"), ("ko", "'", "'")):
            with self.subTest(language=language):
                results = []
                for suffix in ("-01.png", "-02.png"):
                    stem = "draft" + closing + "a" * 36
                    title = self.title(language, stem + suffix)
                    logical, literals = title.source
                    field = title.filename
                    self.assertEqual((opening, closing), (
                        rtl_text.strip_isolates(logical[field.opening:field.start]),
                        rtl_text.strip_isolates(logical[field.end:field.closing])))
                    self.assertEqual(language == "ar", literals is not None)
                    self.assertEqual(language == "ar", logical != rtl_text.strip_isolates(logical))
                    first, last = self.rows(title, 24 * 7)
                    self.assertIn(suffix + closing, last, (first, last))
                    results.append(last)
                self.assertNotEqual(*results)

    def test_french_affix_spaces_get_their_measured_room(self):
        for stem in ("a" * 48, "ب" + "a" * 47):
            for suffix in ("-01.png", "-02.png"):
                with self.subTest(stem=stem, suffix=suffix):
                    expected = "« …" + suffix + " »"
                    title = self.title("fr", stem + suffix)
                    # This is the actual room after the picture and card insets.
                    _, last = self.rows(title, measure(expected), reserve=chat_card_draw.PICTURE + 12)
                    self.assertEqual(expected, last)

    def test_literal_isolates_have_a_distinct_visible_spelling(self):
        for name, displayed in (("a\u2066b.png", r"a\u2066b.png"), (r"a\u2066b.png", r"a\\u2066b.png")):
            title = ui_text.filename_title(attachment_approvals.TITLE_NAMED, name)
            self.assertIn("“" + displayed + "”", title)

    def test_indic_conjuncts_are_whole_at_both_cuts(self):
        for conjunct in ("क्ष", "ক্ত", "ക്ക"):
            for stem in ("a" * 17, "a" * 16 + "ب"):
                with self.subTest(conjunct=conjunct, stem=stem):
                    title = self.title("de", stem + conjunct + "Btail.png")
                    first, last = self.rows(title, measure("„" + stem + conjunct[:-1]))
                    self.assertNotIn(conjunct[0], first)
                    self.assertTrue(last.startswith(conjunct + "Btail.png“"), last)
                    suffix = "north-east-07.png"
                    title = self.title("de", stem * 4 + conjunct + suffix)
                    short, whole = "…" + suffix + "“", "…" + conjunct + suffix + "“"
                    self.assertEqual(short + " i…", self.rows(title, measure(whole) - 1)[-1])
                    self.assertEqual(whole, self.rows(title, measure(whole))[-1])

    def test_attachment_title_and_chips_fit_the_same_geometry_with_or_without_thumbnail(self):
        font = SimpleNamespace(size=lambda *_: None, dimensions=lambda _, value: (measure(value), 1))
        chip_width = chat_card_draw._chip_width
        cases = (("en", "front.png", "thumbnail", "Scene changes"),
                 ("fr", "scan/front.webp", None, "Modifications de la scène"),
                 ("ar", "part.stl", None, "تغييرات المشهد"))
        with patch.dict(sys.modules, {"blf": font}):
            for language, name, picture, kind in cases:
                title = self.title(language, "archive-" * 20 + name)
                for width in (80, 150, 168, 360):
                    with self.subTest(name=name, width=width):
                        card = {"picture": picture, "attachment": True, "kind": kind}
                        chat_card_draw.approval_header(card, title, width, 14)
                        left = chat_card_draw.LEFT
                        extent = card["picture_size"]
                        self.assertEqual(bool(extent), picture is not None)
                        self.assertLessEqual(left, width - left - extent)
                        reserve, offset = card["header_reserve"], card["header_offset"]
                        if offset:
                            self.assertEqual(extent, offset)
                        else:
                            self.assertGreaterEqual(reserve, extent)
                        for row in card["title_rows"]:
                            self.assertLessEqual(left + measure(row), width - left - reserve)
                        for row in chat_card_draw.chip_rows(card["header_chips"], width, reserve):
                            total = sum(map(chip_width, row)) + max(0, len(row) - 1) * chat_card_draw.CHIP_GAP
                            self.assertLessEqual(left + total, width - left - reserve)
                        if width >= 150:
                            self.assertEqual(2, len(card["header_chips"]))


if __name__ == "__main__":
    unittest.main()
