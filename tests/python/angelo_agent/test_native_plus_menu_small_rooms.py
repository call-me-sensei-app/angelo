# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The + menu at large Resolution Scales: every feature stays reachable however little room the chat has. No Blender.

2.2.0 issue this pins (native-pixel-art, Resolution Scale 4): the menu opened above the composer at a floor of one
row, so in a chat 136 x 192 units with the composer's top at 148 it ran past the chat's top with an 11-unit list, less
than any row; the wheel over it reached nothing, and no feature could be opened from the chat bar. The class: a menu
whose least size was a constant, not what the chat had. Covered, with every registered feature, the catalogues and
the canvas's font advances (``test_native_chat_add_layout``'s model), for the chat of a 1024 x 700, a 1280 x 800 and
a 1600 x 1000 window at Resolution Scales 2, 3 and 4 (the chat sizes the GUI runs measured), in all 21 languages:

* the menu is inside the chat; above the composer while that shows its first ``LEAST_ROWS`` rows (or all), else
  covering it (uiux CW-9: one row showed above the composer at 1024 x 700 x2 in English);
* its list shows its tallest row whole, so every tile can be wheeled wholly into view, and it scrolls or fits;
* every feature has a control (its tile, or its collapsed section's tile or More, whose page lists it);
* titles are whole, inside their tiles, and break inside a word only where even a bare tile cannot hold the word;
* the search field lies inside the bar;
* a page keeps its header pinned while a row shows under it, and scrolls it with the rows in less room;
* the fold cue keeps its band only where the band leaves a whole row; ``qa_plus_menu.step`` reaches a feature inside a
  collapsed section through that section's page, as the GUI suites do.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest

import qa_plus_menu
import test_native_chat_add_fit as fit
import test_native_chat_add_layout as base
from test_native_menu_marked_words import marked_words_whole
from angelo_agent import chat_add_layout as layout, chat_destinations as cd, text_layout  # noqa: E402

WINDOWS = {"1024x700": (1024, 700), "1280x800": (1280, 775), "1600x1000": (1600, 1000)}
SCALES = (2.0, 3.0, 4.0)


def chat(window, scale):
    width, height = WINDOWS[window]
    return int(width * fit.SHARE / scale), int((height - fit.REST * scale) / scale), fit.BOTTOM


class SmallRoomTests(base.Registered):
    def test_every_feature_stays_reachable_at_large_scales(self):
        covered = elided = 0
        for code in base.LANGUAGE_CODES:
            translate = base.translator(code)
            for window in WINDOWS:
                for scale in SCALES:
                    width, height, bottom = chat(window, scale)
                    placed, geometry = fit.fitted(translate, width, height, bottom)
                    x, y, w, h = geometry["rect"]
                    area, cells = geometry["list_rect"], geometry["cells"]
                    covered += geometry["covers_composer"]
                    with self.subTest(language=code, window=window, scale=scale):
                        self.assertGreaterEqual(x, 0)
                        self.assertLessEqual(x + w, width + 0.5, "inside the chat's width")
                        self.assertGreaterEqual(y, 0, "inside the chat's height")
                        if geometry["covers_composer"]:
                            self.assertLessEqual(y + h, height - layout.SNUG + 0.5)
                        else:
                            self.assertEqual(y, bottom, "above the composer")
                            self.assertLessEqual(y + h, height - layout.TOP_MARGIN + 0.5)
                            tops = sorted({round(cell["rect"][1], 1) for cell in cells}, reverse=True)
                            row = tops[min(layout.LEAST_ROWS, len(tops)) - 1]   # Its first rows' last, unscrolled.
                            self.assertGreaterEqual(row, area[1] - 0.5, "above the composer only where its first "
                                                    "rows show (uiux CW-9)")
                        tallest = max(cell["rect"][3] for cell in cells)
                        # A whole row, or all the chat holds under the bar (1024 x 700 at 4: a chat 120 units tall).
                        most = height - 2 * layout.SNUG - 2 * layout.PAD - layout.BAR - layout.BAR_GAP - (
                            geometry["footer_top"] - y - layout.PAD)
                        self.assertGreaterEqual(area[3], min(tallest, most) - 0.5, "a whole row shows: every tile can")
                        if not geometry["max_scroll"]:
                            self.assertTrue(all(layout.in_view(cell["rect"], area) for cell in cells))
                        self.assertTrue(all(feature in fit.reachable(placed, geometry) for feature in base.top_level()))
                        self.assertTrue(layout.in_view(geometry["search"], (x + layout.PAD, y, w - 2 * layout.PAD, h)),
                                        "the search field inside the bar")
                        for cell in cells:
                            item = placed[cell["index"]]
                            room = fit.title_room(cell, item, geometry)
                            for line in cell["lines"]:
                                self.assertLessEqual(base.measure(line, layout.TITLE), room + 0.5, line)
                            if "\u200b" in item["title"]:
                                self.assertTrue(marked_words_whole(
                                    cell["lines"], item["title"], lambda part: base.measure(part, layout.TITLE), room),
                                    (item["title"], cell["lines"]))
                            else:
                                self.assertTrue(qa_plus_menu.words_whole(cell["lines"], item["title"]), cell["lines"])
                            word = text_layout.longest_word(item["title"], lambda part: base.measure(part, layout.TITLE))
                            if cell["elided"]:   # Only a word wider than a bare tile is shortened.
                                self.assertTrue(geometry["bare"] and word > room, (item["title"], cell["lines"]))
                                elided += 1
                            else:
                                self.assertEqual(base.reading(cell["lines"]), base.reading([item["title"]]))
        self.assertGreater(covered, 0, "the matrix has a chat too short for the menu above its composer")
        self.assertGreater(elided, 0, "the matrix has a word wider than a bare tile (German at 4 in 1024 x 700)")

    def test_the_common_sizes_keep_their_margins_and_pictures(self):
        for code in base.LANGUAGE_CODES:
            translate = base.translator(code)
            for window, scales in fit.MATRIX.items():
                for scale in scales:
                    width, height, bottom = fit.chat(window, scale)
                    _, geometry = fit.fitted(translate, width, height, bottom)
                    with self.subTest(language=code, window=window, scale=scale):
                        self.assertFalse(geometry["bare"])
                        self.assertFalse(geometry["covers_composer"])
                        self.assertEqual(geometry["rect"][0], layout.SNUG if geometry["snug"] else layout.MARGIN)
                        if geometry["columns"] == 2:
                            self.assertFalse(geometry["snug"], "two columns keep the menu's margins")

    def test_the_menu_gives_up_its_margins_then_its_pictures_only_as_far_as_a_word_needs(self):
        items = [{"title": "Model", "kind": "group", "placement": "grid"}]
        measure = lambda text, size: 7 * len(text)   # noqa: E731
        long = [dict(items[0], title="Apps und Einstellungen")]   # "Einstellungen": 91 units.
        self.assertEqual(layout.room(items, measure, 200), (False, False), "the word fits beside the picture")
        self.assertEqual(layout.room(long, measure, 700), (False, False), "two columns: their own rule")
        self.assertEqual(layout.room(long, measure, 190), (True, False), "the margins are enough")
        self.assertEqual(layout.room(long, measure, 160), (True, True), "the pictures go too")

    def test_the_longest_word_is_measured_between_break_opportunities(self):
        width = lambda text: len(text)   # noqa: E731
        self.assertEqual(text_layout.longest_word("Apps und Einstellungen", width), len("Einstellungen"))
        self.assertEqual(text_layout.longest_word("Live-Link zu", width), len("Live-"), "a hyphen ends a run")
        self.assertEqual(text_layout.longest_word("ライブ​ブラウザー", width), len("ブラウザー"))
        self.assertEqual(text_layout.longest_word("海辺夕暮", width), 1, "unmarked Japanese breaks between characters")
        self.assertEqual(text_layout.longest_word("", width), 0)

    def test_lines_break_between_words_and_shorten_only_a_word_wider_than_the_line(self):
        width = lambda text: 7 * len(text)   # noqa: E731
        self.assertEqual(text_layout.word_lines("Apps und Einstellungen", width, 100),
                         (["Apps und", "Einstellungen"], False))
        self.assertEqual(text_layout.word_lines("Anhängen", width, 40), (["Anhä…"], True))
        lines, elided = text_layout.word_lines("Apps und Einstellungen", width, 60)
        self.assertEqual((lines, elided), (["Apps und", "Einstel…"], True))
        self.assertEqual(text_layout.word_lines("Live-Link zur", width, 40)[0], ["Live-", "Link", "zur"])
        self.assertEqual(text_layout.word_lines("A\nB", width, 40)[0], ["A", "B"])
        for title, lines in (("Apps und Einstellungen", ["Apps und", "Einstel…"]),
                             ("Live-Link zur", ["Live-", "Link", "zur"]), ("Anhängen", ["Anhä…"])):
            self.assertTrue(qa_plus_menu.words_whole(lines, title), lines)
        for lines in (["Anhäng", "en"], ["Apps u", "nd"], ["Apps und", "Einstellungen…"]):
            self.assertFalse(qa_plus_menu.words_whole(lines, "Anhängen" if lines[0].startswith("Anh") else
                                                      "Apps und Einstellungen"), lines)

    def test_the_cue_keeps_its_band_only_where_a_row_still_shows(self):
        self.assertEqual(layout.cue_room((0, 0, 100, 80), 200, 40), (0, layout.CUE_BAND, 100, 80 - layout.CUE_BAND))
        self.assertEqual(layout.cue_room((0, 0, 100, 50), 200, 40), (0, 0, 100, 50), "the band would hide the row")
        self.assertEqual(layout.cue_room((0, 0, 100, 50), 40), (0, 0, 100, 50), "nothing scrolls")

    def test_a_page_header_scrolls_with_its_rows_where_pinning_it_hides_them(self):
        pinned = layout.stack([46, 46, 46], (0, 0, 200, 120), 0, layout.PAGE_HEADER)
        self.assertFalse(pinned["header_scrolls"])
        self.assertEqual(pinned["header"][1], pinned["area"][1] + pinned["area"][3])
        tight = layout.stack([46, 46, 46], (0, 0, 200, 60), 0, layout.PAGE_HEADER)
        self.assertTrue(tight["header_scrolls"])
        self.assertEqual(tight["area"], (0, 0, 200, 60), "no band: it would leave less than a row")
        self.assertFalse(tight["cue"])
        self.assertEqual(tight["max_scroll"], layout.PAGE_HEADER + 3 * 46 - 60)
        end = layout.stack([46, 46, 46], (0, 0, 200, 60), 10 ** 6, layout.PAGE_HEADER)
        self.assertTrue(layout.in_view(end["rows"][-1], end["area"]), "the last row wheels wholly into view")


class PageRoomTests(base.Registered):
    def test_a_page_title_takes_the_lines_it_needs_never_cut(self):
        measure = lambda text, size: 7 * len(text)   # noqa: E731
        lines, height = layout.page_header("Generierungs-Flows", measure, 400)
        self.assertEqual((lines, height), (["Generierungs-Flows"], layout.PAGE_HEADER))
        lines, height = layout.page_header("Generierungs-Flows", measure, 150)
        self.assertEqual(lines, ["Generierungs-", "Flows"], "two balanced lines at the hyphen")
        self.assertEqual(height, layout.PAGE_HEADER + layout.PAGE_TITLE_LINE)

    def test_the_menu_grows_for_a_pages_header_and_row(self):
        translate = base.translator("de")
        width, height, bottom = chat("1024x700", 2.0)
        _, top = fit.fitted(translate, width, height, bottom)
        need = top["page_rect"][3] + 60   # A page whose header and tallest row the top level's room cannot hold.
        shown = [dict(item, section_id=entry["section"]) for item, entry in zip(base.items(translate), cd.entries())]
        _, paged = layout.fit(shown, base.measure, base.wrap, width, height, bottom, fit.collapser(translate),
                              search_label=translate("Search Angelo"), page_least=need)
        most = height - 2 * layout.SNUG - 2 * layout.PAD - layout.BAR - layout.BAR_GAP
        self.assertGreaterEqual(paged["page_rect"][3], min(need, most) - 0.5)
        self.assertLessEqual(paged["rect"][1] + paged["rect"][3], height - layout.SNUG + 0.5, "inside the chat")


class PageRowTests(unittest.TestCase):
    """A page's rows (``chat_add_menu.wrap_subtitles``, whole) in a list too narrow for a word beside the picture."""

    class View:
        def measure(self, text, size):
            return 7 * len(text)

        def _flow_wrap(self, text, width, size):
            return base.wrap(text, width, size)

        def elide(self, text, width, size):
            return text

    def rows(self):
        return [{"kind": "row", "label": "Neuer Flow", "subtitle": "Ein Bild wählen", "glyph": "new"},
                {"kind": "group", "label": "Vorlagen", "subtitle": "", "glyph": "flow"}]

    def test_rows_keep_their_pictures_while_every_word_fits_beside_them(self):
        from angelo_agent import chat_add_menu as menu
        rows = self.rows()
        menu.wrap_subtitles(self.View(), rows, 300, whole=True)
        self.assertEqual([row["text_x"] for row in rows], [menu.TEXT_X] * 2)
        self.assertFalse(any(row["bare"] for row in rows))

    def test_a_narrow_list_drops_the_pictures_so_no_word_breaks(self):
        from angelo_agent import chat_add_menu as menu
        rows = self.rows()
        menu.wrap_subtitles(self.View(), rows, 100, whole=True)   # "Vorlagen": 56 units; beside a picture, 26.
        self.assertTrue(all(row["bare"] and row["text_x"] == menu.BARE_TEXT_X for row in rows))
        self.assertEqual(rows[0]["title_lines"], ["Neuer Flow"], "a row with no chevron gives up its room too")
        self.assertEqual(rows[1]["title_lines"], ["Vorlagen"], "whole beside its chevron")
        rows = self.rows()
        menu.wrap_subtitles(self.View(), rows, 70, whole=True)
        self.assertEqual(rows[0]["title_lines"], ["Neuer", "Flow"], "broken between its words only")

    def test_the_flows_popup_keeps_its_rows_as_they_were(self):
        from angelo_agent import chat_add_menu as menu
        rows = self.rows()
        menu.wrap_subtitles(self.View(), rows, 100)   # Not whole: the Flows popup's rows (flow_menu).
        self.assertFalse(any(row["bare"] for row in rows))


class StepTests(unittest.TestCase):
    """``qa_plus_menu.step`` as the GUI suites use it, on a top level whose Create section is collapsed."""

    def setUp(self):
        import qa_plus_menu
        self.qa = qa_plus_menu
        self.qa._sent.clear()
        self.section = cd.section_page(cd.CREATE)

    def view(self, hits, page=None, drawn=None):
        entries = [{"action": "popup_add_group", "value": "flows", "feature": "flows"},
                   {"action": "popup_add_open", "value": "media_studio", "feature": "media_studio"}]
        hits = [((0, 150, 120, 30), "popup_add_search", None)] + list(hits) + (   # The bar's field: always drawn.
            [((0, 0, 10, 10), self.qa.BACK, drawn)] if drawn else [])
        return {"popover": {"kind": "add", "page": page, "entries": entries, "layout": {"max_scroll": 0},
                            "collapsed": {self.section: ["media_studio", "flows"]}}, "popup_hits": hits}

    def test_a_group_inside_a_collapsed_section_opens_through_its_page(self):
        tile = (10, 10, 100, 30)
        top = self.view([(tile, self.qa.GROUP, self.section)])
        self.assertEqual(self.qa.holder(top, group="flows"), self.section)
        self.assertEqual(self.qa.step(top, None, None, group="flows", now=0), ("open", tile))
        below = self.view([], page=self.section, drawn=self.section)   # Flows' row below the page's fold.
        below["popover"].update(rows=[{"action": "popup_add_open", "value": "media_studio"},
                                      {"action": self.qa.GROUP, "value": "flows"}], scroll=0,
                                layout={"max_scroll": 60, "rect": (0, 0, 120, 180)})
        self.assertEqual(self.qa.step(below, None, None, group="flows", now=5), ("scroll", (0, 0, 120, 180)))
        row = (10, 50, 100, 40)
        on_section = self.view([(row, self.qa.GROUP, "flows")], page=self.section, drawn=self.section)
        self.assertEqual(self.qa.step(on_section, None, None, group="flows", now=5), ("open", row),
                         "on the section's page: the group's row, never Back")
        on_flows = self.view([], page="flows", drawn="flows")
        self.assertEqual(self.qa.step(on_flows, None, None, group="flows", now=10)[0], "there")

    def test_a_feature_inside_a_collapsed_section_is_clicked_on_its_page(self):
        tile = (10, 10, 100, 30)
        top = self.view([(tile, self.qa.GROUP, self.section)])
        self.assertEqual(self.qa.step(top, "popup_add_open", "media_studio", group=None, now=0), ("open", tile))
        row = (10, 50, 100, 40)
        on_section = self.view([(row, "popup_add_open", "media_studio")], page=self.section, drawn=self.section)
        self.assertEqual(self.qa.step(on_section, "popup_add_open", "media_studio", group=None, now=5), ("click", row))

    def test_a_collapsed_tile_scrolled_out_of_view_is_wheeled_back_into_it(self):
        top = self.view([])   # Scrolled to the end: the Create tile is laid out above the list.
        top["popover"]["layout"] = {"max_scroll": 100, "rect": (0, 0, 120, 180), "list_rect": (8, 30, 104, 100),
                                    "cells": [{"rect": (8, 140, 104, 37), "action": self.qa.GROUP,
                                               "value": self.section}]}
        self.assertEqual(self.qa.step(top, None, None, group="flows", now=0), ("scroll_up", (0, 0, 120, 180)))
        top["popover"]["layout"]["cells"][0]["rect"] = (8, -40, 104, 37)   # Below the list: wheel down.
        self.assertEqual(self.qa.step(top, None, None, group="flows", now=0)[0], "scroll")

    def test_the_drawn_page_is_known_when_its_back_is_scrolled_out_of_view(self):
        tight = self.view([], page=self.section)   # No Back hit: the header scrolled away with the rows.
        tight["popover"]["drawn_page"] = self.section
        self.assertEqual(self.qa.drawn_page(tight), self.section)

    def test_a_shown_tile_is_clicked_directly(self):
        tile = (10, 10, 100, 30)
        top = self.view([(tile, "popup_add_open", "media_studio")])
        top["popover"]["collapsed"] = {}
        self.assertEqual(self.qa.step(top, "popup_add_open", "media_studio", group=None, now=0), ("click", tile))


if __name__ == "__main__":
    unittest.main()
