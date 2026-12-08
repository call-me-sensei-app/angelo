# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cards at the person's interface scale (card_kit_fit; 2.2.0 UI/UX audit FR-2 / PE-11): a card is laid out at the
interface scale, shrinks to fit its view only down to a share of it (at 4x cards used to shrink to about 1x), shrinks
as far as needed to fit the view's width, and when still too tall scrolls below its heading, title and x in view.

No Blender here: the notice cards' fake view measures text at a fixed width per character."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_kit as kit, card_kit_fit, card_kit_header as header, update_card  # noqa: E402
from test_native_notice_cards import VIEW  # noqa: E402

TEXT = "Every setting is on the modifier in the Properties editor, and the agent can change them too."


def layout(region, scale, lines=4, ui=None):
    """A corner card like Angelo's object cards: a heading with an x, ``lines`` paragraphs, a row of buttons."""
    ui = ui or kit.UiState()

    def plan(size):
        b = kit.Builder(VIEW, size, 380 * size, ui)
        header.close_button(b, "close")
        b.heading("Flesh", 17, width=b.inner - 40 * size)
        for _ in range(lines):
            b.paragraph(TEXT, 13.5)
        b.buttons([("remove", None, "Remove", "destructive", True), ("done", None, "Done", "primary", True)])
        return update_card.corner_plan(b, region[0], region[1])
    return kit.fit(plan, region[0], region[1], scale)


def control(plan, action):
    return next((rect for rect, name, _ in plan.hits if name == action), None)


class InterfaceScaleTests(unittest.TestCase):
    def assert_inside(self, plan, region):
        x, y, w, h = plan.card
        self.assertGreaterEqual(x, 0, plan.card)
        self.assertLessEqual(x + w, region[0] + 1e-6, plan.card)
        self.assertGreaterEqual(y, 0, plan.card)
        self.assertLessEqual(y + h, region[1] + 1e-6, plan.card)

    def test_a_card_that_fits_is_laid_out_at_the_interface_scale(self):
        for scale in (1.0, 2.0):
            with self.subTest(scale=scale):
                plan = layout((1920, 1080), scale)
                self.assertEqual((plan.scale, plan.full_height, plan.scroll), (scale, 0.0, {}))

    def test_a_card_taller_than_its_view_scrolls_at_the_interface_scale(self):
        """Never smaller than the menus around it (UI/UX audit FR-12: at 1024 x 700 a list shrunk to 60% read at 9 px):
        it keeps the scale and scrolls below its title."""
        plan = layout((1000, 330), 1.0)
        self.assertEqual(plan.scale, 1.0)
        self.assertIn("card", plan.scroll)
        self.assert_inside(plan, (1000, 330))

    def test_a_large_interface_scale_never_shrinks_below_its_share(self):
        """At 2x and 4x in a short view the card keeps the interface scale (the audit's 4x card was ~1x) and scrolls
        below its heading; the title's x and every control stay reachable."""
        for region, scale in (((1920, 700), 2.0), ((2400, 900), 4.0)):
            with self.subTest(region=region, scale=scale):
                plan = layout(region, scale, lines=8)
                self.assertGreaterEqual(plan.scale, card_kit_fit.FLOOR * scale - 1e-6)
                self.assert_inside(plan, region)
                self.assertIn("card", plan.scroll)
                self.assertGreater(plan.full_height, plan.card[3])
                close = control(plan, "close")
                self.assertIsNotNone(close, "the x scrolled away")
                self.assertGreater(close[1], plan.scroll["card"]["rect"][1] + plan.scroll["card"]["rect"][3] - 1)

    def test_a_view_too_short_for_the_title_and_a_row_scrolls_all_of_it(self):
        """Never smaller (FR-12): when the title and a row's window cannot both stay in view, the whole card
        scrolls, its title too, instead of running past the view's bottom."""
        region, scale = (1000, 190), 2.0
        plan = layout(region, scale, lines=8)
        self.assertEqual(plan.scale, scale)
        self.assert_inside(plan, region)
        self.assertTrue(plan.scroll["card"]["whole"])
        tall = layout((1000, 700), scale, lines=8)
        self.assertFalse(tall.scroll["card"]["whole"], "with room, the title stays in view")

    def test_scrolling_reaches_the_buttons(self):
        """The card's action row is a footer under the scroll window (kit-wide decision from light-sky's finding:
        Apply/Done/Place started below the window in a short view): Done and Remove are whole and in reach before
        any scroll and at its end, on the Tab order, and only the body between the heading and them scrolls."""
        region, scale = (1920, 700), 2.0
        full = 36 * scale   # A button's height (Builder.buttons).
        first = layout(region, scale, lines=8)
        window = first.scroll["card"]["rect"]
        ui = kit.UiState(scroll={"card": first.scroll["card"]["content"]})
        last = layout(region, scale, lines=8, ui=ui)
        for plan in (first, last):
            for action in ("done", "remove"):
                rect = control(plan, action)
                self.assertIsNotNone(rect, action)
                self.assertAlmostEqual(rect[3], full, delta=1, msg="%s whole" % action)
                self.assertLessEqual(rect[1] + rect[3], window[1] + 1e-6, "%s under the window" % action)
                self.assertGreaterEqual(rect[1], plan.card[1] - 1e-6, "%s inside the card" % action)
            self.assertEqual(control(first, "done"), control(last, "done"), "the footer never scrolls")
            self.assertIsNotNone(control(plan, "close"), "the x stays in view while scrolling")
            self.assertEqual(plan.focus_order[-2:], [("remove", None), ("done", None)])
        self.assert_inside(first, region)

    def test_a_view_too_short_for_heading_footer_and_a_row_scrolls_the_actions_at_the_end(self):
        """When the heading, the footer and a row's window cannot all stay in view, the whole card scrolls with its
        actions at its end (as before the footer): reachable by scrolling, whole at the end."""
        region, scale = (1000, 260), 2.0   # Room for a whole button in the window, not for heading + footer too.
        first = layout(region, scale, lines=8)
        self.assertTrue(first.scroll["card"].get("whole"), first.scroll)
        self.assertGreaterEqual(first.scroll["card"]["rect"][3], 36 * scale)
        cut = control(first, "done")
        self.assertTrue(cut is None or cut[3] < 36 * scale - 1, "Done starts below the window")
        ui = kit.UiState(scroll={"card": first.scroll["card"]["content"]})
        done = control(layout(region, scale, lines=8, ui=ui), "done")
        self.assertIsNotNone(done)
        self.assertAlmostEqual(done[3], 36 * scale, delta=1)

    def test_only_the_last_buttons_call_is_a_footer(self):
        """A card that ends in something else, or whose last row of buttons is followed by more, keeps the old rule."""
        b = kit.Builder(VIEW, 2.0, 760, kit.UiState())
        b.heading("Flesh", 17)
        for _ in range(10):
            b.paragraph(TEXT, 13.5)
        b.buttons([("done", None, "Done", "primary", True)])
        self.assertIsNotNone(card_kit_fit._footer_top(b, kit._TOP, b.header_bottom))
        b.paragraph(TEXT, 13.5)
        self.assertIsNone(card_kit_fit._footer_top(b, kit._TOP, b.header_bottom))
        self.assertTrue(card_kit_fit.auto_scroll(b, kit._TOP, 400))
        self.assertEqual(b.section["items_end"], len(b.items), "the whole tail scrolls, the buttons too")

    def test_a_card_is_placed_by_its_full_height_not_its_limited_section(self):
        """A card that limits its own section is placed where it would fit whole (card_kit_section.natural_height), so
        it is not dropped into a slot only as tall as its limited window."""
        from angelo_agent import card_kit_section
        b = kit.Builder(VIEW, 2.0, 760, kit.UiState())
        b.heading("Flesh", 17)
        b.scroll_begin("list")
        for _ in range(10):
            b.paragraph(TEXT, 13.5)
        b.scroll_end()
        full = b.height()
        b.limit(300)
        self.assertLess(b.height(), full)
        self.assertAlmostEqual(card_kit_section.natural_height(b), full, delta=0.5)

    def test_a_card_limiting_its_own_section_keeps_it_under_headers_and_over_covers(self):
        """1024 x 700 with the headers drawn over the view's top and a cover (Adjust Last Operation) under the card's
        column: a card that limited its own list to its whole view (the Bake card's maps) keeps that list, narrowed
        to the room Builder.place found, and its Bake button stays whole in the view, under the headers and clear of
        the cover (the bake review: the section was dropped and Bake fell below the fold)."""
        region, cover, head = (1024, 700), (560.0, 0.0, 464.0, 170.0), 60.0
        for scale in (1.0, 1.5):
            with self.subTest(scale=scale):
                ui = kit.UiState(view_w=float(region[0]), top_inset=head, covers=(cover,))
                b = kit.Builder(VIEW, scale, 380 * scale, ui)
                b.heading("Bake Maps", 17, width=b.inner - 40 * scale)
                b.scroll_begin("maps")
                for _ in range(14):
                    b.paragraph(TEXT, 13.5)
                b.scroll_end()
                b.limit(region[1] - 40 * scale)   # What the card can know: its view, not the headers or covers.
                b.buttons([("close", None, "Cancel", "secondary", True), ("bake", None, "Bake", "primary", True)])
                header.close_button(b, "close")
                plan = update_card.corner_plan(b, *region)
                self.assertIn("maps", plan.scroll, "the card's own list is kept")
                self.assertNotIn("card", plan.scroll)
                bake = control(plan, "bake")
                self.assertIsNotNone(bake, "Bake in reach")
                self.assertAlmostEqual(bake[3], 36 * scale, delta=1, msg="Bake whole")
                x, y, w, h = plan.card
                self.assertLessEqual(y + h, region[1] - head + 1e-6, "under the headers")
                overlaps = x < cover[0] + cover[2] and x + w > cover[0] and y < cover[1] + cover[3]
                self.assertFalse(overlaps, (plan.card, cover))

    def test_a_header_icon_taller_than_the_title_stays_out_of_the_scrolled_body(self):
        """An icon beside a one-line title (Sky, Lights, the update card) is pinned whole with the header: the scroll
        window starts below its end, at 4x and in a 1024 x 700 view (light-sky review: the body ran over the icon)."""
        pinned = []
        for region, scale in (((1024, 700), 1.5), ((2400, 900), 4.0), ((1024, 700), 4.0)):
            with self.subTest(region=region, scale=scale):
                ui = kit.UiState(view_w=float(region[0]))

                def plan(size):
                    b = kit.Builder(VIEW, size, 380 * size, ui)
                    b.icon("sky", b.pad, b.pad, 44)
                    b.paragraph("Sky", 15, x=b.pad + 56 * size, width=b.inner - 96 * size)
                    b.y = max(b.y, b.pad + 44 * size) + 10 * size
                    for _ in range(10):
                        b.paragraph(TEXT, 13.5)
                    b.buttons([("done", None, "Done", "primary", True)])
                    header.close_button(b, "close")
                    return update_card.corner_plan(b, *region)
                laid = kit.fit(plan, region[0], region[1], scale)
                self.assertIn("card", laid.scroll)
                window = laid.scroll["card"]["rect"]
                icon = next(op[2] for op in laid.ops if op[0] == "icon" and op[1] == "sky")
                if not laid.scroll["card"].get("whole"):   # Too short for a pinned header: all of it scrolls.
                    pinned.append(region)
                    self.assertLessEqual(window[1] + window[3], icon[1] + 0.5, (window, icon))
        self.assertTrue(pinned, "at least one case scrolls below a pinned header")

    def test_a_pinned_hit_ends_where_the_scroll_window_starts(self):
        """A title bar's drag handle reaching below where the window starts (its whole heading scrolls in a short view,
        or it reaches a few pixels past the header) is cut there: no pinned press lands on a scrolled control
        (light-sky merge, the Sky card at 2x beside a side strip: its handle ran 150 px over the window)."""
        for room in (400, 120):   # Below the header, then everything below the padding.
            with self.subTest(room=room):
                b = kit.Builder(VIEW, 2.0, 760, kit.UiState())
                b.heading("Flesh", 17)
                header.title_handle(b, "move", b.y + 60 * b.s)   # Taller than the header.
                for _ in range(10):
                    b.paragraph(TEXT, 13.5)
                self.assertTrue(card_kit_fit.auto_scroll(b, kit._TOP, room))
                top = b.section["top"]
                pinned = b.hits[:b.section["hits"]]
                self.assertTrue(any(hit[4] == "move" for hit in pinned))
                self.assertTrue(all(hit[1] + hit[3] <= top + 1e-6 for hit in pinned), (top, pinned))

    def test_a_header_button_the_window_would_cross_stays_whole_and_clickable(self):
        """Review of d8fad66c626, SHOULD-5: in the fallback that scrolls everything below the card's padding, the x and
        the chevron (drawn whole, from 12 to 40 px down) cross the window's top; their hits were cut to its first
        pixels. A pinned control keeps its whole hit, where it is drawn; only the drag handle, which draws nothing, is
        cut. Held out: 3x."""
        crossed = 0
        for scale, room in ((2.0, 120), (3.0, 150)):
            with self.subTest(scale=scale):
                b = kit.Builder(VIEW, scale, 760, kit.UiState())
                header.title_handle(b, "move", 60 * b.s)
                header.collapse_button(b, "collapse", False)
                header.close_button(b, "close")
                b.y = max(b.y, 44 * b.s)
                b.heading("Lamps", 17)
                for _ in range(10):
                    b.paragraph(TEXT, 13.5)
                self.assertTrue(card_kit_fit.auto_scroll(b, kit._TOP, room))
                top, pinned = b.section["top"], b.hits[:b.section["hits"]]
                for action in ("collapse", "close"):
                    hit = next(hit for hit in pinned if hit[4] == action)
                    item = next(item for item in b.items[:b.section["items"]] if item[0] == "closebtn"
                                and item[4] == action)
                    self.assertEqual((hit[1], hit[3]), (item[2], item[3]), action)   # Clickable as drawn, whole.
                    crossed += hit[1] < top < hit[1] + hit[3]
                handle = next(hit for hit in pinned if hit[4] == "move")
                self.assertLessEqual(handle[1] + handle[3], top + 1e-6)
        self.assertGreater(crossed, 0, "no header button crossed the window's top: the check would prove nothing")

    def test_a_card_wider_than_its_view_narrows_to_it_at_the_interface_scale(self):
        """Never smaller than the interface scale (FR-12): the card is no wider than its view less its margins
        (``card_room.width``, never below the narrowest card), its text wrapped."""
        region = (1024, 2000)
        plan = layout(region, 4.0, ui=kit.UiState(view_w=float(region[0])))
        self.assertEqual(plan.scale, 4.0)
        self.assert_inside(plan, region)

    def test_a_card_with_an_item_it_cannot_move_is_left_as_it_was(self):
        b = kit.Builder(VIEW, 2.0, 760, kit.UiState())
        b.heading("Flesh", 17)
        for _ in range(12):
            b.paragraph(TEXT, 13.5)
        b.items.append(("unknown-kind", 0, 0))
        self.assertFalse(card_kit_fit.auto_scroll(b, kit._TOP, 300))
        self.assertIsNone(b.section)

    def test_an_open_list_in_a_scrolling_card_shows_where_its_select_is(self):
        """A select opened inside the scrolled part of a card (Pixel Art's Unwrap at 4x): its list follows the select,
        drawn over the card inside the view, its options clickable only there; with the select scrolled out of the
        window, no list and no option hits (they used to stay at the unscrolled place, out of view)."""
        region, scale = (1920, 700), 4.0
        options = [("smart", "Smart"), ("cube", "Cube"), ("sphere", "Sphere")]

        def layout_with(ui):
            def plan(size):
                b = kit.Builder(VIEW, size, 380 * size, ui)
                header.close_button(b, "close")
                b.heading("Pixel Art", 17, width=b.inner - 40 * size)
                for _ in range(8):
                    b.paragraph(TEXT, 13.5)
                b.select("unwrap", None, options, "smart", open=True)
                b.buttons([("done", None, "Done", "primary", True)])
                return update_card.corner_plan(b, region[0], region[1])
            return kit.fit(plan, region[0], region[1], scale)

        first = layout_with(kit.UiState())
        self.assertIn("card", first.scroll)
        self.assertEqual([hit for hit in first.hits if hit[1] == "option"], [])   # The select is below the window.
        end = layout_with(kit.UiState(scroll={"card": first.scroll["card"]["content"]}))
        # Where the select is drawn (its hit may be under its own open list, which takes every press it covers).
        select = next(op[2] for op in end.ops if op[0] == "kit" and op[1] == "select")
        rows = [rect for rect, action, _v in end.hits if action == "option"]
        self.assertEqual(len(rows), len(options))
        for x, y, w, h in rows:
            self.assertTrue(0 <= y and y + h <= region[1], (x, y, w, h))
            self.assertTrue(select[0] - 1 <= x <= select[0] + select[2], (x, select))
        panel = (min(y for _x, y, _w, _h in rows), max(y + h for _x, y, _w, h in rows))
        side_holds = panel[1] - panel[0] <= max(select[1], region[1] - select[1] - select[3]) - 8 * end.scale
        if side_holds:   # Beside the select when a side holds it; else (at 4x here) inside the view, over it.
            self.assertTrue(all(y >= select[1] + select[3] or y + h <= select[1] for _x, y, _w, h in rows))


if __name__ == "__main__":
    unittest.main()
