# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card keeps clear of what it bakes (``bake_maps_card_corner``; doc/angelo/ui_kit.rst, "Cards that act
on objects"; 2.2.0 UI/UX audit CK-1).

Composing (modal), it stands where it hides least of the objects (``card_keep_clear.place_beside``). In the corner
(running, done, stopped, failed) it lays out through ``card_fold``: where every corner would hide more than a quarter
of the objects (a 1024 x 700 window), it opens folded to a title saying what it holds, hides at most
``COVER_LIMIT``, and a click on its title row opens it; the person's choice stands; its title bar drags it and it
stays there. With a real ``card_kit.Builder``, on ``card_gallery``'s stand-in Blender, in both directions."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import card_gallery  # noqa: E402
from angelo_agent import card_fold, card_host_input as card_input, card_keep_clear as keep, card_kit as kit  # noqa: E402
from angelo_agent import bake_maps_card_corner as corner, ui_text  # noqa: E402
from angelo_agent.job_manager import NOT_PUBLISHED  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

KEY = ("bake_maps_card", "BakeMapsCard")
VIEW_1024, VIEW_1600 = (663, 580), (1240, 880)   # The 3D view of a 1024 x 700 and a 1600 x 1000 window.
TALL = (250, 20, 160, 540)     # What it bakes: a figure standing in the middle of the small view, top to bottom.
BODY = (166, 120, 330, 420)    # A seated body in the middle (the Flesh capture): a corner still leaves it clear.
SMALL = (60, 60, 90, 90)       # A small object near a corner.
SHORT, COLUMN = (663, 400), (290, 20, 80, 360)   # A short 3D view (a timeline docked below) and a figure standing
                                                 # in its middle, top to bottom: every card hides more than a quarter.
PHASES = {"running": {"progress": 0.3, "detail": {"files": 4}},
          "done": {"receipt": {"maps": 6, "output": "Texture sets/Crate maps", "materials": ["Crate_baked"]}},
          # A stopped texture-set bake's receipt, as Runner._discard writes it: the card's subtitle (a137cf7f0d6).
          "stopped": {"receipt": {"note": NOT_PUBLISHED}}, "failed": {"reason": "Blender's bake wrote no texel"}}


def laid_out(card, target, region=VIEW_1024, rtl=False, ui=None):
    card.screen = ((), target, (0, 0, 0))
    with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
        return card.layout(VIEW, region[0], region[1], 1.0, ui or kit.UiState())


def text_of(plan):
    """Every word the plan draws, joined (a wrapped title is several text ops)."""
    return " ".join(op[1] for op in plan.ops if isinstance(op, tuple) and op and op[0] == "text")


class CornerTests(unittest.TestCase):
    def card(self, stack, phase):
        card = card_gallery.FACTORIES[KEY](stack)
        card.phase, card.record = phase, dict(PHASES[phase], status="failed" if phase == "failed" else "done")
        return card

    def open_share(self, card, rtl, target=TALL, region=VIEW_1024):
        """The least share of ``target`` the card, open, hides in any corner: card_fold folds it above FOLD_SHARE."""
        built = corner.result(card, VIEW, 1.0, region[0], kit.UiState(), folded=False)
        least = min(key[1] for key, _x, _top in keep.score_corners(built, *region, (), target, rtl))
        return least / (target[2] * target[3])

    def each(self, check):
        import contextlib
        for phase in PHASES:
            for rtl in (False, True):
                with self.subTest(phase=phase, rtl=rtl), contextlib.ExitStack() as stack:
                    check(phase, rtl, self.card(stack, phase))

    def test_where_no_corner_is_clear_it_opens_folded_and_clear(self):
        folds = []

        def check(phase, rtl, card):
            share = self.open_share(card, rtl)
            plan = laid_out(card, TALL, rtl=rtl)
            # card_fold's rule on what this phase draws: a stopped card with a one-line note can stand open here.
            self.assertEqual(card.fold.folded, share > card_fold.FOLD_SHARE, share)
            folds.append(card.fold.folded)
            if not card.fold.folded:   # Open, it still hides more than COVER_LIMIT: drawn see-through (peek).
                self.assertLessEqual(keep.covered(plan.card, TALL), card_fold.FOLD_SHARE + 1e-9, plan.card)
                self.assertGreater(share, keep.COVER_LIMIT)
                self.assertIsNotNone(plan.peek)
                return
            # Folded, it hides no more than its best corner allows, and at most COVER_LIMIT wherever one does
            # (card_fold's own guarantee): its title can take two lines.
            folded = corner.result(card, VIEW, 1.0, VIEW_1024[0], kit.UiState(), folded=True)
            least = min(key[1] for key, _x, _top in keep.score_corners(folded, *VIEW_1024, (), TALL))
            least /= TALL[2] * TALL[3]
            self.assertLessEqual(keep.covered(plan.card, TALL), max(least, keep.COVER_LIMIT) + 1e-9, plan.card)
            self.assertLess(keep.covered(plan.card, TALL), card_fold.FOLD_SHARE)
            self.assertIsNone(plan.peek)
        self.each(check)
        self.assertTrue(any(folds), "the small window hides more than a quarter of the figure in every corner")

    def test_every_phase_folds_where_every_corner_hides_more_than_a_quarter(self):
        def check(phase, rtl, card):
            self.assertGreater(self.open_share(card, rtl, COLUMN, SHORT), card_fold.FOLD_SHARE)
            plan = laid_out(card, COLUMN, region=SHORT, rtl=rtl)
            self.assertTrue(card.fold.folded)
            self.assertLess(keep.covered(plan.card, COLUMN), card_fold.FOLD_SHARE, plan.card)
            self.assertIsNone(plan.peek)
        self.each(check)

    def test_where_a_corner_is_clear_it_opens_there(self):
        def check(phase, rtl, card):
            for target, region in ((BODY, VIEW_1024), (SMALL, VIEW_1600)):
                card.fold = card_fold.Fold()
                plan = laid_out(card, target, region=region, rtl=rtl)
                self.assertFalse(card.fold.folded, target)
                self.assertLessEqual(keep.covered(plan.card, target), keep.COVER_LIMIT, (target, plan.card))
        self.each(check)

    def test_the_folded_title_says_what_it_holds_and_its_row_opens_it(self):
        def check(phase, rtl, card):
            if self.open_share(card, rtl) <= card_fold.FOLD_SHARE:
                card.fold = card_fold.Fold(folded=True)   # It could stand open here: the person folded it.
            plan = laid_out(card, TALL, rtl=rtl)
            self.assertIn("Body, Body_low", text_of(plan))   # "Baking the texture set · 30% · Body, Body_low"
            self.assertIn(card_fold.SEPARATOR.strip(), text_of(plan))
            x, y, w, h = plan.card
            point = (x + w - 120, y + h - 14) if rtl else (x + 30, y + h - 14)   # On the title, clear of the buttons.
            target = kit.hit_test(plan, *point)
            self.assertEqual(target, (card.drag_action, "expand"))
            state = SimpleNamespace(card=card, plan=plan, ui=kit.UiState(pressed=target), pointer=point)
            pressed = card_input.release_action(state, target, target)
            self.assertEqual(pressed, ("expand", None))
            card.act(*pressed, SimpleNamespace(redraw=lambda: None))
            self.assertFalse(card.fold.folded)
            self.assertGreater(laid_out(card, TALL, rtl=rtl).card[3], h)   # Open: taller than its title bar.
        self.each(check)

    def test_the_persons_choice_stands_as_the_view_changes(self):
        def check(phase, rtl, card):
            plan = laid_out(card, SMALL, region=VIEW_1600, rtl=rtl)
            card.act("collapse", None, SimpleNamespace(redraw=lambda: None))
            self.assertLess(laid_out(card, SMALL, region=VIEW_1600, rtl=rtl).card[3], plan.card[3])
            laid_out(card, BODY, rtl=rtl)
            self.assertTrue(card.fold.folded)
            card.act("expand", None, SimpleNamespace(redraw=lambda: None))
            laid_out(card, TALL, rtl=rtl)   # Where it would open folded: the person opened it, it stays open.
            self.assertFalse(card.fold.folded)
        self.each(check)

    def test_its_title_bar_drags_it_and_it_stays_there(self):
        def check(phase, rtl, card):
            plan = laid_out(card, SMALL, region=VIEW_1600, rtl=rtl)
            card.drag(400.0, 600.0)
            moved = laid_out(card, BODY, region=VIEW_1600, rtl=rtl)
            self.assertEqual((moved.card[0], moved.card[1] + moved.card[3]), (400.0, 600.0))
            self.assertNotEqual(moved.card[:2], plan.card[:2])
        self.each(check)

    def test_header_buttons_name_themselves(self):
        def check(phase, rtl, card):
            plan = laid_out(card, SMALL, region=VIEW_1600, rtl=rtl)
            actions = {action for _rect, action, _value in plan.hits}
            self.assertTrue({"collapse", "close", card.drag_action} <= actions, actions)
        self.each(check)


class ComposeTests(unittest.TestCase):
    def test_composing_it_stands_where_it_hides_least_of_what_it_bakes(self):
        import contextlib
        for target in (BODY, (40, 150, 200, 300), (420, 150, 200, 300)):
            for rtl in (False, True):
                with self.subTest(target=target, rtl=rtl), contextlib.ExitStack() as stack:
                    card = card_gallery.FACTORIES[KEY](stack)
                    plan = laid_out(card, target, region=VIEW_1600, rtl=rtl)
                    centred = laid_out(card, None, region=VIEW_1600, rtl=rtl)
                    self.assertLessEqual(keep.covered(plan.card, target), keep.covered(centred.card, target) + 1e-9)
                    self.assertTrue(card.modal)


if __name__ == "__main__":
    unittest.main()
