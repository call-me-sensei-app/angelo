# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A key aimed at a chat control that went away does nothing, and a focus a draw moved is never the person's.

Evidence (review of first-key-lands in R1): Return aimed at a chat control that vanished between Tab and Return (a call
cancelled, a row that moved) fell through to the composer and sent the draft; only a Connect button was guarded
(connect_settle). The class: every chat control. And the chat reported its raw focus to the native guard
(chat_popovers.key_focus), so a focus ``canvas_focus.refollow`` moved could be taken for the person's Tab.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))

from angelo_agent import canvas_controls, canvas_focus, chat_key_arming, chat_popovers, composer_input  # noqa: E402

COPY = ((20, 300, 60, 24), "copy", "reply-2")
SEND = ((360, 40, 28, 28), "send", None)


def key(kind, value='PRESS', repeat=False):
    return SimpleNamespace(type=kind, value=value, shift=False, ctrl=False, oskey=False, alt=False, is_repeat=repeat)


class VanishedControlTests(unittest.TestCase):
    def test_return_aimed_at_any_vanished_chat_control_does_nothing_through_its_key_up(self):
        for vanished in (COPY, ((20, 300, 80, 30), "approve", "call-1"), ((20, 300, 80, 30), "plan_go", ("c", 0))):
            with self.subTest(action=vanished[1]):
                state = {"hits": [vanished, SEND], "focus": (vanished[1], vanished[2])}
                state["hits"] = [SEND]   # Gone before the key: cancelled, moved, scrolled away.
                self.assertIs(canvas_controls.key(key('RET'), state, lambda: None), False, "never the composer's send")
                self.assertIsNone(state.get("focus"))
                self.assertIs(canvas_controls.key(key('RET', 'RELEASE'), state, lambda: None), False)

    def test_other_keys_still_reach_the_field(self):
        state = {"hits": [SEND], "focus": COPY[1:]}
        self.assertIsNone(canvas_controls.key(key('A'), state, lambda: None))


class ClippedControlTests(unittest.TestCase):
    """Review of d5ac952914d, MUST 1: Return held on a control scrolled out of view (still in the Tab order) owns its
    gesture through its key-up, so a click into the draft while it is held never lets a repeat send the draft."""

    def setUp(self):
        canvas_focus.forget_window()
        self.addCleanup(canvas_focus.forget_window)

    def press(self, state, event):
        return canvas_focus.key(event, state, lambda: None, [SEND], on_release=True, reach=[COPY, SEND],
                                guarded=lambda _action: True)

    def test_a_held_return_on_a_clipped_control_reaches_nothing_until_its_key_up(self):
        state = {"hits": [SEND], "focus": COPY[1:], "focus_index": 0}
        self.assertIs(self.press(state, key('RET')), False, "shown, not activated unseen")
        canvas_focus.leave(state)   # A click into the draft while Return is still held hands the field the keyboard.
        self.assertIs(self.press(state, key('RET', repeat=True)), False, "a repeat never reaches the composer")
        self.assertIs(self.press(state, key('RET', 'RELEASE')), False, "its key-up ends the gesture")
        self.assertFalse(canvas_focus.swallowing(state, 'RET'))
        self.assertIsNone(self.press(state, key('RET')), "a fresh press after it is the field's again")

    def test_an_armed_return_whose_control_scrolls_out_is_cancelled_not_fired(self):
        state = {"hits": [COPY, SEND], "focus": COPY[1:], "focus_index": 0}
        self.assertIs(canvas_focus.key(key('RET'), state, lambda: None, [COPY, SEND], on_release=True), False)
        self.assertEqual(state.get("armed"), COPY[1:])
        self.assertIs(self.press(state, key('RET', repeat=True)), False)
        self.assertIsNone(state.get("armed"), "scrolled out under the held key: disarmed")
        self.assertIs(self.press(state, key('RET', 'RELEASE')), False, "its release copies nothing")


class NeverARepeatTests(unittest.TestCase):
    """Reviews of the vanished-control fix, rounds 1-3: a Return held on a chat control kept repeating through every
    handoff (a click into the draft, another chat pane, a popover that closed with no row, a control a draw took away)
    and the repeat sent the draft. The root: the composer sends only on Return's own press, never its auto-repeat."""

    def setUp(self):
        canvas_focus.forget_window()
        self.addCleanup(canvas_focus.forget_window)

    def test_the_chat_acts_on_returns_own_press_only(self):
        """The first key consumer (mention_first, before the @ list, the canvas and the composer) takes a Return's
        auto-repeat and does nothing with it: never a send, a newline, an @ row or the post-send state."""
        from angelo_agent import chat_cover_input
        self.assertTrue(composer_input.fresh(key('RET')))
        self.assertFalse(composer_input.fresh(key('RET', repeat=True)))
        for kind in ('RET', 'NUMPAD_ENTER'):
            with self.subTest(kind=kind):
                self.assertIs(chat_cover_input.mention_first(key(kind, repeat=True), {}, None, None), True)
                self.assertIs(chat_cover_input.mention_first(key(kind), {}, None, None), False, "a fresh press goes on")
        source = (ROOT / "scripts/addons_core/angelo_agent/chat_view.py").read_text(encoding="utf-8")
        self.assertLess(source.index("chat_cover_input.mention_first(event"), source.index("console.execute(bpy.context) else None"),
                        "it sees the key before the composer's send")

    def test_no_popover_row_acts_on_a_repeat(self):
        """Review of 620dc5965df, MUST 2: a provider group wheeled out and back while Return was held toggled on the
        repeat."""
        from angelo_agent import chat_cover_input
        calls = []
        state = {"popover": {"kind": "models", "cursor": 0}, "popup_hits": [((0, 0, 200, 30), "popup_model", 0)],
                 "popup_rect": (0, 0, 200, 300)}
        chat_cover_input.popover_event(lambda *a: calls.append(a), None, None, state, key('RET', repeat=True), 10, 10)
        self.assertEqual(calls, [])

    def test_leaving_the_window_lets_go_of_a_held_key(self):
        """Review of 620dc5965df, MUST 1: Return held on a focused Send, the window switcher, back, release: it sent."""
        from angelo_agent import chat_input_routing
        state = {"hits": [COPY, SEND], "focus": SEND[1:]}
        self.assertIs(canvas_controls.key(key('RET'), state, lambda: None), False)
        self.assertEqual(state.get("armed"), SEND[1:])
        area = SimpleNamespace(as_pointer=lambda: 7, session_uid=7, tag_redraw=lambda: None)
        operator = SimpleNamespace(pending_click=None, dragging=False, refused_press=True)
        chat_input_routing.window_left(operator, [area], {7: state})
        self.assertIsNone(state.get("armed"))
        self.assertFalse(operator.refused_press)
        self.assertIs(canvas_controls.key(key('RET', 'RELEASE'), state, lambda: None), False, "never sent")

    def test_a_press_that_only_shows_the_ring_owns_its_key_up(self):
        """Review of Tab reach 0d8c6d4f420, MUST 3: the first Return on code's focus only shows the ring; held, its
        key-up and repeats were nobody's, so a handoff while it was held left them free."""
        state = {"hits": [COPY, SEND], "focus": COPY[1:], "focus_followed": True, "follow_shown": False}
        self.assertIs(canvas_focus.key(key('RET'), state, lambda: None, on_release=True), False)
        self.assertTrue(canvas_focus.swallowing(state, 'RET'))
        self.assertIsNone(state.get("armed"))
        self.assertIs(canvas_focus.key(key('RET', 'RELEASE'), state, lambda: None, on_release=True), False)
        self.assertFalse(canvas_focus.swallowing(state, 'RET'))

    def test_a_refused_press_is_owned_through_its_key_up(self):
        state = {"hits": [SEND]}
        canvas_focus.refuse(state, key('RET'))
        self.assertIs(canvas_focus.key(key('RET', repeat=True), state, lambda: None, on_release=True), False)
        self.assertIs(canvas_focus.key(key('RET', 'RELEASE'), state, lambda: None, on_release=True), False)
        self.assertFalse(canvas_focus.swallowing(state, 'RET'), "its key-up ended it")
        canvas_focus.refuse(state, key('A'))
        self.assertFalse(canvas_focus.swallowing(state, 'A'), "only activation keys")

    def test_a_return_on_stale_hits_after_a_resize_is_owned_too(self):
        state = {"hits": [COPY, SEND], "focus": COPY[1:], "hit_region": (400, 600)}
        region = SimpleNamespace(width=500, height=600)
        self.assertIs(chat_key_arming.key(key('RET'), state, lambda: None, None, None, hits_for=region), False)
        self.assertTrue(canvas_focus.swallowing(state, 'RET'))

    def test_a_draw_that_loses_the_armed_control_cancels_the_arm(self):
        """Review of 9d8beb19d45, MUST 2: the frame let go of the press owner but kept the arm, so the control drawn
        again before the key-up fired."""
        state = {"hits": [COPY, SEND], "focus": COPY[1:]}
        self.assertIs(canvas_controls.key(key('RET'), state, lambda: None), False)
        self.assertEqual(state.get("armed"), COPY[1:])
        chat_key_arming.gone(state, [SEND[1:]])   # This frame doesn't show it (scrolled away, covered, clipped).
        self.assertIsNone(state.get("armed"))
        state["hits"] = [COPY, SEND]   # Back before the key-up.
        self.assertIs(canvas_controls.key(key('RET', 'RELEASE'), state, lambda: None), False, "never copied")


class OwnGestureTests(unittest.TestCase):
    """Review of 7c4037a1718: an activation belongs to the physical press that armed it, and a key's own press is one
    made while it was up, whatever the platform's repeat flag says (canvas_focus.note_key, fed every window event)."""

    def setUp(self):
        canvas_focus.forget_window()
        self.addCleanup(canvas_focus.forget_window)

    def test_a_release_after_another_press_of_the_key_fires_nothing(self):
        """MUST 1: Return pressed on Send, released over the 3D view (the chat never saw it), pressed there again,
        released over the chat: the second release sent the draft."""
        state = {"hits": [COPY, SEND], "focus": SEND[1:]}
        canvas_focus.note_key(key('RET'))
        self.assertIs(canvas_controls.key(key('RET'), state, lambda: None), False)
        canvas_focus.note_key(key('RET', 'RELEASE'))   # Over the 3D view: the chat's key path never saw it.
        canvas_focus.note_key(key('RET'))              # Pressed again there.
        self.assertIs(canvas_controls.key(key('RET', 'RELEASE'), state, lambda: None), False, "never sent")
        self.assertIsNone(state.get("armed"))
        canvas_focus.note_key(key('RET', 'RELEASE'))
        canvas_focus.note_key(key('RET'))
        self.assertIs(canvas_controls.key(key('RET'), state, lambda: None), False)   # A deliberate Return on Send...
        canvas_focus.note_key(key('RET', 'RELEASE'))
        self.assertEqual(canvas_controls.key(key('RET', 'RELEASE'), state, lambda: None), SEND[1:], "...acts")

    def test_a_key_up_the_window_never_saw_costs_no_deliberate_tap(self):
        """Review of 420ce75b53c (What's New's modal took the key-up): a held key's events come at least every
        canvas_focus.STALE; a press after a longer silence is its own, so the next deliberate Return works."""
        canvas_focus.note_key(key('RET'), now=10.0)
        canvas_focus.note_key(key('RET'), now=10.05)   # A repeat the platform didn't flag: held.
        self.assertFalse(composer_input.fresh(key('RET')))
        canvas_focus.note_key(key('RET'), now=10.05 + canvas_focus.STALE + 0.5)   # Its key-up went to the modal.
        self.assertTrue(composer_input.fresh(key('RET')))

    def test_the_record_is_the_chats_alone(self):
        """Review of 420ce75b53c, MUSTs 4 and 5: a press the recorder knows is held never arms a chat control; another
        surface (Media Studio) keeps its own releases whatever the chat's window recorded."""
        state = {"hits": [COPY, SEND], "focus": SEND[1:]}
        canvas_focus.note_key(key('SPACE'))
        canvas_focus.note_key(key('SPACE'))   # Held: no platform repeat flag (X11 after re-entry).
        self.assertIs(canvas_controls.key(key('SPACE'), state, lambda: None), False)
        self.assertIsNone(state.get("armed"), "a held Space arms no chat control")
        studio = {"hits": [COPY], "focus": COPY[1:]}
        self.assertIs(canvas_focus.key(key('RET'), studio, lambda: None, on_release=True), False)
        canvas_focus.note_key(key('RET'))   # The chat's window saw a press meanwhile (another window's queue).
        self.assertEqual(canvas_focus.key(key('RET', 'RELEASE'), studio, lambda: None, on_release=True), COPY[1:])

    def test_a_held_key_is_held_whatever_the_platform_says(self):
        """MUST 2: X11 reported a held Return as a fresh press after the pointer re-entered the window."""
        canvas_focus.note_key(key('RET'))
        self.assertTrue(composer_input.fresh(key('RET')))
        canvas_focus.note_key(key('RET'))   # is_repeat False, but the key never went up.
        self.assertFalse(composer_input.fresh(key('RET')))
        canvas_focus.note_key(key('RET', 'RELEASE'))
        canvas_focus.note_key(key('RET'))
        self.assertTrue(composer_input.fresh(key('RET')))
        canvas_focus.keys_released()   # The window lost the keyboard: a later press is its own.
        canvas_focus.note_key(key('RET'))
        self.assertTrue(composer_input.fresh(key('RET')))

    def test_a_held_tab_commits_no_at_row_and_a_held_space_still_types_in_a_popover(self):
        """MUSTs 3 and 4."""
        from angelo_agent import chat_cover_input
        self.assertIs(chat_cover_input.mention_first(key('TAB', repeat=True), {"mention": {"rows": []}}, None, None),
                      True)
        shift_tab = SimpleNamespace(type='TAB', value='PRESS', shift=True, ctrl=False, oskey=False, alt=False,
                                    is_repeat=True)
        from unittest import mock
        area = SimpleNamespace(spaces=SimpleNamespace(active=None))
        with mock.patch("angelo_agent.composer_mention_ui.key", lambda *a, **k: False), \
                mock.patch("angelo_agent.rules_sheet.line_of", lambda *a, **k: None):   # The list declines Shift+Tab.
            self.assertIs(chat_cover_input.mention_first(shift_tab, {"mention": {"rows": []}}, area, None), False,
                          "held Shift+Tab keeps navigating (review of c2e7165242d)")
        calls = []
        state = {"popover": {"kind": "rename"}, "popup_hits": [], "popup_rect": (0, 0, 200, 300)}
        chat_cover_input.popover_event(lambda *a: calls.append(a), None, None, state, key('SPACE', repeat=True), 10, 10)
        self.assertEqual(len(calls), 1, "the field gets the space")

    def test_holding_space_on_fast_toggles_once_without_reopening_confirmation(self):
        """Review of f8ae04bea8b, MUST 1: holding Space on Fast (lightning) in the reasoning picker toggles Fast off
        once and never reopens the paid-tier confirmation on repeat (flagged or X11 unflagged), while repeated Space
        still types in model/conversation/add search and rename fields."""
        import ast
        from unittest import mock
        from angelo_agent import (chat_cover_input, chat_fast_confirm, chat_popovers, composer_keys,
                                  scroll_input)
        from angelo_agent.chat_hit_testing import contains, release_active
        source = ROOT / "scripts/addons_core/angelo_agent/chat_view.py"
        tree = ast.parse(source.read_text(encoding="utf-8"))
        wanted = {"_popup_fast", "dispatch_popup", "popover_event"}
        selected = [n for n in tree.body if isinstance(n, ast.FunctionDef) and n.name in wanted]
        toggles = []
        approvals = []

        def toggle_fast(_mode):
            toggles.append(1)
            controller.state["options"]["fast"] = not controller.state["options"]["fast"]
            return {'FINISHED'}

        def set_approval(mode=""):
            approvals.append(mode)
            return {'CANCELLED'}

        ops = SimpleNamespace(angelo=SimpleNamespace(toggle_fast=toggle_fast, set_approval=set_approval))
        grant = SimpleNamespace(
            SHIELDED=frozenset(),
            by_click=lambda _a, _v, fn, *args: fn(*args),
            clicked=lambda target=None: ops.angelo,
        )
        ns = dict(__package__="angelo_agent", bpy=SimpleNamespace(ops=ops), chat_fast_confirm=chat_fast_confirm,
                  chat_popovers=chat_popovers, composer_keys=composer_keys, grant_guard=grant,
                  inside=contains, release_active=release_active, scroll_input=scroll_input,
                  ui_scale=lambda: 1.0)
        exec(compile(ast.Module(body=selected, type_ignores=[]), str(source), "exec"), ns)
        live_popover = ns["popover_event"]
        model = {"id": "gpt-fast", "name": "GPT Fast", "fast_tier": "priority", "efforts": ("low", "high")}
        ctx = SimpleNamespace(region=None, window=SimpleNamespace(as_pointer=lambda: 7, session_uid=7),
                              area=SimpleNamespace(as_pointer=lambda: 11, session_uid=11))

        def space(value='PRESS', repeat=False):
            return SimpleNamespace(type='SPACE', value=value, shift=False, ctrl=False, oskey=False, alt=False,
                                   is_repeat=repeat, unicode=" ")

        # 1. Reasoning picker: Fast ON, Tab-focused on popup_fast -> hold Space (flagged repeat AND X11 unflagged repeat).
        for unflagged in (False, True):
            with self.subTest(picker="controls", unflagged_x11=unflagged):
                canvas_focus.forget_window()
                toggles.clear()
                controller = SimpleNamespace(state={"id": "chat-1", "options": {"fast": True, "model": "gpt-fast"}},
                                             selection_connection_id="conn-1")
                popup = {"kind": "controls", "tab_focus": ("popup_fast", None), "keyboard": True, "scroll": 0,
                         "session": "chat-1", "connection": "conn-1"}
                state = {"popover": popup, "popup_hits": [((10, 10, 28, 28), "popup_fast", None)],
                         "popup_rect": (0, 0, 200, 100)}
                with mock.patch("angelo_agent.chat_settings.selected_model", return_value=model):
                    first = space('PRESS', repeat=False)
                    if unflagged:
                        canvas_focus.note_key(first, now=1.0, window=7)
                    chat_cover_input.popover_event(live_popover, ctx, controller, state, first, 0, 0, window=7)
                    self.assertEqual(len(toggles), 1, "first press turns Fast off")
                    self.assertFalse(controller.state["options"]["fast"])
                    self.assertEqual(popup["kind"], "controls")
                    rep = space('PRESS', repeat=not unflagged)
                    if unflagged:
                        canvas_focus.note_key(rep, now=1.05, window=7)
                    chat_cover_input.popover_event(live_popover, ctx, controller, state, rep, 0, 0, window=7)
                    self.assertEqual(len(toggles), 1, "repeat must not re-trigger Fast")
                    self.assertEqual(popup["kind"], "controls", "repeat must not reopen fast_confirm")
                    if unflagged:
                        rel = space('RELEASE')
                        canvas_focus.note_key(rel, now=1.1, window=7)
                        chat_cover_input.popover_event(live_popover, ctx, controller, state, rel, 0, 0, window=7)
                        fresh = space('PRESS')
                        canvas_focus.note_key(fresh, now=1.2, window=7)
                        chat_cover_input.popover_event(live_popover, ctx, controller, state, fresh, 0, 0, window=7)
                        self.assertEqual(popup["kind"], "fast_confirm", "a deliberate new Space press opens confirm")

        # 2. Approval picker: Space repeat on tab_focus is also suppressed (flagged AND X11 unflagged repeat). A value
        #    the picker draws (AUTO_BOUNDED; chat_settings), never AUTO, which it never offers (ag1-0323 NIT).
        for unflagged in (False, True):
            with self.subTest(picker="approval", unflagged_x11=unflagged):
                canvas_focus.forget_window()
                approvals.clear()
                controller = SimpleNamespace(state={"id": "chat-1", "options": {"approval": "ASK"}},
                                             selection_connection_id="conn-1")
                popup = {"kind": "approval", "tab_focus": ("popup_approval", "AUTO_BOUNDED"), "keyboard": True, "scroll": 0}
                state = {"popover": popup, "popup_hits": [((10, 10, 180, 34), "popup_approval", "AUTO_BOUNDED")],
                         "popup_rect": (0, 0, 200, 150)}
                first = space('PRESS', repeat=False)
                if unflagged:
                    canvas_focus.note_key(first, now=2.0, window=7)
                chat_cover_input.popover_event(live_popover, ctx, controller, state, first, 0, 0, window=7)
                rep = space('PRESS', repeat=not unflagged)
                if unflagged:
                    canvas_focus.note_key(rep, now=2.05, window=7)
                chat_cover_input.popover_event(live_popover, ctx, controller, state, rep, 0, 0, window=7)
                self.assertEqual(approvals, ["AUTO_BOUNDED"], "approval choice activates once, never on Space repeat")

        # 3. Search and rename popovers: repeated Space STILL types spaces.
        for kind, extra in (("models", {"query": "gpt"}), ("conversations", {"rename": ("chat-1", object())}),
                            ("conversations", {}), ("add", {"query": "cube"})):
            with self.subTest(typing_popover=(kind, bool(extra.get("rename")))):
                seen = []
                state = {"popover": {"kind": kind, **extra}, "popup_hits": [], "popup_rect": (0, 0, 200, 200)}
                chat_cover_input.popover_event(lambda *a: seen.append(a[3]), ctx, controller, state,
                                               space('PRESS', repeat=True), 0, 0, window=7)
                self.assertEqual(len(seen), 1, f"{kind} text field keeps repeated Space")

        # 4. Through the real handlers (ag1-0323 NIT): a held Space, flagged or X11-unflagged, types into the models
        #    search and into a conversation's rename field; the query and the title change, not only a call count.
        from angelo_agent.ui_kit_field import FieldState
        for unflagged in (False, True):
            with self.subTest(real_handler="models search", unflagged_x11=unflagged):
                canvas_focus.forget_window()
                controller = SimpleNamespace(state={"id": "chat-1", "options": {"model": "gpt-fast"}},
                                             selection_connection_id="conn-1")
                popup = {"kind": "models", "query": "gpt", "scroll": 0, "rows": []}
                state = {"popover": popup, "popup_hits": [], "popup_rect": (0, 0, 200, 200)}
                import angelo_agent
                ui_stand_in = SimpleNamespace(model_choices=lambda _controller: [model])   # The add-on's ui needs bpy.
                with mock.patch.dict(sys.modules, {"angelo_agent.ui": ui_stand_in}), \
                        mock.patch.object(angelo_agent, "ui", ui_stand_in, create=True):
                    for when, repeat in ((3.0, False), (3.05, True)):
                        event = space('PRESS', repeat=repeat and not unflagged)
                        if unflagged:
                            canvas_focus.note_key(event, now=when, window=7)
                        chat_cover_input.popover_event(live_popover, ctx, controller, state, event, 0, 0, window=7)
                self.assertEqual(popup["query"], "gpt  ", "both Spaces reach the search")
            with self.subTest(real_handler="rename", unflagged_x11=unflagged):
                canvas_focus.forget_window()
                field = FieldState(text="Chat", editing=True)
                popup = {"kind": "conversations", "conversations": True, "rename": ("chat-1", field), "rows": []}
                state = {"popover": popup, "popup_hits": [], "popup_rect": (0, 0, 200, 200)}
                for when, repeat in ((4.0, False), (4.05, True)):
                    event = space('PRESS', repeat=repeat and not unflagged)
                    if unflagged:
                        canvas_focus.note_key(event, now=when, window=7)
                    chat_cover_input.popover_event(live_popover, ctx, controller, state, event, 0, 0, window=7)
                self.assertEqual(field.text, "Chat  ", "both Spaces reach the title")

    def test_canvas_focus_key_enforces_fresh_press_for_space_on_press_and_release(self):
        """canvas_focus.key rejects repeated Space presses (flagged and X11 unflagged) for both on_release=False
        and on_release=True, while fresh presses after release still activate."""
        for on_release in (False, True):
            for gestures in (False, True):
                with self.subTest(on_release=on_release, gestures=gestures):
                    canvas_focus.forget_window()
                    state = {"hits": [COPY, SEND], "focus": SEND[1:]}
                    first = key('SPACE', repeat=False)
                    if gestures:
                        canvas_focus.note_key(first, now=1.0, window=7)
                    got = canvas_focus.key(first, state, lambda: None, on_release=on_release,
                                           gestures=gestures, window=7)
                    if on_release:
                        self.assertIs(got, False)
                        self.assertEqual(state.get("armed"), SEND[1:])
                    else:
                        self.assertEqual(got, SEND[1:], "fresh press activates when on_release=False")
                    state.pop("armed", None)
                    state.pop("armed_key", None)
                    rep = key('SPACE', repeat=not gestures)
                    if gestures:
                        canvas_focus.note_key(rep, now=1.05, window=7)
                    got_rep = canvas_focus.key(rep, state, lambda: None, on_release=on_release,
                                               gestures=gestures, window=7)
                    self.assertIs(got_rep, False, "Space repeat must neither activate nor arm")
                    self.assertIsNone(state.get("armed"))
                    if gestures:
                        rel = key('SPACE', 'RELEASE')
                        canvas_focus.note_key(rel, now=1.1, window=7)
                        canvas_focus.key(rel, state, lambda: None, on_release=on_release, gestures=True, window=7)
                        fresh = key('SPACE', repeat=False)
                        canvas_focus.note_key(fresh, now=1.2, window=7)
                        got_fresh = canvas_focus.key(fresh, state, lambda: None, on_release=on_release,
                                                     gestures=True, window=7)
                        if on_release:
                            self.assertIs(got_fresh, False)
                            self.assertEqual(state.get("armed"), SEND[1:], "fresh press after release arms again")
                        else:
                            self.assertEqual(got_fresh, SEND[1:], "fresh press after release activates again")

    def test_window_key_state_is_scoped_per_window_and_cleared_on_release_and_close(self):
        """Key-hold tracking belongs to the window that saw the events: closing or leaving one window never leaks a
        held key into another window, and a release, deactivation or add-on unload clears any stale repeat flag."""
        from angelo_agent import chat_cover_input, chat_input_routing
        canvas_focus.note_key(key('RET'), now=10.0, window=1)
        canvas_focus.note_key(key('RET'), now=10.05, window=1)   # Held in window 1.
        self.assertFalse(composer_input.fresh(key('RET'), window=1))
        self.assertTrue(composer_input.fresh(key('RET'), window=2), "window 2 is unaffected")
        self.assertTrue(composer_input.fresh(key('RET')), "default scope is unaffected")
        canvas_focus.note_key(key('RET'), now=10.06, window=2)   # Deliberate press in window 2 succeeds.
        self.assertTrue(composer_input.fresh(key('RET'), window=2))
        op1 = SimpleNamespace(pending_click=None, dragging=False, refused_press=False, window_pointer=1)
        chat_input_routing.window_left(op1, [], {})   # Window 1 loses focus: clears window 1, keeps window 2.
        self.assertTrue(composer_input.fresh(key('RET'), window=1))
        canvas_focus.note_key(key('RET'), now=10.08, window=2)   # Still held in window 2.
        self.assertFalse(composer_input.fresh(key('RET'), window=2))
        canvas_focus.note_key(key('RET', 'RELEASE'), now=10.09, window=2)   # Release clears repeat flag too.
        self.assertTrue(composer_input.fresh(key('RET'), window=2))
        canvas_focus.note_key(key('RET'), now=10.10, window=2)
        canvas_focus.forget_window(window=2)   # Window 2 closes: next press on a reused pointer is fresh.
        canvas_focus.note_key(key('RET'), now=10.11, window=2)
        self.assertTrue(composer_input.fresh(key('RET'), window=2))
        canvas_focus.note_key(key('RET'), now=10.12, window=2)
        self.assertFalse(composer_input.fresh(key('RET'), window=2))
        chat_cover_input.forget({})   # Add-on unload clears every window's key record.
        self.assertTrue(composer_input.fresh(key('RET'), window=2))


class ModifiedRepeatTests(unittest.TestCase):
    def setUp(self):
        canvas_focus.forget_window()
        self.addCleanup(canvas_focus.forget_window)

    def test_shift_added_to_a_held_return_ends_the_activation(self):
        """Review of a752da541db (normal use, Wayland): Return held on Send, Shift added, one Shift+Return repeat,
        Return released: it sent. As in 2.2.0, the modified repeat ends the held activation."""
        from angelo_agent import chat_cover_input
        state = {"hits": [COPY, SEND], "focus": SEND[1:]}
        self.assertIs(canvas_controls.key(key('RET'), state, lambda: None), False)
        self.assertEqual(state.get("armed"), SEND[1:])
        shifted = SimpleNamespace(type='RET', value='PRESS', shift=True, ctrl=False, oskey=False, alt=False,
                                  is_repeat=True)
        redraws = []
        area = SimpleNamespace(tag_redraw=lambda: redraws.append(1))
        self.assertIs(chat_cover_input.mention_first(shifted, state, area, None), True)
        self.assertIsNone(state.get("armed"))
        self.assertIsNone(state.get("focus"))
        self.assertTrue(redraws, "the ring goes at once (review of 145916b4a21, MUST)")
        self.assertIs(canvas_controls.key(key('RET', 'RELEASE'), state, lambda: None), False, "never sent")

    def test_every_keyboard_focus_change_in_the_chat_redraws(self):
        """Review of 145916b4a21 (normal use): the modified repeat cleared the focus with no redraw, so the ring stayed
        on screen while the keyboard was already the draft's. The class: a focus change that refreshes no indicator.
        Every canvas_focus.leave in the chat's key paths is given the redraw."""
        import re
        for name in ("chat_cover_input.py", "canvas_focus.py"):
            text = (ROOT / "scripts/addons_core/angelo_agent" / name).read_text(encoding="utf-8")
            bare = [line.strip() for line in text.splitlines() if re.search(r"(?<![\w.])(canvas_focus\.)?leave\(state\)", line)]
            self.assertEqual(bare, [], name)


class ReportedFocusTests(unittest.TestCase):
    def test_the_chat_reports_a_focus_a_draw_moved_as_nobodys(self):
        order = canvas_focus.focus_order([COPY, SEND], False)
        state = {"hits": [COPY, SEND], "focus": ("gone", 1), "focus_index": 0}
        self.assertTrue(canvas_focus.refollow(state, [COPY, SEND]))
        self.assertEqual(state["focus"], order[0], "the ring moved to the control now at its place")
        self.assertEqual(chat_popovers.key_focus(state), ("", None), "a draw moved it: not the person's")
        canvas_focus.key(key('TAB'), state, lambda: None, [COPY, SEND], on_release=True)
        self.assertEqual(state["focus"], order[1])
        self.assertEqual(chat_popovers.key_focus(state), order[1], "the person's Tab makes it theirs")


if __name__ == "__main__":
    unittest.main()
