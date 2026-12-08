# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The + menu's top level fits small windows and large interface scales without scrolling (``chat_add_layout.fit``).
No Blender.

2.2.0 issue this pins: in Director at a 1024 x 700 window the top level scrolled and the Model tile sat below the
fold (native-pixel-art), against the launcher's promise that every feature is in view; each native feature adding a
row made it worse, and at a large interface scale the popup ran past the chat's edges. The class: a fixed grid laid
out for the common laptops and nothing for less room. Covered, with every feature the add-on's modules register, their
real translations and the canvas's font advances (``test_native_chat_add_layout``'s model):

* at a 1024 x 700, a 1280 x 800 and a 1440 x 900 window, at the interface scales in ``MATRIX``, in all 21 languages:
  nothing scrolls, the popup is inside the chat, and every top-level feature is reachable from a control wholly in
  view: its own tile, button or link, or the tile of its collapsed section (or the More link) whose page lists it;
* at the common laptops (1440 x 900, 1280 x 800, also on a 100-dpi display) nothing collapses: one click each (on a
  100-dpi display at 1280 x 800 the rows are dense: the release line's grid was 8 to 26 units short there);
* ``fit`` makes rows dense first, then folds the footer, then collapses the section of the most tiles, and only as
  much as it takes;
* the popup is never wider than its chat, at any width;
* a collapsed section's page lists its tiles, More lists the footer's links, and Back from a group opened on a
  section's page returns to that page.

The promise (coordinator ruling, 2026-11-27): no scrolling at 1024 x 700 up to scale 1.25, and at 1280 x 800 and
1440 x 900 up to 1.5. Below that room (1.5 and 2 at 1024 x 700, 2 at the others: a 512 x 350 screen at 2) the
menu never covers the composer; there, in English, German and Arabic, its describing strip goes, it stays inside the
chat with nothing cut and a row of tiles in view, and its list fits or shows a fold cue (a badge with a chevron on the
edge with more beyond; at 1024 x 700 and 2 it scrolls).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest

import test_native_chat_add_layout as base   # The fonts' advances, the catalogues, the registered features.
from angelo_agent import chat_add_draw as draw, chat_add_layout as layout, chat_add_nav as nav  # noqa: E402
from angelo_agent import chat_destinations as cd  # noqa: E402

# A window's chat in Director (``SCREENS``' model: the chat takes 502/1440 of the width, 55 points of rows sit above and
# below it, the composer's top is 126 up). The rows above and below grow with the interface scale; the canvas's units
# are the window's points over it.
SHARE, REST, BOTTOM = 502 / 1440, 55, 126
WINDOWS = {"1024x700": (1024, 700), "1280x800": (1280, 775), "1440x900": (1440, 875)}
MATRIX = {"1024x700": (1.0, 1.25), "1280x800": (1.0, 1.25, 1.5), "1440x900": (1.0, 1.25, 1.5)}


class Recorder:
    """A view that records what the fold cue draws: shapes' rects, and each stroke's bounding box."""
    def __init__(self):
        self.shapes, self.strokes = [], []

    def shape(self, x, y, w, h, *_):
        self.shapes.append((x, y, w, h))

    def stroke(self, x1, y1, x2, y2, *_):
        self.strokes.append((min(x1, x2), min(y1, y2), abs(x2 - x1), abs(y2 - y1)))


def chat(window, scale):
    width, height = WINDOWS[window]
    return int(width * SHARE / scale), int((height - REST * scale) / scale), BOTTOM


def collapser(translate):
    """``chat_add_draw.collapsed_tile`` with its title in the language laid out (it translates with Blender's
    catalogue at draw time)."""
    def collapse(section, members):
        tile = draw.collapsed_tile(section, members)
        tile["title"] = translate(cd.MORE if section is None else section)
        return tile
    return collapse


def fitted(translate, width, height, bottom, worker=False):
    shown = [dict(item, section_id=entry["section"])   # The section's own name: a collapsed section's page id.
             for item, entry in zip(base.items(translate, worker), cd.entries(worker))]
    return layout.fit(shown, base.measure, base.wrap, width, height, bottom, collapser(translate),
                      search_label=translate(nav.SEARCH), search_short=translate(nav.SEARCH_SHORT))


def title_room(cell, item, geometry):
    """The room a tile's title has: its width less the picture's column (none in a bare menu) and its end."""
    return cell["rect"][2] - geometry["title_x"] - layout._end(item["kind"] == "group", geometry["title_x"])


def reachable(placed, geometry):
    """Feature id -> whether a control wholly in view reaches it (its own, or the collapsed tile holding it)."""
    found = {placed[cell["index"]]["feature"]: layout.in_view(cell["rect"], geometry["list_rect"])
             for cell in geometry["cells"]}
    found.update({placed[i]["feature"]: layout.in_view(rect, geometry["rect"])
                  for i, rect in geometry["attach"] + geometry["links"]})
    for item in placed:
        for member in item.get("members", ()):
            found[member] = found.get(item["feature"], False)
    return found


class FitTests(base.Registered):
    def test_every_feature_is_reachable_without_scrolling_at_small_windows_and_large_scales(self):
        self.assertEqual(len(base.LANGUAGE_CODES), 21)
        for code in base.LANGUAGE_CODES:
            translate = base.translator(code)
            for window, scales in MATRIX.items():
                for scale in scales:
                    width, height, bottom = chat(window, scale)
                    placed, geometry = fitted(translate, width, height, bottom)
                    found = reachable(placed, geometry)
                    x, y, w, h = geometry["rect"]
                    with self.subTest(language=code, window=window, scale=scale):
                        self.assertTrue(geometry["fits"], "collapsed %s" % geometry["collapsed"])
                        self.assertEqual(geometry["max_scroll"], 0, "the top level never scrolls")
                        self.assertGreaterEqual(x, 0)
                        self.assertLessEqual(x + w, width + 0.5, "inside the chat's width")
                        self.assertLessEqual(y + h, height - layout.TOP_MARGIN + 0.5, "inside the chat's height")
                        off = sorted(feature for feature in base.top_level() if not found.get(feature))
                        self.assertEqual(off, [], "below the fold or missing")
                        grid = [item.get("collapsed", False) for item in placed
                                if item.get("placement", "grid") == "grid"]
                        self.assertEqual(grid, sorted(grid, reverse=True), "collapsed tiles first, then headed ones")
                        for cell in geometry["cells"]:
                            item = placed[cell["index"]]
                            room = title_room(cell, item, geometry)
                            self.assertEqual(base.reading(cell["lines"]), base.reading([item["title"]]), item["feature"])
                            for line in cell["lines"]:
                                self.assertLessEqual(base.measure(line, layout.TITLE), room + 0.5, line)

    def test_the_search_field_always_has_room_for_a_placeholder(self):
        """2.2.0: at 1024 x 700 and 1.25 the Arabic field kept its 60-unit least width, too narrow for any placeholder,
        and showed an empty box; German showed Blender's "Suchbereich" (a search area) for Angelo's short "Search",
        which now carries Angelo's message context."""
        self.assertEqual(base.translator("de")(nav.SEARCH_SHORT), "Suche")
        for code in base.LANGUAGE_CODES:
            translate = base.translator(code)
            short = base.measure(translate(nav.SEARCH_SHORT), layout.SEARCH_SIZE)
            for window, scales in MATRIX.items():
                for scale in scales + (2.0,):
                    width, height, bottom = chat(window, scale)
                    _, geometry = fitted(translate, width, height, bottom)
                    with self.subTest(language=code, window=window, scale=scale):
                        self.assertLessEqual(short, geometry["search"][2] - layout.SEARCH_PAD + 0.5)

    def test_a_collapsed_tile_alone_on_its_row_spans_it(self):
        """2.2.0: at 1024 x 700 the lone collapsed Create tile left half its row empty; alone, it takes the row and
        lists what it holds (``chat_add_draw.contents``)."""
        lone = 0
        for code in base.LANGUAGE_CODES:
            translate = base.translator(code)
            for window, scales in MATRIX.items():
                for scale in scales + (2.0,):
                    width, height, bottom = chat(window, scale)
                    placed, geometry = fitted(translate, width, height, bottom)
                    full = geometry["rect"][2] - 2 * layout.PAD
                    rows = {}
                    for cell in geometry["cells"]:
                        rows.setdefault(round(cell["rect"][1], 1), []).append(cell)
                    for cells in rows.values():
                        if len(cells) == 1 and placed[cells[0]["index"]].get("collapsed"):
                            lone += 1
                            with self.subTest(language=code, window=window, scale=scale):
                                self.assertTrue(cells[0]["spans"])
                                self.assertAlmostEqual(cells[0]["rect"][2], full, delta=0.5)
        self.assertGreater(lone, 0, "the matrix has a lone collapsed tile (1024 x 700's Create)")

    def test_a_spanning_collapsed_tile_lists_its_tiles_whole(self):
        titles = ("Media Studio", "Photo to 3D model…", "Angelo Library")
        measure = lambda text: 7 * len(text)   # noqa: E731
        self.assertEqual(draw.contents(titles, measure, 1000), "Media Studio · Photo to 3D model… · Angelo Library")
        self.assertEqual(draw.contents(titles, measure, 7 * len("Media Studio · Photo to 3D model… · +1")),
                         "Media Studio · Photo to 3D model… · +1")
        self.assertEqual(draw.contents(titles, measure, 7 * len("Media Studio · +2")), "Media Studio · +2",
                         "how many are left out, never an ellipsis (qa reads one as a cut title)")
        self.assertEqual(draw.contents(titles, measure, 20), "", "never a cut title")

    def test_the_common_laptops_keep_the_full_grid(self):
        for code in base.LANGUAGE_CODES:
            translate = base.translator(code)
            for screen, (width, height, bottom) in base.SCREENS.items():
                for scale in (1.0, base.DPI_100):
                    _, geometry = fitted(translate, width / scale, height / scale, bottom)
                    with self.subTest(language=code, screen=screen, scale=round(scale, 4)):
                        self.assertEqual(geometry["collapsed"], [], "every feature one click at a common laptop")
                        if scale == 1.0:
                            self.assertFalse(geometry["dense"], "the full grid as designed at scale 1")

    def test_fit_goes_dense_then_folds_the_footer_then_the_largest_section_and_only_as_much_as_it_takes(self):
        english = base.translator(base.ENGLISH)
        width, height, bottom = chat("1024x700", 1.0)
        _, geometry = fitted(english, width, height, bottom)
        self.assertTrue(geometry["dense"], "dense rows before anything collapses")
        self.assertEqual(geometry["collapsed"][:1], [None], "the footer's links fold first")
        sizes = {}
        for entry in cd.entries():
            if entry.get("placement", "grid") == "grid":
                sizes[entry["section"]] = sizes.get(entry["section"], 0) + 1
        self.assertEqual(geometry["collapsed"][1], max(sizes, key=sizes.get), "the section of the most tiles next")
        self.assertLess(len(geometry["collapsed"]), 1 + len(sizes), "not every section: only as much as it takes")
        for dropped in range(1, len(geometry["collapsed"])):   # One step fewer did not fit.
            fewer = geometry["collapsed"][:dropped]
            items = [dict(entry, section_id=entry["section"]) for entry in base.items(english)]
            collapse = collapser(english)
            for name in fewer:
                members = [item for item in items if (item.get("placement") == "footer" if name is None else
                                                      item.get("placement", "grid") == "grid"
                                                      and item["section_id"] == name)]
                first = items.index(members[0])
                items = [item for item in items if item not in members]
                items.insert(first, collapse(name, members))
                items = layout._collapsed_first(items)
            self.assertFalse(layout.place(items, base.measure, base.wrap, width, height, bottom,
                                          search_label="Search Angelo", dense=True)["fits"], fewer)
        self.assertFalse(layout.place([dict(entry, section_id=entry["section"]) for entry in base.items(english)],
                                      base.measure, base.wrap, width, height, bottom, search_label="Search Angelo",
                                      dense=True)["fits"], "dense alone does not fit here")

    def test_the_popup_is_never_wider_than_its_chat(self):
        for width in range(20, 900, 7):
            for snug, margin in ((False, layout.MARGIN), (True, layout.SNUG)):
                if width <= 2 * margin + 1:   # No room for any menu: a chat narrower than its margins.
                    continue
                with self.subTest(width=width, snug=snug):
                    self.assertLessEqual(margin + layout.popup_width(width, snug), width - margin + 0.5)

    def test_beyond_the_promise_nothing_is_cut_and_the_fold_cue_shows(self):
        beyond = [("1024x700", 1.5), ("1024x700", 2.0), ("1280x800", 2.0), ("1440x900", 2.0)]
        for code in (base.ENGLISH, "de", "ar"):
            translate = base.translator(code)
            for window, scale in beyond:
                width, height, bottom = chat(window, scale)
                placed, geometry = fitted(translate, width, height, bottom)
                x, y, w, h = geometry["rect"]
                found = reachable(placed, geometry)
                with self.subTest(language=code, window=window, scale=scale):
                    self.assertGreaterEqual(x, 0)
                    self.assertLessEqual(x + w, width + 0.5, "inside the chat's width")
                    top = layout.SNUG if geometry["covers_composer"] else layout.TOP_MARGIN
                    self.assertLessEqual(y + h, height - top + 0.5, "inside the chat's height")
                    tallest = max(cell["rect"][3] for cell in geometry["cells"])
                    self.assertGreaterEqual(geometry["list_rect"][3], tallest - 0.5, "a whole row of tiles shows")
                    self.assertTrue(all(feature in found for feature in base.top_level()), "every feature has a control")
                    for cell in geometry["cells"]:
                        item = placed[cell["index"]]
                        room = title_room(cell, item, geometry)
                        self.assertEqual(base.reading(cell["lines"]), base.reading([item["title"]]), item["feature"])
                        for line in cell["lines"]:
                            self.assertLessEqual(base.measure(line, layout.TITLE), room + 0.5, line)
                    area, most = geometry["list_rect"], geometry["max_scroll"]
                    if (window, scale) == ("1024x700", 2.0):   # The smallest room: it scrolls (the cue shows), or it
                        # covers the composer and shows everything (uiux CW-9: one row above the composer was too few).
                        self.assertTrue(most > 0 or geometry["covers_composer"], "it scrolls or covers the composer")
                    if not most:   # It fits without its describing strip: nothing to cue.
                        self.assertFalse(geometry["strip_shown"])
                        self.assertEqual(layout.fold_cue(area, 0, most), {"above": None, "below": None})
                        continue
                    top = layout.fold_cue(area, 0, most)
                    self.assertIsNone(top["above"])
                    band = (area[0], area[1] - layout.CUE_BAND, area[2], layout.CUE_BAND)   # Kept free of rows.
                    self.assertTrue(top["below"] and layout.in_view(top["below"], band), "a cue under the fold")
                    self.assertLessEqual(band[1] + band[3], area[1] + 0.5, "rows draw clipped to the list, not the band")
                    self.assertGreaterEqual(band[1], geometry["footer_top"] - 0.5, "the band is above the footer")
                    bar = [rect for _, rect in geometry["attach"]] + [geometry["search"]]
                    self.assertTrue(all(layout.in_view(rect, geometry["rect"]) for rect in bar), "the bar is whole")
                    end = layout.fold_cue(area, most, most)
                    self.assertIsNone(end["below"])
                    self.assertTrue(end["above"] and layout.in_view(end["above"], band), "a cue for rows above, too")
                    middle = layout.fold_cue(area, most / 2, most)   # Both, side by side, in the band.
                    self.assertTrue(middle["above"] and middle["below"] and middle["above"][0] < middle["below"][0])
                    drawn = Recorder()
                    from angelo_agent import chat_add_menu
                    chat_add_menu.draw_scrollbar(drawn, {"layout": {"max_scroll": most}, "scroll": 0}, area)
                    cue = top["below"]
                    self.assertEqual(len([s for s in drawn.strokes if layout.in_view(s, cue)]), 2, "its chevron")
                    self.assertIn(tuple(cue), [tuple(s) for s in drawn.shapes], "its badge")

    def test_within_the_promise_no_cue_is_drawn(self):
        width, height, bottom = chat("1024x700", 1.0)
        _, geometry = fitted(base.translator(base.ENGLISH), width, height, bottom)
        self.assertEqual(layout.fold_cue(geometry["list_rect"], 0, geometry["max_scroll"]),
                         {"above": None, "below": None})


class PageTests(base.Registered):
    def test_a_collapsed_sections_page_lists_its_tiles_and_more_lists_the_footer(self):
        entries = cd.entries()
        for section in {entry["section"] for entry in entries if entry.get("placement", "grid") == "grid"}:
            page = cd.section_page(section)
            expected = [entry["feature"] for entry in entries
                        if entry.get("placement", "grid") == "grid" and entry["section"] == section]
            with self.subTest(section=section):
                self.assertEqual([row["feature"] for row in cd.group_rows(page)], expected)
                self.assertEqual(cd.page_title(page), section)
        self.assertEqual([row["feature"] for row in cd.group_rows(cd.MORE_PAGE)],
                         [entry["feature"] for entry in entries if entry.get("placement") == "footer"])
        self.assertEqual(cd.page_title(cd.MORE_PAGE), cd.MORE_TITLE)
        bar = [entry["feature"] for entry in entries if entry.get("placement") == "bar"]   # The bar as one tile.
        self.assertEqual([row["feature"] for row in cd.group_rows(cd.section_page(cd.ATTACH))], bar)
        self.assertEqual(cd.page_title("flows"), cd.feature("flows").title)

    def test_a_collapsed_tile_opens_its_page_and_says_what_it_holds(self):
        members = [entry for entry in cd.entries() if entry["section"] == cd.CREATE]
        tile = draw.collapsed_tile(cd.CREATE, members)
        self.assertEqual((tile["kind"], tile["action"], tile["value"]), ("group", "popup_add_group",
                                                                         cd.section_page(cd.CREATE)))
        self.assertEqual(tile["members"], tuple(entry["feature"] for entry in members))
        self.assertIn(str(len(members)), tile["why"])
        titled = draw.collapsed_tile(cd.CREATE, [dict(entry, title="T%d" % n) for n, entry in enumerate(members)])
        self.assertEqual(titled["member_titles"], tuple("T%d" % n for n in range(len(members))))
        more = draw.collapsed_tile(None, [entry for entry in cd.entries() if entry.get("placement") == "footer"])
        self.assertEqual((more["placement"], more["value"]), ("footer", cd.MORE_PAGE))

    def test_back_from_a_group_opened_on_a_sections_page_returns_to_that_page(self):
        popup = {}
        nav.open_page(popup, cd.section_page(cd.CREATE))
        nav.open_page(popup, "flows")
        nav.back(popup)
        self.assertEqual(popup["page"], cd.section_page(cd.CREATE))
        nav.back(popup)
        self.assertIsNone(popup["page"])
        nav.open_page(popup, "flows")   # Opened from the top level: Back goes to the top level.
        nav.back(popup)
        self.assertIsNone(popup["page"])
        nav.open_page(popup, "flows")   # One group's page replacing another's leaves no trail.
        nav.open_page(popup, "base_mesh")
        nav.back(popup)
        self.assertIsNone(popup["page"])


if __name__ == "__main__":
    unittest.main()
