# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A surface drawn over Angelo's own controls takes every press inside it (2.2.0 final audit: Media Studio's notice
painted over the columns and only its close strip took a click, so a click on the notice ran the control under it).

* ``canvas_focus.occlude``: what a cover leaves of the hits beneath it.
* Media Studio: the notice's height is kept clear below the columns (``studio_layout``'s ``bottom``), and nothing
  registered beneath its rectangle survives, at every size and notice length.
* The card kit: an open select's whole panel (its padding too) is the popover's; no card control under it.

Run: python3 -m unittest test_native_overlay_covers (host Python, no Blender). The running app's proof is
test_blender_overlay_covers_gui.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from test_native_notice_cards import FakeView  # noqa: E402
from angelo_agent import canvas_focus, card_kit as kit, card_kit_fit  # noqa: E402
from angelo_agent.studio_state import studio_layout  # noqa: E402


def inside(rect, x, y):
    return rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]


def overlap(a, b):
    return min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1])


def area(rect):
    return max(0, rect[2]) * max(0, rect[3])


class Occlude(unittest.TestCase):
    COVER = (100, 100, 200, 50)

    def test_a_hit_clear_of_the_cover_is_kept_as_it_was(self):
        hits = [((0, 0, 50, 50), "a", 1), ((301, 151, 10, 10), "b", None)]   # Past its edges (which are its own).
        self.assertEqual(canvas_focus.occlude(hits, self.COVER), hits)

    def test_a_hit_covered_whole_is_gone(self):
        self.assertEqual(canvas_focus.occlude([((120, 110, 30, 20), "under", None)], self.COVER), [])

    def test_a_partly_covered_hit_keeps_exactly_what_is_still_shown(self):
        hit = ((50, 80, 300, 100), "wide", 7)   # Sticks out on every side.
        pieces = canvas_focus.occlude([hit], self.COVER)
        self.assertTrue(all(action == "wide" and value == 7 for _r, action, value in pieces))
        self.assertTrue(all(not overlap(rect, self.COVER) for rect, _a, _v in pieces))
        # What it keeps is the hit less the cover and the one-pixel ring the cover's edges own (whole pixels).
        ring = (self.COVER[0] - 1, self.COVER[1] - 1, self.COVER[2] + 2, self.COVER[3] + 2)
        self.assertAlmostEqual(sum(area(rect) for rect, _a, _v in pieces), area(hit[0]) - area(ring))
        for x, y in ((60, 120), (320, 120), (200, 90), (200, 170)):   # Left, right, below, above the cover.
            self.assertTrue(any(inside(rect, x, y) for rect, _a, _v in pieces), (x, y))

    def test_every_point_inside_the_cover_finds_no_hit_beneath(self):
        hits = [((x, y, 37, 23), "grid", (x, y)) for x in range(0, 400, 31) for y in range(0, 260, 19)]
        kept = canvas_focus.occlude(hits, self.COVER)
        for x in range(101, 300, 7):
            for y in range(101, 150, 7):
                self.assertIsNone(next((h for h in kept if inside(h[0], x, y)), None), (x, y))

    def test_an_empty_cover_takes_nothing(self):
        hits = [((0, 0, 10, 10), "a", None)]
        self.assertEqual(canvas_focus.occlude(hits, (5, 5, 0, 10)), hits)


class StudioNotice(unittest.TestCase):
    def test_no_column_lies_under_the_notice_at_any_size(self):
        from angelo_agent import studio_notice
        for width in (300, 420, 739, 740, 900, 1400):
            for height in (150, 320, 800):
                for rows in (1, 2, 3):
                    notice = (["row"] * rows, 21 + studio_notice.PITCH * rows, True)
                    cover = studio_notice.cover(width, notice)
                    for collapsed in (False, True):
                        geometry = studio_layout(width, height, collapsed, studio_notice.reserved(notice))
                        for name in ("create", "folders", "assets"):
                            rect = geometry[name]
                            if rect[2] > 0 and rect[3] > 0:
                                self.assertFalse(overlap(rect, cover), (width, height, rows, collapsed, name, rect))
                                self.assertGreaterEqual(rect[1], cover[1] + cover[3] + studio_notice.COLUMN_GAP - 1e-6)

    def test_without_a_notice_the_columns_are_where_they_were(self):
        from angelo_agent import studio_notice
        self.assertEqual(studio_notice.reserved(None), 0)
        self.assertEqual(studio_layout(900, 600, False, 0), studio_layout(900, 600, False))
        self.assertEqual(studio_layout(900, 600)["create"][1], studio_notice.COLUMNS_BOTTOM)


class CardPopover(unittest.TestCase):
    def plan(self):
        from angelo_agent.ui_kit_field import FieldState
        b = kit.Builder(FakeView(), 1.0, 400)
        b.select("select", "m", [("a", "Alpha"), ("b", "Beta"), ("c", "Gamma")], "a", open=True)
        b.text_field("field", "under", FieldState(), placeholder="Below the select")
        b.buttons([("below_a", None, "First", "secondary", True), ("below_b", None, "Second", "primary", True)])
        return b.place(0, 800, False, (1000, 1000))

    def test_a_press_anywhere_on_an_open_selects_panel_is_the_popovers(self):
        plan = self.plan()
        op = next(op for op in plan.ops if op[0] == "kit" and op[1] == "select_popover")
        panel = card_kit_fit.overlay_cover(op[1], op[2], op[3], 1.0)
        options = [rect for rect, action, _v in plan.hits if action == "option"]
        self.assertTrue(options)
        covered = [hit for hit in plan.hits if hit[1] != "option" and overlap(hit[0], panel)]
        self.assertEqual(covered, [], "a card control still lies under the open popover")
        x0, y0, w, h = panel
        for fx in (0.01, 0.5, 0.99):
            for fy in (0.003, 0.5, 0.997):   # Its padding (top, bottom, sides) and between its rows.
                found = kit.hit_test(plan, x0 + fx * w, y0 + fy * h)
                self.assertTrue(found is None or found[0] == "option", (fx, fy, found))

    def test_the_wheel_over_an_open_popover_scrolls_nothing_beneath_it(self):
        plan = self.plan()
        self.assertEqual(len(plan.covers), 1)
        panel = plan.covers[0]
        plan.scroll["card"] = {"rect": (0, 0, 1000, 1000), "content": 5000, "visible": 1000}   # Scrolls everywhere.
        self.assertIsNone(card_kit_fit.scroll_box_at(plan, panel[0] + panel[2] / 2, panel[1] + panel[3] / 2, 30))
        self.assertEqual(card_kit_fit.scroll_box_at(plan, 2, 2, 30), "card")   # Outside it the card still scrolls.

    def test_the_controls_beside_the_panel_still_take_their_press(self):
        plan = self.plan()
        op = next(op for op in plan.ops if op[0] == "kit" and op[1] == "select_popover")
        panel = card_kit_fit.overlay_cover(op[1], op[2], op[3], 1.0)
        shown = [hit for hit in plan.hits if hit[1] not in ("option",) and not overlap(hit[0], panel)]
        self.assertTrue(shown)
        for rect, action, value in shown:
            self.assertEqual(kit.hit_test(plan, rect[0] + rect[2] / 2, rect[1] + rect[3] / 2), (action, value))



class EdgesAndRegions(unittest.TestCase):
    """The cover owns its edges in Python's inclusive hit test and in C's half-open whole-pixel regions
    (``grant_guard.canvas_regions`` truncates origin and extent), and a control's strips never put one press in two C
    regions (C refuses that as ambiguous)."""

    COVERS = [(100, 100, 200, 50), (100.5, 99.25, 199.5, 50.5), (14, 15, 1546, 35)]

    @staticmethod
    def c_region(rect):
        return int(rect[0]), int(rect[1]), int(rect[2]), int(rect[3])   # As grant_guard sends it (scale 1).

    @staticmethod
    def in_c(region, x, y):
        return region[0] <= x < region[0] + region[2] and region[1] <= y < region[1] + region[3]

    def test_no_point_of_the_cover_reaches_a_strip_in_python_or_c(self):
        for cover in self.COVERS:
            for hit in [((50, 80, 400, 100), "wide", 1), ((cover[0] - 30, cover[1], 30, 10), "touching", 2),
                        ((cover[0] + cover[2], cover[1] + 5, 20, 10), "touching_right", 3),
                        ((150.75, 60.5, 40.25, 60.25), "fractional", 4)]:
                pieces = canvas_focus.occlude([hit], cover)
                xs = range(int(cover[0]), int(cover[0] + cover[2]) + 2)
                ys = range(int(cover[1]), int(cover[1] + cover[3]) + 2)
                for px in xs:
                    for py in ys:
                        if inside(cover, px, py):
                            for rect, action, _v in pieces:
                                self.assertFalse(inside(rect, px, py), (cover, action, rect, px, py))
                                self.assertFalse(self.in_c(self.c_region(rect), px, py), (cover, action, rect, px, py))

    def test_a_controls_strips_never_share_a_c_pixel(self):
        for cover in self.COVERS:
            pieces = [self.c_region(rect) for rect, _a, _v in
                      canvas_focus.occlude([((0, 0, 2000, 400), "big", None)], cover)]
            for i, a in enumerate(pieces):
                for b in pieces[i + 1:]:
                    shared = (min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0])
                              and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1]))
                    self.assertFalse(shared, (cover, a, b))


class StudioShortRegions(unittest.TestCase):
    """At every height Studio takes (150 px up), the notice is either kept clear below the columns with the columns at
    least ``MIN_BODY`` tall (fewer rows when that needs them), or it lies over the columns' bottom as a cover and the
    columns are laid out as with no notice: a reservation never squeezes a column until its controls overlap (the
    review of 30675728a43: a three-row notice at 151 px put Generate over the tab row)."""

    def test_the_notice_never_squeezes_the_columns(self):
        from angelo_agent import studio_notice
        rows = ["one", "two", "three"]
        for height in range(150, 1201, 7):
            notice = studio_notice.fit(lambda most: rows[:most], height)
            for width in (300, 739, 740, 1400):
                with self.subTest(height=height, width=width):
                    geometry = studio_layout(width, height, False, studio_notice.reserved(notice))
                    if notice[2]:
                        self.assertGreaterEqual(geometry["create"][3], studio_notice.MIN_BODY)
                        self.assertFalse(overlap(geometry["create"], studio_notice.cover(width, notice)))
                    else:
                        self.assertEqual(geometry, studio_layout(width, height, False))
            if height >= 500:
                self.assertEqual(len(notice[0]), 3)   # Tall enough: the whole sentence, kept clear.


class Stacking(unittest.TestCase):
    """Popovers cover in paint order: the card's controls and the popovers drawn before one lose what it paints over,
    and a covered control leaves the Tab order (the review of 30675728a43: First Launch's language menu)."""

    def plan(self):
        from angelo_agent import firstlaunch_controls as fc
        b = fc.Builder(FakeView(), 1.0, 400, kit.UiState())
        b.buttons([("under", None, "Under the menu", "primary", True)])
        b.y += 200
        b.custom(0, 0, b.width, b.height(), lambda *a: None, hit=("menu_close", None), focus=False, overlay=True)
        b.custom(40, 20, 200, 120, fc.menu_panel, overlay=True)
        b.custom(48, 28, 184, 30, fc.menu_item, "English", True, hit=("language", "en"), overlay=True)
        return b.place(0, 800, False, (1000, 1000))

    def test_the_menu_takes_its_panel_and_the_catcher_the_rest(self):
        plan = self.plan()
        panel, item = plan.covers[1], plan.covers[2]
        self.assertEqual(kit.hit_test(plan, item[0] + item[2] / 2, item[1] + item[3] / 2), ("language", "en"))
        pad = (panel[0] + panel[2] / 2, panel[1] + 2)   # The panel's own padding, below its item.
        self.assertIsNone(kit.hit_test(plan, *pad))
        card = plan.card
        corner = (card[0] + 2, card[1] + card[3] - 2)
        if not inside(panel, *corner):
            self.assertEqual(kit.hit_test(plan, *corner), ("menu_close", None))
        self.assertNotIn(("under", None), [(a, v) for _r, a, v in plan.hits])
        self.assertNotIn(("under", None), plan.focus_order)   # No Tab to a control the menu covers.

    def test_a_popover_item_a_later_popover_covers_leaves_the_tab_order(self):
        from angelo_agent import firstlaunch_controls as fc
        b = fc.Builder(FakeView(), 1.0, 400, kit.UiState())
        b.y += 300
        b.custom(40, 20, 120, 30, fc.menu_item, "First", False, hit=("language", "first"), overlay=True)
        b.custom(30, 10, 200, 100, fc.menu_panel, overlay=True)   # Drawn after it, over it.
        b.custom(48, 60, 120, 30, fc.menu_item, "Second", False, hit=("language", "second"), overlay=True)
        plan = b.place(0, 800, False, (1000, 1000))
        self.assertNotIn(("language", "first"), [(a, v) for _r, a, v in plan.hits])
        self.assertNotIn(("language", "first"), plan.focus_order)
        self.assertIn(("language", "second"), plan.focus_order)

    def test_a_popover_past_the_card_is_the_cards(self):
        plan = self.plan()
        card = plan.card
        plan.covers.append((card[0] + card[2] - 10, card[1] - 50, 60, 40))   # Reaching below and right of it.
        self.assertTrue(kit.over(plan, card[0] + card[2] + 20, card[1] - 30))
        self.assertFalse(kit.inside(card, card[0] + card[2] + 20, card[1] - 30))
        self.assertFalse(kit.over(plan, card[0] + card[2] + 20, card[1] + 5))   # Beside it, past the card: not.


class SplitRectConsumers(unittest.TestCase):
    """When ``canvas_focus.occlude`` splits a partially covered control into 2..4 fragments, focus rings, hover/press
    overlays and kit ``Plan.focus_rect`` must cover all fragments (union), never fragment 0 alone."""

    def test_focused_hit_and_draw_ring_use_union_of_all_fragments(self):
        from unittest import mock
        from angelo_agent import canvas_controls
        hit = ((50, 80, 300, 100), "wide", 7)
        pieces = canvas_focus.occlude([hit], (150, 110, 100, 40))   # 4 fragments around center cover.
        self.assertEqual(len(pieces), 4)
        state = {"hits": pieces, "focus": ("wide", 7)}
        focused = canvas_focus.focused_hit(state)
        self.assertEqual(focused[0], (50, 80, 300, 100))   # Full union, not fragment 0.
        drawn = []
        with mock.patch.object(canvas_controls, "ring", lambda x, y, w, h, *_a: drawn.append((x, y, w, h))):
            rect = canvas_focus.draw_ring(state, scale=1.0, drawn=True, radius=4.0)
        self.assertEqual(rect, (50, 80, 300, 100))
        self.assertEqual(drawn, [(47, 77, 306, 106)])   # 3 px outside the full union rect.

    def test_canvas_controls_paints_hover_on_every_fragment_and_ring_on_union(self):
        import types
        from unittest import mock
        from angelo_agent import canvas_controls
        pieces = canvas_focus.occlude([((40, 60, 200, 40), "act", 1)], (100, 50, 60, 60))   # Left & right fragments.
        self.assertEqual(len(pieces), 2)
        fills, rings = [], []

        class RecordingView(FakeView):
            def shape(self, x, y, w, h, *_a):
                fills.append((x, y, w, h))

        gpu_fake = types.ModuleType("gpu")
        gpu_fake.state = types.SimpleNamespace(blend_set=lambda _mode: None)
        with mock.patch.dict(sys.modules, {"gpu": gpu_fake}), \
                mock.patch.object(canvas_controls, "ring", lambda *_a: None), \
                mock.patch.object(canvas_focus, "ring_around", lambda rect, *_a: rings.append(rect)):
            canvas_controls.draw(RecordingView(), pieces, hover=("act", 1), pressed=None, focus=("act", 1),
                                 scale=1.0, region_width=400)
        self.assertEqual(len(fills), 2, "hover fill must paint every visible fragment")
        self.assertEqual(rings, [canvas_focus.union_rect([r for r, _a, _v in pieces])])

    def test_plan_focus_rect_for_split_kit_control_is_union_of_fragments(self):
        from angelo_agent import firstlaunch_controls as fc
        ui = kit.UiState(focus=("row", "split"))
        b = fc.Builder(FakeView(), 1.0, 400, ui)
        b.list_row("row", "split", "A wide row", "Subtitle")
        row_top = 0
        # Narrow vertical cover slicing the row cleanly into left and right fragments.
        b.custom(160, row_top, 60, 120, fc.menu_panel, overlay=True)
        plan = b.place(0, 600, False, (800, 800))
        frags = [r for r, a, v in plan.hits if (a, v) == ("row", "split")]
        self.assertEqual(len(frags), 2)
        self.assertEqual(plan.focus_rect, canvas_focus.union_rect(frags))
        self.assertGreater(plan.focus_rect[2], frags[0][2] + frags[1][2])

    def test_distinct_unsplit_controls_sharing_key_do_not_merge_focus_ring(self):
        """SHOULD-1: two separate unsplit controls sharing ('cancel', None) stay distinct (never unioned into a giant
        spanning ring), while fragments of one occluded control still union."""
        two = [((10, 10, 40, 20), "cancel", None), ((300, 200, 40, 20), "cancel", None)]
        focused = canvas_focus.focused_hit({"hits": two, "focus": ("cancel", None)})
        self.assertEqual(focused[0], (10, 10, 40, 20))
        self.assertEqual(canvas_focus.control_rect(two, 1), (300, 200, 40, 20))


if __name__ == "__main__":
    unittest.main()
