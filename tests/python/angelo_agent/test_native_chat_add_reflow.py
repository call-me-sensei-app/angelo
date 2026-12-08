# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Word fallback and Arabic source ownership in the + menu."""

import suite_isolation  # noqa: F401

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import canvas_rtl, chat_add_draw, chat_add_layout, chat_add_menu, chat_destinations
from angelo_agent import rtl_isolate, rtl_text, text_layout


class View:
    _font = 0
    _scale = 1

    def measure(self, value, size, *, shaped=True):
        glyphs = canvas_rtl.visual(value, remember=False) if shaped else value
        return len(glyphs) * size / 2


class MenuReflow(unittest.TestCase):
    def test_fallback_and_two_line_layout_agree_on_legal_breaks(self):
        for words in (("ライブ", "ブラウザー"), ("京都", "写真集編集"), ("กก", "ขขขขขข")):
            with self.subTest(words=words):
                value = text_layout.BREAK.join(words)
                self.assertIsNone(text_layout.two_lines(value, len, 3))
                self.assertEqual(text_layout.word_lines(value, len, 3), ([words[0], words[1][:2] + "…"], True))
        self.assertEqual(text_layout.word_lines("撮影構図夜景", len, 2), (["撮影", "構図", "夜景"], False))
        self.assertEqual(text_layout.word_lines("撮影（夜）景", len, 3), (["撮影", "（夜）", "景"], False))

    def test_ordinary_spaces_leave_unmarked_cjk_boundaries_available(self):
        for title, width, rows in (
                ("猫 風景撮影", 2, ["猫", "風景", "撮影"]),
                ("UV 纹理设置", 3, ["UV", "纹理设", "置"]),
                ("光 影（星）", 3, ["光 影", "（星）"])):
            with self.subTest(title=title):
                self.assertEqual(text_layout.word_lines(title, len, width), (rows, False))
        self.assertIsNone(text_layout.two_lines("猫 風景撮", len, 2))
        self.assertEqual(text_layout.two_lines("猫 風景撮", len, 3), ["猫", "風景撮"])

    def test_strip_measurement_stops_when_it_cannot_fit_the_viewport(self):
        for width, height in ((84, 117), (141, 184.5)):
            with self.subTest(width=width, height=height):
                drawn = []

                def wrap(text, _room, _size):
                    for line in text.splitlines():
                        drawn.append(line)
                        yield line

                item = {"title": "Send", "why": "Draft\n" * 1000, "value_line": True, "section": "",
                        "kind": "row"}
                geometry = chat_add_layout.place([item], View().measure, wrap, width, height, 126)
                self.assertLess(len(drawn), len(item["why"].splitlines()))
                self.assertFalse(geometry["fits"])

    def test_the_ellipsis_is_measured_with_a_complete_grapheme(self):
        for grapheme in ("👩‍💻", "👨🏽‍🎨", "🇳🇿", "A\u0308", "क्\u200dष"):
            with self.subTest(grapheme=grapheme):
                word = grapheme + "motion"
                self.assertEqual(text_layout.word_lines(word, len, len(grapheme)), (["…"], True))
                self.assertEqual(text_layout.word_lines(word, len, len(grapheme) + 1), ([grapheme + "…"], True))
                self.assertEqual(text_layout.word_lines(word, len, 0.5), ([""], True))

    def test_a_page_row_wraps_joined_arabic_without_losing_source(self):
        def tail(text, first):
            source, spans = rtl_text.logical_for_cut(rtl_text.isolate(text))
            cut = source.index(first)
            return rtl_text.cut_visual(source[cut:], spans, cut, carried=rtl_text.open_isolates(source[:cut]))

        for words in (("one two-'", "alpha beta-'"), ("blue green-'", "red violet-'")):
            with self.subTest(words=words):
                parts = [tail("خذ '" + word + " هنا", word) for word in words]
                joined = chat_add_layout.joined(*parts)
                # The subtitle has about twelve Latin glyphs of room and the splitter runs across both isolates.
                row = dict(kind="row", label="Entry", subtitle=joined, shown_subtitle=True)
                chat_add_menu.wrap_subtitles(View(), [row], 144, whole=True)
                lines = row["subtitle_lines"]
                self.assertGreater(len(lines), 1)
                for word in words:
                    ending = word.split()[-1]
                    line = next(line for line in lines if ending in line)
                    record = rtl_text.source_record(line)
                    self.assertIsNotNone(record)
                    self.assertTrue(any(ending in record.text[start:stop] and depth > 0
                                        for start, stop, depth in record.fragments))
                    self.assertIn(rtl_text._RLI, record.text)

    def test_hidden_grid_elision_does_not_write_or_promote_the_folded_draft(self):
        group = chat_destinations.Feature("group", "Example group", children=lambda *_: ())
        with mock.patch.object(chat_destinations, "_features", {"group": group}), \
                mock.patch.object(chat_add_draw, "_lines", lambda view, part, width, size: [part]), \
                mock.patch.object(rtl_isolate, "_ISOLATED", {}):
            closed = rtl_text.to_visual(rtl_text.isolate("أول " + "م" * 64 + " آخر"))
            rtl_text.to_visual(rtl_text.isolate("مثال مختلف"))
            before = list(rtl_isolate._ISOLATED.items())
            folded = (("send", closed),)
            _, items, geometry = chat_add_draw.top_level(View(), 112, 360, 126, folded=folded, probe_grid=True)
            send = next(cell for cell in geometry["cells"] if items[cell["index"]]["value"] == "send")
            self.assertTrue(send.get("choice") and send["choice"] != closed)
            self.assertEqual(list(rtl_isolate._ISOLATED.items()), before)


if __name__ == "__main__":
    unittest.main()
