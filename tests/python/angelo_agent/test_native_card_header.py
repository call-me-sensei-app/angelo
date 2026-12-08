# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A card's header controls, for every card (card_kit_header, card_host_input; doc/angelo/ui_kit.rst): the title bar
drags a card that names a ``drag_action`` (UI/UX audit FL-7), including a quick drag whose moves Blender folds into one,
never out of the view or under its headers, and a release after a drag acts on nothing while a click on the title bar
is its own (2.2.0 card kit review, SHOULD-4); icon-only controls name themselves in a tooltip that belongs to the
control under the pointer (FL-3). A minimal card on the notice cards' fake view; no Blender."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
from angelo_agent import card_host_input as card_input, card_kit as kit, card_tips  # noqa: E402
from test_native_notice_cards import VIEW  # noqa: E402


class Card(kit.BaseCard):
    """A corner card with a draggable title bar, a collapse chevron, an x, a row with its own x and a Done button that
    shares the x's action (as many cards' do)."""
    kind, modal, priority, cancel_action = "test", False, 1, "done"
    drag_action = "move"

    def __init__(self):
        self.anchor = None

    def drag(self, x, top):
        self.anchor = (x, top)

    def layout(self, view, region_w, region_h, scale, ui):
        def plan(size):
            b = kit.Builder(view, size, 380 * size, ui)
            b.title_handle("move", 52 * size, click="title")
            b.collapse_button("collapse", False)
            b.close_button("done")
            b.heading("Card", 17, width=b.inner - 72 * size)
            top = b.y
            height = b.list_row("row", "Seat", "Seat", trailing=("space", 32), clickable=False)
            b.row_close_button("drop", "Seat", top, height, tip="Remove Seat")
            b.buttons([("done", None, "Done", "primary", True)])
            x, top = self.anchor or (region_w - b.width - 20 * size, 20 * size + b.height())
            return b.place(x, top, False, (region_w, region_h))
        return kit.fit(plan, region_w, region_h, scale)

    def act(self, action, value, host):
        pass


def layout(card, ui=None, region=(1600, 900)):
    return card.layout(VIEW, region[0], region[1], 1.0, ui or kit.UiState())


def rects(plan, key):
    return [rect for rect, *hit in plan.hits if tuple(hit) == key]


class DragTests(unittest.TestCase):
    def state(self, card):
        return SimpleNamespace(card=card, ui=kit.UiState(), plan=layout(card), drag=None)

    def test_the_title_bar_drags_the_card(self):
        card = Card()
        state = self.state(card)
        x, y, w, h = state.plan.card
        title = (x + 40, y + h - 20)
        self.assertEqual(kit.hit_test(state.plan, *title), ("move", "title"))
        self.assertEqual(card_input.pointer_for(card, ("move", None)), "SCROLL_XY")
        state.ui.pressed, state.pointer = ("move", None), title
        for step in range(1, 5):
            self.assertTrue(card_input.dragged(state, (title[0] - 30 * step, title[1] + 10 * step), SimpleNamespace(
                tag_redraw=lambda: None)))
        self.assertEqual(layout(card).card[:2], (x - 120, y + 40))

    def test_a_quick_drag_whose_moves_were_folded_moves_all_the_way(self):
        """Blender folds the moves queued since its last pass into one: the first move after the press can be the
        last, and counts from where the pointer was pressed."""
        card = Card()
        state = self.state(card)
        x, y, w, h = state.plan.card
        state.ui.pressed, state.pointer = ("move", None), (x + 40, y + h - 20)
        card_input.dragged(state, (x + 40 - 200, y + h - 20 + 50), SimpleNamespace(tag_redraw=lambda: None))
        self.assertEqual(layout(card).card[:2], (x - 200, y + 50))

    def test_a_card_dragged_far_away_stays_in_the_view_below_its_headers(self):
        """Pushed past every edge, the title bar stays in reach: inside the view and under the headers drawn over its
        top; the next drag starts from where it is drawn, so there is no slack to win back."""
        card = Card()
        for far in ((-5000, 5000), (5000, -5000), (5000, 5000), (-5000, -5000)):
            state = self.state(card)
            state.ui.top_inset = 60.0
            x, y, w, h = state.plan.card
            state.ui.pressed, state.pointer = ("move", "title"), (x + 40, y + h - 20)
            card_input.dragged(state, (x + 40 + far[0], y + h - 20 + far[1]), SimpleNamespace(tag_redraw=lambda: None))
            self.assertIsNone(card_input.release_action(state, ("move", "title"), None), "a release after a drag acts on "
                              "nothing, wherever it is let go")
            state.plan = layout(card, state.ui)   # The next draw: laid out where the last move took it, then anchored.
            card_input.rebased(state)
            cx, cy, cw, ch = layout(card, state.ui).card
            self.assertTrue(0 <= cx and cx + cw <= 1600 and 0 <= cy, far)
            self.assertLessEqual(cy + ch, 900 - 60 - 12 + 1e-6, far)
            self.assertEqual(card.anchor, (cx, cy + ch), "anchored where it is drawn")

    def test_a_click_on_the_title_bar_is_its_own(self):
        """A press and a release without a move (under ``DRAG_SLOP``) is the title bar's click (a folded card opens);
        never the drag's action."""
        card = Card()
        state = self.state(card)
        x, y, w, h = state.plan.card
        state.ui.pressed, state.pointer = ("move", "title"), (x + 40, y + h - 20)
        card_input.dragged(state, (x + 41, y + h - 21), SimpleNamespace(tag_redraw=lambda: None))
        self.assertIsNone(card.anchor, "a twitch is not a drag")
        self.assertEqual(card_input.release_action(state, ("move", "title"), ("move", "title")), ("title", None))
        self.assertEqual(card_input.release_action(state, ("done", None), ("done", None)), ("done", None))
        self.assertIsNone(card_input.release_action(state, ("done", None), None), "let go elsewhere: nothing")

    def test_a_drag_let_go_before_a_redraw_stays_where_it_was_let_go(self):
        """The moves and the release can all arrive before the card is drawn again (a quick flick; a GUI suite's
        simulated events): the card is anchored on the layout its last move made, never on the plan drawn before
        the drag, which would put it back."""
        card = Card()
        state = self.state(card)
        x, y, w, h = state.plan.card
        state.ui.pressed, state.pointer = ("move", "title"), (x + 40, y + h - 20)
        area = SimpleNamespace(tag_redraw=lambda: None)
        for step in range(1, 11):
            card_input.dragged(state, (x + 40 - 12 * step, y + h - 20), area)
        self.assertIsNone(card_input.release_action(state, ("move", "title"), ("move", "title")))
        state.plan = layout(card)   # The next draw lays it out, then anchors it (card_host_input.sync).
        card_input.rebased(state)
        self.assertEqual(layout(card).card[:2], (x - 120, y))

    def test_the_host_drags_by_the_pointer_on_screen(self):
        """Right to left the card is mirrored about itself: the hit test maps the pointer (``layout_x``), the drag must
        not, or a move right would move the card left and run away from the pointer (review SHOULD-1)."""
        source = (HERE.parents[2] / "scripts/addons_core/angelo_agent/card_host.py").read_text()
        self.assertIn("card_input.moved(state, (x, y), area=area, screen=screen)", source)
        self.assertIn("state.pointer = target, False, None, screen", source)

    def test_moves_without_a_press_on_the_title_bar_drag_nothing(self):
        card = Card()
        state = self.state(card)
        state.ui.pressed = ("done", None)
        self.assertFalse(card_input.dragged(state, (10, 10), SimpleNamespace(tag_redraw=lambda: None)))
        self.assertIsNone(card.anchor)


class TooltipTests(unittest.TestCase):
    """Header buttons name themselves through ``card_tips`` with their place in the card."""

    def test_icon_controls_name_themselves(self):
        plan = layout(Card())
        self.assertEqual(plan.tips[("done", None)], card_tips.CLOSE)
        self.assertEqual(plan.tips[("collapse", None)], ("Collapse", "Angelo"))
        self.assertEqual(plan.tips[("drop", "Seat")], "Remove Seat")
        self.assertNotIn(("row", "Seat"), plan.tips)
        self.assertEqual(card_tips.text(("Collapse", "Angelo")), "Collapse")

    def test_the_tooltip_belongs_to_the_control_under_the_pointer(self):
        """The x and Done share "done": the x's tooltip shows over the x, none over the worded Done."""
        ui = kit.UiState()
        ui.hover, ui.hover_since = ("done", None), 0.0
        plan = layout(Card(), ui)
        x_button, done = sorted(rects(plan, ("done", None)), key=lambda rect: -rect[1])   # The x is higher (y up).
        ui.pointer = (x_button[0] + 2, x_button[1] + 2)
        self.assertEqual(card_tips.due(plan, ui, now=10.0), (x_button, card_tips.CLOSE))
        ui.pointer = (done[0] + 2, done[1] + 2)
        self.assertIsNone(card_tips.due(plan, ui, now=10.0))
        ui.pointer = None   # The keyboard's focus on it: the icon's place still decides where the tip stands.
        ui.focus = ("done", None)
        self.assertEqual(card_tips.due(plan, ui, now=10.0)[0], x_button)

if __name__ == "__main__":
    unittest.main()
