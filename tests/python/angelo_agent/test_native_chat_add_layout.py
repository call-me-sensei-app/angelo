# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The composer's + menu puts every feature in view without scrolling, in every language (``chat_add_layout``). No Blender.

1.0.8 regression this pins: the menu was a list of two-line rows whose groups opened inline and stayed open across
launches; at a 1440 x 900 screen it showed 10 of its 19 features, 6 with Generation Flows open, and a GUI suite failed
when a new row pushed Workflows below the fold. Covered here, with every feature the add-on's modules register (read
from their source) and their real translations (``locale``), measured with the advance widths of the fonts the canvas
draws with (``fixtures/menu_font_advances.json``):

* at a 1440 x 900 and a 1280 x 800 screen's chat, every top-level feature (``chat_destinations.TOP_LEVEL``) has a tile,
  button or footer link wholly inside the menu, in all 21 languages, and the menu does not scroll;
* opening a group never moves the top level (a group is a page: the same popup, the same tiles when it closes);
* no title is cut: one line or two whole-word lines, the whole row when half is too narrow; the strip shows every
  description whole;
* the two-line breaker balances lines, breaks Chinese and Japanese only where a line may break, and only at the
  catalogue's word marks when a title has them.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import functools
import json
import math
import sys
import unicodedata
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(ROOT / "scripts/angelo"))
sys.path.insert(0, str(HERE))
from angelo_agent import chat_add_layout as layout, chat_add_nav as nav, chat_destinations as cd  # noqa: E402
from angelo_agent import rtl_text, text_layout, ui_text  # noqa: E402
from i18n import languages, po  # noqa: E402
from plus_menu_features import shipped_features  # noqa: E402

ADVANCES = json.loads((HERE / "fixtures/menu_font_advances.json").read_text(encoding="utf-8"))["advances"]
# A chat column as Angelo lays it out (width, height above its bottom edge, the composer's top + 8): measured at a
# 1440 x 875 window (a 1440 x 900 screen less the menu bar), and the same layout at 1280 x 775 (1280 x 800).
SCREENS = {"1440x900": (502, 820, 126), "1280x800": (446, 720, 126)}
# The interface scale of a 100-dpi display (Linux and Windows at 100%, Xvfb's default): the same window's chat lays out
# 96/100 as many canvas units (``chat_view.ui_scale``), which the GUI audits draw at.
DPI_100 = 100 / 96


def advance(character):
    found = ADVANCES.get(format(ord(character), "x"))
    if found is not None:
        return found
    code = ord(character)
    if unicodedata.combining(character) or unicodedata.category(character) in ("Mn", "Me", "Cf"):
        return 0
    if 0xAC00 <= code <= 0xD7AF:
        return ADVANCES["hangul"]
    if unicodedata.east_asian_width(character) in ("W", "F"):
        return ADVANCES["han"]
    return 650   # A glyph the table lacks: wider than an average Latin letter.


def measure(text, size):
    """Glyph advances are whole pixels at the drawn size (``chat_view.measure``): each is rounded up here, so a title
    that fits this model fits the canvas."""
    return sum(math.ceil(size * advance(character) / 1000) for character in text if advance(character))


def wrap(text, width, size):
    """Lines as the canvas wraps them (``canvas_wrap.iter_wrap``): right-to-left text in reading order, each line
    back in its visual form (``rtl_text.rows_to_visual``; 2.2.0: a one-word Arabic title broken in a narrow menu read
    in the wrong order)."""
    if rtl_text.has_rtl(text) or rtl_text.strip_isolates(text) != text:
        return rtl_text.rows_to_visual(text, lambda part: measure(part, size), width)
    return _wrap(text, width, size, lambda part: measure(part, size))


def _wrap(text, width, size, measured):
    lines, rest = [], text
    while rest:
        low, high = 1, len(rest)
        while low < high:
            middle = (low + high + 1) // 2
            low, high = (middle, high) if measured(rest[:middle]) <= width else (low, middle - 1)
        cut = text_layout.line_break(rest, low)
        lines.append(rest[:cut].rstrip())
        rest = rest[cut:].lstrip(" ")
    return lines


def reading(lines):
    """Drawn lines as the text they read, without spaces or word marks: Arabic lines are stored and drawn in visual
    order, each on its own, so each is turned back to reading order first."""
    text = "".join(rtl_text.to_logical(line) if rtl_text.is_visual(line) else line for line in lines)
    return "".join(text.split()).replace("​", "")


def catalogue(path, context=""):
    if not path.exists() or path.read_bytes().startswith(b"version https://git-lfs"):
        return {}
    _header, entries = po.read(str(path))
    return {entry.id: entry.str for entry in entries
            if entry.str and not entry.obsolete and (entry.ctxt or "") == context}


ENGLISH = "en_US"
LANGUAGE_CODES = (ENGLISH,) + tuple(language.code for language in languages.LANGUAGES)   # The source and its 20.


@functools.lru_cache(maxsize=None)
def translator(code):
    """Text as the canvas shows it in ``language`` (``ui_text.iface_``: Angelo's "Angelo" context first, then
    Blender's catalogue, then Angelo's; 2.2.0: the model skipped the context, so the + menu's short "Search" was
    measured as Angelo's word while German showed Blender's "Suchbereich")."""
    if code == ENGLISH:
        return lambda message: message
    language = languages.BY_CODE[code]
    blender = catalogue(ROOT / "locale/po" / (language.po + ".po"))
    angelo = catalogue(ROOT / "locale/angelo/po" / (language.po + ".po"))
    own = catalogue(ROOT / "locale/angelo/po" / (language.po + ".po"), ui_text.ANGELO)
    return lambda message: own.get(message) or blender.get(message) or angelo.get(message) or message


def empty_groups():
    """The built-in groups (``chat_destinations.GROUPS``) with no member registered: the menu leaves them out."""
    return {group for group in getattr(cd, "GROUPS", (cd.VIDEO_GROUP, cd.RENDER_GROUP)) if not cd.members(group)}


def rows(geometry):
    """Tile rows the grid lays out: distinct tops of its cells (a tile spanning both columns is a row of its own)."""
    return len({cell["rect"][1] for cell in geometry["cells"]})


def top_level():
    return set(cd.TOP_LEVEL) - empty_groups()


def items(translate, worker=False):
    return [dict(entry, title=translate(entry["label"]), why=translate(entry.get("subtitle") or ""),
                 section=translate(entry["section"])) for entry in cd.entries(worker)]


class Registered(unittest.TestCase):
    def setUp(self):
        saved = dict(cd._features)
        self.addCleanup(lambda: (cd._features.clear(), cd._features.update(saved)))
        for feature in shipped_features():
            cd.register(feature)


class SectionTests(Registered):
    def test_each_heading_is_drawn_once(self):
        """The grid's sections are contiguous: a tile whose order falls among another section's tiles draws its heading
        a second time (2.1.0: Scatter at order 45, after Work on hands, drew a second "Create" under "Start from")."""
        sections = [entry["section"] for entry in cd.entries() if entry.get("placement", "grid") == "grid"]
        runs = [section for index, section in enumerate(sections) if index == 0 or section != sections[index - 1]]
        self.assertEqual(len(runs), len(set(runs)), "a heading drawn twice: %s" % runs)


class BarTests(unittest.TestCase):
    def test_the_bars_buttons_stay_inside_the_popup_with_or_without_a_search_label(self):
        """2.1.0 attachment markup: a second labelled button beside Attach ran off the popup's left edge in six
        languages, because the buttons turned to icons only when the caller passed a search label. The rule holds for
        any labels: buttons that would leave the search field no room are icons."""
        for search_label in ("", "Search Angelo"):
            for count in (1, 2, 3):
                for length in (6, 20, 40):
                    items = [{"title": "W" * length, "why": "", "section": "", "placement": "bar", "kind": "tile"}
                             for _ in range(count)]
                    with self.subTest(search_label=search_label, count=count, length=length):
                        geometry = layout.place(items, measure, wrap, 446, 720, 126, search_label=search_label)
                        for _, rect in geometry["attach"]:
                            self.assertTrue(layout.in_view(rect, geometry["rect"]), rect)
                        self.assertGreaterEqual(geometry["search"][2], layout.SEARCH_LEAST, "the field keeps its width")
                        self.assertLessEqual(geometry["search"][0] + geometry["search"][2],
                                             min(rect[0] for _, rect in geometry["attach"]) + 0.5, "no overlap")


class FoldTests(Registered):
    def test_every_feature_is_in_view_without_scrolling_on_common_laptops_in_every_language(self):
        self.assertEqual(len(LANGUAGE_CODES), 21)
        for code in LANGUAGE_CODES:
            translate = translator(code)
            shown = items(translate)
            self.assertEqual({entry["feature"] for entry in shown}, top_level(), "one entry per feature")
            for screen, (width, height, bottom) in SCREENS.items():
                with self.subTest(language=code, screen=screen):
                    geometry = layout.place(shown, measure, wrap, width, height, bottom, translate("Search Angelo"))
                    self.assertEqual(geometry["max_scroll"], 0, "the top level never scrolls")
                    self.assertTrue(geometry["fits"])
                    popup = geometry["rect"]
                    found = {shown[cell["index"]]["feature"]: (cell["rect"], geometry["list_rect"])
                             for cell in geometry["cells"]}
                    found.update({shown[i]["feature"]: (rect, popup) for i, rect in geometry["attach"]})
                    found.update({shown[i]["feature"]: (rect, popup) for i, rect in geometry["links"]})
                    for feature in top_level():
                        rect, area = found[feature]
                        self.assertTrue(layout.in_view(rect, area), "%s is below the fold: %s" % (feature, rect))
                    self.assertLessEqual(popup[1] + popup[3], height - layout.TOP_MARGIN + 0.5, "inside the chat")

    def test_the_grid_holds_at_most_its_row_budget_and_the_budget_fits_exactly(self):
        """The top level's row budget (``chat_destinations.ROW_BUDGET``): every lane adding a tile sees here, not in a
        GUI run, that the menu is full and its tool belongs in a group (Inspect, Model, Render, Video). Capacity is in
        rows of the two-column grid, not tiles: a tile joining a section with an odd count fills its half-row for free,
        one joining an even section starts a row (a tile count was exact only for one parity: v210-character-qa,
        2026-11-15, the moment Model got a member). The budget is tight: filled to it with the grid's longest title,
        the menu fits at 1280 x 800 in every language; one row more and it scrolls in at least one."""
        budget = getattr(cd, "ROW_BUDGET", None)
        self.assertIsInstance(budget, int, "chat_destinations.ROW_BUDGET")
        english = items(lambda message: message)
        used = rows(layout.place(english, measure, wrap, *SCREENS["1280x800"]))
        self.assertLessEqual(used, budget, "the grid uses %d tile rows: the budget is %d; put the new tool in a group "
                             "(chat_destinations.GROUPS), or in a section with an odd number of tiles" % (used, budget))
        overflowed = []
        for code in LANGUAGE_CODES:
            translate = translator(code)
            shown = items(translate)
            grid = [entry for entry in shown if entry["placement"] == "grid"]
            rest = [entry for entry in shown if entry["placement"] != "grid"]
            longest = max(grid, key=lambda entry: measure(entry["title"], layout.TITLE))

            def filled(target):
                """The menu with filler tiles in its last section until the grid has ``target`` rows."""
                extra = 0
                while True:
                    filler = [dict(longest, kind="row", feature="budget_%d" % index, value="budget_%d" % index,
                                   section=grid[-1]["section"]) for index in range(extra)]
                    geometry = layout.place(grid + filler + rest, measure, wrap, *SCREENS["1280x800"],
                                            translate("Search Angelo"))
                    if rows(geometry) >= target or extra > 60:
                        return geometry
                    extra += 1
            at_budget = filled(budget)
            with self.subTest(language=code):
                self.assertEqual(rows(at_budget), budget)
                self.assertEqual(at_budget["max_scroll"], 0, "%d tile rows must fit" % budget)
                self.assertTrue(at_budget["fits"])
            beyond = filled(budget + 1)
            if beyond["max_scroll"] > 0 or not beyond["fits"]:
                overflowed.append(code)
        self.assertTrue(overflowed, "ROW_BUDGET %d is loose: %d rows fit in every language" % (budget, budget + 1))

    def test_every_language_keeps_the_grid_within_its_row_budget(self):
        """``ROW_BUDGET`` counts rows in each language as shown, not only in English: a title that cannot fit two lines
        in half a tile takes a whole row (``chat_add_layout``), one row more than English, in that language alone. Held
        at each screen and at that screen's canvas on a 100-dpi display (the narrowest two-column width the GUI audits
        draw). Evidence: test_blender_plus_menu_audit/fold at 1280 x 775 on Xvfb (2026-11-18), where a Swedish title
        took a whole row and the top level scrolled, while English counted 9 rows."""
        budget = cd.ROW_BUDGET
        for code in LANGUAGE_CODES:
            translate = translator(code)
            shown = items(translate)
            for screen, (width, height, bottom) in SCREENS.items():
                for scale in (1.0, DPI_100):
                    geometry = layout.place(shown, measure, wrap, width / scale, height / scale, bottom,
                                            translate("Search Angelo"))
                    half = layout.popup_width(width / scale) / 2
                    whole = [shown[cell["index"]]["title"] for cell in geometry["cells"] if cell["rect"][2] > half]
                    with self.subTest(language=code, screen=screen, scale=round(scale, 4)):
                        self.assertLessEqual(rows(geometry), budget, "titles taking a whole row: %s" % whole)

    def test_no_title_or_description_is_cut_in_any_language(self):
        for code in LANGUAGE_CODES:
            translate = translator(code)
            shown = items(translate)
            for screen, (width, height, bottom) in SCREENS.items():
                geometry = layout.place(shown, measure, wrap, width, height, bottom)
                for cell in geometry["cells"]:
                    item, (_, _, cw, _) = shown[cell["index"]], cell["rect"]
                    room = cw - layout.TITLE_X - (layout.CHEVRON if item["kind"] == "group" else layout.END)
                    with self.subTest(language=code, screen=screen, feature=item["feature"]):
                        self.assertEqual(reading(cell["lines"]), reading([item["title"]]), "every character drawn")
                        for line in cell["lines"]:
                            self.assertLessEqual(measure(line, layout.TITLE), room + 0.5, line)
                strip = geometry["strip_lines"]
                for item in shown:
                    if item["placement"] == "grid":
                        self.assertLessEqual(len(wrap(layout.describe(item), geometry["rect"][2] - 28, layout.WHY)),
                                             strip, "%s's description fits the strip" % item["feature"])

    def test_the_footer_and_the_bar_hold_their_features(self):
        shown = items(lambda message: message)
        placed = {entry["feature"]: entry["placement"] for entry in shown}
        self.assertEqual(placed["attach"], "bar")
        self.assertEqual((placed["report_bug"], placed["request_feature"]), ("footer", "footer"))
        groups = [entry["feature"] for entry in shown if entry["kind"] == "group"]
        self.assertTrue(groups and all(placed[group] == "grid" for group in groups), "a group is a tile")
        with self.assertRaises(ValueError):
            cd.register(cd.Feature("x", "X", children=lambda chosen, fit: [], placement="footer"))

    def test_a_workers_chat_reflows_without_the_lead_only_tools(self):
        shown = items(lambda message: message, worker=True)
        self.assertNotIn("base_mesh", {entry["feature"] for entry in shown})
        geometry = layout.place(shown, measure, wrap, *SCREENS["1280x800"])
        self.assertEqual(geometry["max_scroll"], 0)

    def test_a_narrow_chat_falls_back_to_one_column_and_only_then_scrolls(self):
        shown = items(lambda message: message)
        narrow = layout.place(shown, measure, wrap, 300, 500, 126)
        self.assertEqual(narrow["columns"], 1)
        self.assertGreater(narrow["max_scroll"], 0)
        self.assertEqual(layout.place(shown, measure, wrap, 300, 500, 126, scroll=10 ** 6)["scroll"], narrow["max_scroll"])
        self.assertEqual(layout.place(shown, measure, wrap, *SCREENS["1280x800"])["columns"], 2)

    def test_the_menu_is_only_as_tall_as_its_content(self):
        shown = items(lambda message: message)
        short = layout.place(shown, measure, wrap, 502, 820, 126)
        tall = layout.place(shown, measure, wrap, 502, 2000, 126)
        self.assertEqual(short["rect"][3], tall["rect"][3])
        self.assertLess(short["rect"][3], 820 - 126 - layout.TOP_MARGIN)

    def test_a_page_uses_the_same_popup_and_its_rows_scroll_inside_it(self):
        shown = items(lambda message: message)
        top = layout.place(shown, measure, wrap, *SCREENS["1280x800"])
        page = layout.stack([46] * 30, top["list_rect"], 10 ** 6, header=layout.PAGE_HEADER)
        self.assertGreater(page["max_scroll"], 0)
        self.assertEqual(page["scroll"], page["max_scroll"])
        lx, ly, lw, lh = top["list_rect"]
        self.assertEqual(page["header"][1] + page["header"][3], ly + lh, "the header sits at the list's top")
        self.assertTrue(layout.in_view(page["rows"][-1], page["area"]), "scrolled to its end, the last row shows")


class KeyTests(unittest.TestCase):
    """The launcher's keys (break-it review, 1.0.8): a stop activates only with the keyboard on it; arrows move by
    column and mirror in a right-to-left interface; the list scrolls to the keyboard's stop before the next draw."""

    def press(self, popup, kind, rtl=False, text=""):
        from types import SimpleNamespace
        event = SimpleNamespace(type=kind, value='PRESS', unicode=text, ctrl=False, oskey=False, shift=False)
        return nav.key(popup, event, rtl=rtl)

    def stops(self):
        return [("popup_add_attach", "attach", -1, 1), ("popup_add_open", "a", 0, 0), ("popup_add_open", "b", 0, 1),
                ("popup_add_group", "g", 1, 0)]

    def test_return_does_nothing_until_the_keyboard_is_on_a_stop(self):
        popup = {"stops": self.stops(), "cursor": 2, "keyboard": False}   # The model list's cursor, say.
        self.assertIsNone(self.press(popup, 'RET'), "a stale cursor never fires an unseen tile")
        self.press(popup, 'DOWN_ARROW')
        self.assertEqual(popup["cursor"], 0, "the first key starts at the first stop, not the stale index")
        self.assertEqual(self.press(popup, 'RET'), {"action": "popup_add_attach", "value": "attach"})
        popup["keyboard"] = False   # The pointer moved: it has the focus now.
        self.assertIsNone(self.press(popup, 'RET'))

    def test_the_first_key_on_a_page_lands_on_its_first_row(self):
        page = {"stops": [("popup_add_attach", "attach", -1, 1), ("popup_add_back", "g", -1, 0),
                          ("popup_add_pick", "m", 0, 0)], "page": "g", "query": ""}
        self.press(page, 'DOWN_ARROW')
        self.assertEqual(page["stops"][page["cursor"]][1], "m")

    def test_left_and_right_follow_the_reading_direction(self):
        popup = {"stops": self.stops(), "cursor": 1, "keyboard": True}
        self.press(popup, 'RIGHT_ARROW')
        self.assertEqual(popup["cursor"], 2)
        self.press(popup, 'RIGHT_ARROW', rtl=True)   # Mirrored grid: Right moves toward column 0.
        self.assertEqual(popup["cursor"], 1)
        page = {"stops": [("popup_add_attach", "attach", -1, 1), ("popup_add_back", "g", -1, 0)], "cursor": 1,
                "keyboard": True, "page": "g", "query": ""}
        self.press(page, 'RIGHT_ARROW', rtl=True)
        self.assertIsNone(page["page"], "in a right-to-left interface Right goes back")

    def test_the_list_scrolls_to_a_stop_below_the_fold_before_the_next_draw(self):
        area = (0, 100, 300, 200)
        rows = [("popup_add_pick", n, n, 0, (0, 300 - 46 * (n + 1), 300, 46)) for n in range(10)]
        popup = {"stops": rows, "cursor": 3, "keyboard": True, "scroll": 0,
                 "layout": {"area": area, "max_scroll": 260, "drawn_scroll": 0}}
        self.press(popup, 'DOWN_ARROW')
        self.press(popup, 'DOWN_ARROW')   # A second key before any redraw.
        _, ry, _, rh = rows[5][4]
        self.assertEqual(popup["cursor"], 5)
        self.assertGreaterEqual(ry + popup["scroll"], area[1], "the stop is whole in view")


class RegistryTests(Registered):
    def test_a_group_found_by_search_shows_a_closed_chevron_and_a_row_says_where_it_lives(self):
        shown = lambda row, key: row.get(key) if isinstance(row.get(key), str) else ""  # noqa: E731
        found = nav.search("render", (), "", False, shown)
        self.assertTrue(found)
        self.assertFalse(any(row.get("open") for row in found))
        inside = [row for row in found if row.get("feature") in cd.PARENTS and row["kind"] == "row"]
        self.assertTrue(inside and all(row["subtitle"] and row.get("shown_subtitle") for row in inside))

    def test_search_finds_english_and_product_names_in_any_language(self):
        """People type a feature's English name in a translated interface ("render" in Japanese found nothing)."""
        translate = translator("ja")
        shown = lambda row, key: translate(row.get(key)) if isinstance(row.get(key), str) else ""  # noqa: E731
        found = [row.get("feature") for row in nav.search("render", (), "", False, shown)]
        self.assertIn("render_tools", found)
        self.assertTrue(nav.search("レンダー", (), "", False, shown), "and its own words still match")

    def test_only_the_grids_headings_carry_over(self):
        cd.register(cd.Feature("zz_tile", "Z", operator="angelo.z", order=1))   # After Attach, with no heading.
        entry = next(entry for entry in cd.entries() if entry["value"] == "zz_tile")
        self.assertNotEqual(entry["section"], cd.ATTACH)

    def test_the_strip_holds_every_text_it_shows_and_one_row_of_tiles_always_stays(self):
        shown = items(lambda message: message)
        note = "word " * 120
        geometry = layout.place(shown, measure, wrap, *SCREENS["1440x900"], notes=(note,))
        self.assertGreaterEqual(geometry["strip_lines"], len(wrap(note, geometry["rect"][2] - 28, layout.WHY)))
        # Placed as the menu is drawn (chat_add_layout.fit, 2.2.0): however short the chat, the menu stays inside it, its
        # grid keeps a row of tiles and a page keeps its header and one row (``page_rect``: before the grid's cue band).
        from angelo_agent import chat_add_draw
        sectioned = [dict(item, section_id=entry["section"]) for item, entry in zip(shown, cd.entries())]
        _, tiny = layout.fit(sectioned, measure, wrap, 230, 300, 120, chat_add_draw.collapsed_tile)
        self.assertGreaterEqual(tiny["page_rect"][3], layout.PAGE_HEADER + layout.PAGE_ROW)
        self.assertGreaterEqual(tiny["list_rect"][3], layout.DENSE_CELL)
        top = layout.SNUG if tiny["covers_composer"] else layout.TOP_MARGIN   # Covering it: a snug margin (CW-9).
        self.assertLessEqual(tiny["rect"][1] + tiny["rect"][3], 300 - top + 0.5)


class FoldedControlsTests(Registered):
    def test_the_composers_folded_controls_lead_the_grid_and_never_collapse(self):
        """2.2.0 uiux CW-6: what a narrow chat took off its toolbar was a click away there, so in the menu it comes
        first and stays a tile of its own, however small the room (it was laid after every collapsed tile, or folded
        into a This chat tile after Share)."""
        from angelo_agent import chat_add_draw
        folded = (("approval", "Ask for approval"), ("model", "GPT-6.1 Sol Mittel"))
        entries = cd.entries(folded=folded)
        shown = [dict(entry, title=entry["label"], why=entry.get("subtitle") or "", section=entry["section"],
                      section_id=entry["section"]) for entry in entries]
        shortened = 0
        for width, height in ((420, 700), (230, 300), (160, 260), (90, 220)):
            placed, geometry = layout.fit(shown, measure, wrap, width, height, 120, chat_add_draw.collapsed_tile)
            grid = [item for item in placed if item.get("placement", "grid") == "grid"]
            self.assertEqual([item.get("value") for item in grid[:2]], ["approval", "model"], (width, height))
            self.assertNotIn(cd.THIS_CHAT, geometry["collapsed"], (width, height))
            # uiux CW-7: each says its current choice under its whole title, its row tall enough for both; a
            # shortened title (CW-10) or a list too short for one whole such row leaves it to the tooltip.
            self.assertGreaterEqual(geometry["list_rect"][3] + 0.5,
                                    max(cell["rect"][3] + 2 for cell in geometry["cells"]), "a whole row shows")
            fell_back = not any(item.get("value_line") for item in placed)   # Too short for one such whole row.
            for cell in geometry["cells"]:
                item = placed[cell["index"]]
                if item.get("action") != "popup_add_composer":
                    continue
                if fell_back:   # The choice then goes to the tooltip: the tile counts as shortened.
                    self.assertFalse(cell.get("choice"), (width, height))
                    self.assertTrue(cell["elided"], (width, height, item["value"]))
                    continue
                if cell["lines"] and reading(cell["lines"]) != reading([item["title"]]):
                    self.assertFalse(cell.get("choice"), "a shortened title leaves its choice to the tooltip (CW-10)")
                    self.assertTrue(cell["elided"])
                    shortened += 1
                    continue
                self.assertTrue(cell.get("choice"), (width, height, item["value"]))
                self.assertTrue(cell["choice"] == item["why"] or cell["choice"].endswith("…"))
                self.assertGreaterEqual(cell["rect"][3] + 2, (len(cell["lines"]) + 1) * layout.TITLE_LINE + 10)
                if cell["choice"] != item["why"]:
                    self.assertTrue(cell["elided"], "an elided choice shows whole where the tile is pointed at")
        self.assertGreater(shortened, 0, "the sizes include a tile too narrow for its title (CW-10)")


class CrossingTests(unittest.TestCase):
    """qa_plus_menu.crossings, the GUI suites' check that no text the menu draws crosses from one band into another
    (1.0.8 cut 03cb462ddb5: a scrolled page's rows ran over its pinned toggle and the strip, the clip never on)."""

    def view(self):
        layout = {"rect": (12, 120, 420, 540), "list_rect": (20, 204, 404, 412), "area": (20, 204, 404, 376),
                  "strip": (12, 156, 420, 44), "search": (20, 618, 300, 34)}   # Header 580-616 above the list.
        return {"popover": {"kind": "add", "layout": layout}}

    def test_a_row_over_the_strip_is_caught_and_a_clipped_one_is_not(self):
        import qa_plus_menu
        row = ("Body Female – Stylized", (70, 196, 160, 14))   # Its lower part below the list, over the strip.
        self.assertEqual(len(qa_plus_menu.crossings(self.view(), [row + (None,)])), 1)
        self.assertEqual(qa_plus_menu.crossings(self.view(), [row + ((20, 204, 404, 376),)]), [])

    def test_an_invisible_cut_out_is_caught_and_a_visible_one_is_not(self):
        import qa_plus_menu
        from angelo_agent import chat_add_menu, ui_tokens
        ground = (0.165, 0.165, 0.165, 1)
        disc = ("shape", (7, 7, 18, 18), ui_tokens.TEAL)
        before = [disc, ("shape", (8.6, 8.6, 14.8, 14.8), ui_tokens.TEAL_SOFT),
                  ("stroke", (8, 15, 16, 1.4), ui_tokens.TEAL)]   # 1.0.8's web glyph: a solid disc.
        self.assertEqual(len(qa_plus_menu.invisible(before, ground)), 2)
        after = [disc, ("shape", (8.6, 8.6, 14.8, 14.8), chat_add_menu.opening()), ("stroke", (8, 15, 16, 1.4), ui_tokens.TEAL)]
        self.assertEqual(qa_plus_menu.invisible(after, ground), [])

    def test_an_item_only_the_lists_rule_hides_is_not_reported_and_others_are(self):
        """The F4 Mac round (2.2.0): Insert Detail's glyph at the Model list's bottom edge. Its arc's two apex strokes
        sat at the list's scissor; their points inside it were under the footer's line (drawn over the list's last row)
        and the glyph's own block, so they read as invisible on a row the list just cuts (d6c1755433d's check reports
        exactly the Mac boxes here). Without the line they show: the list's own rule alone hides them, as rows scroll
        under it by design. Anything hidden for another reason, however near an edge, is still reported."""
        import math
        import qa_plus_menu
        from angelo_agent import ui_tokens
        ground = (0.165, 0.165, 0.165, 1)

        def detail_glyph(tx, ty, clip):   # chat_add_menu.draw_glyph("detail"), as recorded (frame-buffer pixels).
            teal = ui_tokens.TEAL
            items = [("shape", (tx, ty, 32, 32), ui_tokens.TEAL_SOFT, 8, clip)]
            for step in range(10):
                a0, a1 = math.pi * (0.15 + 0.7 * step / 10), math.pi * (0.15 + 0.7 * (step + 1) / 10)
                items.append(("stroke", (tx + 16 + 14 * math.cos(a0), ty - 2 + 14 * math.sin(a0),
                                         tx + 16 + 14 * math.cos(a1), ty - 2 + 14 * math.sin(a1), 1.8), teal, 0, clip))
            items.append(("shape", (tx + 12, ty + 12, 8, 7), teal, 2, clip))
            return items

        tx, ty = 28.0, 215.04   # The Mac finding's two apex strokes: boxes (43.1 | 40.0, 225.8, 4.9, 2.1).
        # Wherever the list's scissor and its footer line fell around them (d6c1755433d's check flagged the strokes
        # with the edge at 226.24, the line on it), they are cut by the scissor, or judged and hidden only by the
        # footer's line (seen without it), so never reported.
        for edge in (225.5, 226.0, 226.24, 226.5):
            for line in (edge, edge - 0.5, edge + 0.5):
                list_clip = (20, edge, 400, 300)
                footer_line = ("shape", (21.0, line, 398.0, 1.0), ui_tokens.HIGHLIGHT, 0, (0, 0, 440, 600))
                self.assertEqual(qa_plus_menu.invisible(detail_glyph(tx, ty, list_clip) + [footer_line], ground), [],
                                 (edge, line))
        list_clip = (20, 226, 400, 300)
        footer_line = ("shape", (21.0, 226.0, 398.0, 1.0), ui_tokens.HIGHLIGHT, 0, (0, 0, 440, 600))
        # Held out. The same glyph wholly inside a list: judged and clean.
        whole = (20, 190, 400, 300)
        self.assertEqual(qa_plus_menu.invisible(detail_glyph(tx, ty, whole), ground), [])
        # A teal stroke wholly on the teal block is caught.
        hidden = ("stroke", (tx + 14, ty + 15, tx + 18, ty + 15, 1.2), ui_tokens.TEAL, 0, whole)
        self.assertEqual(len(qa_plus_menu.invisible(detail_glyph(tx, ty, whole) + [hidden], ground)), 1)
        # Near an edge but whole (review of 7b08ed4ef8e): a vertical teal stroke ending 1.2 px inside the top of a
        # search list, over an opaque teal backing, is caught; one the scissor cuts is not judged.
        clip = (0, 0, 100, 100)
        backing = ("shape", (10, 80, 20, 20), ui_tokens.TEAL, 0, clip)
        near = ("stroke", (20, 90, 20, 98.8, 2.0), ui_tokens.TEAL, 0, clip)
        self.assertEqual(len(qa_plus_menu.invisible([backing, near], ground)), 1)
        crossing = ("stroke", (20, 90, 20, 100.6, 2.0), ui_tokens.TEAL, 0, clip)
        self.assertEqual(qa_plus_menu.invisible([backing, crossing], ground), [])
        # A popup's rim drawn to its own scissor, hidden by a fill grown to the same bounds, is caught, a list's
        # footer line inside the popup or not (it is no rule at the rim's own edges).
        rim = ("shape", (0, 0, 100, 100), ui_tokens.HIGHLIGHT, 15, clip)
        fill = ("shape", (0, 0, 100, 100), ui_tokens.MUTED, 15, clip)
        inner_line = ("shape", (1, 30, 98, 1), ui_tokens.HIGHLIGHT, 0, clip)
        self.assertEqual(len(qa_plus_menu.invisible([rim, fill], ground)), 1)
        self.assertEqual(len(qa_plus_menu.invisible([rim, fill, inner_line], ground)), 1)
        # At the list's bottom: a stroke under its own footer line scrolls under it by design (not judged); one hidden
        # by any other opaque shape there (a block, not a line) is caught.
        under = ("stroke", (40, 226.5, 46, 226.5, 1.0), ui_tokens.TEAL, 0, list_clip)
        self.assertEqual(qa_plus_menu.invisible([under, footer_line], ground), [])
        block = ("shape", (38, 226, 12, 4), ui_tokens.MUTED, 0, (0, 0, 440, 600))
        self.assertEqual(len(qa_plus_menu.invisible([under, block], ground)), 1)
        # An opening painted in its backing's own opaque colour (1.0.8's Bake Maps glyph), scrolled so the footer line
        # covers only its lowest pixels, is still caught: without the line it is just as invisible.
        backing = ("shape", (40, 226, 20, 20), ui_tokens.TEAL, 0, list_clip)
        opening = ("shape", (45, 227.2, 9.6, 9.6), ui_tokens.TEAL, 0, list_clip)   # Opaque, the backing's RGB.
        thick_line = ("shape", (21.0, 226.0, 398.0, 2.0), ui_tokens.HIGHLIGHT, 0, (0, 0, 440, 600))
        found = qa_plus_menu.invisible([backing, opening, thick_line], ground)
        self.assertEqual([box for _, box, _ in found], [[45, 227.2, 9.6, 9.6]])

    def test_an_invisible_finding_says_what_hid_it(self):
        """A failed visibility check carries its evidence (the audit's JSON), so a Mac-only finding is diagnosed
        without a rerun: the item's clip, its points inside the clip, and the layers over and under them."""
        import qa_plus_menu
        from angelo_agent import ui_tokens
        ground = (0.165, 0.165, 0.165, 1)
        clip = (0, 0, 100, 100)
        stroke = ("stroke", (10, 50, 30, 2), ui_tokens.TEAL, 0.0, clip)
        cover = ("shape", (5, 45, 40, 12), ui_tokens.MUTED, 0.0, None)   # Opaque, drawn after it.
        (kind, box, colour, why), = qa_plus_menu.invisible([stroke, cover], ground, explain=True)
        self.assertEqual((kind, why["clip"]), ("stroke", [0, 0, 100, 100]))
        self.assertEqual((box, why["painted"]), ([9, 50, 32, 2], [10, 50, 30, 2]))   # Padded box; what it paints.
        self.assertTrue(why["points"])
        self.assertEqual([(layer["order"], layer["kind"], layer["box"]) for layer in why["layers"]],
                         [("after", "shape", [5, 45, 40, 12])])
        self.assertEqual(qa_plus_menu.invisible([stroke, cover], ground), [("stroke", box, colour)])   # Unchanged.

    def test_a_cut_out_seen_where_it_covers_a_shape_is_visible(self):
        # Shape Cut's glyph (2.2.0): a round bite in the tile's colour over a block's corner. Held only by the tile, it
        # was judged against the tile alone and called invisible in 27 states of the b6edc4dae33 Mac 1 audit.
        import qa_plus_menu
        from angelo_agent import chat_add_menu, ui_tokens
        ground = (0.165, 0.165, 0.165, 1)
        tile = ("shape", (0, 0, 32, 32), chat_add_menu.opening())
        block = ("shape", (6, 6, 18, 18), ui_tokens.TEAL)
        bite = ("shape", (14, 14, 14, 14), chat_add_menu.opening())
        self.assertEqual(qa_plus_menu.invisible([tile, block, bite], ground), [])
        # Held out: the same bite off the block (nothing but the tile under it) is still caught, and so is one over a
        # second shape that is itself the tile's colour; a bite wholly inside the block stays visible.
        self.assertEqual(len(qa_plus_menu.invisible([tile, block, ("shape", (25, 25, 6, 6), chat_add_menu.opening())],
                                                    ground)), 1)
        same = ("shape", (2, 2, 10, 10), chat_add_menu.opening())
        self.assertEqual(len(qa_plus_menu.invisible([tile, same, ("shape", (8, 8, 8, 8), chat_add_menu.opening())],
                                                    ground)), 2)
        self.assertEqual(qa_plus_menu.invisible([tile, block, ("shape", (10, 10, 6, 6), chat_add_menu.opening())],
                                                ground), [])

    def test_a_cut_out_whose_contrast_a_later_shape_masks_is_caught(self):
        # The review of a8e4be4adc2: a gray mask drawn over the teal block under every point of the cut-out leaves the
        # cut-out nothing to differ from (the mask itself is seen, over the block); zero alpha draws nothing; each
        # point composites its own alpha. Literal colours: the tokens follow the theme.
        import qa_plus_menu
        ground, gray, teal = (0.165, 0.165, 0.165, 1), (0.2, 0.2, 0.2, 1), (0.2, 0.7, 0.65, 1)
        tile, block = ("shape", (0, 0, 32, 32), gray), ("shape", (6, 6, 18, 18), teal)
        mask, cut = ("shape", (10, 10, 17, 17), gray), ("shape", (14, 14, 16, 16), gray)
        self.assertEqual(qa_plus_menu.invisible([tile, block, mask, cut], ground), [("shape", [14, 14, 16, 16],
                                                                                    [0.2, 0.2, 0.2, 1])])
        self.assertEqual(qa_plus_menu.invisible([tile, block, cut], ground), [])   # unmasked: seen over the block
        clear = ("shape", (14, 14, 16, 16), (0.2, 0.7, 0.65, 0.0))
        self.assertEqual(len(qa_plus_menu.invisible([tile, block, clear], ground)), 1)
        faint = ("shape", (14, 14, 16, 16), (0.2, 0.2, 0.2, 0.05))   # Over teal, too faint to differ there.
        self.assertEqual(len(qa_plus_menu.invisible([tile, block, faint], ground)), 1)

    def test_a_cut_out_is_judged_in_the_finished_frame_and_its_clip(self):
        # The review of f4a849770ff: a cut-out a later opaque shape covers is not seen, and contrast outside the
        # list's clip does not count (the recorder keeps the GPU scissor in force as each shape's clip).
        import qa_plus_menu
        ground, gray, teal = (0.165, 0.165, 0.165, 1), (0.2, 0.2, 0.2, 1), (0.2, 0.7, 0.65, 1)
        tile, block, cut = ("shape", (0, 0, 32, 32), gray), ("shape", (6, 6, 18, 18), teal), \
            ("shape", (14, 14, 16, 16), gray)
        covered = qa_plus_menu.invisible([tile, block, cut, ("shape", (6, 6, 18, 18), teal)], ground)
        self.assertIn(("shape", [14, 14, 16, 16], [0.2, 0.2, 0.2, 1]), covered)
        # Only whole items are judged (recheck 4: an icon cut at a scrolled list's edge may show nothing by design):
        # one wholly inside its clip is judged there, one its clip cuts is not.
        whole_in = ("shape", (14, 14, 16, 16), gray, 0, (0, 0, 40, 40))
        cut_seen = ("shape", (14, 14, 16, 16), teal, 0, (0, 0, 40, 40))   # Teal over teal: caught.
        self.assertEqual(qa_plus_menu.invisible([tile, block, whole_in], ground), [])
        found = qa_plus_menu.invisible([tile, ("shape", (0, 0, 32, 32), teal), cut_seen], ground)
        self.assertIn([14, 14, 16, 16], [item[1] for item in found])   # (The tile under the teal block is hidden too.)
        for clip in ((0, 20, 40, 20), (0, 25, 40, 20)):   # Cut by its scissor: not judged, seen or not.
            self.assertEqual(qa_plus_menu.invisible([tile, block, ("shape", (14, 14, 16, 16), gray, 0, clip)],
                                                    ground), [])

    def test_a_rounded_cut_out_is_judged_only_where_it_draws(self):
        # A disc's corners lie outside it: a round cut-out over a block's corner is seen only if its round part is.
        import qa_plus_menu
        ground, gray, teal = (0.165, 0.165, 0.165, 1), (0.2, 0.2, 0.2, 1), (0.2, 0.7, 0.65, 1)
        tile, block = ("shape", (0, 0, 40, 40), gray), ("shape", (0, 0, 12, 12), teal)
        # The box (10, 10, 14, 14) touches the block only at its corner, outside the 7 px round.
        self.assertEqual(len(qa_plus_menu.invisible([tile, block, ("shape", (10, 10, 14, 14), gray, 7)], ground)), 1)
        self.assertEqual(qa_plus_menu.invisible([tile, block, ("shape", (4, 4, 14, 14), gray, 7)], ground), [])

    def test_strokes_are_judged_by_the_line_they_paint(self):
        # The review of bcf643173f3: strokes were skipped as covers when their box was wider and taller than 3 px, so
        # a six-pixel teal stroke across a cut-out could fill it and both passed; and the + glyph's two crossed strokes
        # were each judged at their middle only, where the other covers it (both reported invisible in recheck 3).
        import qa_plus_menu
        ground, gray, teal = (0.165, 0.165, 0.165, 1), (0.2, 0.2, 0.2, 1), (0.2, 0.7, 0.65, 1)
        tile, block = ("shape", (0, 0, 40, 40), gray), ("shape", (6, 6, 24, 24), teal)
        cut = ("shape", (14, 15, 4.8, 4.8), gray)
        bar = ("stroke", (4, 17.4, 36, 17.4, 6), teal)   # Over the cut-out, end to end.
        found = qa_plus_menu.invisible([tile, block, cut, bar], ground)
        self.assertEqual([item[0] for item in found], ["shape"], found)   # The cut-out, never the bar.
        slanted = ("stroke", (4, 4, 36, 36, 1.5), teal)   # A diagonal line covers only its own band.
        self.assertEqual(qa_plus_menu.invisible([tile, block, cut, slanted], ground), [])
        plus = [tile, ("stroke", (9, 16, 23, 16, 1.8), teal), ("stroke", (16, 9, 16, 23, 1.8), teal)]
        self.assertEqual(qa_plus_menu.invisible(plus, ground), [])

    def test_a_one_pixel_border_is_seen_and_a_hidden_one_is_not(self):
        import qa_plus_menu
        ground, edge, fill = (0.165, 0.165, 0.165, 1), (0.23, 0.23, 0.23, 1), (0.165, 0.165, 0.165, 1)
        framed = [("shape", (0, 0, 200, 300), edge, 8), ("shape", (1, 1, 198, 298), fill, 7)]
        self.assertEqual(qa_plus_menu.invisible(framed, ground), [])
        flush = [("shape", (0, 0, 200, 300), edge, 8), ("shape", (0, 0, 200, 300), fill, 8)]   # Wholly covered.
        self.assertEqual(len(qa_plus_menu.invisible(flush, ground)), 1)

    def test_a_stroke_is_seen_only_inside_its_scissor(self):
        import qa_plus_menu
        ground, gray, teal = (0.165, 0.165, 0.165, 1), (0.2, 0.2, 0.2, 1), (0.2, 0.7, 0.65, 1)
        tile = ("shape", (0, 0, 40, 40), gray)
        # Wholly inside its scissor, a teal stroke over teal is caught and over the tile is seen; cut by its scissor
        # it is not judged (recheck 4).
        stroke = ("stroke", (20, 4, 20, 16, 2), teal, 0, (0, 0, 40, 20))
        self.assertEqual(len(qa_plus_menu.invisible([tile, ("shape", (0, 0, 40, 20), teal), stroke], ground)), 1)
        self.assertEqual(qa_plus_menu.invisible([tile, ("shape", (0, 0, 40, 10), teal), stroke], ground), [])
        cut = ("stroke", (20, 10, 20, 30, 2), teal, 0, (0, 0, 40, 20))
        self.assertEqual(qa_plus_menu.invisible([tile, ("shape", (0, 0, 40, 20), teal), cut], ground), [])

    def test_text_past_the_popups_sides_is_caught(self):
        import qa_plus_menu
        records = [("Angelo Link zu einem Unreal-Engine-Projekt hinzufügen", (70, 300, 400, 14), None)]
        self.assertEqual(len(qa_plus_menu.overflowing(self.view(), records)), 1)
        self.assertEqual(qa_plus_menu.overflowing(self.view(), [("Web-Export", (70, 300, 80, 14), None)]), [])

    def test_a_row_over_a_pinned_toggle_is_caught(self):
        import qa_plus_menu
        row = ("Head – Generic Topology", (70, 575, 160, 14))   # Across the list's top into the page's header.
        self.assertEqual(len(qa_plus_menu.crossings(self.view(), [row + (None,)])), 1)
        self.assertEqual(qa_plus_menu.crossings(self.view(), [("Match the size of Cube", (68, 590, 160, 13), None)]), [])


class TwoLinesTests(unittest.TestCase):
    def width(self, text):
        return measure(text, layout.TITLE)

    def test_one_line_when_it_fits_else_balanced_whole_words(self):
        self.assertEqual(text_layout.two_lines("Web export", self.width, 200), ["Web export"])
        self.assertEqual(text_layout.two_lines("Live-Link zur Game-Engine", self.width, 110),
                         ["Live-Link zur", "Game-Engine"])

    def test_two_texts_join_in_reading_order(self):
        first, second = rtl_text.to_visual("تدفقات"), rtl_text.to_visual("التوليد")
        self.assertEqual(rtl_text.to_logical(layout.joined(first, second)), "تدفقات · التوليد")
        self.assertEqual(layout.joined("Video", "A clip"), "Video · A clip")

    def test_arabic_breaks_in_reading_order(self):
        title = "تدفقات التوليد"   # "Generation Flows": the first word belongs on the top line.
        lines = text_layout.two_lines(rtl_text.to_visual(title), self.width, self.width(rtl_text.to_visual(title)) * 0.7)
        self.assertEqual([rtl_text.to_logical(line) for line in lines], ["تدفقات", "التوليد"])

    def test_no_break_fits_is_none_never_a_cut_word(self):
        self.assertIsNone(text_layout.two_lines("Live-webbläsarförhandsvisning", self.width, 100))

    def test_japanese_breaks_at_its_marks_and_never_before_a_long_vowel(self):
        marked = "ライブ​ブラウザー​プレビュー"
        lines = text_layout.two_lines(marked, self.width, 110)
        self.assertEqual([line.replace("​", "") for line in lines], ["ライブブラウザー", "プレビュー"])
        unmarked = text_layout.two_lines("ライブブラウザープレビュー", self.width, 120)
        self.assertFalse(any(line[0] in "ーァィゥェォッャュョ" for line in unmarked), unmarked)


class StepTests(unittest.TestCase):
    """qa_plus_menu.step, the GUI suites' person walking to a feature: a group tile outside what the top level draws (a
    short window's chat, where the top level scrolls) is wheeled to, down or back up, then opened, and a tile the
    list never reaches is reported missing (native-autorig and native-fbx GUI proofs, 2026-11-27)."""

    def view(self, tiles, drawn, scroll, max_scroll=180):
        """The top level listing ``tiles`` (its rows) and drawing those in ``drawn``."""
        rows = [{"kind": "group", "action": "popup_add_group", "value": group} for group in tiles]
        hits = [((20, 400 - 60 * i, 120, 48), "popup_add_group", group) for i, group in enumerate(drawn)]
        return {"popover": {"kind": "add", "page": None, "rows": rows, "scroll": scroll,
                            "layout": {"rect": (12, 120, 420, 340), "max_scroll": max_scroll}},
                "popup_hits": hits}

    def step(self, view):
        import qa_plus_menu
        return qa_plus_menu.step(view, "popup_add_open", "rig_auto", group="rig", now=100.0)

    def setUp(self):
        import qa_plus_menu
        qa_plus_menu._sent.clear()

    def test_a_group_tile_below_the_fold_is_wheeled_down_to_then_opened(self):
        tiles = ["model", "texture", "rig"]
        self.assertEqual(self.step(self.view(tiles, ["model", "texture"], 0)), ("scroll", (12, 120, 420, 340)))
        self.assertEqual(self.step(self.view(tiles, ["texture", "rig"], 90)), ("open", (20, 340, 120, 48)))

    def test_a_group_tile_above_the_fold_is_wheeled_back_up_to(self):
        tiles = ["rig", "model", "texture"]
        self.assertEqual(self.step(self.view(tiles, ["model", "texture"], 90)), ("scroll_up", (12, 120, 420, 340)))

    def test_a_tile_the_list_never_reaches_is_missing(self):
        self.assertEqual(self.step(self.view(["model", "texture"], ["model", "texture"], 180)), ("missing", None))


if __name__ == "__main__":
    unittest.main()
