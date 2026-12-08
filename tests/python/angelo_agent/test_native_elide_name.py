# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A narrow chat never drops a name a line quotes (2.2.0 UI/UX audit RA-7).

``canvas_rtl.elide_name`` shortens a quoted name in its middle before it cuts the line's end; a card title wraps to
two rows (``chat_card_draw.title_rows``) before anything is cut. Dependency-free: text is 7 px per character.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, call as mock_call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import canvas_rtl, chat_card_draw, rtl_isolate, rtl_text, text_layout  # noqa: E402
from host_file_modules import bound  # noqa: E402

MEASURE = lambda text: 7.0 * len(text)  # noqa: E731
# Lines of several kinds and quote styles, none of them the audit's own strings.
LINES = ("Brought in “front_view_of_the_bracket.png”", "In the new collection “Attached · gearbox housing v2”",
         "Opened «chapter_04_storyboard.pdf» for you", "Saved \"render_final_take_03.exr\" next to the file",
         "Linked 「森の小屋のテクスチャ.png」 here")


def name_of(line):
    return canvas_rtl.quoted_name(line)[1]


class ElideNameTests(unittest.TestCase):
    def test_a_line_that_fits_is_unchanged(self):
        for line in LINES:
            self.assertEqual(line, canvas_rtl.elide_name(line, MEASURE, MEASURE(line)))

    def test_the_name_loses_its_middle_and_the_sentence_stays(self):
        for line in LINES:
            name = name_of(line)
            before, after = line.split(name)
            for width in range(int(MEASURE(line)) - 7, int(MEASURE(before + after) + 7 * 8), -7):
                with self.subTest(line=line, width=width):
                    cut = canvas_rtl.elide_name(line, MEASURE, width)
                    self.assertLessEqual(MEASURE(cut), width)
                    self.assertTrue(cut.startswith(before) and cut.endswith(after), cut)
                    kept = cut[len(before):len(cut) - len(after)]
                    head, _, tail = kept.partition("…")
                    self.assertTrue(name.startswith(head) and name.endswith(tail), cut)
                    self.assertGreaterEqual(min(len(head), len(tail)), canvas_rtl.NAME_KEEP, cut)

    def test_a_name_at_its_shortest_is_never_cut_the_words_around_it_give_way(self):
        for line in LINES:
            name = name_of(line)
            before, after = line.split(name)
            quoted = before[-1] + name[:canvas_rtl.NAME_KEEP] + "…" + name[-canvas_rtl.NAME_KEEP:] + after[0]
            shortest = before + quoted[1:-1] + after
            for width in range(int(MEASURE(shortest)) - 7, int(MEASURE(quoted)) + 7 * 5, -7):
                with self.subTest(line=line, width=width):
                    cut = canvas_rtl.elide_name(line, MEASURE, width)
                    self.assertLessEqual(MEASURE(cut), width)
                    self.assertIn(quoted, cut)                      # Both ends of the name and its quotes.
                    self.assertTrue(cut.startswith(before[:1]), cut)  # The line still begins as it did.
                    lead, _, rest = cut.partition(quoted)
                    if after[1:] and rest != after[1:]:
                        # The words after the name go first; the words before it only once those are gone.
                        self.assertTrue(rest.endswith("…"), cut)
                        self.assertTrue(lead == before[:-1] or rest == "…", cut)

    def test_the_words_after_a_name_go_before_the_words_ahead_of_it(self):
        line = LINES[3]   # Saved "render_final_take_03.exr" next to the file
        cut = canvas_rtl.elide_name(line, MEASURE, MEASURE('Saved "ren…exr" next to…'))
        self.assertEqual('Saved "ren…exr" next to…', cut)
        cut = canvas_rtl.elide_name(line, MEASURE, MEASURE('Sav… "ren…exr"…'))
        self.assertEqual('Sav… "ren…exr"…', cut)

    def test_a_row_too_narrow_for_the_quoted_name_alone_is_elide(self):
        line = LINES[1]
        cut = canvas_rtl.elide_name(line, MEASURE, 7 * 5)
        self.assertLessEqual(MEASURE(cut), 7 * 5)
        self.assertTrue(cut.endswith("…"), cut)

    def test_every_quote_pair_the_languages_use_keeps_its_name(self):
        name = "front_view_of_the_bracket.png"
        for open_, close in canvas_rtl.QUOTE_PAIRS:
            line = "Brought in %s%s%s just now" % (open_, name, close)
            with self.subTest(quotes=open_ + close):
                self.assertEqual(name, name_of(line))
                cut = canvas_rtl.elide_name(line, MEASURE, MEASURE(line) - 7 * 8)
                self.assertTrue(cut.startswith("Brought in " + open_ + "fro") and cut.endswith("png" + close
                                + " just now"), cut)

    def test_the_catalogues_quote_names_only_with_known_pairs(self):
        import re
        known = {open_ + close for open_, close in canvas_rtl.QUOTE_PAIRS}
        root = Path(__file__).resolve().parents[3] / "locale/angelo"
        for po in sorted(root.glob("po/*.po")):
            for open_, close in re.findall(r'([“„”«»‹「『‘])\{name\}([”“»«›」』’])', po.read_text(encoding="utf-8")):
                with self.subTest(po=po.name, quotes=open_ + close):
                    self.assertIn(open_ + close, known)

    def test_a_line_quoting_no_name_or_a_short_one_is_elide(self):
        for line in ("Search models or providers", "Brought in “a.png” and more words after it"):
            for width in (40, 100, 160):
                self.assertEqual(canvas_rtl.elide(line, MEASURE, width), canvas_rtl.elide_name(line, MEASURE, width))

    def test_arabic_keeps_its_first_words_and_both_ends_of_the_name(self):
        name = "front_view_bracket.png"
        logical = "تم إحضار “%s” إلى المشهد" % name
        visual = rtl_text.to_visual(logical)
        cut = canvas_rtl.elide_name(visual, MEASURE, MEASURE(visual) - 7 * 6)
        self.assertLessEqual(MEASURE(cut), MEASURE(visual) - 7 * 6)
        back = rtl_text.to_logical(cut)
        self.assertTrue(back.startswith("تم إحضار") and back.endswith("إلى المشهد"), back)
        self.assertIn("…", back)
        self.assertIn(name[:canvas_rtl.NAME_KEEP], back)
        self.assertIn(name[-canvas_rtl.NAME_KEEP:], back)

    def test_a_later_name_keeps_its_context_when_the_lead_ends_inside_nested_isolates(self):
        title = '\u2067خذ \u2066درب عميق جدا جدا\u2069\u2069 "configuration.yaml"'
        expected = '\u2067خذ \u2066درب… \u2069\u2069"con…aml"'
        with rtl_text.probing():
            visual = rtl_text.to_visual(expected)
        cut = canvas_rtl.elide_name(title, len, len(visual))
        self.assertEqual(expected, rtl_text.to_logical(cut, isolates=True))
        self.assertEqual(visual, cut)

    def test_shortening_a_name_closes_and_reopens_sibling_isolates(self):
        title = 'خذ "\u2066prefix-long\u2069\u2066tail.cfg\u2069"'
        expected = 'خذ "\u2066pr…\u2069\u2066fg\u2069"'
        with rtl_text.probing():
            visual = rtl_text.to_visual(expected)
        cut = canvas_rtl.elide_name(title, len, len(visual))
        self.assertEqual(expected, rtl_text.to_logical(cut, isolates=True))
        self.assertEqual(visual, cut)


class ElideClusterTests(unittest.TestCase):
    def test_joiners_and_marks_use_the_same_boundaries_for_wrap_and_elision(self):
        cases = (
            ("a\u200dب", [2, 3]), ("ب\u200dر", [2, 3]), ("ب\u200cر", [2, 3]),
            ("❤️\u200d🔥x", [4, 5]), ("👩🏽\u200d💻x", [4, 5]), ("क्\u200dषx", [4, 5]),
            ("a\u200d\r\nb", [2, 4, 5]),
            *((f"a\u200d{s}\u0301b", [2, 4, 5]) for s in (" ", "\u2009", "\u2003")),
            *((f"a\u200d{s}\u200db", [2, 3, 4, 5]) for s in (
                "\t", "\n", "\u2028", text_layout.BREAK, *rtl_text._MARKS, rtl_text._UNIT)),
        )
        for text, ends in cases:
            with self.subTest(text=text):
                self.assertEqual(list(text_layout.cluster_ends(text)), ends)
                for cut in range(1, len(text)):
                    expected = max(end for end in [0, *ends] if end <= cut)
                    self.assertEqual(text_layout.cluster_cut(text, cut, keep_first=False), expected)

    def test_wrapping_splitting_and_eliding_keep_space_with_combining_mark(self):
        from test_native_review_preparation import canvas_wrap

        font = types.SimpleNamespace(size=lambda *args: None, dimensions=lambda _, value: (len(value), 1))
        with patch.object(canvas_wrap, "blf", font):
            for separator in (" ", "\u2009", "\u2003"):
                with self.subTest(separator=separator):
                    marked_space = separator + "\u0301"
                    ltr = "a" + marked_space + "b"
                    self.assertEqual(list(canvas_wrap.iter_source_rows(ltr, None, 2, 14, 0, 1)),
                                     [("a", 0), (marked_space, 1), ("b", 3)])
                    self.assertEqual(list(canvas_wrap.iter_wrap(ltr, 3, 14, 0)), [("a" + marked_space, 0), ("b", 3)])
                    self.assertEqual(text_layout.label_rows(ltr, 2), ["a" + marked_space, "b"])
                    self.assertIsNone(text_layout.two_lines(ltr, len, 3))
                    self.assertEqual(text_layout.two_lines("a" + separator + marked_space + "b", len, 3),
                                     ["a", marked_space + "b"])
                    self.assertEqual(canvas_rtl.elide(ltr, len, 3), "a…")
                    self.assertEqual(canvas_rtl.elide(ltr + "c", len, 4), "a" + marked_space + "…")

                    rtl = "ب" + marked_space + "ت"
                    rows = list(canvas_wrap.iter_source_rows(rtl, (), 2, 14, 0, 1))
                    self.assertEqual([(rtl_text.to_logical(row), offset) for row, offset in rows],
                                     [("ب", 0), (marked_space, 1), ("ت", 3)])
                    self.assertEqual(rtl_text.to_logical(canvas_rtl.elide(rtl, len, 3)), "ب…")
                    self.assertEqual(rtl_text.to_logical(canvas_rtl.elide(rtl + "د", len, 4)), "ب" + marked_space + "…")

    def test_soft_break_search_continues_past_a_marked_separator(self):
        from test_native_review_preparation import canvas_wrap

        font = types.SimpleNamespace(size=lambda *args: None, dimensions=lambda _, value: (len(value), 1))
        with patch.object(canvas_wrap, "blf", font):
            for lead, word, end, literals in (("a", "bc", "d", None), ("ب", "رد", "ه", ())):
                for separator in (" ", "\u2009", "\u2003"):
                    tail = word + separator + "\u0301" + end
                    source = lead + " " + tail
                    with self.subTest(source=source):
                        rows = list(canvas_wrap.iter_source_rows(source, literals, 5, 14, 0, 1))
                        self.assertEqual([(rtl_text.to_logical(row), offset) for row, offset in rows],
                                         [(lead, 0), (tail, 2)])
                for nbsp in ("\u00a0", "\u202f"):
                    source = lead + " " + word + nbsp + end
                    rows = list(canvas_wrap.iter_source_rows(source, literals, 5, 14, 0, 1))
                    self.assertEqual([(rtl_text.to_logical(row), offset) for row, offset in rows],
                                     [(lead, 0), (word + nbsp + end, 2)])
                zero = text_layout.BREAK
                source = lead + zero + word + end
                rows = list(canvas_wrap.iter_source_rows(source, literals, 3, 14, 0, 1))
                # LTR trims trailing U+200B via _trim_break_end (text_layout.py:414); RTL uses row.rstrip() (rtl_layout.py:193).
                expected_first = lead if literals is None else lead + zero
                self.assertEqual([(rtl_text.to_logical(row), offset) for row, offset in rows],
                                 [(expected_first, 0), (word + end, 2)])

    def test_joiner_before_a_word_or_line_break_keeps_the_cut_after_its_base(self):
        left, right = "a\u200d", "bc"
        for separator in (" ", "\u2009", "\u2003", text_layout.BREAK):
            with self.subTest(separator=separator):
                text = left + separator + right
                self.assertEqual(text_layout.line_break(text, len(left)), len(left) + 1)
                self.assertEqual(text_layout.two_lines(text, len, 2), [left, right])
                self.assertEqual(canvas_rtl.elide(text, len, 3), left + "…")
        self.assertEqual(list(text_layout.ltr_row_slices(left + "\r\n" + right, len, 3)), [(left, 0), (right, 4)])

    def test_native_draft_wrap_keeps_the_soft_separator_and_its_caret_offset(self):
        from test_native_review_preparation import canvas_wrap

        font = types.SimpleNamespace(size=lambda *args: None, dimensions=lambda _, value: (len(value), 1))
        with patch.object(canvas_wrap, "blf", font):
            for left, separator, right in (("abc", " ", "def"), ("模型", "\u2009", "uv"),
                                           ("a\u200d", "\u200b", "bc")):
                with self.subTest(separator=separator):
                    source = left + separator + right
                    self.assertEqual(list(canvas_wrap.iter_wrap(source, len(left), 14, 0, ordered=False)),
                                     [(left + separator, 0), (right, len(left) + 1)])

    def test_native_draft_wrap_keeps_the_separator_run_and_next_caret_offset(self):
        from test_native_review_preparation import canvas_wrap

        font = types.SimpleNamespace(size=lambda *args: None, dimensions=lambda _, value: (len(value), 1))
        with patch.object(canvas_wrap, "blf", font):
            for left, separators, right in (("arc", "   ", "rim"), ("模型", "\u200b \u2009", "uv"),
                                            ("a\u200d", "\u2003\u200b ", "bc")):
                source = left + separators + right
                with self.subTest(source=source):
                    rows = list(canvas_wrap.iter_wrap(source, len(left), 14, 0, ordered=False))
                    self.assertEqual(rows, [(left + separators, 0), (right, len(left + separators))],
                                     "wrap the draft at the end of the full separator run")
            rows = list(canvas_wrap.iter_wrap("Cr\u2003 \u0301xy", 2, 14, 0, ordered=False))
            self.assertEqual(rows[:2], [("Cr\u2003", 0), (" \u0301", 3)], "keep the marked space with its combiner")

    def test_a_cut_keeps_complete_clusters_in_drawn_order(self):
        for cluster in ("هَ", "ه\u08f0", "🇯🇵", "❤️", "👍🏽", "👩🏽‍💻"):
            with self.subTest(cluster=cluster):
                self.assertEqual(0, text_layout.cluster_cut(cluster, 1, keep_first=False))
                text = cluster + " ب بعيد"
                self.assertEqual("…", canvas_rtl.elide(text, len, len(cluster)))
                visible = canvas_rtl.elide(text, len, len(cluster) + 1)
                expected = "…" + cluster if rtl_text.has_rtl(cluster) else cluster + "…"
                self.assertEqual(expected, rtl_text.unshape(visible))
                for logical in ("ب " + cluster + " د", "\u2067ب " + cluster + " د\u2069"):
                    visual = rtl_text.to_visual(logical)
                    self.assertEqual("د " + cluster + " ب", rtl_text.unshape(visual))

    def test_consecutive_flags_keep_their_pairs_and_ltr_run(self):
        self.assertEqual("د🇯🇵🇩🇪ب", rtl_text.unshape(rtl_text.to_visual("ب🇯🇵🇩🇪د")))
        self.assertEqual(2, text_layout.cluster_cut("🇯🇵🇩🇪", 3))

    def test_hangul_jamo_and_syllables_share_cluster_boundaries(self):
        for syllable in ("가", "각", "ᄀ나", "각", "각ᆨ", "\ua960\ud7b0\ud7cb"):
            with self.subTest(syllable=syllable):
                self.assertEqual([1, 1 + len(syllable), 2 + len(syllable)],
                                 list(text_layout.cluster_ends("x" + syllable + "y")))
                for cut in range(2, 1 + len(syllable)):
                    self.assertEqual(1, text_layout.cluster_cut("x" + syllable + "y", cut))

    def test_the_first_cluster_and_ellipsis_only_fallback_both_obey_width(self):
        self.assertEqual("…", canvas_rtl.elide("هَنا", len, 2))
        self.assertEqual("", canvas_rtl.elide("هَنا", lambda value: len(value) + value.count("…"), 1))
        self.assertEqual(["…"], canvas_rtl.limited_rows("ه\u08f0", len, 1, 2))


class CardTitleTests(unittest.TestCase):
    def setUp(self):
        def wrap(value, width, size, font):
            return tuple((row, 0) for row in canvas_rtl.rows(value, MEASURE, width))
        view = types.SimpleNamespace(_font=0, wrap=wrap, canvas_rtl=canvas_rtl,
                                     measure=lambda part, size, *, shaped: MEASURE(part),
                                     elide_name=lambda value, width, size: canvas_rtl.elide_name(value, MEASURE, width))
        patcher = patch.object(chat_card_draw, "_view", return_value=view)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_title_that_fits_is_one_row(self):
        self.assertEqual(("Bring “front.png” into the scene",),
                         chat_card_draw.title_rows("Bring “front.png” into the scene", 72 + 7 * 40, 14))
        self.assertEqual(0, chat_card_draw.title_extra("Bring “front.png” into the scene", 72 + 7 * 40, 14))

    def test_a_narrow_card_wraps_its_title_and_keeps_every_word(self):
        title = "Bring “front.png” into the scene"
        rows = chat_card_draw.title_rows(title, 72 + 7 * 20, 14)
        self.assertEqual(2, len(rows))
        self.assertEqual(title.split(), " ".join(rows).split())
        self.assertGreater(chat_card_draw.title_extra(title, 72 + 7 * 20, 14), 0)

    def test_a_picture_on_the_card_leaves_the_title_less_room(self):
        title = "Bring “front.png” into the scene"
        self.assertEqual(1, len(chat_card_draw.title_rows(title, 72 + 7 * 40, 14)))
        self.assertEqual(2, len(chat_card_draw.title_rows(title, 72 + 7 * 40, 14, reserve=7 * 20)))

    def test_a_title_too_long_for_two_rows_cuts_the_second_keeping_the_name(self):
        title = "Bring “a_very_long_attachment_name_from_the_scanner.png” into the scene for this shot"
        rows = chat_card_draw.title_rows(title, 72 + 7 * 24, 14)
        self.assertEqual(2, len(rows))
        self.assertTrue(all(MEASURE(row) <= 7 * 24 for row in rows), rows)
        self.assertTrue(rows[-1].endswith('scanner.png”'), rows)
        self.assertIn("…", rows[-1])

    def test_paired_filenames_keep_their_distinguishing_suffix_and_original_quotes(self):
        for template, stem, opening, closing in (
            ("Bring “{}” into the scene", "a" * 36, "“", "”"),
            ("„{}“ in die Szene holen", "Streifen" * 8, "„", "“"),
            ("„{}“ in die Szene holen", "ب" + "a" * 40, "„", "“"),
            ("إحضار «{}» إلى المشهد", "a" * 38 + "ب" + "a" * 30, "«", "»"),
        ):
            with self.subTest(template=template, stem=stem):
                pairs = []
                for suffix in ("-01.png", "-02.png"):
                    name = stem + suffix
                    if template.startswith("إ"):
                        name = rtl_text.isolate_left_to_right(name)
                    first, last = chat_card_draw.title_rows(template.format(name), 72 + 7 * 24, 14)
                    self.assertTrue(all(MEASURE(row) <= 7 * 24 for row in (first, last)))
                    self.assertEqual(1, (first + last).count(opening))
                    self.assertEqual(1, (first + last).count(closing))
                    self.assertIn(suffix, last)
                    pairs.append(last)
                self.assertNotEqual(*pairs)

    def test_wrapping_inside_a_filename_keeps_every_real_space(self):
        for lead, stem, close, prose in (
            ("Bring “", "a" * 12, "”", " in"),
            ("„", "a" * 18, "“", " holen"),
            ("„", "ب" + "a" * 17, "“", " holen"),
            ("إحضار «\u2066", "a" * 12, "\u2069»", " هنا"),
        ):
            with self.subTest(lead=lead, stem=stem):
                pairs = []
                for spaces in (" ", "  "):
                    title = lead + stem + spaces + "Btail.png" + close + prose
                    logical, literals = rtl_text.logical_for_cut(title)
                    cut = len(lead + stem + " ")
                    prefix, suffix = logical[:cut], logical[cut:]
                    expected = (rtl_text.cut_visual(prefix, literals, remember=False),
                                rtl_text.cut_visual(suffix, literals, cut,
                                                    carried=rtl_text.open_isolates(prefix), remember=False))
                    drawn = chat_card_draw.title_rows(title, 72 + 7 * 20, 14)
                    self.assertEqual(expected, drawn)
                    self.assertTrue(all(MEASURE(row) <= 7 * 20 for row in drawn))
                    pairs.append(drawn)
                self.assertNotEqual(*pairs)

    def test_final_row_uses_the_exact_source_on_both_sides_of_a_name_cut(self):
        name = "a" * 39 + "Tail.png"
        title = f"Bring “{name}” into the scene"
        first, last = chat_card_draw.title_rows(title, 72 + 7 * 40, 14)
        self.assertEqual("Bring", first)
        left, right = name_of(last).split("…")
        self.assertTrue(name.startswith(left) and name.endswith(right), last)
        self.assertTrue(right.endswith("Tail.png"), last)

    def test_quote_first_title_keeps_the_continued_suffix_and_closing_quote(self):
        name = "Streifen" * 12 + "-West.png"
        title = f"„{name}“ in die Szene übernehmen"
        first, last = chat_card_draw.title_rows(title, 72 + 7 * 40, 14)
        self.assertEqual(("„" + name)[:40], first)
        self.assertIn("-West.png“", last)
        self.assertTrue(name.endswith(last.split("“")[0].removeprefix("…")), last)

    def test_both_wrapped_title_cuts_keep_each_cluster(self):
        for cluster in ("🇯🇵", "👩🏽‍💻", "e\u0301", "가"):
            with self.subTest(cluster=cluster):
                title = "a" * 11 + cluster + "b" * 17 + cluster + "ending"
                first, last = chat_card_draw.title_rows(title, 72 + 7 * 12, 14)
                self.assertEqual("a" * 11, first)
                self.assertTrue(last.startswith(cluster) and last.endswith("…"), last)
                self.assertIn(11 + len(last.removesuffix("…")), text_layout.cluster_ends(title))

    def test_a_hangul_syllable_stays_whole_at_the_first_break_and_the_suffix_cut(self):
        syllable = "가"
        for stem in ("a" * 18, "ب" + "a" * 17):
            with self.subTest(stem=stem):
                title = f"„{stem}{syllable}Btail.png“ holen"
                first, last = chat_card_draw.title_rows(title, 72 + 7 * 20, 14)
                self.assertEqual(canvas_rtl.visual("„" + stem), first)
                self.assertEqual(syllable + "Btail.png“ holen", last)
                extension = "north-east-07.png"
                title = f"„{stem * 4}{syllable}{extension}“ in die Szene holen"
                short, whole = f"…{extension}“", f"…{syllable}{extension}“"
                # One jamo's worth of room fits the tail ellipsis while the syllable needs both jamo.
                _, below = chat_card_draw.title_rows(title, 72 + MEASURE(whole) - MEASURE("ᄀ"), 14)
                self.assertEqual(short + "…", below)
                self.assertEqual(whole, chat_card_draw.title_rows(title, 72 + MEASURE(whole), 14)[-1])

    def test_picture_title_has_no_minimum_room_past_the_picture(self):
        reserve = chat_card_draw.PICTURE + 12
        for width in (132, 150, 168, 195, 240):
            with self.subTest(width=width):
                picture_left = width - 32 - chat_card_draw.PICTURE
                rows = chat_card_draw.title_rows("„" + "x" * 70 + "West.png“", width, 14, reserve)
                self.assertTrue(all(32 + MEASURE(row) <= picture_left for row in rows), rows)

    def test_an_arabic_title_elides_the_source_tail_of_a_wrapped_literal(self):
        logical = rtl_text.isolate("خذ `uv map/` هنا المزيد")
        expected = ("`uv " + rtl_text.to_visual("خذ"), "…" + rtl_text.to_visual("هن") + " map/`")
        for title in (logical, rtl_text.to_visual(logical)):
            with self.subTest(title=title):
                rows = chat_card_draw.title_rows(title, 72 + 7 * 9, 14)
                self.assertEqual(expected, rows)
                self.assertEqual(7 * 9, MEASURE(rows[-1]))

    def test_an_arabic_title_keeps_a_complete_name_after_a_split_quote(self):
        title = rtl_text.isolate('خذ "first-segment tail/" "configuration.yaml" هنا المزيد')
        first, last = chat_card_draw.title_rows(title, 72 + 7 * 18, 14)
        self.assertIn('"first-segment ', first)
        self.assertTrue(last.startswith('tail/" "…') and last.endswith('.yaml"'), last)


class PreparedApprovalTitleTests(unittest.TestCase):
    def test_two_prepared_cards_survive_a_colliding_row_and_eviction(self):
        from angelo_agent import approval_review, approval_wait, chat_cards
        from test_native_review_preparation import call_for, canvas_wrap, drain

        calls = [call_for(), call_for()]
        calls[1].id = "other-review"
        owners = (111, 222)
        lead = "التعليمات هنا X 'one two"
        titles = [rtl_text.isolate(lead + " three four' هناك"), rtl_text.isolate(lead)]
        for call, title in zip(calls, titles):
            call.target_labels = {"title": title}

        def message(*args, target_labels, **kwargs):
            logical = target_labels["title"]
            title = rtl_text.to_visual(logical)
            self.assertEqual(title, rtl_text.to_visual("\u2067" + logical + "\u2069"))
            return {"title": title, "body": "Body", "warning": ""}

        font = types.SimpleNamespace(size=lambda *args: None, dimensions=lambda _, value: (len(value) * 3.5, 1))
        view = types.SimpleNamespace(_font=0, _mono=1, _scale=1.0, measure=lambda value, *args, **kwargs: MEASURE(value),
                                     wrap=lambda *args: (), text=Mock(), shape=lambda *args: None)
        controller = types.SimpleNamespace(reviewed_calls=set())
        width, size, line_height = 72 + 7 * 11, 14, 22
        states = [{}, {}]

        def block(index):
            area = types.SimpleNamespace(as_pointer=lambda: owners[index], session_uid=owners[index])
            return chat_card_draw.approval_block(controller, calls[index], area, width, size, line_height,
                                                 set(), states[index])

        with (bound({canvas_wrap.__name__: canvas_wrap}), patch.object(canvas_wrap, "blf", font),
              patch.object(approval_review, "approval_message", message),
              patch.object(chat_card_draw, "_view", return_value=view),
              patch.object(chat_card_draw, "chip_rows", return_value=((("needs_you", "Approve"),),)),
              patch.object(chat_card_draw, "_status"), patch.object(chat_card_draw, "_button", return_value=100),
              patch.object(approval_wait, "reason_rows", return_value=()), patch.object(approval_wait, "until_rows", return_value=()),
              patch.object(chat_cards, "always_allow_rows", return_value=()),
              patch.object(chat_cards, "always_allow_button", return_value=()),
              patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", 16)):
            for call, owner in zip(calls, owners):
                drain(call, width=width - chat_card_draw.REVIEW_INSET, owner=owner)
            first, second = (call._approval_review.layouts[owner] for call, owner in zip(calls, owners))
            self.assertEqual(first.summary.title.source[0], rtl_text.logical_for_cut(titles[0])[0])
            self.assertTrue(first.summary.title.source[1])
            self.assertEqual((), second.summary.title.source[1])
            alias = first.preview[0][0]
            self.assertEqual(alias, second.preview[0][0])
            self.assertEqual(alias, canvas_rtl.rows(titles[1], len, 24)[0])
            self.assertEqual((), rtl_isolate._ISOLATED[alias][1])
            card_a = block(0)
            for index in range(rtl_isolate._ISOLATED_LIMIT + 1):
                rtl_text.to_visual(rtl_text.isolate("مجلد " + str(index)))
            self.assertNotIn(alias, rtl_isolate._ISOLATED)
            card_b = block(1)
            self.assertEqual((rtl_text.to_visual("التعليمات"), "X 'one… " + rtl_text.to_visual("هنا")),
                             card_a[1]["title_rows"])
            self.assertEqual((rtl_text.to_visual("التعليمات"), "…X 'one " + rtl_text.to_visual("هنا")),
                             card_b[1]["title_rows"])
            for index, card in enumerate((card_a, card_b)):
                role, message, body, height, key, _ = card
                context = dict(state=states[index], controller=controller, width=width, size=size,
                               line_height=line_height, band=(-100, 500), expanded=set())
                self.assertEqual((("Body", 0),), body)
                self.assertEqual(approval_review.review_token(calls[index]), states[index]["approval_review"])
                with patch.object(chat_card_draw, "title_rows", side_effect=AssertionError("title reflow")):
                    self.assertIs(message["title_rows"], block(index)[1]["title_rows"])
                    view.text.reset_mock()
                    chat_card_draw.draw(role, message, body, key, 300, 300 - height, context)
                header = [call.args[0] for call in view.text.call_args_list if call.kwargs.get("shaped") is False]
                self.assertEqual(list(message["title_rows"]), header)
                self.assertTrue(all(isinstance(row, str) and row == rtl_text.strip_isolates(row) for row in header))

    def test_expanded_prepared_and_ordinary_details_use_their_owned_source(self):
        from angelo_agent import approval_review, approvals
        from test_native_review_preparation import call_for, canvas_wrap

        logical = rtl_text.isolate("التعليمات هنا X 'one two")
        longer = rtl_text.isolate("التعليمات هنا X 'one two three four' هناك")
        width, size = 12, 14
        font = types.SimpleNamespace(size=lambda *args: None, dimensions=lambda _, value: (len(value), 1))

        def details_message(*args, **kwargs):
            with rtl_text.probing():
                return {"title": rtl_text.to_visual(logical), "body": "Body", "warning": ""}

        def message(name, *args, **kwargs):
            return ({"title": "Separate summary", "body": "Body", "warning": ""} if name == "angelo_attachment_file"
                    else details_message())

        def wrap(value, room, size, font):
            return tuple(canvas_wrap.iter_wrap(value, room, size, font))

        with (bound({canvas_wrap.__name__: canvas_wrap}), patch.object(canvas_wrap, "blf", font),
              patch.object(approval_review, "approval_message", message),
              patch.object(approvals, "approval_message", details_message),
              patch.object(rtl_isolate, "_ISOLATED", {}), patch.object(rtl_isolate, "_ISOLATED_LIMIT", 16)):
            with rtl_text.probing():
                visual = rtl_text.to_visual(logical)
                expected = tuple(rtl_text.rows_to_visual(logical, len, width))
            with patch.object(rtl_text, "_recall", wraps=rtl_text._recall) as recall:
                for evicted in (False, True):
                    for prepared in (False, True):
                        with self.subTest(evicted=evicted, prepared=prepared):
                            call = call_for() if prepared else types.SimpleNamespace(
                                name="angelo_attachment_file", arguments={"reference": "file"})
                            owner = 1
                            if prepared:
                                while not call._approval_review.layouts.get(owner) or not call._approval_review.layouts[owner].preview:
                                    approval_review.advance_review_layout(call, owner, width, size, 0, 1, wrap, 0)
                            # Import a real split quote from the shaping pipeline into the bounded history.
                            self.assertEqual(visual, canvas_rtl.rows(longer, len, 24)[0])
                            self.assertTrue(rtl_isolate._ISOLATED[visual][1])
                            if evicted:
                                for index in range(17):
                                    rtl_text.to_visual(rtl_text.isolate("مجلد " + str(index)))
                                self.assertNotIn(visual, rtl_isolate._ISOLATED)
                            recall.reset_mock()
                            if prepared:
                                while approval_review.advance_review_layout(call, owner, width, size, 0, 1, wrap, 0):
                                    pass
                            title, _, rows = approval_review.review_card(call, owner, width, size, 0, 1, wrap, True)
                            self.assertEqual(expected, tuple(text for text, _ in rows[:len(expected)]))
                            self.assertNotIn(mock_call(visual), recall.call_args_list)
                            if not prepared:
                                self.assertEqual("Separate summary", title.value)
                                self.assertEqual(("Body",), tuple(text for text, _ in rows[len(expected):]))


if __name__ == "__main__":
    unittest.main()
