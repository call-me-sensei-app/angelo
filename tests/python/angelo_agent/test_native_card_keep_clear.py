# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a card that acts on objects stands (``card_keep_clear``; 2.2.0 UI/UX audit CK-1): the corner that covers
none of Angelo's overlays and least of the objects, above the asset shelf and the pills under it, inside the free span
between the side strips, the same on screen in a right-to-left language (a card mirrors about itself), never hopping
on a small orbit; a modal card beside the objects when there is room; and, at
1024 x 700 for every place an object can stand in the view, a card of a corner card's size hides at most
``COVER_LIMIT`` of it whenever a corner exists that does. Contract: doc/angelo/ui_kit.rst, "Cards that act on objects".
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_keep_clear as keep, card_kit as kit  # noqa: E402

VIEW_1024 = (663, 580)   # The 3D view of a 1024 x 700 window beside the chat (the PX-7 capture).


class Card:
    """A built card's size, as ``card_keep_clear`` reads it."""

    def __init__(self, width, height, s=1.0, bottom_inset=0.0, room=None, covers=()):
        self.width, self._height, self.s = width, height, s
        self.ui = kit.UiState(bottom_inset=bottom_inset, room=room, covers=covers)

    def height(self):
        return self._height

    def place(self, x, top, modal, region):
        return kit.Plan(card=(x, top - self._height, self.width, self._height), scale=self.s)


class KeepClearTests(unittest.TestCase):
    def test_nothing_to_clear_is_the_bottom_right_corner(self):
        plan, corner, share = keep.place_corner(Card(300, 200), 1000, 800)
        self.assertEqual((plan.card, corner, share), ((680, 20, 300, 200), 0, 0.0))

    def test_it_stands_above_the_shelf_and_a_pill_under_it(self):
        pill = (640, 100, 200, 30)
        plan, _corner, _share = keep.place_corner(Card(300, 200, bottom_inset=80), 1000, 800, (pill,))
        self.assertFalse(keep.overlap(plan.card, pill))
        self.assertGreaterEqual(plan.card[1], 130)

    def test_it_takes_the_corner_away_from_the_objects(self):
        for target, corner in (((700, 40, 200, 200), 1), ((60, 40, 200, 200), 0), ((60, 500, 900, 260), 0),
                               ((60, 20, 900, 260), 2)):
            plan, chosen, share = keep.place_corner(Card(300, 200), 1000, 800, (), target)
            self.assertEqual((chosen, share), (corner, 0.0), target)

    def test_overlays_weigh_before_the_objects(self):
        gizmo = (900, 640, 80, 140)
        plan, corner, _share = keep.place_corner(Card(300, 200), 1000, 800, (gizmo,), (40, 40, 300, 300))
        self.assertFalse(keep.overlap(plan.card, gizmo))
        self.assertNotEqual(corner, 2)

    def test_right_to_left_places_as_left_to_right(self):
        """A card mirrors about its own rectangle (card_room.axis), never across the view: the toolbar, the pills and
        the objects are where they are on screen in every language, so the corner is the same."""
        cases = (((60, 40, 200, 200), (0, 0, 0)), ((700, 40, 200, 200), (60, 240, 50)), (None, (60, 0, 0)))
        for target, edges in cases:
            ltr = keep.place_corner(Card(300, 200), 1000, 800, ((10, 100, 128, 30),), target, edges=edges)
            rtl = keep.place_corner(Card(300, 200), 1000, 800, ((10, 100, 128, 30),), target, rtl=True, edges=edges)
            self.assertEqual((ltr[0].card, ltr[1], ltr[2]), (rtl[0].card, rtl[1], rtl[2]), target)

    def test_corners_start_inside_the_free_span_and_keep_clear_of_the_covers(self):
        """card_room's measure: the free span between the side strips (UiState.room) and the covers it lifts cards
        over (UiState.covers, Adjust Last Operation): the corner chosen is one Builder.place leaves where it is."""
        adjust = (90, 40, 260, 140)   # Adjust Last Operation, bottom left
        card = Card(300, 200, room=(70, 760), covers=(adjust,))
        plan, corner, _share = keep.place_corner(card, 1000, 800, (), (420, 40, 300, 300))
        x, y, w, h = plan.card
        self.assertGreaterEqual(x, 70 + 20)
        self.assertLessEqual(x + w, 760 - 20)
        self.assertFalse(keep.overlap(plan.card, adjust))
        plan, _share = keep.place_beside(Card(460, 600, room=(70, 760)), 1400, 900)
        self.assertEqual(plan.card[0], 70 + (760 - 70 - 460) / 2)   # Centred in the span, not the view.

    def test_a_small_orbit_never_makes_it_hop(self):
        card = Card(300, 200)
        _plan, corner, _ = keep.place_corner(card, 1000, 800, (), (600, 40, 120, 120))
        self.assertEqual(corner, 1)
        # The object drifts under the card's edge, while bottom-right would hide none of it: the card stays.
        _plan, again, _ = keep.place_corner(card, 1000, 800, (), (300, 40, 120, 120), previous=corner)
        self.assertEqual(again, corner)
        # It moves clearly under the card: the card goes.
        _plan, moved, share = keep.place_corner(card, 1000, 800, (), (40, 40, 200, 160), previous=corner)
        self.assertNotEqual(moved, corner)
        self.assertEqual(share, 0.0)

    def test_it_stays_inside_the_toolbar_the_sidebar_and_the_headers(self):
        """Texture Paint's toolbar, the sidebar and the tool header are drawn over the view (region overlap)."""
        edges = (60, 240, 50)   # left, right, top
        card = Card(300, 200)
        for target, corner in ((None, 0), ((400, 20, 400, 300), 1), ((40, 20, 900, 300), 2)):
            plan, chosen, _share = keep.place_corner(card, 1000, 800, (), target, edges=edges)
            x, y, w, h = plan.card
            self.assertEqual(chosen, corner, target)
            self.assertGreaterEqual(x, 60 + 20)
            self.assertLessEqual(x + w, 1000 - 240 - 20)
            self.assertLessEqual(y + h, 800 - 50 - 20)
        # Right to left: the toolbar stays on the left of the screen, so the card stands where it does left to right.
        plan, _chosen, _share = keep.place_corner(card, 1000, 800, (), None, rtl=True, edges=edges)
        self.assertEqual(plan.card[0], 1000 - 240 - 20 - 300)
        plan, _share = keep.place_beside(Card(460, 600), 1400, 900, (40, 380, 600, 120), edges=(0, 300, 0))
        self.assertLessEqual(plan.card[0] + 460, 1400 - 300 - 20)

    def test_a_card_too_tall_keeps_its_heading_in_view(self):
        plan, _corner, _share = keep.place_corner(Card(300, 900), 1000, 800)
        self.assertLessEqual(plan.card[1] + plan.card[3], 790 + 1e-6)

    def test_a_modal_card_stands_beside_the_objects_when_there_is_room(self):
        card = Card(460, 600)
        plan, share = keep.place_beside(card, 1400, 900, (640, 380, 120, 120))
        self.assertEqual(share, 0.0)
        self.assertEqual(keep.place_beside(card, 1400, 900)[0].card[0], 470)   # Nothing to clear: centred.
        plan, share = keep.place_beside(card, 1400, 900, (300, 380, 120, 120))
        self.assertGreater(plan.card[0], 420)   # Objects left of centre: the card goes right.
        self.assertEqual(share, 0.0)
        # No side leaves the objects in view: it stays centred.
        self.assertEqual(keep.place_beside(card, 663, 580, (280, 250, 104, 96))[0].card[0], (663 - 460) / 2)

    def test_at_1024_x_700_a_corner_card_never_hides_more_than_it_must(self):
        """For every place a 100-px object can stand in the 3D view of a 1024 x 700 window, a real card of the compact
        result size (320 x 240, above a 96-px shelf) hides at most COVER_LIMIT of it, measured on the rect
        ``Builder.place`` drew, whenever one of the four corners does (CK-1)."""
        from test_native_scatter_card import VIEW
        w, h = VIEW_1024

        def card():
            b = kit.Builder(VIEW, 1.0, 320, kit.UiState(bottom_inset=96))
            b.gap(240 - 2 * b.pad / b.s)
            return b
        self.assertEqual(card().height(), 240)
        for x in range(0, w - 100, 20):
            for y in range(96, h - 100, 20):
                target = (x, y, 100, 100)
                least = min(keep.covered(card().place(cx, top, False, (w, h)).card, target)   # Each corner, drawn.
                            for _key, cx, top in keep.score_corners(card(), w, h, (), target))
                plan, _corner, share = keep.place_corner(card(), w, h, (), target)
                self.assertAlmostEqual(share, keep.covered(plan.card, target))
                self.assertLessEqual(share, max(least, keep.COVER_LIMIT) + 1e-9, target)

    def test_several_objects_count_together_and_the_first_is_measured(self):
        """A posed body on the right and what presses on it (a seat bottom left): the card takes the corner clear of
        both; ``covered`` measures the first, the main objects (Flesh: body, colliders, the rest of the selection)."""
        card = Card(380, 300)
        body, seat = (500, 0, 500, 700), (0, 0, 400, 300)
        plan, _corner, share = keep.place_corner(card, 1000, 700, (), (body, seat))
        x, y, w, h = plan.card
        self.assertLess(x + w, 501)
        self.assertGreater(y, 300)                                    # The top-left corner: clear of both.
        self.assertEqual(share, 0.0)
        self.assertEqual(keep.covered((0, 0, 10, 10), ((5, 0, 10, 10), (0, 0, 10, 10))), 0.5)
        self.assertEqual(keep.targets_of(None), [])

    def test_a_small_object_moves_the_card_off_it(self):
        """The corner is kept through small orbits by a slack of a quarter of the card, or of the objects when they are
        smaller: against the card alone, a light or a small prop under the card could never move it (native-light-sky,
        CK-1 on the Lights card)."""
        card = Card(300, 200)
        light = (700, 40, 48, 48)                                     # Under a bottom-right card.
        _plan, corner, share = keep.place_corner(card, 1000, 800, (), light, previous=0)
        self.assertNotEqual(corner, 0)
        self.assertEqual(share, 0.0)


if __name__ == "__main__":
    unittest.main()
