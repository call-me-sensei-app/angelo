# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""An open list fits the band of the view a person can click (``ui_kit_select``'s ``band``, set by
``card_kit_fit.place_overlays`` from the host's ``UiState.bottom_inset`` and ``top_inset``).

Found by the review of the sky star merge (e1714b8b216, MUST-4): a list was sized and placed against the whole region,
so in a 400 px view at 1x a list of 12 or more options put its last row at y = 8-40, under an overlapping asset shelf
that owns the pointer there: that option could not be clicked even at full scroll. Now every option a list shows lies
inside the band, the wheel reaches every option, and the list's cover stays in it; with nothing drawn over the view the
list is placed as before. Contract: doc/angelo/ui_kit.rst, "Using the kit".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import unittest
from types import SimpleNamespace
from unittest import mock

from test_native_every_surface_scrolls import VIEW, inside, kit, ui_kit_select
from angelo_agent import card_kit_fit


def wheel(kind):
    return SimpleNamespace(type=kind, value='PRESS', mouse_prev_y=0, mouse_y=0)


def plan(ui, count, scale, region, anchor_y):
    """A card with a list of ``count`` options opened from a control whose card stands with its top at ``anchor_y``."""
    options = [("v%02d" % index, "Option %d" % index) for index in range(count)]
    b = kit.Builder(VIEW, scale, min(400 * scale, region[0] - 32 * scale), ui, padding=24)
    b.select("list_open", None, options, "v00", open=True, label="Choice", option_action="pick")
    return b.place((region[0] - b.width) / 2, anchor_y, True, region), {value for value, _label in options}


def r0_popover_rects(anchor, count, scale, region_h=None, flip=True):
    """R0's placement (589f6091cc9), kept verbatim: with nothing over the view the list must be placed exactly so."""
    x, y, w, h = anchor
    pad, row = 4 * scale, ui_kit_select.ROW_HEIGHT * scale
    total = count
    if flip and region_h is not None:
        count = max(1, min(count, int((region_h - 8 * scale - 2 * pad) // row)))
    height = count * row + 2 * pad
    top = y - 4 * scale - height
    if flip and top < 4 * scale:
        above = y + h + 4 * scale
        if region_h is None or above + height <= region_h - 4 * scale:
            top = above
        else:
            top = top if y > region_h - y - h else above
            top = max(4 * scale, min(top, region_h - 4 * scale - height))
    gutter = 6 * scale if count < total else 0.0   # Scrollbar-safe row gutter (keeps scrollbar track inert).
    return (x, top, w, height), [(x + pad, top + height - pad - (i + 1) * row, max(0.0, w - 2 * pad - gutter), row)
                                 for i in range(count)]


class ShelfBandTests(unittest.TestCase):
    CASES = ((13, 1.0, (800, 400), 260), (12, 1.0, (800, 400), 140), (40, 1.0, (800, 400), 300),
             (13, 2.0, (1600, 800), 520), (60, 1.0, (1200, 900), 120), (8, 2.0, (900, 700), 600))

    def test_every_option_is_reached_inside_the_band(self):
        checked = 0
        for count, scale, region, anchor in self.CASES:
            for shelf, header, cover in ((80.0 * scale, 0.0, 0.0), (120.0 * scale, 30.0 * scale, 0.0),
                                         (0.0, 26.0 * scale, 0.0), (60.0 * scale, 0.0, 28.0 * scale)):
                if region[1] - shelf - header - cover < 150 * scale:
                    continue   # No room for the card's own opener: placing the card is another surface's rule.
                with self.subTest(count=count, scale=scale, region=region, anchor=anchor, shelf=shelf, header=header,
                                  cover=cover):
                    covers = ((0.0, shelf, float(region[0]), cover),) if cover else ()   # The shelf's header.
                    ui = kit.UiState(bottom_inset=shelf, top_inset=header, covers=covers)
                    placed, values = plan(ui, count, scale, region, anchor)
                    op = next((op for op in placed.ops if op[0] == "kit" and op[1] == "select_popover"), None)
                    self.assertIsNotNone(op, "the list was not placed: the fixture checks nothing")
                    low = shelf + cover
                    band = (0, low, region[0], region[1] - header - low)
                    seen = set()
                    for _ in range(200):
                        for rect, action, value in placed.hits:
                            if action == "pick":
                                self.assertTrue(inside(rect, band, slack=0.5), (value, rect, band))
                                seen.add(value)
                        self.assertTrue(all(inside(c, band, slack=0.5) for c in placed.covers), (placed.covers, band))
                        box = placed.scroll.get(card_kit_fit.list_key("pick", None, "list_open"))
                        if box is None or box["offset"] >= box["content"] - box["visible"] - 1e-6:
                            break
                        x, y = box["rect"][0] + box["rect"][2] / 2, box["rect"][1] + box["rect"][3] / 2
                        self.assertTrue(kit.turn(placed, ui, wheel('WHEELDOWNMOUSE'), x, y))
                        placed, _ = plan(ui, count, scale, region, anchor)
                    self.assertEqual(seen, values)
                    checked += 1
        self.assertGreaterEqual(checked, 12)

    def test_nothing_over_the_view_places_the_list_as_r0_did(self):
        for count in (1, 2, 8, 13, 40):
            for scale in (1.0, 2.0):
                for region_h in (None, 300, 400, 900):
                    for y in (20.0, 60.0, 200.0, 380.0):
                        anchor = (100.0, y, 300.0, 36.0 * scale)
                        if region_h is not None and y + anchor[3] > region_h:
                            continue   # An opener past the view's top: R0 put its list outside the view; now inside.
                        with self.subTest(count=count, scale=scale, region_h=region_h, y=y):
                            self.assertEqual(ui_kit_select.popover_rects(anchor, count, scale, region_h),
                                             r0_popover_rects(anchor, count, scale, region_h))

    def test_an_opener_past_the_views_top_keeps_its_list_inside_the_view(self):
        for count in (1, 2, 8):
            panel, _rows = ui_kit_select.popover_rects((100.0, 380.0, 300.0, 36.0), count, 1.0, 300)
            self.assertLessEqual(panel[1] + panel[3], 300 - 4 + 1e-6, count)
            self.assertGreaterEqual(panel[1], 4 - 1e-6, count)

    def test_both_edges_stay_in_the_band_and_a_thin_band_falls_back_to_the_region(self):
        # Review r1 of 59941bb636d, MUST-2: an opener low in the view, two options, a band from 80 to 400.
        panel, rows = ui_kit_select.popover_rects((100.0, 24.0, 300.0, 36.0), 2, 1.0, 400, band=(80.0, 400.0))
        self.assertGreaterEqual(panel[1], 80.0 + 4.0 - 1e-6)
        self.assertLessEqual(panel[1] + panel[3], 400.0 - 4.0 + 1e-6)
        thin = ui_kit_select.popover_rects((100.0, 24.0, 300.0, 36.0), 5, 1.0, 400, band=(380.0, 400.0))
        self.assertEqual(thin, r0_popover_rects((100.0, 24.0, 300.0, 36.0), 5, 1.0, 400))

    def test_the_band_counts_every_cover_in_the_lists_column(self):
        def band(covers, rtl=False):
            builder = SimpleNamespace(ui=kit.UiState(bottom_inset=50.0, top_inset=20.0, covers=covers), width=400.0,
                                      s=1.0)
            with mock.patch("angelo_agent.ui_text.is_rtl", return_value=rtl):
                return card_kit_fit.list_band(builder, (200.0, 100.0, 300.0, 36.0), (900, 600),
                                              lambda *a: (100.0, 0.0, 0.0, 0.0))
        self.assertEqual(band(()), (50.0, 580.0))
        self.assertEqual(band(((0.0, 50.0, 900.0, 30.0),)), (80.0, 580.0), "the shelf's header")
        self.assertEqual(band(((180.0, 40.0, 60.0, 200.0),)), (240.0, 580.0), "a cover crossing the column")
        self.assertEqual(band(((600.0, 40.0, 60.0, 200.0),)), (50.0, 580.0), "a cover beside the column")
        self.assertEqual(band(((0.0, 540.0, 900.0, 40.0),)), (50.0, 540.0), "a header docked at the top")
        # Right to left the list is drawn mirrored about the card's centre (axis 300): its column is 100 to 400.
        self.assertEqual(band(((100.0, 40.0, 60.0, 200.0),), rtl=True), (240.0, 580.0))
        self.assertEqual(band(((450.0, 40.0, 60.0, 200.0),), rtl=True), (50.0, 580.0))

    def test_a_cover_reaching_the_views_middle_leaves_the_gap_by_the_opener(self):
        # Review r2 of 0f5a7276a0d, MUST-1: in a 600 px view the shelf (0-320) and its header (320-350) were sorted to
        # opposite halves, leaving no band; the list fell back over the shelf. The free gap above them holds it.
        def band(anchor_y, covers, bottom=320.0):
            builder = SimpleNamespace(ui=kit.UiState(bottom_inset=bottom, top_inset=0.0, covers=covers), width=400.0,
                                      s=1.0)
            return card_kit_fit.list_band(builder, (100.0, anchor_y, 300.0, 36.0), (900, 600),
                                          lambda *a: (100.0, 0.0, 0.0, 0.0))
        header = ((0.0, 320.0, 900.0, 30.0),)
        self.assertEqual(band(400.0, header), (350.0, 600.0))
        panel, rows = ui_kit_select.popover_rects((100.0, 400.0, 300.0, 36.0), 5, 1.0, 600, band=(350.0, 600.0))
        self.assertTrue(panel[1] >= 354.0 - 1e-6 and panel[1] + panel[3] <= 596.0 + 1e-6, panel)
        self.assertEqual(len(rows), 5)
        # A floating cover (Adjust Last Operation) below the opener: the gap the opener is in, never the far side.
        self.assertEqual(band(400.0, ((120.0, 150.0, 200.0, 100.0),), bottom=50.0), (250.0, 600.0))
        self.assertEqual(band(100.0, ((120.0, 150.0, 200.0, 100.0),), bottom=50.0), (50.0, 150.0))
        # A cover reaching past the view is clipped to it: no gap is found outside the view (review r3).
        self.assertEqual(band(100.0, ((120.0, 650.0, 200.0, 40.0),), bottom=560.0), (0.0, 600.0))
        # No gap that holds a padded row: the whole region (ui_kit_select's fallback).
        self.assertEqual(band(100.0, ((0.0, 0.0, 900.0, 590.0),), bottom=0.0), (0.0, 600.0))

    def test_the_list_cover_is_the_drawn_panel(self):
        ui = kit.UiState(bottom_inset=80.0, top_inset=0.0)
        placed, _values = plan(ui, 13, 1.0, (800, 400), 260)
        op = next(op for op in placed.ops if op[0] == "kit" and op[1] == "select_popover")
        drawn = ui_kit_select.popover_rects(op[2], 13, 1.0, op[3]["region_h"], True, band=op[3]["band"])[0]
        self.assertIn(drawn, placed.covers)
        self.assertEqual(placed.scroll[card_kit_fit.list_key("pick", None, "list_open")]["rect"], drawn)
        self.assertGreaterEqual(drawn[1], 80.0 - 0.5)


if __name__ == "__main__":
    unittest.main()
