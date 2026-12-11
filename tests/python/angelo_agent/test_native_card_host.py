# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The notice cards' host (card_host.py): the queue and the modal operator's input rules, on a stand-in bpy.

Covered: one card of each kind waits, by priority; a corner card yields to a more important one and comes
back; a card is recorded as shown only when it is on screen; the operator's input rules (hover, a press
released on the same control acts and one released elsewhere does not, a disabled control can't be
clicked, Tab order and wrap, Return with nothing focused, Escape, a click outside What's New), a corner
card that lets the viewport have everything except presses on itself, timers, window events, Blender's
motionless hover refresh and the quit key that always pass through, and a closed card's operator (or one whose
area went) that is woken and ends at once, passing its event on. Pixels are ``test_blender_update_crash``'s.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
from angelo_agent import card_kit as kit  # noqa: E402
from notices_fakes import Notices  # noqa: E402

CARD_RECT = (100, 100, 400, 200)
BUTTONS = {"first": (120, 120, 80, 30), "second": (220, 120, 80, 30)}


class FakeCard(kit.BaseCard):
    """Two buttons and a card rectangle; ``act`` records."""

    def __init__(self, kind="crash", modal=True, priority=100, outside=False):
        self.kind, self.modal, self.priority, self.outside_dismisses = kind, modal, priority, outside
        self.cancel_action, self.default_action = "cancel", None
        self.acts, self.closes = [], []

    def layout(self, view, region_w, region_h, scale, ui):
        plan = kit.Plan(card=CARD_RECT)
        plan.hits = [(rect, action, None) for action, rect in BUTTONS.items()]
        plan.focus_order = [(action, None) for action in BUTTONS]
        return plan

    def act(self, action, value, host):
        self.acts.append(action)
        if action in {"cancel", "second"}:
            host.close(action)

    def closed(self, how):
        self.closes.append(how)


def event(kind, value='NOTHING', x=0, y=0, shift=False):
    return SimpleNamespace(type=kind, value=value, mouse_x=x, mouse_y=y, mouse_prev_y=y, shift=shift)


def middle(name):
    x, y, w, h = BUTTONS[name]
    return x + w / 2, y + h / 2


class HostCase(unittest.TestCase):
    def setUp(self):
        self.notices = Notices(chat_view=SimpleNamespace(_views={}))
        self.n = self.notices.__enter__()
        self.addCleanup(self.notices.__exit__, None, None, None)
        self.host = self.n.card_host
        self.wm = self.n.bpy.context.window_manager
        self.window = self.wm.windows[0]
        self.context = SimpleNamespace(window=self.window, window_manager=self.wm)
        self.host._queue.clear()
        self.host.history.clear()
        self.n.bpy.ops.angelo.card_host = self.invoke

    def invoke(self, mode):
        self.operator = self.host.ANGELO_OT_card_host()
        return self.operator.invoke(self.context, event('NONE'))

    def show(self, card):
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.host._active.plan = card.layout(None, 1200, 800, 1.0, self.host._active.ui)
        return card

    def send(self, *events):
        return [self.operator.modal(self.context, e) for e in events]


class QueueTests(HostCase):
    def test_cards_wait_by_priority_one_of_each_kind(self):
        update, whatsnew, crash = FakeCard("update", False, 10), FakeCard("whatsnew", True, 50), FakeCard("crash", True, 100)
        for card in (update, whatsnew, crash, FakeCard("update", False, 10)):
            self.host.request(card)
        self.assertEqual([c.kind for c in self.host.queued()], ["crash", "whatsnew", "update"])
        self.assertFalse(self.host.pump(lambda: False), "not shown before the window is ready")
        self.assertTrue(self.host.pump(lambda: True))
        self.assertEqual((self.host.active_card(), self.host.history), (crash, ["crash"]))
        self.assertFalse(self.host.pump(lambda: True), "one card at a time")

    def test_a_corner_card_yields_to_a_more_important_one_and_comes_back(self):
        corner = self.show(FakeCard("update", False, 10))
        self.host.request(FakeCard("crash", True, 100))
        self.assertIsNone(self.host.active_card())
        self.assertEqual(corner.closes, ["replaced"])
        self.assertEqual([c.kind for c in self.host.queued()], ["crash", "update"])

    def test_a_canvas_above_the_card_passes_on_what_the_card_takes(self):
        # The showcase (connect_hero) asks before taking an event: its operator may sit above the card's.
        area = self.window.screen.areas[0].as_pointer()
        self.assertFalse(self.host.takes_input(area, 5, 5) or self.host.shown_on(area))
        modal = self.show(FakeCard("crash", True, 100))
        self.assertTrue(self.host.shown_on(area))
        self.assertTrue(self.host.takes_input(area, 5, 5), "A modal card owns its whole 3D view")
        self.assertFalse(self.host.takes_input(area + 1, 5, 5), "Only its own view")
        self.host.close("done")
        self.assertEqual(modal.closes, ["done"])
        self.show(FakeCard("update", False, 10))
        self.assertTrue(self.host.takes_input(area, 150, 150), "A corner card owns its rectangle")
        self.assertFalse(self.host.takes_input(area, 5, 5), "The rest of the view is not the card's")

    def test_a_modal_card_is_never_replaced(self):
        crash = self.show(FakeCard("crash", True, 100))
        self.host.request(FakeCard("other", True, 200))
        self.assertIs(self.host.active_card(), crash)

    def test_a_card_whose_operator_did_not_start_is_not_recorded_as_shown(self):
        self.n.bpy.ops.angelo.card_host = lambda mode: {'CANCELLED'}
        self.host.request(FakeCard())
        self.assertFalse(self.host.pump(lambda: True))
        self.assertEqual(self.host.history, [])

    def test_a_card_that_lost_its_view_returns_when_it_asks_to(self):
        card = self.show(FakeCard())
        card.retry_when_lost = True
        self.host.close("lost")
        self.assertEqual([c.kind for c in self.host.queued()], ["crash"])

    def test_request_deduplicates_against_active_card_of_same_kind(self):
        first_modal = self.show(FakeCard("dup_modal", True, 50))
        self.host.request(FakeCard("dup_modal", True, 50))
        self.assertIs(self.host.active_card(), first_modal)
        self.assertEqual(self.host.queued(), [], "same modal kind already active must not queue behind itself")
        self.host.close("done")
        first = self.show(FakeCard("anime", False, 30))
        second = FakeCard("anime", False, 30)
        self.host.request(second)
        self.assertEqual(self.host.queued(), [second], "non-modal replaces active without requeueing old card")
        self.assertIsNot(self.host.active_card(), first)

    def test_motion_card_editor_fields_blurs_prompt_steps(self):
        from angelo_agent import card_host_input, ui_kit_field as field
        import importlib
        sys.modules.pop("angelo_agent.motion_card", None)
        self.addCleanup(sys.modules.pop, "angelo_agent.motion_card", None)
        motion_card = importlib.import_module("angelo_agent.motion_card")
        card = object.__new__(motion_card.MotionCard)
        card.steps = [[field.FieldState(text="walk forward", editing=True), 4],
                      [field.FieldState(text="turn left", editing=False), 3]]
        self.assertTrue(card_host_input.editing(card))
        self.assertTrue(card_host_input.end_editing(card))
        self.assertFalse(card_host_input.editing(card))
        self.assertFalse(any(fs.editing for fs, _ in card.steps))


class WindowTests(HostCase):
    """A card shows in the window holding the area it asks for, whichever window that is (Media Studio's own)."""

    def setUp(self):
        super().setUp()
        Area, Window = type(self.window.screen.areas[0]), type(self.window)
        self.studio = Area('CONSOLE', 22)
        self.wm.windows.append(Window(pointer=2, areas=[self.studio]))
        self.shown = []
        self.host._show = lambda card, window: self.shown.append((card, window.session_uid)) or True

    def card_over(self, pointer):
        card = FakeCard()
        card.target_area = lambda window: next((a for a in window.screen.areas if a.session_uid == pointer), None)
        return card

    def test_a_card_asked_for_over_an_area_in_another_window_shows_there(self):
        card = self.card_over(self.studio.as_pointer())
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.assertEqual(self.shown, [(card, 2)], "Studio's window, never the main window's 3D view")
        from angelo_agent import card_host_area
        self.assertIs(card_host_area.target_area(self.wm.windows[1], card), self.studio)

    def test_a_card_asked_for_over_preferences_shows_in_its_temporary_window(self):
        self.wm.windows[1].screen.is_temporary = True   # Preferences' own window.
        card = self.card_over(self.studio.as_pointer())
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.assertEqual(self.shown, [(card, 2)])

    def test_a_card_without_an_area_never_falls_back_to_a_temporary_window(self):
        self.wm.windows[0].screen.is_temporary = True
        self.wm.windows[1].screen.areas.append(type(self.studio)('VIEW_3D', 23))
        card = FakeCard()
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.assertEqual(self.shown, [(card, 2)])

    def test_a_card_whose_area_is_nowhere_falls_back_to_a_3d_view(self):
        card = self.card_over(999)
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.assertEqual(self.shown, [(card, 1)])

    def test_a_card_that_asks_for_no_area_shows_over_the_3d_view(self):
        card = FakeCard()
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.assertEqual(self.shown, [(card, 1)])


class InputTests(HostCase):
    def test_hover_then_press_and_release_on_the_same_control_acts(self):
        card = self.show(FakeCard())
        x, y = middle("first")
        self.send(event('MOUSEMOVE', x=x, y=y))
        self.assertEqual((self.host._active.ui.hover, self.window.cursors[-1]), (("first", None), "HAND"))
        self.send(event('LEFTMOUSE', 'PRESS', x, y))
        self.assertEqual(self.host._active.ui.pressed, ("first", None))
        self.send(event('LEFTMOUSE', 'RELEASE', x, y))
        self.assertEqual(card.acts, ["first"])

    def test_a_press_released_elsewhere_does_nothing(self):
        card = self.show(FakeCard())
        x, y = middle("first")
        results = self.send(event('LEFTMOUSE', 'PRESS', x, y), event('LEFTMOUSE', 'RELEASE', x, y + 120))
        self.assertEqual((card.acts, results), ([], [{'RUNNING_MODAL'}, {'RUNNING_MODAL'}]))

    def test_a_control_without_a_hit_area_cannot_be_clicked(self):
        card = self.show(FakeCard())
        self.host._active.plan.hits = [h for h in self.host._active.plan.hits if h[1] != "first"]   # As a disabled one.
        x, y = middle("first")
        self.send(event('MOUSEMOVE', x=x, y=y), event('LEFTMOUSE', 'PRESS', x, y), event('LEFTMOUSE', 'RELEASE', x, y))
        self.assertEqual((card.acts, self.host._active.ui.hover), ([], None))

    def test_tab_walks_the_focus_order_and_wraps_shift_tab_goes_back(self):
        card = self.show(FakeCard())
        ui = self.host._active.ui
        self.send(event('TAB', 'PRESS', 900, 700))
        self.assertEqual((ui.focus, self.host._active.keyboard), (("first", None), True))
        self.send(event('TAB', 'PRESS', 900, 700), event('TAB', 'PRESS', 900, 700))
        self.assertEqual(ui.focus, ("first", None))
        self.send(event('TAB', 'PRESS', 900, 700, shift=True))
        self.assertEqual(ui.focus, ("second", None))
        self.send(event('RET', 'PRESS', 900, 700))
        self.assertEqual(card.acts, ["second"])

    def test_return_with_nothing_focused_does_nothing_and_escape_cancels(self):
        card = self.show(FakeCard())
        self.send(event('RET', 'PRESS', 900, 700), event('SPACE', 'PRESS', 900, 700))
        self.assertEqual(card.acts, [])
        self.send(event('ESC', 'PRESS', 900, 700))
        self.assertEqual((card.acts, card.closes, self.host.active_card()), (["cancel"], ["cancel"], None))

    def test_a_mouse_press_hides_the_focus_ring(self):
        self.show(FakeCard())
        self.send(event('TAB', 'PRESS', 900, 700), event('LEFTMOUSE', 'PRESS', 900, 700))
        self.assertEqual((self.host._active.keyboard, self.host._active.ui.focus), (False, None))

    def test_a_click_outside_whats_new_closes_it(self):
        card = self.show(FakeCard("whatsnew", True, 50, outside=True))
        self.send(event('LEFTMOUSE', 'PRESS', 900, 700))
        self.assertEqual(card.acts, ["cancel"])

    def test_a_modal_card_takes_input_over_the_view_and_passes_it_elsewhere(self):
        self.show(FakeCard())
        self.assertEqual(self.send(event('MIDDLEMOUSE', 'PRESS', 900, 700))[0], {'RUNNING_MODAL'})
        self.assertEqual(self.send(event('MIDDLEMOUSE', 'PRESS', 1300, 700))[0], {'PASS_THROUGH'}, "outside the view")

    def test_a_corner_card_takes_only_presses_on_itself(self):
        card = self.show(FakeCard("update", False, 10))
        inside, outside = (150, 280), (900, 700)
        for kind in ('MIDDLEMOUSE', 'RIGHTMOUSE', 'WHEELUPMOUSE'):
            self.assertEqual(self.send(event(kind, 'PRESS', *outside))[0], {'PASS_THROUGH'}, kind)
            self.assertEqual(self.send(event(kind, 'PRESS', *inside))[0], {'RUNNING_MODAL'}, kind)
        self.assertEqual(self.send(event('LEFTMOUSE', 'PRESS', *inside))[0], {'RUNNING_MODAL'}, "the card's background")
        self.assertEqual(self.send(event('LEFTMOUSE', 'PRESS', *outside))[0], {'PASS_THROUGH'})
        self.assertEqual(self.send(event('MOUSEMOVE', x=inside[0], y=inside[1]))[0], {'PASS_THROUGH'})
        for key in ('ESC', 'TAB', 'RET', 'A'):
            self.assertEqual(self.send(event(key, 'PRESS', *inside))[0], {'PASS_THROUGH'}, key)
        self.assertEqual(card.acts, [])

    def over_the_chat(self, card):
        """``card`` shown over the chat (``card_host_area`` handed it there): its area is a console."""
        self.show(card)
        area = self.window.screen.areas[0]
        area.type, self.host._active.host = 'CONSOLE', 'CONSOLE'
        self.addCleanup(setattr, area, "type", 'VIEW_3D')
        return card

    def test_a_corner_card_over_the_chat_leaves_the_chat_its_input_off_itself(self):
        """Over the chat a corner card takes nothing beside itself: the composer's keys, Esc, presses, wheel turns and
        moves are the chat's (break-it review of card-rtl e959718f024, MUST-1: it froze the whole chat)."""
        card = self.over_the_chat(FakeCard("update", False, 10))
        inside, outside = (150, 280), (900, 700)
        for kind in ('LEFTMOUSE', 'MIDDLEMOUSE', 'WHEELUPMOUSE'):
            self.assertEqual(self.send(event(kind, 'PRESS', *outside))[0], {'PASS_THROUGH'}, kind)
        self.assertEqual(self.send(event('MOUSEMOVE', x=outside[0], y=outside[1]))[0], {'PASS_THROUGH'})
        for key in ('ESC', 'A', 'BACK_SPACE', 'RET'):
            self.assertEqual(self.send(event(key, 'PRESS', *outside))[0], {'PASS_THROUGH'}, key)
        self.assertIs(self.host._active.card, card, "Esc off the card never closes it")
        self.assertEqual(card.acts, [])

    def test_a_corner_card_over_the_chat_takes_everything_on_itself(self):
        """On itself it takes moves and keys too, so nothing of the chat under it highlights or takes a key unseen
        (the review's SHOULD-2: the chat hint passed hover and keys to the Outliner's hidden toggles)."""
        card = self.over_the_chat(FakeCard("update", False, 10))
        inside = (150, 280)
        self.assertEqual(self.send(event('MOUSEMOVE', x=inside[0], y=inside[1]))[0], {'RUNNING_MODAL'})
        for key in ('A', 'BACK_SPACE', 'ESC'):
            self.assertEqual(self.send(event(key, 'PRESS', *inside))[0], {'RUNNING_MODAL'}, key)
        self.assertEqual(self.send(event('LEFTMOUSE', 'PRESS', *inside))[0], {'RUNNING_MODAL'})
        self.assertEqual(card.acts, [], "a key on a corner card is swallowed, never its action")
        self.assertIs(self.host._active.card, card)

    def test_a_modal_card_over_the_chat_still_takes_all(self):
        card = self.over_the_chat(FakeCard())
        self.assertEqual(self.send(event('A', 'PRESS', 900, 700))[0], {'RUNNING_MODAL'})
        self.assertEqual(self.send(event('ESC', 'PRESS', 900, 700))[0], {'RUNNING_MODAL'})
        self.assertEqual(card.acts, ["cancel"])

    def test_other_surfaces_ask_the_same_rule(self):
        """``takes_input``/``takes_keys`` (the chat's blocked notice, the session rail, the showcase) agree with what
        the card's own handler does, over the chat and over the 3D view."""
        self.over_the_chat(FakeCard("update", False, 10))
        pointer = self.host._active.area
        self.assertTrue(self.host.takes_input(pointer, 150, 280))
        self.assertFalse(self.host.takes_input(pointer, 900, 700))
        self.assertTrue(self.host.takes_keys(pointer, 150, 280))
        self.assertFalse(self.host.takes_keys(pointer, 900, 700))
        self.assertFalse(self.host.takes_keys(pointer), "where the pointer is not known: the chat's")
        self.host._active.host = 'VIEW_3D'
        self.assertFalse(self.host.takes_keys(pointer, 150, 280), "over the 3D view a corner card takes no key")
        self.assertTrue(self.host.takes_input(pointer, 150, 280))

    def test_timers_always_pass_through(self):
        self.show(FakeCard())
        for kind in ('TIMER', 'TIMER_REPORT', 'TIMERREGION', 'NONE'):
            self.assertEqual(self.send(event(kind, x=300, y=200))[0], {'PASS_THROUGH'}, kind)

    def test_a_modal_card_passes_blenders_refresh_window_events_and_the_quit_key(self):
        """A quit waits for one motionless move; a card opened after the request sits in front of it."""
        self.show(FakeCard())
        self.wm.keyconfigs = SimpleNamespace(user=SimpleNamespace(keymaps={"Window": SimpleNamespace(keymap_items=[
            SimpleNamespace(idname="wm.quit_blender", active=True, type='Q', value='PRESS', shift=0, ctrl=1, alt=0,
                            oskey=0)])}))
        inside = middle("first")
        refresh = SimpleNamespace(type='MOUSEMOVE', value='NOTHING', mouse_x=inside[0], mouse_y=inside[1],
                                  mouse_prev_x=inside[0], mouse_prev_y=inside[1])
        self.assertEqual(self.send(refresh)[0], {'PASS_THROUGH'})
        self.assertEqual(self.host._active.ui.hover, ("first", None), "after showing its hover")
        moved = SimpleNamespace(**dict(vars(refresh), mouse_prev_x=inside[0] - 3))
        self.assertEqual(self.send(moved)[0], {'RUNNING_MODAL'}, "the person's move stays with the card")
        self.assertEqual(self.send(event('WINDOW_DEACTIVATE', x=300, y=200))[0], {'PASS_THROUGH'})
        quit_key = SimpleNamespace(**dict(vars(event('Q', 'PRESS', *inside)), ctrl=True, alt=False, oskey=False))
        self.assertEqual(self.send(quit_key)[0], {'PASS_THROUGH'})
        self.assertEqual(self.send(event('Q', 'PRESS', *inside))[0], {'RUNNING_MODAL'}, "Q alone stays")

    def test_a_card_that_lost_its_area_passes_its_event_on(self):
        self.show(FakeCard())
        self.window.screen.areas.clear()
        self.assertEqual(self.send(event('MOUSEMOVE', x=300, y=200))[0], {'FINISHED', 'PASS_THROUGH'})

    def test_a_card_whose_area_closed_without_an_event_waits_again(self):
        # The chat hint's own Hide chat closes the chat it stands over; no input may follow (1.0.3 GUI suite).
        card = self.show(FakeCard("chat_hint", False, 5))
        card.retry_when_lost = True
        self.assertFalse(self.host.check_area(), "its area is still there")
        self.window.screen.areas.clear()
        self.assertTrue(self.host.check_area())
        self.assertIsNone(self.host.active_card())
        self.assertEqual(card.closes, ["lost"])
        self.assertEqual(self.host.queued(), [card], "shown again by the next pump, where it belongs now")
        self.assertFalse(self.host.check_area(), "nothing visible: nothing to do")

    def test_a_closed_cards_operator_is_woken_and_ends_passing_its_event_on(self):
        self.show(FakeCard())
        operator = self.operator
        self.host.close("done")
        self.assertEqual(len(self.wm.timers), 1, "a one-shot timer wakes the operator")
        self.assertIs(self.wm.timers[0].window, self.window)
        self.assertEqual(operator.modal(self.context, event('TIMER')), {'FINISHED', 'PASS_THROUGH'})
        self.assertEqual(self.wm.removed_timers, self.wm.timers)
        self.assertEqual(operator.modal(self.context, event('LEFTMOUSE', 'PRESS', 150, 130)), {'FINISHED', 'PASS_THROUGH'})

    def test_the_wake_up_timer_is_removed_by_half_a_second_at_the_latest(self):
        self.show(FakeCard())
        self.host.close("done")
        timers = self.n.bpy.app.timers.registered
        self.assertEqual(timers.get(self.host._end_nudge), 0.5)
        self.assertIsNone(self.host._end_nudge())
        self.assertEqual(self.wm.removed_timers, self.wm.timers, "even when no operator ever saw it")

    def test_opening_a_file_closes_the_card_as_lost_without_a_wake_up(self):
        self.host.register()
        self.assertIn(self.host._load_pre, self.n.bpy.app.handlers.load_pre)
        card = self.show(FakeCard())
        card.retry_when_lost = True
        self.host._load_pre(None)
        self.assertEqual((card.closes, self.host.active_card(), self.wm.timers), (["lost"], None, []))
        self.assertEqual([c.kind for c in self.host.queued()], ["crash"], "shown again once the file is open")
        self.host.unregister()
        self.assertEqual(self.n.bpy.app.handlers.load_pre, [])

    def test_a_cancelled_operator_closes_its_card_and_the_next_one_shows(self):
        """Blender cancels the operator when its window closes (no event reaches it): its card closes as lost, so the
        cards behind it are never held back (2.2.0 audit: with the chat hint off nothing else closed it)."""
        card = self.show(FakeCard())
        card.retry_when_lost = True
        waiting = FakeCard(kind="whats_new", priority=50)
        self.host.request(waiting)
        self.operator.cancel(self.context)
        self.assertEqual((card.closes, self.host.active_card(), self.wm.timers), (["lost"], None, []))
        self.assertEqual([c.kind for c in self.host.queued()], ["crash", "whats_new"], "it asks to come back")
        self.assertTrue(self.host.pump(lambda: True))
        self.assertIs(self.host.active_card(), card)

    def test_an_ended_operators_cancel_leaves_the_card_shown_by_another(self):
        self.show(FakeCard())
        stale = self.host.ANGELO_OT_card_host()   # An operator whose card is not the one showing now.
        stale.cancel(self.context)
        self.assertIsNotNone(self.host.active_card())
        never_started = self.host.ANGELO_OT_card_host()   # Cancelled before invoke gave it a token.
        never_started.cancel(self.context)
        self.assertIsNotNone(self.host.active_card())

    def test_a_card_asked_for_by_a_cards_action_is_asked_from_that_cards_window(self):
        """A card's operator runs with a window and no area, so a card one of its actions asks for would bind nothing;
        it binds the acting card's window and scene (card_scene.asking), and the asking ends with the action."""
        self.window.scene = SimpleNamespace(name="Shot")
        asked, later = FakeCard(kind="whats_new", priority=50), FakeCard(kind="update", priority=40)
        card = self.show(FakeCard())
        card.act = lambda action, value, host: self.host.request(asked)
        self.operator._act("first", None, self.host._active)
        self.assertEqual(asked.opened_window, self.window.as_pointer())
        self.assertEqual(asked.opened_scene().name, "Shot")
        self.host.request(later)   # Outside an action, a context with no area (a timer's) binds nothing.
        self.assertIsNone(getattr(later, "opened_scene", None))

    def test_work_a_card_leaves_to_a_timer_runs_in_its_window_and_area(self):
        card = self.show(FakeCard())
        origin = self.host.Host(self.host._active).origin()
        area = self.window.screen.areas[0]
        self.assertEqual(self.host.context_of(origin),
                         {"window": self.window, "area": area, "region": area.regions[0]})
        self.assertEqual(self.host.context_of((99, origin[1])), {}, "its window closed: the timer's own context")
        self.assertEqual(self.host.context_of(None), {})
        learn = (HERE.parents[2] / "scripts/addons_core/angelo_agent/learn_ui.py").read_text(encoding="utf-8")
        self.assertIn("host.origin()", learn)
        self.assertIn("temp_override(**card_host.context_of(origin))", learn)
        del card

    def test_the_view_reads_the_chat_fonts_at_every_use(self):
        chat = SimpleNamespace(_font=3, _mono=0, wrap=None, shape=None, text=None, stroke=None)
        view = self.n.card_host._View.__new__(self.n.card_host._View)
        view._chat = chat
        self.assertEqual((view._font, view._mono), (3, 3))
        chat._font, chat._mono = 7, 8   # Reloaded after a file was opened or a theme applied.
        self.assertEqual((view._font, view._mono), (7, 8))


class AnimationTests(HostCase):
    def test_a_card_that_stops_animating_is_drawn_once_more_and_the_timer_ends(self):
        """A worker thread ends a card's spinning state (a check or download finishing): the timer's last tick still
        redraws the card's area, so the new state shows without waiting for the person's next event (2026-11-30: the
        In-between card stayed on "Checking this computer..." in an untouched window)."""
        card = self.show(FakeCard("crash", True, 100))
        card.animated = True
        area = self.window.screen.areas[0]
        before = area.redraws
        self.assertEqual(self.host._animate(), self.host.ANIMATION_STEP)
        self.assertEqual(area.redraws, before + 1)
        card.animated = False   # As the worker sets it between two ticks.
        self.assertIsNone(self.host._animate(), "the timer ends once nothing animates")
        self.assertEqual(area.redraws, before + 2, "the last tick draws the state that stopped it")

    def test_a_card_that_opens_spinning_animates_from_the_start(self):
        """A card shown while it animates (a check running on a worker thread) gets the animation timer at once, so
        the state that ends its spinning is drawn without waiting for an event (2026-11-30: the In-between card opened
        on "Checking this computer..." and never redrew in an untouched window)."""
        card = FakeCard("crash", True, 100)
        card.animated = True
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.assertTrue(self.n.bpy.app.timers.is_registered(self.host._animate))


class PopoverRoutingTests(HostCase):
    """MUST-1 (scene check over overlapping sidebar) and MUST-3 (queued keys before redraw)."""

    def _picker_card(self, *, scene_actions=frozenset(), modal=False):
        options = tuple(("w%02d" % i, "World %02d" % i) for i in range(40))
        chosen = []

        class PickerCard(kit.BaseCard):
            kind, priority, cancel_action, default_action = "picker", 50, "close", None
            outside_dismisses = False

            def __init__(self):
                self.modal = modal
                self.scene_actions = scene_actions
                self.open = True
                self.selected = "w00"
                self.error = ""
                self.acts = chosen

            def layout(self, view, region_w, region_h, scale, ui):
                plan = kit.Plan(card=CARD_RECT)
                if self.open:
                    plan.open_select = {
                        "key": "list:pick", "open_action": "toggle", "open_value": None,
                        "option_action": "pick", "options": options, "selected": self.selected,
                        "highlighted": None, "shown": 8, "first": 0, "row_h": 30.0,
                        "panel": (120, 40, 200, 248),
                    }
                    plan.covers = [plan.open_select["panel"]]
                return plan

            def act(self, action, value, host):
                self.acts.append((action, value))
                if action == "pick":
                    self.selected, self.open = value, False
                elif action == "toggle":
                    self.open = not self.open

        return PickerCard()

    def test_keyboard_selection_over_sidebar_and_view_both_respect_scene_check(self):
        """MUST-1: switching window from Scene A to Scene B refuses keyboard selection over BOTH the 3D view and an
        overlapping 3D View sidebar (``keeps_key`` uses the same scene-checked dispatch)."""
        from unittest import mock
        from angelo_agent import card_host_input, card_scene, view_overlap
        scene_a = SimpleNamespace(name="SceneA", session_uid=101)
        scene_b = SimpleNamespace(name="SceneB", session_uid=202)
        self.window.scene = scene_a
        self.n.bpy.data.scenes = [scene_a, scene_b]
        card = self._picker_card(scene_actions=frozenset({"pick"}), modal=False)
        self.show(card)
        card.opened_scene = lambda: scene_a

        # Switch the window to Scene B: both routes MUST refuse the write and set card.error!
        self.window.scene = scene_b
        # Route 1: pointer over the 3D view (over=True).
        with mock.patch.object(view_overlap, "owns", lambda *_a: True):
            self.send(event('RET', 'PRESS', 200, 200))
        self.assertEqual(card.acts, [], "view route must refuse scene-A write while window shows scene B")
        self.assertIn("SceneA", card.error)
        self.assertIsNone(self.host._active.plan.open_select)

        # Route 2: pointer over overlapping 3D View sidebar (over=False -> keeps_key).
        card.open, card.error = True, ""
        self.host._active.plan = card.layout(None, 1200, 800, 1.0, self.host._active.ui)
        self.host._active.ui.popover_swallow = None
        with mock.patch.object(view_overlap, "owns", lambda *_a: False):
            res = self.send(event('RET', 'PRESS', 1100, 200))
        self.assertEqual(res, [{'RUNNING_MODAL'}])
        self.assertEqual(card.acts, [], "sidebar keeps_key route must refuse scene-A write while window shows scene B")
        self.assertIn("SceneA", card.error)

        # Direct keeps_key without explicit dispatch also refuses after scene switch.
        card.open, card.error = True, ""
        self.host._active.plan = card.layout(None, 1200, 800, 1.0, self.host._active.ui)
        self.host._active.ui.popover_swallow = None
        region = self.window.screen.areas[0].regions[0]
        self.assertTrue(card_host_input.keeps_key(
            self.host._active, event('RET', 'PRESS', 1100, 200),
            self.host.Host(self.host._active), region, self.host.POINTER_EVENTS))
        self.assertEqual(card.acts, [], "default keeps_key dispatch must refuse after scene switch")
        self.assertIn("SceneA", card.error)

        # Back on Scene A: sidebar selection succeeds!
        self.window.scene = scene_a
        card.open, card.error = True, ""
        self.host._active.plan = card.layout(None, 1200, 800, 1.0, self.host._active.ui)
        self.host._active.ui.popover_swallow = None
        with mock.patch.object(view_overlap, "owns", lambda *_a: False):
            self.send(event('RET', 'PRESS', 1100, 200))
        self.assertEqual(card.acts, [("pick", "w00")])

    def test_queued_down_and_return_before_redraw_uses_live_highlight_and_closes_immediately(self):
        """MUST-3: Blender drains queued keys before redrawing; Down+Return selects w01, Down+Down+Return selects w02,
        and a second queued Return before redraw does not act again on the closed picker."""
        card = self._picker_card(modal=False)
        self.show(card)
        # Sequence A: Down + Return + extra Return without rebuilding state.plan between events!
        self.send(event('DOWN_ARROW', 'PRESS', 200, 200),
                  event('RET', 'PRESS', 200, 200),
                  event('RET', 'PRESS', 200, 200))
        self.assertEqual(card.acts, [("pick", "w01")])
        self.assertFalse(card.open)
        self.assertIsNone(self.host._active.plan.open_select)

        # Sequence B: Reopen and queue Down + Down + Return without rebuilding state.plan!
        card.acts.clear()
        card.selected, card.open = "w00", True
        self.host._active.ui = kit.UiState()
        self.host._active.plan = card.layout(None, 1200, 800, 1.0, self.host._active.ui)
        self.send(event('DOWN_ARROW', 'PRESS', 200, 200),
                  event('DOWN_ARROW', 'PRESS', 200, 200),
                  event('RET', 'PRESS', 200, 200))
        self.assertEqual(card.acts, [("pick", "w02")])
        self.assertFalse(card.open)

    def _show_real(self, card, width=1200, height=800):
        from test_native_notice_cards import FakeView
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self.host._active.plan = card.layout(FakeView(), width, height, 1.0, self.host._active.ui)
        return self.host._active

    def _prepare_draw(self, width=1200, height=800, extra_regions=()):
        """Wire the stand-in ``bpy.context`` so real ``card_host._draw()`` (including ``plan_key`` caching and
        ``card_host_input.measure``) runs on ``FakeView``."""
        from test_native_notice_cards import FakeView
        area = self.window.screen.areas[0]
        area.width, area.height = width, height
        reg = area.regions[0]
        reg.width, reg.height = width, height
        reg.as_pointer = lambda: 101
        reg.session_uid = 101
        area.regions = [reg] + list(extra_regions)
        self.n.bpy.context.area = area
        self.n.bpy.context.region = reg
        self.n.bpy.context.window = self.window
        self.n.bpy.context.space_data = None
        self.n.bpy.context.preferences.view = SimpleNamespace(use_translate_interface=False)
        self.n.bpy.app.translations = SimpleNamespace(
            locale="en_US",
            pgettext_iface=lambda s, c=None: s,
            pgettext_tip=lambda s, c=None: s,
            pgettext_rpt=lambda s, c=None: s,
            pgettext_data=lambda s, c=None: s,
        )
        self.host._view = FakeView()
        return area

    def _run_draw(self):
        from unittest import mock
        with mock.patch.dict(sys.modules, {
            "angelo_agent.asset_shelf_add": SimpleNamespace(places={}),
            "angelo_agent.connect_hero": SimpleNamespace(paint_beneath=lambda *a: None),
            "bpy_extras": SimpleNamespace(),
            "bpy_extras.view3d_utils": SimpleNamespace(location_3d_to_region_2d=lambda *a: None),
        }), mock.patch.object(self.host.card_draw, "draw", lambda *a: None), \
                mock.patch.object(self.host.card_tips, "draw", lambda *a: None):
            self.host._draw()

    def test_mouse_closed_world_picker_does_not_reapply_or_reopen_on_queued_keys(self):
        """MUST-2: clicking a World in Lights through card_host disables option hits and clears pending option presses
        immediately while keeping the painted cover blocking controls beneath, so a queued double-click, Return, or
        Escape on the SAME plan never applies World twice or reopens the picker."""
        from angelo_agent import light_card
        from test_native_notice_cards import FakeView
        worlds = ["World_%02d" % i for i in range(12)]
        rows = [{"name": "World_00", "type": "WORLD", "energy": 1.0, "on": True, "solo": False, "color": None,
                 "temperature": None, "role": None, "gobo": None, "ies": None}]
        saved_fold = light_card.SESSION["folded"]
        light_card.SESSION["folded"] = False
        self.addCleanup(light_card.SESSION.__setitem__, "folded", saved_fold)
        card = light_card.LightCard(rows=rows, worlds=worlds)
        adjusted = []
        def fake_adjust(action, value, name=None):
            adjusted.append((action, name))
            if action == "USE" and name:
                rows[0]["name"] = name
        card._adjust = fake_adjust
        card.picked, card.open = "World_00", "world"
        state = self._show_real(card)
        opt = next(r for r, a, v in state.plan.hits if (a, v) == ("world", "World_02"))
        cx, cy = opt[0] + opt[2] / 2, opt[1] + opt[3] / 2
        # Queued double-click + Return on World_02 on the SAME plan (no redraw in between!).
        res = self.send(event('LEFTMOUSE', 'PRESS', cx, cy),
                        event('LEFTMOUSE', 'RELEASE', cx, cy),
                        event('LEFTMOUSE', 'PRESS', cx, cy),
                        event('LEFTMOUSE', 'RELEASE', cx, cy),
                        event('RET', 'PRESS', cx, cy))
        self.assertEqual(adjusted, [("USE", "World_02")], "double-click / queued Return must not push a second Undo")
        self.assertIsNone(card.open)
        self.assertIsNone(state.plan.open_select)
        self.assertIsNone(kit.hit_test(state.plan, cx, cy), "closed picker option hits must be disabled immediately")
        self.assertTrue(state.plan.covers, "painted popover cover must keep blocking underlying controls until redraw")
        self.assertEqual(res[2:4], [{'RUNNING_MODAL'}, {'RUNNING_MODAL'}])

        # Pending press on an option cleared immediately if Escape closes the picker before mouse release.
        card.open = "world"
        state.plan = card.layout(FakeView(), 1200, 800, 1.0, state.ui)
        opt4 = next(r for r, a, v in state.plan.hits if (a, v) == ("world", "World_04"))
        cx4, cy4 = opt4[0] + opt4[2] / 2, opt4[1] + opt4[3] / 2
        self.send(event('LEFTMOUSE', 'PRESS', cx4, cy4))
        self.assertEqual(state.ui.pressed, ("world", "World_04"))
        self.send(event('ESC', 'PRESS', cx4, cy4))
        self.assertIsNone(state.ui.pressed, "pending option press must clear immediately when picker closes")
        self.send(event('LEFTMOUSE', 'RELEASE', cx4, cy4))
        self.assertEqual(adjusted, [("USE", "World_02")], "release after picker close must not apply World")

        # Reopen, click World_03, immediately queue Escape on the SAME plan -> never reopens the picker!
        card.open = "world"
        state.ui.popover_swallow = None
        state.plan = card.layout(FakeView(), 1200, 800, 1.0, state.ui)
        opt3 = next(r for r, a, v in state.plan.hits if (a, v) == ("world", "World_03"))
        cx3, cy3 = opt3[0] + opt3[2] / 2, opt3[1] + opt3[3] / 2
        self.send(event('LEFTMOUSE', 'PRESS', cx3, cy3),
                  event('LEFTMOUSE', 'RELEASE', cx3, cy3),
                  event('ESC', 'PRESS', cx3, cy3))
        self.assertIsNone(card.open, "queued Escape after mouse-closed picker must not reopen it")
        self.assertEqual(adjusted, [("USE", "World_02"), ("USE", "World_03")])

    def test_pixel_art_surviving_picker_rebuilds_cache_and_closed_picker_noop_reuses_it(self):
        """MUST-1 + SHOULD-3 + NIT-2: clicking an already-selected Pixel size while Palette is open rebuilds layout
        once on the next draw so keyboard navigation works again, whereas clicking it with Palette closed leaves the
        cached plan clean (0 layout rebuilds)."""
        from angelo_agent import pixel_art_card

        # 1. Closed-picker no-op (SHOULD-3): Palette closed -> click already-selected Pixel size -> 0 layout calls.
        self._prepare_draw(1200, 800)
        acts = SimpleNamespace(run=lambda s: {}, paint=lambda: None, export=lambda: None, painter=lambda r: None)
        pa = pixel_art_card.PixelArtCard("Crate", ("Rock", "Moss"), acts)
        calls = [0]
        real_layout = pa.layout

        def counted_layout(*args, **kwargs):
            calls[0] += 1
            return real_layout(*args, **kwargs)

        pa.layout = counted_layout
        self.host.request(pa)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        d32 = next(r for r, a, v in self.host._active.plan.hits if (a, v) == ("density", 32))
        px, py = d32[0] + d32[2] / 2, d32[1] + d32[3] / 2
        self.send(event('MOUSEMOVE', 'NOTHING', px, py))
        self._run_draw()
        calls[0] = 0
        before_version = pa.version()
        self.send(event('LEFTMOUSE', 'PRESS', px, py), event('LEFTMOUSE', 'RELEASE', px, py))
        self.assertEqual(pa.version(), before_version)
        self._run_draw()
        self.assertEqual(calls[0], 0, "closed-picker no-op must reuse cached layout without calling card.layout")
        self.assertIsNotNone(self.host._active.plan_key)

        # 2. Surviving-picker case (MUST-1 + SHOULD-3): Palette open -> click already-selected Pixel size -> 1 rebuild
        #    and keyboard nav picks "Rock" cleanly (assert user-visible behaviour before metadata).
        pa.palette_open = True
        self._run_draw()
        d32 = next(r for r, a, v in self.host._active.plan.hits if (a, v) == ("density", 32))
        px, py = d32[0] + d32[2] / 2, d32[1] + d32[3] / 2
        self.send(event('MOUSEMOVE', 'NOTHING', px, py))
        self._run_draw()
        calls[0] = 0
        before_version = pa.version()
        self.send(event('LEFTMOUSE', 'PRESS', px, py), event('LEFTMOUSE', 'RELEASE', px, py))
        self.assertEqual(pa.version(), before_version)
        self._run_draw()
        self.send(event('DOWN_ARROW', 'PRESS', px, py), event('RET', 'PRESS', px, py))
        self.assertEqual(pa.spec["from_palette"], "Rock")
        self.assertFalse(pa.palette_open)
        self.assertEqual(calls[0], 1, "surviving-picker invalidation must trigger exactly 1 layout rebuild")
        # Subsequent draw with unchanged state reuses the cache again (0 extra rebuilds).
        self._run_draw()
        calls_after = calls[0]
        self._run_draw()
        self.assertEqual(calls[0], calls_after)

    def test_bake_maps_surviving_picker_keeps_escape_swallow_across_frame(self):
        """MUST-1 + NIT-2: clicking Make a baked material while Packing is open leaves Packing owning dismissal so a
        held Escape before redraw closes Packing and repeats after redraw never cancel Bake Maps."""
        from angelo_agent import bake_maps_card

        self._prepare_draw(1200, 1400)
        self.n.bpy.data.objects = {}
        bake = bake_maps_card.BakeMapsCard(["Cube"], "Cube")
        bake.select_open = True
        bake.missing_uvs = lambda: []
        bake.request = lambda: {"output": "/tmp/bake"}
        self.host.request(bake)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        mat = next(r for r, a, v in self.host._active.plan.hits if a == "material")
        mx, my = mat[0] + mat[2] / 2, mat[1] + mat[3] / 2
        self.send(event('LEFTMOUSE', 'PRESS', mx, my), event('LEFTMOUSE', 'RELEASE', mx, my))
        self.assertTrue(bake.select_open, "Make a baked material leaves Packing open")
        # User-visible behaviour first: Escape before redraw closes Packing without closing Bake Maps.
        self.send(event('ESC', 'PRESS', mx, my))
        self.assertFalse(bake.select_open)
        self.assertIsNotNone(self.host._active)
        # Next frame redraws with Packing closed; held Escape repeat must NEVER cancel Bake Maps!
        self._run_draw()
        esc_rep = SimpleNamespace(type='ESC', value='PRESS', mouse_x=mx, mouse_y=my, mouse_prev_y=my, shift=False,
                                  is_repeat=True)
        self.send(esc_rep, esc_rep)
        self.assertIsNotNone(self.host._active, "held Escape repeat across next frame must not cancel Bake Maps")
        self.assertEqual(self.host._active.ui.popover_swallow, 'ESC')
        self.send(event('ESC', 'RELEASE', mx, my))
        self.assertIsNone(self.host._active.ui.popover_swallow)
        # Fresh Escape now cancels Bake Maps normally.
        self.send(event('ESC', 'PRESS', mx, my))
        self.assertIsNone(self.host._active)

    def test_pixel_art_predraw_open_click_and_held_escape_never_cancels_card(self):
        """MUST-1 (r5): clicking Palette registers its close callback with the shared handler immediately before its
        first draw, so Escape before redraw closes Palette and records gesture swallowing, and a repeat after redraw
        never cancels Pixel Art; toggling closed before redraw releases ownership so Escape cancels normally."""
        from angelo_agent import pixel_art_card

        self._prepare_draw(1200, 800)
        acts = SimpleNamespace(run=lambda s: {}, paint=lambda: None, export=lambda: None, painter=lambda r: None)
        pa = pixel_art_card.PixelArtCard("Crate", ("Rock", "Moss"), acts)
        self.host.request(pa)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        pal = next(r for r, a, v in self.host._active.plan.hits if a == "palette_open")
        px, py = pal[0] + pal[2] / 2, pal[1] + pal[3] / 2
        # Open click + Escape press BEFORE first draw of Palette popover.
        self.send(event('LEFTMOUSE', 'PRESS', px, py), event('LEFTMOUSE', 'RELEASE', px, py))
        self.assertTrue(pa.palette_open)
        self.send(event('ESC', 'PRESS', px, py))
        self.assertFalse(pa.palette_open, "Escape before first draw must dismiss Palette")
        self.assertIsNotNone(self.host._active, "Escape closing pre-draw Palette must not cancel Pixel Art")
        # Redraw, then deliver held Escape repeat from the same gesture: MUST be swallowed!
        self._run_draw()
        esc_rep = SimpleNamespace(type='ESC', value='PRESS', mouse_x=px, mouse_y=py, mouse_prev_y=py, shift=False,
                                  is_repeat=True)
        self.send(esc_rep, esc_rep)
        self.assertIsNotNone(self.host._active, "held Escape repeat after redraw must not cancel Pixel Art")
        self.assertEqual(self.host._active.ui.popover_swallow, 'ESC')
        self.send(event('ESC', 'RELEASE', px, py))
        self.assertIsNone(self.host._active.ui.popover_swallow)
        # Double-click Palette (open then close) before redraw releases ownership so Escape cancels Pixel Art.
        self.send(event('LEFTMOUSE', 'PRESS', px, py), event('LEFTMOUSE', 'RELEASE', px, py),
                  event('LEFTMOUSE', 'PRESS', px, py), event('LEFTMOUSE', 'RELEASE', px, py))
        self.assertFalse(pa.palette_open)
        self.send(event('ESC', 'PRESS', px, py))
        self.assertIsNone(self.host._active, "Escape after closing pre-draw picker must cancel Pixel Art")

    def test_two_painted_pickers_retire_option_hits_by_picker_identity(self):
        """SHOULD-1 (r5): with both Palette and Unwrap painted on a tall Pixel Art card, picking a Palette row retires
        ONLY Palette's option hits (leaving Palette's cover intact and still-open Unwrap's hits active), so a stale
        second click on another old Palette row before redraw never changes the palette while Unwrap still responds."""
        from angelo_agent import pixel_art_card

        self._prepare_draw(1200, 1400)
        acts = SimpleNamespace(run=lambda s: {}, paint=lambda: None, export=lambda: None, painter=lambda r: None)
        pa = pixel_art_card.PixelArtCard("Crate", ("Rock", "Moss"), acts)
        pa.uvs_open = pa.palette_open = pa.unwrap_open = True
        self.host.request(pa)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        plan = self.host._active.plan
        rock = next(r for r, a, v in plan.hits if (a, v) == ("palette_pick", "Rock"))
        moss = next(r for r, a, v in plan.hits if (a, v) == ("palette_pick", "Moss"))
        seams = next(r for r, a, v in plan.hits if (a, v) == ("unwrap_pick", "SEAMS"))
        rx, ry = rock[0] + rock[2] / 2, rock[1] + rock[3] / 2
        mx, my = moss[0] + moss[2] / 2, moss[1] + moss[3] / 2
        sx, sy = seams[0] + seams[2] / 2, seams[1] + seams[3] / 2
        # Pick Rock, then deliver a stale click on Moss before redraw.
        self.send(event('LEFTMOUSE', 'PRESS', rx, ry), event('LEFTMOUSE', 'RELEASE', rx, ry),
                  event('LEFTMOUSE', 'PRESS', mx, my), event('LEFTMOUSE', 'RELEASE', mx, my))
        self.assertEqual(pa.spec["from_palette"], "Rock", "stale click on closed Palette row must not change choice")
        self.assertFalse(pa.palette_open)
        self.assertTrue(pa.unwrap_open, "closed Palette cover click must not dismiss still-open Unwrap")
        self.assertEqual([h for h in plan.hits if h[1] == "palette_pick"], [])
        self.assertTrue([h for h in plan.hits if h[1] == "unwrap_pick"], "still-open Unwrap hits must stay active")
        # Still before redraw, clicking an Unwrap row selects it and closes Unwrap cleanly.
        self.send(event('LEFTMOUSE', 'PRESS', sx, sy), event('LEFTMOUSE', 'RELEASE', sx, sy))
        self.assertEqual(pa.spec["unwrap"], "SEAMS")
        self.assertFalse(pa.unwrap_open)
        self.assertEqual([h for h in plan.hits if h[1] == "unwrap_pick"], [])

    def test_asset_shelf_fits_world_list_unobscured_and_blocks_fully_covered_return(self):
        """MUST-3: in a 720 px 3D view with an overlapping asset shelf, a 40-World list fits strictly above the shelf
        for drawing, hits and keyboard activation (never y=8..40 behind the shelf); if the shelf leaves no room for a
        row, Return cannot commit a hidden World while Escape still dismisses."""
        from angelo_agent import light_card, ui_kit_select
        worlds = ["World_%02d" % i for i in range(40)]
        rows = [{"name": "World_00", "type": "WORLD", "energy": 1.0, "on": True, "solo": False, "color": None,
                 "temperature": None, "role": None, "gobo": None, "ies": None}]
        saved_fold = light_card.SESSION["folded"]
        light_card.SESSION["folded"] = False
        self.addCleanup(light_card.SESSION.__setitem__, "folded", saved_fold)
        shelf = SimpleNamespace(type='ASSET_SHELF', x=0, y=0, width=1200, height=120, is_overlapping=True)
        header = SimpleNamespace(type='HEADER', x=0, y=694, width=1200, height=26, is_overlapping=True)
        self._prepare_draw(1200, 720, extra_regions=(shelf, header))
        card = light_card.LightCard(rows=rows, worlds=worlds)
        adjusted = []
        card._adjust = lambda a, v, name=None: adjusted.append((a, name))
        card.picked, card.open = "World_00", "world"
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        # Jump to END, redraw, and verify World_39 + every drawn/hit row stays strictly clear of shelf and header.
        self.send(event('END', 'PRESS', 200, 400))
        self._run_draw()
        plan = self.host._active.plan
        self.assertIsNotNone(plan.open_select)
        # User-visible hit geometry and selection FIRST (before checking internal metadata keys like bounds).
        world_hits = [(r, v) for r, a, v in plan.hits if a == "world"]
        self.assertTrue(world_hits)
        for r, _v in world_hits:
            self.assertGreaterEqual(r[1], 120.0, "no World option may lie behind the asset shelf")
            self.assertLessEqual(r[1] + r[3], 694.0)
        w39 = next(r for r, v in world_hits if v == "World_39")
        self.assertGreaterEqual(w39[1], 120.0)
        pop_op = next(op for op in plan.ops if op[0] == "kit" and op[1] == "select_popover")
        drawn_panel, drawn_rows = ui_kit_select.popover_rects(
            pop_op[2], len(pop_op[3]["options"]), pop_op[5], pop_op[3]["region_h"],
            pop_op[3]["flip"], bounds=pop_op[3].get("bounds"))
        self.assertEqual(drawn_panel, plan.open_select["panel"])
        self.assertEqual(tuple(drawn_rows), plan.open_select["rows"])
        self.assertGreaterEqual(drawn_panel[1], 120.0, "popover panel must sit above overlapping asset shelf")
        self.assertLessEqual(drawn_panel[1] + drawn_panel[3], 694.0, "popover panel must stay below overlapping header")
        self.assertEqual([r for r, _v in world_hits], drawn_rows, "hits and drawing must share exact fitted rows")
        self.send(event('RET', 'PRESS', 200, 400))
        self.assertEqual(adjusted, [("USE", "World_39")])
        self.assertIsNone(card.open)
        self.host.close("done")

        # Shelf covering the whole viewport band (< 1 row unobstructed): Return must NEVER select a covered World!
        tall_shelf = SimpleNamespace(type='ASSET_SHELF', x=0, y=0, width=1200, height=690, is_overlapping=True)
        self._prepare_draw(1200, 720, extra_regions=(tall_shelf,))
        adjusted.clear()
        card2 = light_card.LightCard(rows=rows, worlds=worlds)
        card2._adjust = lambda a, v, name=None: adjusted.append((a, name))
        card2.picked, card2.open = "World_00", "world"
        self.host.request(card2)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        self.assertIsNone(self.host._active.plan.open_select)
        self.assertIsNotNone(self.host._active.plan.hidden_select)
        self.assertEqual([h for h in self.host._active.plan.hits if h[1] == "world"], [])
        self.send(event('END', 'PRESS', 200, 700), event('RET', 'PRESS', 200, 700))
        self.assertEqual(adjusted, [], "fully shelf-covered list must never commit a World on Return")
        self.send(event('ESC', 'PRESS', 200, 700))
        self.assertIsNone(card2.open, "Escape still dismisses a shelf-hidden picker")

    def test_wheel_timing_and_held_return_through_host_never_commit_unpainted_row(self):
        """MUST-3: hovering a top row with another row keyboard-focused, then wheeling down and pressing Return in the
        same batch must not commit the keyboard row; revealing an offscreen choice requires redraw + fresh press."""
        from angelo_agent import light_card
        from test_native_notice_cards import FakeView
        worlds = ["World_%02d" % i for i in range(40)]
        rows = [{"name": "World_00", "type": "WORLD", "energy": 1.0, "on": True, "solo": False, "color": None,
                 "temperature": None, "role": None, "gobo": None, "ies": None}]
        saved_fold = light_card.SESSION["folded"]
        light_card.SESSION["folded"] = False
        self.addCleanup(light_card.SESSION.__setitem__, "folded", saved_fold)
        card = light_card.LightCard(rows=rows, worlds=worlds)
        adjusted = []
        def fake_adjust(action, value, name=None):
            adjusted.append((action, name))
            if action == "USE" and name:
                rows[0]["name"] = name
        card._adjust = fake_adjust
        card.picked, card.open = "World_00", "world"
        state = self._show_real(card, 800, 320)
        redraw = lambda: setattr(state, "plan", card.layout(FakeView(), 800, 320, 1.0, state.ui))
        self.assertIsNotNone(state.plan.open_select)
        # 1. Focus visible row World_05 via keyboard, hover top row World_01, then wheel down + Return in ONE batch.
        for _ in range(5):
            self.send(event('DOWN_ARROW', 'PRESS', 200, 200))
        redraw()
        opt1 = next(r for r, a, v in state.plan.hits if (a, v) == ("world", "World_01"))
        hx, hy = opt1[0] + opt1[2] / 2, opt1[1] + opt1[3] / 2
        self.send(event('MOUSEMOVE', 'NOTHING', hx, hy))
        self.assertEqual(state.ui.hover, ("world", "World_01"))
        # Wheel down far enough that live scroll excludes World_01 while painted frame still highlights World_01.
        wheel_ev = lambda: SimpleNamespace(type='WHEELDOWNMOUSE', value='PRESS', mouse_x=hx, mouse_y=hy,
                                           mouse_prev_x=hx, mouse_prev_y=hy, shift=False, ctrl=False, alt=False,
                                           oskey=False, is_repeat=False)
        self.send(wheel_ev(), wheel_ev(), wheel_ev(), event('RET', 'PRESS', hx, hy))
        self.assertEqual(adjusted, [], "Return after same-batch wheel must not commit the keyboard row World_05")
        self.assertEqual(card.open, "world")

        # 2. Held Return on offscreen choice: END -> redraw -> wheel back to top -> redraw -> hold Return across redraw.
        state.ui = kit.UiState()
        redraw()
        self.send(event('END', 'PRESS', 200, 200))
        redraw()
        key_name = state.plan.open_select["key"]
        state.ui.scroll[key_name] = 0.0
        redraw()
        self.assertEqual(state.plan.open_select["first"], 0)
        ret_repeat = lambda: SimpleNamespace(type='RET', value='PRESS', mouse_x=200, mouse_y=200, shift=False,
                                             ctrl=False, alt=False, oskey=False, is_repeat=True)
        # First press reveals World_39 without committing.
        self.send(event('RET', 'PRESS', 200, 200))
        self.assertEqual(adjusted, [])
        self.assertGreater(state.ui.scroll[key_name], 0.0)
        # Repeat and even fresh press before redraw must not commit unpainted World_39.
        self.send(ret_repeat(), event('RET', 'PRESS', 200, 200))
        self.assertEqual(adjusted, [], "unpainted row must not commit before redraw")
        # Redraw paints World_39; a repeat from the held reveal press still must not commit!
        redraw()
        self.assertIn("World_39", {v for _r, a, v in state.plan.hits if a == "world"})
        self.send(ret_repeat())
        self.assertEqual(adjusted, [], "repeat of reveal press must not commit after redraw")
        # Release then fresh Return commits World_39!
        self.send(event('RET', 'RELEASE', 200, 200), event('RET', 'PRESS', 200, 200))
        self.assertEqual(adjusted, [("USE", "World_39")])
        self.assertIsNone(card.open)

    def test_hidden_picker_in_bake_maps_and_sky_gates_selection_and_swallows_escape_repeats(self):
        """MUST-1 held-out: when layout hides an open picker in BakeMapsCard or SkyCard, Down/Return cannot select and
        Escape + Escape repeat closes the hidden picker without closing the card."""
        import datetime as dt
        from angelo_agent import bake_maps_card, sky_card
        from test_native_notice_cards import FakeView

        # SkyCard: open When (moment_open), wheel card down until trigger scrolls out of view.
        saved_sky_fold = sky_card.SESSION["folded"]
        sky_card.SESSION["folded"] = False
        self.addCleanup(sky_card.SESSION.__setitem__, "folded", saved_sky_fold)
        sky = sky_card.SkyCard(today=dt.date(2026, 6, 21))
        sky.live = SimpleNamespace(start=lambda *a: None, changed=lambda: None, restore=lambda: None,
                                   refusal=lambda: None)
        sky.moment_open = True
        state = self._show_real(sky, 640, 260)
        redraw_sky = lambda: setattr(state, "plan", sky.layout(FakeView(), 640, 260, 1.0, state.ui))
        box = state.plan.scroll["card"]["rect"]
        px, py = box[0] + 4.0, box[1] + box[3] / 2
        w_down = lambda: SimpleNamespace(type='WHEELDOWNMOUSE', value='PRESS', mouse_x=px, mouse_y=py,
                                         mouse_prev_x=px, mouse_prev_y=py, shift=False, ctrl=False, alt=False,
                                         oskey=False, is_repeat=False)
        for _ in range(30):
            self.send(w_down())
            redraw_sky()
            if state.plan.open_select is None:
                break
        self.assertIsNone(state.plan.open_select)
        self.assertTrue(sky.moment_open)
        before_moment = sky.moment
        self.send(event('DOWN_ARROW', 'PRESS', px, py), event('RET', 'PRESS', px, py))
        self.assertEqual(sky.moment, before_moment)
        esc_repeat = SimpleNamespace(type='ESC', value='PRESS', mouse_x=px, mouse_y=py, shift=False, ctrl=False,
                                     alt=False, oskey=False, is_repeat=True)
        self.send(event('ESC', 'PRESS', px, py))
        self.assertFalse(sky.moment_open)
        redraw_sky()
        self.send(esc_repeat, esc_repeat)
        self.assertIsNotNone(self.host._active, "Escape repeat after closing hidden Sky picker must not close SkyCard")
        self.host.close("done")

        # BakeMapsCard: open Packing (select_open), wheel options until trigger scrolls out of view.
        self.n.bpy.data.objects = {}
        bake = bake_maps_card.BakeMapsCard(["Cube"], "Cube")
        bake.select_open = True
        bake.missing_uvs = lambda: []
        bake.request = lambda: {"output": "/tmp/bake"}
        state = self._show_real(bake, 640, 320)
        redraw_bake = lambda: setattr(state, "plan", bake.layout(FakeView(), 640, 320, 1.0, state.ui))
        skey = next(k for k, b in state.plan.scroll.items() if not b.get("over"))
        box = state.plan.scroll[skey]["rect"]
        bx, by = box[0] + 4.0, box[1] + box[3] / 2
        w_up = lambda: SimpleNamespace(type='WHEELUPMOUSE', value='PRESS', mouse_x=bx, mouse_y=by,
                                       mouse_prev_x=bx, mouse_prev_y=by, shift=False, ctrl=False, alt=False,
                                       oskey=False, is_repeat=False)
        w_dn = lambda: SimpleNamespace(type='WHEELDOWNMOUSE', value='PRESS', mouse_x=bx, mouse_y=by,
                                       mouse_prev_x=bx, mouse_prev_y=by, shift=False, ctrl=False, alt=False,
                                       oskey=False, is_repeat=False)
        for _ in range(30):
            if state.plan.open_select is None:
                break
            self.send(w_up())
            redraw_bake()
        if state.plan.open_select is not None:
            for _ in range(30):
                if state.plan.open_select is None:
                    break
                self.send(w_dn())
                redraw_bake()
        self.assertIsNone(state.plan.open_select)
        self.assertTrue(bake.select_open)
        before_packing = bake.packing
        self.send(event('DOWN_ARROW', 'PRESS', bx, by), event('RET', 'PRESS', bx, by))
        self.assertEqual(bake.packing, before_packing)
        esc_rep_b = SimpleNamespace(type='ESC', value='PRESS', mouse_x=bx, mouse_y=by, shift=False, ctrl=False,
                                    alt=False, oskey=False, is_repeat=True)
        self.send(event('ESC', 'PRESS', bx, by))
        self.assertFalse(bake.select_open)
        redraw_bake()
        self.send(esc_rep_b, esc_rep_b)
        self.assertIsNotNone(self.host._active, "Escape repeat after closing hidden Bake picker must not close card")

    def test_setup_language_picker_predraw_held_escape_grid_and_compact_never_skips_setup(self):
        """MUST-1 (r6): Setup's Language picker (both 3-column grid and compact scrollable list) routes through
        b.register_picker so opening registers menu_close immediately before first draw; held Escape before first draw
        or after draw closes Language and swallows repeats after redraw without skipping Setup."""
        from angelo_agent import setup_card
        from test_native_first_launch_cards import Recorder

        def make_setup():
            outcomes = []
            card = setup_card.SetupCard(Recorder(), outcomes.append)
            return card, outcomes

        # 1. Tall view (3-column grid) AND short view (compact select_popover): pre-draw held Escape + repeat after redraw.
        for label, region_h, expect_grid in (("grid", 960, True), ("compact", 420, False)):
            with self.subTest(layout=label):
                self._prepare_draw(1200, region_h)
                card, outcomes = make_setup()
                self.host.request(card)
                self.assertTrue(self.host.pump(lambda: True))
                try:
                    self._run_draw()
                    trig = next(r for r, a, _v in self.host._active.plan.hits if a == "language_menu")
                    tx, ty = trig[0] + trig[2] / 2, trig[1] + trig[3] / 2
                    # Click Language trigger, then hold Escape BEFORE first draw of the Language menu.
                    self.send(event('LEFTMOUSE', 'PRESS', tx, ty), event('LEFTMOUSE', 'RELEASE', tx, ty))
                    self.assertTrue(card.menu_open)
                    esc_rep = SimpleNamespace(type='ESC', value='PRESS', mouse_x=tx, mouse_y=ty, mouse_prev_y=ty,
                                              shift=False, is_repeat=True)
                    self.send(event('ESC', 'PRESS', tx, ty), esc_rep)
                    self.assertFalse(card.menu_open, f"{label}: pre-draw Escape must close Language menu")
                    self.assertIsNotNone(self.host._active, f"{label}: pre-draw Escape repeat must not skip Setup")
                    self.assertEqual(outcomes, [])
                    # Redraw with menu closed, then deliver Escape repeat from the same held gesture: MUST be swallowed!
                    self._run_draw()
                    self.send(esc_rep, esc_rep)
                    self.assertIsNotNone(self.host._active, f"{label}: Escape repeat after redraw must not skip Setup")
                    self.assertEqual(outcomes, [])
                    self.assertEqual(self.host._active.ui.popover_swallow, 'ESC')
                    self.send(event('ESC', 'RELEASE', tx, ty))
                    self.assertIsNone(self.host._active.ui.popover_swallow)

                    # Now open AND draw the menu, verify layout mode, then hold Escape across redraw.
                    self.send(event('LEFTMOUSE', 'PRESS', tx, ty), event('LEFTMOUSE', 'RELEASE', tx, ty))
                    self.assertTrue(card.menu_open)
                    self._run_draw()
                    if expect_grid:
                        self.assertIsNone(self.host._active.plan.open_select)
                        self.assertTrue(any(a == "language" for _r, a, _v in self.host._active.plan.hits))
                    else:
                        self.assertIsNotNone(self.host._active.plan.open_select)
                    self.send(event('ESC', 'PRESS', tx, ty), esc_rep)
                    self.assertFalse(card.menu_open)
                    self.assertIsNotNone(self.host._active)
                    self._run_draw()
                    self.send(esc_rep, esc_rep)
                    self.assertIsNotNone(self.host._active, f"{label}: post-draw Escape repeat must not skip Setup")
                    self.assertEqual(outcomes, [])
                    self.send(event('ESC', 'RELEASE', tx, ty))
                    # Fresh Escape with menu closed skips Setup normally.
                    self.send(event('ESC', 'PRESS', tx, ty))
                    self.assertIsNone(self.host._active)
                    self.assertEqual(outcomes, ["skip"])
                finally:
                    if self.host._active is not None:
                        self.host.close("done")

        # 2. Drawn 3-column grid still supports clicking / picking a language cleanly and retiring grid hits.
        self._prepare_draw(1200, 960)
        card_g, _ = make_setup()
        card_g.menu_open = True
        self.host.request(card_g)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        ja_rect = next(r for r, a, v in self.host._active.plan.hits if a == "language" and v.startswith("ja"))
        jx, jy = ja_rect[0] + ja_rect[2] / 2, ja_rect[1] + ja_rect[3] / 2
        self.send(event('LEFTMOUSE', 'PRESS', jx, jy), event('LEFTMOUSE', 'RELEASE', jx, jy))
        self.assertFalse(card_g.menu_open)
        self.assertTrue(card_g.effects.language().startswith("ja"))
        self.assertEqual([h for h in self.host._active.plan.hits if h[1] == "language"], [])
        self.host.close("done")

    def test_tension_map_rest_switch_closes_shape_key_picker_and_frees_home_and_done(self):
        """MUST-2 (r6): switching Tension Map Rest shape to Original while Shape Key picker is open closes self.picking
        immediately through the shared path so Home before redraw passes through to the viewport and a single click on
        Done after redraw closes the card."""
        from angelo_agent import tension_map_card, tension_map_logic as tlogic

        class LiveFakeTensionSource:
            def __init__(self):
                self.rest = "SHAPE_KEY"
                self.shape_key = "Basis"
                self.shape_keys = ("Basis", "Smile", "Frown")

            def snapshot(self):
                return tlogic.Snapshot(names=("Body",), rest_sources=(self.rest,), shape_key=self.shape_key,
                                       shape_keys=self.shape_keys, attribute="tension", shown=True,
                                       values=(0.25, 0.25, 0.85))

            def apply(self, action, value):
                if action == "rest":
                    self.rest = value
                elif action == "shape_key":
                    self.shape_key = value

        for predraw in (False, True):
            with self.subTest(predraw=predraw):
                self._prepare_draw(1200, 900)
                src = LiveFakeTensionSource()
                card = tension_map_card.TensionCard(src)
                self.host.request(card)
                self.assertTrue(self.host.pump(lambda: True))
                try:
                    self._run_draw()
                    key_trig = next(r for r, a, _v in self.host._active.plan.hits if a == "key_open")
                    kx, ky = key_trig[0] + key_trig[2] / 2, key_trig[1] + key_trig[3] / 2
                    self.send(event('LEFTMOUSE', 'PRESS', kx, ky), event('LEFTMOUSE', 'RELEASE', kx, ky))
                    self.assertTrue(card.picking)
                    if not predraw:
                        self._run_draw()
                        self.assertIsNotNone(self.host._active.plan.open_select)
                    orig = next(r for r, a, v in self.host._active.plan.hits if (a, v) == ("rest", "ORIGINAL"))
                    ox, oy = orig[0] + orig[2] / 2, orig[1] + orig[3] / 2
                    self.send(event('LEFTMOUSE', 'PRESS', ox, oy), event('LEFTMOUSE', 'RELEASE', ox, oy))
                    self.assertEqual(src.rest, "ORIGINAL")
                    # User-visible behaviour FIRST: Home before redraw reaches viewport (PASS_THROUGH), NOT swallowed!
                    res = self.send(event('HOME', 'PRESS', 100, 100))
                    self.assertEqual(res, [{'PASS_THROUGH'}], "Home before redraw must reach viewport")
                    # AFTER redraw: single click on Done closes Tension Map!
                    self._run_draw()
                    done = next(r for r, a, _v in self.host._active.plan.hits if a == "done")
                    dx, dy = done[0] + done[2] / 2, done[1] + done[3] / 2
                    self.send(event('LEFTMOUSE', 'PRESS', dx, dy), event('LEFTMOUSE', 'RELEASE', dx, dy))
                    self.assertIsNone(self.host._active, "single Done click after redraw must close Tension Map")
                    self.assertFalse(card.picking, "removing Shape Key trigger must close picker immediately")
                finally:
                    if self.host._active is not None:
                        self.host.close("done")

        # Refused scene action (wrong scene): Rest shape stays SHAPE_KEY so picker stays open.
        self._prepare_draw(1200, 900)
        src_r = LiveFakeTensionSource()
        card_r = tension_map_card.TensionCard(src_r)
        shot, other = SimpleNamespace(name="Shot"), SimpleNamespace(name="Other")
        self.window.scene = shot
        card_r.opened_scene, card_r.opened_window = (lambda: shot), self.window.as_pointer()
        card_r.picking = True
        self.host.request(card_r)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        self.window.scene = other   # Switch scene after opening so "rest" is refused by card_scene.
        orig = next(r for r, a, v in self.host._active.plan.hits if (a, v) == ("rest", "ORIGINAL"))
        ox, oy = orig[0] + orig[2] / 2, orig[1] + orig[3] / 2
        self.send(event('LEFTMOUSE', 'PRESS', ox, oy), event('LEFTMOUSE', 'RELEASE', ox, oy))
        self.assertEqual(src_r.rest, "SHAPE_KEY")
        self.assertTrue(card_r.picking, "refused rest switch must leave Shape Key picker open")
        self.host.close("done")

    def test_covered_lower_picker_row_blocks_return_after_escape_before_redraw(self):
        """SHOULD-1 (r6): when picker B's painted panel covers picker A's highlighted row, pressing Escape closes B
        (leaving B's painted cover intact until redraw); pressing Return before redraw must not commit A's covered row,
        whereas after redraw a fresh Return commits it."""
        class TwoOverlappingPickersCard(kit.BaseCard):
            kind, modal, priority = "overlap_pickers", False, 10

            def __init__(self):
                self.a_open = True
                self.b_open = True
                self.picked_a = "A1"
                self.picked_b = "B1"

            def version(self):
                return (self.a_open, self.b_open, self.picked_a, self.picked_b)

            def layout(self, view, rw, rh, scale, ui):
                b = kit.Builder(view, scale, 320, ui, padding=16)
                b.select("a_open", None, [("A1", "Alpha 1"), ("A2", "Alpha 2"), ("A3", "Alpha 3")], self.picked_a,
                         open=lambda: self.a_open, option_action="a_pick", close_action="a_close")
                b.y -= 28 * scale   # Overlap B's trigger/popover directly over A's popover.
                b.select("b_open", None, [("B1", "Beta 1"), ("B2", "Beta 2"), ("B3", "Beta 3")], self.picked_b,
                         open=lambda: self.b_open, option_action="b_pick", close_action="b_close")
                return b.place(20, rh - 40, False, (rw, rh))

            def act(self, action, value, host):
                if action == "a_close":
                    self.a_open = False
                elif action == "b_close":
                    self.b_open = False
                elif action == "a_pick":
                    self.picked_a, self.a_open = value, False
                elif action == "b_pick":
                    self.picked_b, self.b_open = value, False
                host.redraw()

        self._prepare_draw(1200, 800)
        card = TwoOverlappingPickersCard()
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        try:
            self._run_draw()
            plan = self.host._active.plan
            self.assertEqual(len(plan.open_selects), 2)
            # Close upper picker B with Escape (B's cover remains painted until redraw).
            self.send(event('ESC', 'PRESS', 100, 100), event('ESC', 'RELEASE', 100, 100))
            self.assertFalse(card.b_open)
            self.assertTrue(card.a_open)
            # User-visible behaviour FIRST: Return on lower picker A under B's painted cover must NOT commit!
            self.send(event('DOWN_ARROW', 'PRESS', 100, 100), event('RET', 'PRESS', 100, 100),
                      event('RET', 'RELEASE', 100, 100))
            self.assertEqual(card.picked_a, "A1", "Return must not commit a row still covered by a painted upper cover")
            self.assertTrue(card.a_open)
            self.assertTrue(plan.open_selects[0].get("above_covers"), "lower picker must record covers painted above it")
            # After redraw (B's cover gone), fresh Return commits A2!
            self._run_draw()
            self.send(event('RET', 'PRESS', 100, 100), event('RET', 'RELEASE', 100, 100))
            self.assertEqual(card.picked_a, "A2")
            self.assertFalse(card.a_open)
        finally:
            if self.host._active is not None:
                self.host.close("done")

    def test_pending_mouse_press_bound_to_picker_identity_never_transfers_across_pickers(self):
        """SHOULD-2 (r6/r7): with distinct opener values (same option action/value so the base assigns distinct keys
        and keeps picker A's row hittable after Escape closes picker B), pressing a row in picker B, closing B with
        Escape while holding LEFTMOUSE, and releasing over picker A's matching row must never dispatch picker A."""
        from angelo_agent import card_host_input

        class SharedActionPickersCard(kit.BaseCard):
            kind, modal, priority = "shared_action_pickers", False, 10

            def __init__(self):
                self.a_open = True
                self.b_open = True
                self.picks = []

            def version(self):
                return (self.a_open, self.b_open, tuple(self.picks))

            def layout(self, view, rw, rh, scale, ui):
                b = kit.Builder(view, scale, 320, ui, padding=16)
                b.select("open_pick", "first", [("same", "Same"), ("other", "Other")], "other",
                         open=lambda: self.a_open, option_action="pick", close_action="a_close")
                b.gap(4)
                b.select("open_pick", "second", [("same", "Same"), ("other", "Other")], "other",
                         open=lambda: self.b_open, option_action="pick", close_action="b_close")
                return b.place(20, rh - 40, False, (rw, rh))

            def act(self, action, value, host):
                if action == "a_close":
                    self.a_open = False
                elif action == "b_close":
                    self.b_open = False
                elif action == "pick":
                    self.picks.append(value)
                host.redraw()

        self._prepare_draw(1200, 800)
        card = SharedActionPickersCard()
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        same_hits = [h for h in self.host._active.plan.hits if (h[1], h[2]) == ("pick", "same")]
        self.assertEqual(len(same_hits), 2)
        hit_a, hit_b = same_hits[0], same_hits[1]
        self.assertNotEqual(hit_a.select_key, hit_b.select_key)
        # Press on picker B's "same", close B with Escape -> A's row stays hittable, release over A must NOT dispatch!
        bx, by = hit_b[0][0] + hit_b[0][2] / 2, hit_b[0][1] + hit_b[0][3] / 2
        ax, ay = hit_a[0][0] + hit_a[0][2] / 2, hit_a[0][1] + hit_a[0][3] / 2
        self.send(event('LEFTMOUSE', 'PRESS', bx, by))
        self.send(event('ESC', 'PRESS', bx, by), event('ESC', 'RELEASE', bx, by))
        self.assertFalse(card.b_open)
        self.assertEqual(kit.hit_test(self.host._active.plan, ax, ay), ("pick", "same"),
                         "picker A's matching row must stay hittable after Escape closes picker B")
        self.send(event('LEFTMOUSE', 'RELEASE', ax, ay))
        self.assertEqual(card.picks, [], "releasing after closing picker B must never activate picker A's matching row")
        self.assertIsNone(card_host_input.release_action(
            self.host._active, ("pick", "same"), ("pick", "same"),
            pressed_select=hit_b.select_key, hit_select=hit_a.select_key))
        self.host.close("done")

    def test_picker_keys_derive_from_trigger_identity_independent_of_registration_order(self):
        """SHOULD-1 (r7): two pickers sharing option_action and open_value=None with distinct open_action derive keys
        from trigger identity independently of registration order; omitting picker 1 on redraw drops its live dismissal
        ownership, never reassigns picker 1's key to picker 2, and never transfers a pending press."""
        from angelo_agent import card_host_input

        class OrderIndependentPickersCard(kit.BaseCard):
            kind, modal, priority = "order_independent_pickers", False, 10

            def __init__(self):
                self.show_a = True
                self.a_open = True
                self.b_open = True
                self.picks = []

            def version(self):
                return (self.show_a, self.a_open, self.b_open, tuple(self.picks))

            def layout(self, view, rw, rh, scale, ui):
                b = kit.Builder(view, scale, 320, ui, padding=16)
                if self.show_a:
                    b.select("a_open", None, [("same", "Same"), ("other", "Other")], "other",
                             open=lambda: self.a_open, option_action="pick", close_action="a_close")
                    b.gap(4)
                b.select("b_open", None, [("same", "Same"), ("other", "Other")], "other",
                         open=lambda: self.b_open, option_action="pick", close_action="b_close")
                return b.place(20, rh - 40, False, (rw, rh))

            def act(self, action, value, host):
                if action == "a_close":
                    self.a_open = False
                elif action == "b_close":
                    self.b_open = False
                elif action == "pick":
                    self.picks.append(value)
                host.redraw()

        self._prepare_draw(1200, 800)
        card = OrderIndependentPickersCard()
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        same_hits = [h for h in self.host._active.plan.hits if (h[1], h[2]) == ("pick", "same")]
        self.assertEqual(len(same_hits), 2)
        hit_a, hit_b = same_hits[0], same_hits[1]
        key_a, key_b = hit_a.select_key, hit_b.select_key
        self.assertNotEqual(key_a, key_b)
        ax, ay = hit_a[0][0] + hit_a[0][2] / 2, hit_a[0][1] + hit_a[0][3] / 2
        self.send(event('LEFTMOUSE', 'PRESS', ax, ay))
        self.assertEqual(self.host._active.ui.pressed_select, key_a)
        # Redraw omitting picker A while picker B stays open -> picker B keeps key_b, never takes key_a!
        card.show_a = False
        self._run_draw()
        b_hits = [h for h in self.host._active.plan.hits if (h[1], h[2]) == ("pick", "same")]
        self.assertEqual(len(b_hits), 1)
        self.assertEqual(b_hits[0].select_key, key_b, "omitting picker A must never transfer key_a to picker B")
        self.assertNotEqual(b_hits[0].select_key, key_a)
        self.assertNotIn(key_a, self.host._active.ui.live_selects or {})
        self.assertIsNone(card_host_input.release_action(
            self.host._active, ("pick", "same"), ("pick", "same"),
            pressed_select=key_a, hit_select=b_hits[0].select_key))
        bx, by = b_hits[0][0][0] + b_hits[0][0][2] / 2, b_hits[0][0][1] + b_hits[0][0][3] / 2
        self.send(event('LEFTMOUSE', 'RELEASE', bx, by))
        self.assertEqual(card.picks, [])
        self.host.close("done")

    def test_source_removal_closes_picker_across_cards(self):
        """MUST-2 sweep (r6): collapsing Pixel Art UVs, switching Scatter mode to selection, hiding UV Checker, or
        turning off Sky Until/Custom closes the removed picker immediately and releases dismissal ownership."""
        import datetime as dt
        from angelo_agent import pixel_art_card, scatter_card, sky_card, uv_checker_card

        # 1. PixelArtCard: collapse UVs while Unwrap picker is open.
        self._prepare_draw(1200, 1200)
        acts = SimpleNamespace(run=lambda s: {}, paint=lambda: None, export=lambda: None, painter=lambda r: None)
        pa = pixel_art_card.PixelArtCard("Crate", ("Rock",), acts)
        pa.uvs_open = pa.unwrap_open = True
        self.host.request(pa)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        uvs_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "uvs")
        self.send(event('LEFTMOUSE', 'PRESS', uvs_btn[0] + 4, uvs_btn[1] + 4),
                  event('LEFTMOUSE', 'RELEASE', uvs_btn[0] + 4, uvs_btn[1] + 4))
        self.assertFalse(pa.unwrap_open)
        self.assertFalse(kit.has_live_popover(self.host._active.plan, self.host._active.ui))
        self.send(event('ESC', 'PRESS', 10, 10))
        self.assertIsNone(self.host._active, "Escape after collapsing UVs must cancel modal PixelArtCard directly")

        # 2. ScatterCard: switch mode from biome to selection while Biome picker is open.
        self._prepare_draw(1200, 1200)
        sc = scatter_card.ScatterCard("Ground", [])
        sc.biome_open = True
        self.host.request(sc)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        sel_btn = next(r for r, a, v in self.host._active.plan.hits if (a, v) == ("mode", "selection"))
        self.send(event('LEFTMOUSE', 'PRESS', sel_btn[0] + 4, sel_btn[1] + 4),
                  event('LEFTMOUSE', 'RELEASE', sel_btn[0] + 4, sel_btn[1] + 4))
        self.assertFalse(sc.biome_open)
        self.assertFalse(kit.has_live_popover(self.host._active.plan, self.host._active.ui))
        self.host.close("done")

        # 3. UVCheckerCard: toggle show off while UV layer picker is open.
        area = self._prepare_draw(1200, 1200)
        scene = SimpleNamespace(name="Scene", camera=None)
        self.n.bpy.context.scene = self.window.scene = scene
        self.window.workspace = None
        uv_cfg = uv_checker_card._Defaults()
        uv_cfg.show = True
        area.spaces.active._pointer = 77
        area.spaces.active.uv_checker = uv_cfg
        uv = uv_checker_card.UVCheckerCard(77, uv_map_names=("UVMap", "LightMap"))
        uv.select_open = True
        self.host.request(uv)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        show_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "show")
        self.send(event('LEFTMOUSE', 'PRESS', show_btn[0] + 4, show_btn[1] + 4),
                  event('LEFTMOUSE', 'RELEASE', show_btn[0] + 4, show_btn[1] + 4))
        self.assertFalse(uv_cfg.show)
        self.assertFalse(uv.select_open)
        self.assertFalse(kit.has_live_popover(self.host._active.plan, self.host._active.ui))
        self.assertEqual(self.send(event('HOME', 'PRESS', 10, 10)), [{'PASS_THROUGH'}])
        self.host.close("done")

        # 4. SkyCard: Through off compatibility check (NIT: kept alongside Weather->Star handoff replay below).
        self._prepare_draw(1200, 1200)
        self.n.bpy.context.scene = self.window.scene = SimpleNamespace(name="Scene", camera=None)
        self.window.workspace = None
        saved_fold = sky_card.SESSION["folded"]
        sky_card.SESSION["folded"] = False
        self.addCleanup(sky_card.SESSION.__setitem__, "folded", saved_fold)
        sky = sky_card.SkyCard(today=dt.date(2026, 6, 21))
        sky.live = SimpleNamespace(start=lambda *a: None, changed=lambda: None, restore=lambda: None,
                                   refusal=lambda: None)
        sky.through = sky.until_open = True
        self.host.request(sky)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        thr_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "through")
        self.send(event('LEFTMOUSE', 'PRESS', thr_btn[0] + 4, thr_btn[1] + 4),
                  event('LEFTMOUSE', 'RELEASE', thr_btn[0] + 4, thr_btn[1] + 4))
        self.assertFalse(sky.until_open)
        self.assertFalse(kit.has_live_popover(self.host._active.plan, self.host._active.ui))
        self.send(event('ESC', 'PRESS', 10, 10))
        self.assertIsNone(self.host._active, "Escape after turning off Through must close modal SkyCard directly")

    def test_sky_weather_to_star_handoff_and_predraw_escape(self):
        """NIT (r7): Sky Weather (look_open) -> Star (star_open) handoff closes Weather cleanly and owns pre-draw
        Escape + repeat without closing SkyCard or scheduling a preview rebuild (fails on parent 04f37212af8)."""
        import datetime as dt
        from angelo_agent import sky_card

        self._prepare_draw(1200, 1200)
        self.n.bpy.context.scene = self.window.scene = SimpleNamespace(name="Scene", camera=None)
        self.window.workspace = None
        saved_fold = sky_card.SESSION["folded"]
        sky_card.SESSION["folded"] = False
        self.addCleanup(sky_card.SESSION.__setitem__, "folded", saved_fold)
        sky2 = sky_card.SkyCard(today=dt.date(2026, 6, 21))
        live_changes = []
        sky2.live = SimpleNamespace(start=lambda *a: None, changed=lambda: live_changes.append(1),
                                    restore=lambda: None, refusal=lambda: None)
        self.host.request(sky2)
        self.assertTrue(self.host.pump(lambda: True))
        self._run_draw()
        look_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "look_open")
        star_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "star_open")
        self.send(event('LEFTMOUSE', 'PRESS', look_btn[0] + 4, look_btn[1] + 4),
                  event('LEFTMOUSE', 'RELEASE', look_btn[0] + 4, look_btn[1] + 4))
        self.assertTrue(sky2.look_open)
        self.assertFalse(sky2.star_open)
        # Click Star trigger directly while Weather is open -> Weather closes cleanly, Star opens, pre-draw Esc closes Star!
        self.send(event('LEFTMOUSE', 'PRESS', star_btn[0] + 4, star_btn[1] + 4),
                  event('LEFTMOUSE', 'RELEASE', star_btn[0] + 4, star_btn[1] + 4))
        self.assertFalse(sky2.look_open, "opening Star must hand off and close Weather")
        self.assertTrue(sky2.star_open)
        live_changes.clear()
        esc_rep = SimpleNamespace(type='ESC', value='PRESS', mouse_x=10, mouse_y=10, mouse_prev_y=10, shift=False,
                                  is_repeat=True)
        self.send(event('ESC', 'PRESS', 10, 10), esc_rep)
        self.assertFalse(sky2.star_open, "pre-draw Escape must close Star picker")
        self.assertIsNotNone(self.host._active, "pre-draw Escape must close Star picker, not SkyCard")
        self.assertEqual(live_changes, [], "closing Star picker must not schedule a live sky preview rebuild")
        self._run_draw()
        self.send(esc_rep, event('ESC', 'RELEASE', 10, 10))
        self.assertIsNotNone(self.host._active, "Escape repeat after redraw must stay swallowed")
        self.send(event('ESC', 'PRESS', 10, 10))
        self.assertIsNone(self.host._active, "fresh Escape after Star closes must close SkyCard")

    def test_tension_map_navigation_keypresses_trigger_zero_snapshots_and_layout_takes_one(self):
        """MUST-3 (r7): Tension Map caches Shape Key picker availability from the existing layout snapshot and refreshes
        on source change/activation, so open layout takes 1 snapshot (not 4) and keyboard navigation presses over the
        viewport trigger 0 Live.snapshot() calls (UV Checker also triggers 0 settings lookups during navigation)."""
        from angelo_agent import tension_map_card, tension_map_logic as tlogic, uv_checker_card

        class CountingTensionSource:
            def __init__(self):
                self.calls = 0
                self.rest = "SHAPE_KEY"
                self.shape_key = "Basis"
                self.shape_keys = ("Basis", "Smile", "Frown", "Blink", "Jaw")

            def snapshot(self):
                self.calls += 1
                return tlogic.Snapshot(names=("Body",), rest_sources=(self.rest,), shape_key=self.shape_key,
                                       shape_keys=self.shape_keys, attribute="tension", shown=True,
                                       values=(0.25, 0.25, 0.85))

            def apply(self, action, value):
                if action == "rest":
                    self.rest = value
                elif action == "shape_key":
                    self.shape_key = value

        self._prepare_draw(1200, 900)
        src = CountingTensionSource()
        card = tension_map_card.TensionCard(src)
        self.host.request(card)
        self.assertTrue(self.host.pump(lambda: True))
        try:
            self._run_draw()
            key_trig = next(r for r, a, _v in self.host._active.plan.hits if a == "key_open")
            kx, ky = key_trig[0] + key_trig[2] / 2, key_trig[1] + key_trig[3] / 2
            self.send(event('LEFTMOUSE', 'PRESS', kx, ky), event('LEFTMOUSE', 'RELEASE', kx, ky))
            self._run_draw()
            self.assertTrue(card.picking)
            self.assertIsNotNone(self.host._active.plan.open_select)
            # Navigation keypresses over the viewport must trigger ZERO snapshot() calls!
            src.calls = 0
            for k in ('DOWN_ARROW', 'DOWN_ARROW', 'UP_ARROW', 'END', 'HOME', 'PAGE_DOWN', 'PAGE_UP'):
                res = self.send(event(k, 'PRESS', 100, 100))
                self.assertEqual(res, [{'RUNNING_MODAL'}])
            self.assertEqual(src.calls, 0, "navigation keypresses must trigger 0 Live.snapshot() calls")
            picker_key = self.host._active.plan.open_select["key"]
            self.assertIn(picker_key, self.host._active.ui.list_highlights)
            # Open layout itself must take exactly 1 snapshot (reusing it for open/available, not 4!).
            src.calls = 0
            card.layout(self.host._view, 1200, 900, 1.0, self.host._active.ui)
            self.assertEqual(src.calls, 1, "open TensionCard.layout() must take exactly 1 snapshot")
        finally:
            if self.host._active is not None:
                self.host.close("done")

        # UVCheckerCard: navigation keypresses must also trigger 0 settings/window walks!
        area = self._prepare_draw(1200, 900)
        scene = SimpleNamespace(name="Scene", camera=None)
        self.n.bpy.context.scene = self.window.scene = scene
        self.window.workspace = None
        uv_cfg = uv_checker_card._Defaults()
        uv_cfg.show = True
        area.spaces.active._pointer = 88
        area.spaces.active.uv_checker = uv_cfg
        settings_reads = []

        class CountingUVCard(uv_checker_card.UVCheckerCard):
            @property
            def settings(self):
                settings_reads.append(1)
                return super().settings

        uv = CountingUVCard(88, uv_map_names=("UVMap", "LightMap", "Detail"))
        self.host.request(uv)
        self.assertTrue(self.host.pump(lambda: True))
        try:
            self._run_draw()
            trig = next(r for r, a, _v in self.host._active.plan.hits if a == "uv_open")
            tx, ty = trig[0] + trig[2] / 2, trig[1] + trig[3] / 2
            self.send(event('LEFTMOUSE', 'PRESS', tx, ty), event('LEFTMOUSE', 'RELEASE', tx, ty))
            self._run_draw()
            self.assertIsNotNone(self.host._active.plan.open_select)
            settings_reads.clear()
            for k in ('DOWN_ARROW', 'UP_ARROW', 'END', 'HOME'):
                self.assertEqual(self.send(event(k, 'PRESS', 100, 100)), [{'RUNNING_MODAL'}])
            self.assertEqual(len(settings_reads), 0, "UV Checker nav keypresses must trigger 0 settings lookups")
        finally:
            if self.host._active is not None:
                self.host.close("done")

    def test_choice_widen_to_segments_activates_segment_on_first_click_without_draw_mutation(self):
        """Option (c): opening a Builder.choice dropdown at narrow width on Shape Key Toolkit (plus Anime & Hand Grab)
        and widening so it renders segments must never call card.act() inside _draw, must release live picker dismissal
        ownership on redraw, and clicking a widened segment activates it on the very first click."""
        from angelo_agent import anime_card, hand_grab_card, shape_key_card

        class FakeSource:
            def __init__(self, snap):
                self._snap = snap

            def snapshot(self):
                return self._snap

            def apply(self, *_a):
                return True, "ok"

        cases = (
            (shape_key_card.ShapeKeyCard(FakeSource(shape_key_card.Snapshot(active_name="Body", key_count=3))),
             "sync_mode", "COPY_VALUES", lambda c: c.sync_mode),
            (anime_card.AnimeCard(FakeSource(anime_card.Snapshot(names=("Cube",)))),
             "style", "NPR_LIGHT", lambda c: c.style),
            (hand_grab_card.HandGrabCard(FakeSource(hand_grab_card.Snapshot(armature="Rig", props=("Cup",)))),
             "clearance", "2mm", lambda c: c.clearance),
        )
        for card, choice_name, target_value, getter in cases:
            with self.subTest(card=card.kind, choice=choice_name):
                card.fold.folded = False
                area = self._prepare_draw(260, 900)
                reg = area.regions[0]
                self.host.request(card)
                self.assertTrue(self.host.pump(lambda: True))
                self.operator.report = lambda *a: None
                try:
                    self._run_draw()
                    trig = next(r for r, a, v in self.host._active.plan.hits if (a, v) == ("choice_open", choice_name))
                    tx, ty = trig[0] + trig[2] / 2, trig[1] + trig[3] / 2
                    self.send(event('LEFTMOUSE', 'PRESS', tx, ty), event('LEFTMOUSE', 'RELEASE', tx, ty))
                    self._run_draw()
                    self.assertEqual(card.open_choice, choice_name)
                    self.assertIsNotNone(self.host._active.plan.open_select)
                    draw_acts = []
                    orig_act = card.act
                    card.act = lambda a, v, h, _orig=orig_act: (draw_acts.append((a, v)), _orig(a, v, h))[1]
                    area.width = reg.width = 1200
                    self._run_draw()
                    card.act = orig_act
                    self.assertEqual(draw_acts, [], f"{card.kind}: _draw must never invoke card.act() on widen")
                    self.assertIsNone(self.host._active.plan.open_select)
                    self.assertFalse(kit.has_live_popover(self.host._active.plan, self.host._active.ui))
                    seg = next(r for r, a, v in self.host._active.plan.hits if (a, v) == (choice_name, target_value))
                    sx, sy = seg[0] + seg[2] / 2, seg[1] + seg[3] / 2
                    self.send(event('LEFTMOUSE', 'PRESS', sx, sy), event('LEFTMOUSE', 'RELEASE', sx, sy))
                    self.assertEqual(getter(card), target_value, f"{card.kind}: 1st click on segment must activate")
                    self.assertIsNone(card.open_choice)
                finally:
                    if self.host._active is not None:
                        self.host.close("done")

    def test_opening_second_picker_closes_previous_picker_and_routes_keys_to_new_picker(self):
        """MUST-1 (r11): activating a different picker opener closes the previously open picker through its registered
        close callback, retires its option hits by identity while keeping painted covers until redraw, never calls
        card.act() during draw, and routes End+Return to the newly opened picker only (Pixel Art and generic card)."""
        from angelo_agent import pixel_art_card

        # 1. Pixel Art: UVs expanded, open Unwrap then open Palette via the live host route.
        self._prepare_draw(1200, 1200)
        acts = SimpleNamespace(run=lambda s: {}, paint=lambda: None, export=lambda: None, painter=lambda r: None)
        pa = pixel_art_card.PixelArtCard("Crate", ("Rock", "Moss"), acts)
        pa.uvs_open = True
        self.host.request(pa)
        self.assertTrue(self.host.pump(lambda: True))
        try:
            self._run_draw()
            unwrap_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "unwrap_open")
            ux, uy = unwrap_btn[0] + unwrap_btn[2] / 2, unwrap_btn[1] + unwrap_btn[3] / 2
            self.send(event('LEFTMOUSE', 'PRESS', ux, uy), event('LEFTMOUSE', 'RELEASE', ux, uy))
            self._run_draw()
            self.assertTrue(pa.unwrap_open)
            self.assertFalse(pa.palette_open)
            self.assertEqual(self.host._active.plan.open_select["option_action"], "unwrap_pick")
            unwrap_covers = list(self.host._active.plan.covers)
            self.assertTrue(unwrap_covers)
            pal_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "palette_open")
            px, py = pal_btn[0] + pal_btn[2] / 2, pal_btn[1] + pal_btn[3] / 2
            self.send(event('LEFTMOUSE', 'PRESS', px, py), event('LEFTMOUSE', 'RELEASE', px, py))
            # Before redraw: Unwrap closed via unwrap_close, its hits retired, painted cover intact until redraw.
            self.assertFalse(pa.unwrap_open, "opening Palette must close Unwrap through its registered callback")
            self.assertTrue(pa.palette_open)
            self.assertEqual([h for h in self.host._active.plan.hits if h[1] == "unwrap_pick"], [],
                             "Unwrap option hits must be retired immediately on switching openers")
            self.assertEqual(self.host._active.plan.covers, unwrap_covers,
                             "painted covers must remain intact until redraw")
            draw_acts = []
            orig_act = pa.act
            pa.act = lambda a, v, h, _orig=orig_act: (draw_acts.append((a, v)), _orig(a, v, h))[1]
            self._run_draw()
            pa.act = orig_act
            self.assertEqual(draw_acts, [], "_draw must never call card.act()")
            self.assertEqual(len(self.host._active.plan.open_selects), 1)
            self.assertEqual(self.host._active.plan.open_select["option_action"], "palette_pick")
            self.send(event('END', 'PRESS', 100, 100), event('END', 'RELEASE', 100, 100),
                      event('RET', 'PRESS', 100, 100), event('RET', 'RELEASE', 100, 100))
            self.assertEqual(pa.spec["from_palette"], "Moss", "End+Return must act on Palette")
            self.assertEqual(pa.spec["unwrap"], "SMART", "Unwrap value must stay unchanged")
            self.assertFalse(pa.palette_open)
            self.assertFalse(pa.unwrap_open)
        finally:
            if self.host._active is not None:
                self.host.close("done")

        # 2. Generic two-picker card whose act() never closes picker A when opening picker B: fixed in shared layer.
        class TwoIndependentPickersCard(kit.BaseCard):
            kind, modal, priority = "two_indep_pickers", True, 20

            def __init__(self):
                self.a_open = self.b_open = False
                self.picked_a, self.picked_b = "A1", "B1"

            def version(self):
                return (self.a_open, self.b_open, self.picked_a, self.picked_b)

            def layout(self, view, rw, rh, scale, ui):
                b = kit.Builder(view, scale, 360, ui, padding=16)
                b.select("b_open", None, [("B1", "Beta 1"), ("B2", "Beta 2"), ("B3", "Beta 3")], self.picked_b,
                         open=lambda: self.b_open, option_action="b_pick", close_action="b_close")
                b.gap(160)
                b.select("a_open", None, [("A1", "Alpha 1"), ("A2", "Alpha 2"), ("A3", "Alpha 3")], self.picked_a,
                         open=lambda: self.a_open, option_action="a_pick", close_action="a_close")
                return b.place(20, rh - 40, True, (rw, rh))

            def act(self, action, value, host):
                if action == "a_open":
                    self.a_open = not self.a_open
                elif action == "a_close":
                    self.a_open = False
                elif action == "a_pick":
                    self.picked_a, self.a_open = value, False
                elif action == "b_open":
                    self.b_open = not self.b_open
                elif action == "b_close":
                    self.b_open = False
                elif action == "b_pick":
                    self.picked_b, self.b_open = value, False
                host.redraw()

        self._prepare_draw(1200, 1200)
        generic = TwoIndependentPickersCard()
        self.host.request(generic)
        self.assertTrue(self.host.pump(lambda: True))
        try:
            self._run_draw()
            a_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "a_open")
            self.send(event('LEFTMOUSE', 'PRESS', a_btn[0] + 4, a_btn[1] + 4),
                      event('LEFTMOUSE', 'RELEASE', a_btn[0] + 4, a_btn[1] + 4))
            self._run_draw()
            self.assertTrue(generic.a_open)
            b_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "b_open")
            self.send(event('LEFTMOUSE', 'PRESS', b_btn[0] + 4, b_btn[1] + 4),
                      event('LEFTMOUSE', 'RELEASE', b_btn[0] + 4, b_btn[1] + 4))
            self.assertFalse(generic.a_open, "shared picker layer must close A when opener B activates")
            self.assertTrue(generic.b_open)
            self._run_draw()
            self.send(event('END', 'PRESS', 100, 100), event('END', 'RELEASE', 100, 100),
                      event('RET', 'PRESS', 100, 100), event('RET', 'RELEASE', 100, 100))
            self.assertEqual(generic.picked_b, "B3", "End+Return must act on B only")
            self.assertEqual(generic.picked_a, "A1", "A must remain unchanged")
            self.assertFalse(generic.a_open)
            self.assertFalse(generic.b_open)
        finally:
            if self.host._active is not None:
                self.host.close("done")

    def test_uv_checker_header_disable_clears_uv_map_picker_without_draw_act(self):
        """MUST-2 (r11): opening UV Map, disabling the checker from the viewport header, redrawing (with zero
        card.act() calls during draw), and re-enabling Show (or header toggle) must keep UV Map closed."""
        from unittest import mock
        import angelo_agent
        from angelo_agent import uv_checker_card

        had_uv_checker = hasattr(angelo_agent, "uv_checker")
        saved_uv_checker = getattr(angelo_agent, "uv_checker", None)
        self.addCleanup(lambda: setattr(angelo_agent, "uv_checker", saved_uv_checker) if had_uv_checker
                        else (delattr(angelo_agent, "uv_checker") if hasattr(angelo_agent, "uv_checker") else None))
        with mock.patch.dict(sys.modules, {"angelo_agent.chat_toggle": SimpleNamespace(redraw_top_bars=lambda: None)}):
            from angelo_agent import uv_checker
            area = self._prepare_draw(1200, 1200)
            scene = SimpleNamespace(name="Scene", camera=None)
            self.n.bpy.context.scene = self.window.scene = scene
            self.window.workspace = None
            uv_cfg = uv_checker_card._Defaults()
            uv_cfg.show = True
            area.spaces.active.type = 'VIEW_3D'
            area.spaces.active._pointer = 77
            area.spaces.active.uv_checker = uv_cfg
            uv = uv_checker_card.UVCheckerCard(77, uv_map_names=("UVMap", "LightMap"))
            self.host.request(uv)
            self.assertTrue(self.host.pump(lambda: True))
            try:
                self._run_draw()
                # 1. Open UV Map, disable from viewport header, redraw, re-enable via card Show -> stays closed.
                trig = next(r for r, a, _v in self.host._active.plan.hits if a == "uv_open")
                self.send(event('LEFTMOUSE', 'PRESS', trig[0] + 4, trig[1] + 4),
                          event('LEFTMOUSE', 'RELEASE', trig[0] + 4, trig[1] + 4))
                self._run_draw()
                self.assertTrue(uv.select_open)
                self.assertIsNotNone(self.host._active.plan.open_select)

                header_ctx = SimpleNamespace(space_data=area.spaces.active, window=self.window)
                from qa_operator import stand_in
                toggle = stand_in(uv_checker.ANGELO_OT_uv_checker_toggle)   # The header's button, as Blender calls it.
                uv_checker.ANGELO_OT_uv_checker_toggle.execute(toggle, header_ctx)
                self.assertFalse(uv_cfg.show)
                self.assertFalse(uv.select_open, "disabling checker from header must clear picker state immediately")
                self.assertFalse(kit.has_live_popover(self.host._active.plan, self.host._active.ui))
                self.assertEqual([h for h in self.host._active.plan.hits if h[1] == "uv_map"], [])

                draw_acts = []
                orig_act = uv.act
                uv.act = lambda a, v, h, _orig=orig_act: (draw_acts.append((a, v)), _orig(a, v, h))[1]
                self._run_draw()
                uv.act = orig_act
                self.assertEqual(draw_acts, [], "_draw must never dispatch card.act()")
                self.assertIsNone(self.host._active.plan.open_select)

                show_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "show")
                self.send(event('LEFTMOUSE', 'PRESS', show_btn[0] + 4, show_btn[1] + 4),
                          event('LEFTMOUSE', 'RELEASE', show_btn[0] + 4, show_btn[1] + 4))
                self._run_draw()
                self.assertTrue(uv_cfg.show)
                self.assertFalse(uv.select_open, "re-enabling Show after header disable must keep UV Map closed")
                self.assertIsNone(self.host._active.plan.open_select)
                self.assertFalse(kit.has_live_popover(self.host._active.plan, self.host._active.ui))

                # 2. Open UV Map, disable from header, redraw, re-enable from header -> stays closed.
                trig = next(r for r, a, _v in self.host._active.plan.hits if a == "uv_open")
                self.send(event('LEFTMOUSE', 'PRESS', trig[0] + 4, trig[1] + 4),
                          event('LEFTMOUSE', 'RELEASE', trig[0] + 4, trig[1] + 4))
                self._run_draw()
                self.assertTrue(uv.select_open)
                uv_checker.ANGELO_OT_uv_checker_toggle.execute(toggle, header_ctx)
                self._run_draw()
                uv_checker.ANGELO_OT_uv_checker_toggle.execute(toggle, header_ctx)
                self._run_draw()
                self.assertTrue(uv_cfg.show)
                self.assertFalse(uv.select_open)
                self.assertIsNone(self.host._active.plan.open_select)

                # 3. Direct property disable outside operator -> redraw (no draw act) -> card Show -> stays closed.
                trig = next(r for r, a, _v in self.host._active.plan.hits if a == "uv_open")
                self.send(event('LEFTMOUSE', 'PRESS', trig[0] + 4, trig[1] + 4),
                          event('LEFTMOUSE', 'RELEASE', trig[0] + 4, trig[1] + 4))
                self._run_draw()
                self.assertTrue(uv.select_open)
                uv_cfg.show = False
                draw_acts = []
                uv.act = lambda a, v, h, _orig=orig_act: (draw_acts.append((a, v)), _orig(a, v, h))[1]
                self._run_draw()
                uv.act = orig_act
                self.assertEqual(draw_acts, [])
                show_btn = next(r for r, a, _v in self.host._active.plan.hits if a == "show")
                self.send(event('LEFTMOUSE', 'PRESS', show_btn[0] + 4, show_btn[1] + 4),
                          event('LEFTMOUSE', 'RELEASE', show_btn[0] + 4, show_btn[1] + 4))
                self._run_draw()
                self.assertTrue(uv_cfg.show)
                self.assertFalse(uv.select_open)
                self.assertIsNone(self.host._active.plan.open_select)
            finally:
                if self.host._active is not None:
                    self.host.close("done")

    def test_decals_right_then_return_consumed_by_painted_picker_over_viewport_and_sidebar(self):
        """SHOULD-3 (r11): replaying Decals Right then Return while the painted Where-it-shows picker is open over
        both the 3D viewport and an overlapping sidebar consumes Right, keeps the selected picture put, and applies
        Return only to that picture's saved mask while leaving the other picture's saved mask untouched."""
        from unittest import mock
        from angelo_agent import decal_card, decal_spec, view_overlap

        saved_fold = decal_card.SESSION["folded"]
        decal_card.SESSION["folded"] = False
        self.addCleanup(decal_card.SESSION.__setitem__, "folded", saved_fold)

        class FakePictures:
            def __init__(self):
                self.masks = {"image:first": "AUTO", "image:second": "DARK"}
                self.choices = []

            def listed(self):
                return [
                    (decal_spec.Item("image:first", "IMAGE", "First", (), 1.0, image="First", use="COLOR",
                                     mask=self.masks["image:first"], pixels=(256, 256)), self.masks["image:first"]),
                    (decal_spec.Item("image:second", "IMAGE", "Second", (), 1.0, image="Second", use="COLOR",
                                     mask=self.masks["image:second"], pixels=(256, 256)), self.masks["image:second"]),
                ]

            def choose(self, item_id, use, mask):
                self.choices.append((item_id, use, mask))
                self.masks[item_id] = mask
                return self.listed()

            def painter(self, _item):
                return lambda _rect: None

        area = self._prepare_draw(1200, 900)
        reg = area.regions[0]
        sidebar = SimpleNamespace(type='UI', x=920, y=0, width=280, height=900, is_overlapping=True)
        area.regions.append(sidebar)
        self.assertTrue(view_overlap.owns(area, reg, 100, 100))
        self.assertFalse(view_overlap.owns(area, reg, 1050, 400))

        with mock.patch.object(decal_card.card_keep_clear, "view_screen",
                               lambda *_a: decal_card.card_keep_clear.NOTHING):
            for route_name, px, py in (("viewport", 100, 100), ("overlapping_sidebar", 1050, 400)):
                with self.subTest(route=route_name):
                    pics = FakePictures()
                    card = decal_card.DecalCard("", 0, False, lambda _i: None, lambda *_a: None, lambda *_a: None,
                                                pictures=pics, start="image:first")
                    self.host.request(card)
                    self.assertTrue(self.host.pump(lambda: True))
                    try:
                        self._run_draw()
                        self.assertEqual(card.item, "image:first")
                        trig = next(r for r, a, _v in self.host._active.plan.hits if a == "mask_open")
                        self.send(event('LEFTMOUSE', 'PRESS', trig[0] + 4, trig[1] + 4),
                                  event('LEFTMOUSE', 'RELEASE', trig[0] + 4, trig[1] + 4))
                        self._run_draw()
                        self.assertTrue(card.select_open)
                        self.assertEqual(self.host._active.plan.open_select["option_action"], "mask")
                        # Move highlight to ALPHA, then replay Right followed by Return over this route.
                        res = self.send(event('DOWN_ARROW', 'PRESS', px, py), event('DOWN_ARROW', 'RELEASE', px, py),
                                        event('RIGHT_ARROW', 'PRESS', px, py), event('RIGHT_ARROW', 'RELEASE', px, py),
                                        event('RET', 'PRESS', px, py), event('RET', 'RELEASE', px, py))
                        self.assertEqual(res, [{'RUNNING_MODAL'}] * 6)
                        self.assertEqual(card.item, "image:first",
                                         f"{route_name}: painted picker must consume Right so selected picture stays put")
                        self.assertEqual(pics.masks["image:first"], "ALPHA",
                                         f"{route_name}: Return must save the highlighted mask on the selected picture")
                        self.assertEqual(pics.masks["image:second"], "DARK",
                                         f"{route_name}: second picture's saved mask must remain untouched")
                        self.assertEqual(pics.choices, [("image:first", "COLOR", "ALPHA")])
                        self.assertFalse(card.select_open)
                        # Plain Right then Return without stepping: keeps picture put and saves current mask on first.
                        self._run_draw()
                        trig = next(r for r, a, _v in self.host._active.plan.hits if a == "mask_open")
                        self.send(event('LEFTMOUSE', 'PRESS', trig[0] + 4, trig[1] + 4),
                                  event('LEFTMOUSE', 'RELEASE', trig[0] + 4, trig[1] + 4))
                        self._run_draw()
                        self.send(event('RIGHT_ARROW', 'PRESS', px, py), event('RIGHT_ARROW', 'RELEASE', px, py),
                                  event('RET', 'PRESS', px, py), event('RET', 'RELEASE', px, py))
                        self.assertEqual(card.item, "image:first")
                        self.assertEqual(pics.masks, {"image:first": "ALPHA", "image:second": "DARK"})
                        self.assertFalse(card.select_open)
                        # Control check: once closed, Right navigates Decals to the second picture.
                        self._run_draw()
                        self.send(event('RIGHT_ARROW', 'PRESS', 100, 100), event('RIGHT_ARROW', 'RELEASE', 100, 100))
                        self.assertEqual(card.item, "image:second")
                    finally:
                        if self.host._active is not None:
                            self.host.close("done")


if __name__ == "__main__":
    unittest.main()

