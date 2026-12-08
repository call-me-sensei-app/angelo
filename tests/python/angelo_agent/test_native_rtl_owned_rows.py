# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Approval Details keep the paragraph's visual order and their own reading order across wraps."""

import suite_isolation  # noqa: F401  First: never expose real provider logins.

import importlib
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from host_file_modules import bound
from test_native_approval_filename_title import shipped

from angelo_agent import approval_review, attachment_approvals, chat_card_draw, rtl_text, ui_text


class OwnedRowTests(unittest.TestCase):
    def setUp(self):
        font = SimpleNamespace(size=lambda *_: None, dimensions=lambda _, value: (len(value), 1))
        with patch.dict(sys.modules, {"blf": font}):
            self.canvas_wrap = importlib.import_module("angelo_agent.canvas_wrap")
        self.enterContext(bound({self.canvas_wrap.__name__: self.canvas_wrap}))
        self.enterContext(patch.object(self.canvas_wrap, "blf", font))

    def details(self, title, width):
        rows = approval_review._detail_rows((title,), width, 14, 0, self.canvas_wrap.iter_wrap, 1.0)
        return [row for row, _ in rows]

    def test_arabic_attachment_details_keep_the_complete_quoted_filename(self):
        # The attachment GUI receipt at both scales recovered a stray opening quote inside this name.
        name = "Schicht" * 18 + "-Nord-73.png"
        call = SimpleNamespace(name="angelo_attachment_file")
        translated = shipped("ar")
        with patch.dict(ui_text._pgettext, iface=lambda message, *_:
                        translated if message == attachment_approvals.TITLE_NAMED else message):
            _, title = approval_review._approval_message_with_title(call, {"reference": "file"}, {"file": name})

        logical, _ = title.source
        bounds = title.filename
        self.assertEqual(name, logical[bounds.start:bounds.end])
        leading = rtl_text.to_visual(logical[:bounds.opening].rstrip())
        trailing = rtl_text.to_visual(logical[bounds.closing:].lstrip())
        for cut in (len(name) - 16, len(name) - 3):
            with self.subTest(cut=cut):
                shown = self.details(title, cut + 1)
                # Check the actual glyphs on both sides of the wrap independently of the reading-order source.
                self.assertEqual([leading, "«" + name[:cut], trailing + " " + name[cut:] + "»"], shown)
                # The same reading-order check as the GUI, using the rows as published to the draw.
                reading = "".join(rtl_text.to_logical(row) if rtl_text.is_visual(row) else row for row in shown)
                self.assertIn("«" + name + "»", reading)

        view = SimpleNamespace(_font=0, _scale=1.0, measure=lambda value, *_args, **_kwargs: len(value))
        with patch.object(chat_card_draw, "_view", return_value=view):
            header, = title.rows(view, 72 + len(title.value), 14, 0)
        self.assertIn("«" + name + "»", header)

    def test_hebrew_details_keep_the_latin_run_in_order_at_every_width(self):
        lead, tail = "אב", "גד"
        cases = ("stage:[Map-7].cache", rtl_text.isolate_left_to_right("(Mesh?rev=24).draft"),
                 "zoom(2.4)/tile:East")
        for marked in cases:
            token = rtl_text.strip_isolates(marked)
            logical = lead + token + tail
            title = approval_review._owned_title(rtl_text.to_visual(lead + marked + tail))
            token_end = len(lead) + len(token)
            for width in range(1, len(logical) + 1):
                with self.subTest(token=token, width=width):
                    shown = self.details(title, width)
                    expected = []
                    for start in range(0, len(logical), width):
                        stop = start + width
                        before = logical[start:min(stop, len(lead))]
                        latin = logical[max(start, len(lead)):min(stop, token_end)]
                        after = logical[max(start, token_end):stop]
                        expected.append(after[::-1] + latin + before[::-1])
                    self.assertEqual(expected, shown)
                    self.assertEqual(logical, "".join(map(rtl_text.to_logical, shown)))

    def test_hebrew_details_mirror_even_when_a_row_contains_only_a_neutral(self):
        for opening, closing in (("[", "]"), ("(", ")")):
            logical = f"אב{opening}Lens4{closing}גד"
            title = approval_review._owned_title(rtl_text.to_visual(logical))
            for width, expected in ((6, [f"Len{closing}בא", f"דג{opening}s4"]),
                                    (1, list(f"אב{closing}Lens4{opening}גד"))):
                with self.subTest(opening=opening, width=width):
                    shown = self.details(title, width)
                    self.assertEqual(expected, shown)
                    self.assertEqual(logical, "".join(map(rtl_text.to_logical, shown)))

    def test_wrapping_reshapes_arabic_and_keeps_offsets_across_paragraphs(self):
        title = approval_review._owned_title(rtl_text.to_visual("لا\n\nב(A)ד"))
        # Make the ligature wider than either of its individual letters.
        with patch.object(self.canvas_wrap.blf, "dimensions",
                          lambda _, value: (len(rtl_text.unshape(value)), 1)):
            rows = list(approval_review._detail_rows((title,), 1, 14, 0, self.canvas_wrap.iter_wrap, 1.0))
        self.assertEqual([(rtl_text.to_visual("ل"), 0), (rtl_text.to_visual("ا"), 1), ("", 3),
                          ("ב", 4), (")", 5), ("A", 6), ("(", 7), ("ד", 8)], rows)


if __name__ == "__main__":
    unittest.main()
