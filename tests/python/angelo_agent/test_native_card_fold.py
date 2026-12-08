# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card that acts on objects and cannot open clear of them opens folded (``card_fold``; doc/angelo/ui_kit.rst,
"Cards that act on objects"; 2.2.0 UI/UX audit CK-1, decided for every object card).

Evidence: at 1024 x 700 the Flesh card hid 41% of the seated body in its best corner; the decal library 42% of its
crate; the Sky card 68% of the camera frame. Checked here for every place an object of each size can stand in that
view, with a real ``card_kit.Builder``: the card opens folded exactly when open it would hide more than
``FOLD_SHARE``; folded, it hides at most ``COVER_LIMIT`` wherever one corner allows; the person's choice stands and the
rule never runs again while the view orbits; opened while it still hides more than ``COVER_LIMIT``, it peeks
(see-through while the pointer is elsewhere, solid under it); a click on a folded card's title row opens it."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import card_fold, card_host_input as card_input, card_keep_clear as keep, card_kit as kit  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

VIEW_1024 = (663, 580)   # The 3D view of a 1024 x 700 window beside the chat.


class Card(kit.BaseCard):
    """A corner card that acts on an object: a title bar that folds it (chevron, or a click on the folded title), and
    a body as tall as the Flesh card's compact one."""
    kind, modal, drag_action = "test", False, "move"

    def __init__(self, folded=None, body=280):
        self.fold, self.body, self.screen = card_fold.Fold(folded), body, keep.NOTHING

    def layout(self, view, region_w, region_h, scale, ui):
        def build(size, folded):
            b = kit.Builder(view, size, 396 * size, ui, padding=20)
            title = card_fold.title("Flesh", ["Natural", "Seat, Hand"]) if folded else "Flesh"
            b.heading(title, 17, width=b.inner - 72 * size)
            b.title_handle(self.drag_action, b.y + 6 * size, click="expand" if folded else None)
            b.collapse_button("collapse", folded)
            if not folded:
                b.gap(self.body)
                b.buttons([("done", None, "Done", "primary", True)])
            b.close_button("done")
            return b
        return card_fold.layout(self.fold, build, region_w, region_h, scale, self.screen)

    def act(self, action, value, host):
        if action in ("collapse", "expand"):
            self.fold.toggle()


def screen(target):
    return ((), target, (0, 0, 0))


def plan_of(card, target, region=VIEW_1024, ui=None):
    card.screen = screen(target)
    return card.layout(VIEW, region[0], region[1], 1.0, ui or kit.UiState())


class FoldTests(unittest.TestCase):
    def test_it_opens_folded_exactly_when_open_it_would_hide_too_much(self):
        w, h = VIEW_1024
        for size in (100, 200, 330):
            for x in range(0, w - size, 40):
                for y in range(0, h - size, 40):
                    target = (x, y, size, size)
                    with self.subTest(target=target):
                        card = Card()
                        plan = plan_of(card, target)
                        open_share = keep.covered(plan_of(Card(folded=False), target).card, target)
                        self.assertEqual(card.fold.folded, open_share > card_fold.FOLD_SHARE)
                        if card.fold.folded:
                            least = min(key[1] for key, _x, _top in keep.score_corners(
                                self.folded_builder(), w, h, (), target)) / (size * size)
                            self.assertLessEqual(keep.covered(plan.card, target),
                                                 max(least, keep.COVER_LIMIT) + 1e-9)

    def folded_builder(self):
        b = kit.Builder(VIEW, 1.0, 396, kit.UiState(), padding=20)
        b.heading(card_fold.title("Flesh", ["Natural", "Seat, Hand"]), 17, width=b.inner - 72)
        b.close_button("done")
        return b

    def test_the_seated_body_at_1024_x_700(self):
        """The 2.2.0 capture: the body's box takes the middle half of the view."""
        body = (166, 120, 330, 420)
        card = Card()
        plan = plan_of(card, body)
        self.assertTrue(card.fold.folded)
        self.assertLessEqual(keep.covered(plan.card, body), keep.COVER_LIMIT)
        self.assertIsNone(plan.peek)

    def test_the_rule_is_read_once_and_the_persons_choice_stands(self):
        body = (166, 120, 330, 420)
        card = Card()
        plan_of(card, body)
        card.act("expand", None, None)   # A click on the folded title row.
        self.assertFalse(card.fold.folded)
        self.assertTrue(card.fold.chosen)
        plan = plan_of(card, (300, 300, 60, 60))   # The view orbits: nothing folds it again.
        self.assertFalse(card.fold.folded)
        card = Card()
        plan_of(card, (40, 40, 60, 60))             # Clear when it opens: open, and it stays open.
        plan = plan_of(card, body)
        self.assertFalse(card.fold.folded)
        self.assertIsNotNone(plan.peek)

    def test_open_over_its_objects_it_peeks_until_the_pointer_comes_onto_it(self):
        from unittest import mock
        import types
        gpu = types.ModuleType("gpu")
        held = [(0, 0, 1920, 1080)]   # The scissor rectangle, kept as a GPU keeps it.
        gpu.state = SimpleNamespace(
            color_mask_set=lambda *m: None, depth_mask_get=lambda: True, depth_mask_set=lambda value: None,
            blend_set=lambda mode: None, scissor_test_set=lambda on: None, scissor_get=lambda: held[0],
            scissor_set=lambda *a: held.__setitem__(0, a), viewport_get=lambda: (0, 0, 1920, 1080))
        with mock.patch.dict(sys.modules, {"gpu": gpu}):
            from angelo_agent import card_draw
        body = (166, 120, 330, 420)
        card = Card(folded=False)
        ui = kit.UiState()
        plan = plan_of(card, body, ui=ui)
        self.assertIs(plan.peek, ui)
        ui.pointer = None
        self.assertTrue(card_draw.peeking(plan), "the pointer elsewhere: see-through")
        x, y, w, h = plan.card
        ui.pointer = (x + w / 2, y + h / 2)
        self.assertFalse(card_draw.peeking(plan), "the pointer on it: solid")
        ui.pointer = (x - 30, y - 30)
        self.assertTrue(card_draw.peeking(plan))
        faded = card_draw.Faded(SimpleNamespace(shape=lambda *a: seen.append(a[4])), card_draw.PEEK_ALPHA)
        seen = []
        faded.shape(0, 0, 10, 10, (1, 1, 1, 0.5))
        self.assertAlmostEqual(seen[0][3], 0.5 * card_draw.PEEK_ALPHA)
        clear = plan_of(Card(folded=False), (40, 40, 60, 60))
        self.assertIsNone(clear.peek, "clear of its objects: never see-through")

    def test_a_peeking_card_redraws_as_the_pointer_crosses_its_edge(self):
        body = (166, 120, 330, 420)
        card = Card(folded=False)
        state = SimpleNamespace(card=card, ui=kit.UiState(), plan=None, arming=None, window=None, drag=None)
        state.plan = plan_of(card, body, ui=state.ui)
        x, y, w, h = state.plan.card
        redraws = []
        area = SimpleNamespace(tag_redraw=lambda: redraws.append(1))
        card_input.moved(state, (x - 40, y + 10), area=area)
        card_input.moved(state, (x + 10, y + 10), area=area)    # Onto it.
        card_input.moved(state, (x + 20, y + 20), area=area)    # Still on it.
        card_input.moved(state, (x - 40, y + 10), area=area)    # Off it.
        self.assertEqual(len(redraws), 2)

    def test_a_click_on_the_folded_title_row_opens_it(self):
        body = (166, 120, 330, 420)
        card = Card()
        plan = plan_of(card, body)
        x, y, w, h = plan.card
        target = kit.hit_test(plan, x + 30, y + h - 14)
        self.assertEqual(target, ("move", "expand"))
        state = SimpleNamespace(card=card, plan=plan, ui=kit.UiState(pressed=target), pointer=(x + 30, y + h - 14))
        self.assertEqual(card_input.release_action(state, target, target), ("expand", None))

    def test_the_folded_title_says_what_the_card_holds(self):
        self.assertEqual(card_fold.title("Flesh", ["Natural", "", "Seat, Hand"]), "Flesh · Natural · Seat, Hand")


if __name__ == "__main__":
    unittest.main()
