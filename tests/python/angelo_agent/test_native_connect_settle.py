# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A press never lands on a connection control that only just moved under the pointer (``connect_settle``).

2.2.0 cut blocker (plan_card_states_gui@small): the Gemini offer arrived from its CLI search thread after the chat had
painted Claude/ChatGPT, the welcome stack re-laid out, and a press aimed at "Connect ChatGPT" started a real Google
sign-in. Each rendered region tracks where its connection controls were painted; a place a control moved into or out
of, for any reason (a late row, a note that wraps longer, a section that appears, an offer that goes away), takes no
press for ``SETTLE``. A held press fires only its own control if it is still under the pointer on release
(``chat_hit_testing.release_active``), and keys act on the focused control's identity, never a place: a key whose
control went away does nothing. The Linux GUI proof drives the real chat with simulated input.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import ast
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
ADDON = ROOT / "scripts/addons_core/angelo_agent"
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import canvas_focus, chat_hit_testing, connect_settle as settle  # noqa: E402


def key_guarded(*args, **kwargs):
    """canvas_focus.key as the chat calls it (canvas_controls.key): a vanished Connect button's key is guarded."""
    kwargs.setdefault("guarded", settle.CHAT.__contains__)
    return canvas_focus.key(*args, **kwargs)

CHAT = settle.CHAT
BEFORE = ["team", "claude_subscription", "codex_subscription", "api_key"]
AFTER = ["team", "claude_subscription", "codex_subscription", "gemini_subscription", "api_key"]


def rows(ids, top=400, heights=None):
    """Hits of the welcome card's stack (first at the top), as chat_welcome draws them."""
    action = {"team": ("welcome_team", None), "api_key": ("welcome_api_key", None)}
    hits, y = [], top
    for index, name in enumerate(ids):
        height = (heights or {}).get(name, 40)
        y -= height
        hits.append(((20, y, 300, height - 8), *action.get(name, ("welcome_connect", name))))
    return hits


def centre(hits, action, value=None):
    (x, y, w, h), _, _ = next(hit for hit in hits if hit[1:] == (action, value))
    return x + w / 2, y + h / 2


def under(hits, x, y):
    return next(((a, v) for (rx, ry, rw, rh), a, v in reversed(hits) if rx <= x <= rx + rw and ry <= y <= ry + rh), None)


class TrackerRules(unittest.TestCase):
    def test_a_first_paint_unsettles_nothing(self):
        tracker = settle.Tracker(CHAT)
        tracker.drawn(rows(BEFORE), now=0)
        self.assertTrue(tracker.lands(*centre(rows(BEFORE), "welcome_api_key"), now=0))

    def test_a_late_row_unsettles_the_place_it_took_until_it_settled(self):
        tracker = settle.Tracker(CHAT)
        tracker.drawn(rows(BEFORE), now=0)
        aim = centre(rows(BEFORE), "welcome_api_key")
        tracker.drawn(rows(AFTER), now=10)   # Gemini arrives late and takes "Use an API key"'s place.
        self.assertEqual(under(rows(AFTER), *aim), ("welcome_connect", "gemini_subscription"))
        self.assertFalse(tracker.lands(*aim, now=10))
        self.assertFalse(tracker.lands(*aim, now=10 + settle.SETTLE - 0.01))
        self.assertTrue(tracker.lands(*aim, now=10 + settle.SETTLE + 0.01))
        # The rows above it never moved: a press on them lands at once.
        self.assertTrue(tracker.lands(*centre(rows(AFTER), "welcome_connect", "codex_subscription"), now=10))

    def test_a_bottom_anchored_stack_unsettles_every_row_that_moved(self):
        """A small chat anchors the stack's bottom: one more row lifts every row (the exposing case)."""
        tracker = settle.Tracker(CHAT)
        before, after = rows(BEFORE, top=200), rows(AFTER, top=240)
        tracker.drawn(before, now=0)
        aim = centre(before, "welcome_connect", "codex_subscription")
        tracker.drawn(after, now=5)
        self.assertNotEqual(under(after, *aim), ("welcome_connect", "codex_subscription"))
        self.assertFalse(tracker.lands(*aim, now=5.1))

    def test_a_note_that_wraps_longer_moves_rows_without_any_new_row(self):
        tracker = settle.Tracker(CHAT)
        tracker.drawn(rows(BEFORE), now=0)
        aim = centre(rows(BEFORE), "welcome_api_key")
        tracker.drawn(rows(BEFORE, heights={"codex_subscription": 58}), now=3)   # Same keys, a taller ChatGPT row.
        self.assertFalse(tracker.lands(*aim, now=3.1))

    def test_a_vanished_row_unsettles_the_place_it_left(self):
        tracker = settle.Tracker(CHAT)
        tracker.drawn(rows(AFTER), now=0)
        aim = centre(rows(AFTER), "welcome_connect", "gemini_subscription")
        tracker.drawn(rows(BEFORE), now=2)
        self.assertFalse(tracker.lands(*aim, now=2.1))

    def test_an_ordinary_control_drawn_where_a_row_left_keeps_its_click(self):
        """A plan card drawn where the welcome rows were a moment ago: its own controls take presses at once."""
        tracker = settle.Tracker(CHAT)
        tracker.drawn(rows(BEFORE), now=0)
        tracker.drawn([((20, 300, 300, 40), "plan_go", "p1")], now=1)   # Connected: the rows went, a card came.
        self.assertTrue(tracker.lands(170, 320, now=1.1, action="plan_go"))
        self.assertFalse(tracker.lands(170, 320, now=1.1, action="welcome_connect"))
        self.assertFalse(tracker.lands(170, 320, now=1.1))   # No action named: any press there.

    def test_controls_it_does_not_track_never_unsettle(self):
        """Streaming transcript rows and other controls move all the time: only connection controls count."""
        tracker = settle.Tracker(CHAT)
        message = [((0, 0, 500, 40), "copy", "m1")]
        tracker.drawn(rows(BEFORE) + message, now=0)
        tracker.drawn(rows(BEFORE) + [((0, 60, 500, 40), "copy", "m1")], now=1)
        self.assertTrue(tracker.lands(250, 20, now=1))
        self.assertTrue(tracker.lands(250, 80, now=1))

    def test_every_painted_instance_of_a_control_counts(self):
        """The same control drawn twice (a notice's Sign in and the pinned reconnect row): a move of either counts."""
        tracker = settle.Tracker(CHAT)
        notice, pinned = ((20, 300, 120, 30), "welcome_team", ""), ((20, 40, 120, 30), "welcome_team", "")
        tracker.drawn([notice, pinned], now=0)
        tracker.drawn([((20, 260, 120, 30), "welcome_team", ""), pinned], now=1)   # The notice scrolled.
        self.assertFalse(tracker.lands(80, 315, now=1.1))   # Where it was,
        self.assertFalse(tracker.lands(80, 275, now=1.1))   # where it is,
        self.assertTrue(tracker.lands(80, 55, now=1.1))     # and the pinned one never moved.

    def test_a_tracker_for_a_whole_surface_counts_every_control(self):
        """A connection's ⋯ menu: Cancel connection becomes Sign in again in the same place."""
        tracker = settle.Tracker(settle.EVERY)
        tracker.drawn([((0, 0, 200, 30), "cancel_login", "c1")], now=0)
        tracker.drawn([((0, 0, 200, 30), "reconnect", "c1")], now=1)
        self.assertFalse(tracker.lands(100, 15, now=1.2))
        self.assertTrue(tracker.lands(100, 15, now=1 + settle.SETTLE + 0.01))

    def test_each_region_keeps_its_own(self):
        first, second = {}, SimpleNamespace()
        settle.tracker(first, CHAT).drawn(rows(BEFORE), now=0)
        settle.tracker(first, CHAT).drawn(rows(AFTER), now=1)
        settle.tracker(second, CHAT).drawn(rows(AFTER), now=1)   # Another chat area first painted after the change.
        aim = centre(rows(BEFORE), "welcome_api_key")
        self.assertFalse(settle.tracker(first, CHAT).lands(*aim, now=1.1))
        self.assertTrue(settle.tracker(second, CHAT).lands(*aim, now=1.1))
        self.assertIs(settle.tracker(first, CHAT), first["connect_settle"])


class HeldPressesAndKeys(unittest.TestCase):
    def test_a_held_press_fires_its_own_control_or_nothing(self):
        before, after = rows(BEFORE), rows(AFTER)
        x, y = centre(before, "welcome_api_key")
        pressed = next(hit for hit in before if hit[1] == "welcome_api_key")
        # The late row lands between press and release: API key moved away from the pointer, Gemini is under it.
        self.assertFalse(chat_hit_testing.release_active(pressed, after, x, y))
        # Nothing moved: it fires.
        self.assertTrue(chat_hit_testing.release_active(pressed, before, x, y))

    def key(self, kind, value='PRESS'):
        return SimpleNamespace(type=kind, value=value, shift=False, ctrl=False, alt=False, oskey=False,
                               is_repeat=False)

    def test_a_focused_row_fires_itself_after_a_late_row_took_its_place(self):
        for name in ("RET", "SPACE", "NUMPAD_ENTER"):
            with self.subTest(key=name):
                state = {"focus": ("welcome_api_key", None)}
                self.assertEqual(key_guarded(self.key(name), state, lambda: None, rows(AFTER)),
                                 ("welcome_api_key", None))

    def test_an_armed_key_fires_the_armed_row_or_nothing(self):
        state = {"focus": ("welcome_connect", "codex_subscription")}
        self.assertFalse(key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True))
        moved = rows(AFTER, top=480)   # Codex moved too, under a late row.
        self.assertEqual(key_guarded(self.key('RET', 'RELEASE'), state, lambda: None, moved, on_release=True),
                         ("welcome_connect", "codex_subscription"))
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('SPACE'), state, lambda: None, rows(BEFORE), on_release=True)
        gone = rows(["team", "claude_subscription", "gemini_subscription", "api_key"])
        self.assertFalse(key_guarded(self.key('SPACE', 'RELEASE'), state, lambda: None, gone, on_release=True))

    def test_the_whole_gesture_of_a_lost_control_reaches_nothing(self):
        """Hold Return on a chip a late row clips away: the press, its repeats and its release all do nothing (the
        composer's Return, on press or release, never sends); a new press is the field's; Shift+Enter stays the
        field's at once (a newline)."""
        gone = rows(["team", "claude_subscription", "gemini_subscription", "api_key"])
        state = {"focus": ("welcome_connect", "codex_subscription")}
        self.assertIs(key_guarded(self.key('RET'), state, lambda: None, gone, on_release=True), False)
        repeat = self.key('RET')
        repeat.is_repeat = True
        self.assertIs(key_guarded(repeat, state, lambda: None, gone, on_release=True), False)
        self.assertIs(key_guarded(self.key('RET', 'RELEASE'), state, lambda: None, gone, on_release=True), False)
        self.assertIsNone(key_guarded(self.key('RET'), state, lambda: None, gone, on_release=True))
        # Armed, then the control went away before the release: the release reaches nothing.
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True)
        self.assertIs(key_guarded(self.key('RET', 'RELEASE'), state, lambda: None, gone, on_release=True), False)
        # Held on a control that then went away: Shift on a repeat, and its key-up, still reach nothing; the chat's
        # release filter hands that key-up to the helper instead of passing it on.
        from angelo_agent import canvas_controls
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True)   # Armed.
        shifted = self.key('RET')
        shifted.shift, shifted.is_repeat = True, True
        self.assertIs(key_guarded(shifted, state, lambda: None, gone, on_release=True), False)
        self.assertTrue(canvas_controls.releases(self.key('RET', 'RELEASE'), {"swallow": 'RET'}))
        # Armed, then another key in between (an arrow) takes the focus away: the held Return's next repeat and its
        # key-up still reach nothing (review r4 of 0ab89ef62bf); a fresh Return press is the field's.
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True)   # Armed.
        canvas_focus.leave(state)   # Whatever took the focus away (an arrow's leave, Escape, the control clipped).
        repeat = self.key('RET')
        repeat.is_repeat = True
        self.assertIs(key_guarded(repeat, state, lambda: None, rows(BEFORE), on_release=True), False)
        self.assertTrue(canvas_controls.releases(self.key('RET', 'RELEASE'), state))
        self.assertIs(key_guarded(self.key('RET', 'RELEASE'), state, lambda: None, rows(BEFORE), on_release=True),
                      False)
        self.assertIsNone(key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True))
        # Focus moved away while the key is held (Tab past the last stop: chat_key_arming drops the arm): its repeats
        # and key-up still reach nothing; and a second key (Space) never overwrites the first held one.
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True)   # Armed by Return.
        canvas_focus.cancel_arm(state)
        state["swallow"] = set(state["swallow"]) | {"SPACE"}
        self.assertTrue(canvas_focus.swallowing(state, "RET") and canvas_focus.swallowing(state, "SPACE"))
        self.assertIs(key_guarded(repeat, state, lambda: None, rows(BEFORE), on_release=True), False)
        # Shift added while the still-focused Return repeats: that repeat is nobody's (never a newline in the field).
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True)
        shifted_repeat = self.key('RET')
        shifted_repeat.shift, shifted_repeat.is_repeat = True, True
        self.assertIs(key_guarded(shifted_repeat, state, lambda: None, rows(BEFORE), on_release=True), False)
        # Only the key that armed a control fires it: Space let go while Return armed it does nothing.
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True)
        self.assertIsNone(key_guarded(self.key('SPACE', 'RELEASE'), state, lambda: None, rows(BEFORE),
                                           on_release=True))
        self.assertEqual(state["armed"], ("welcome_connect", "codex_subscription"))
        # Return held on it, then Space pressed too and Return let go first: Space takes over, Return (still a
        # cancelled gesture) reaches nothing, and the chat's release filter admits only the arming key's release.
        from angelo_agent import canvas_controls
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE), on_release=True)
        key_guarded(self.key('SPACE'), state, lambda: None, rows(BEFORE), on_release=True)
        self.assertEqual(state["armed_key"], 'SPACE')
        self.assertTrue(canvas_focus.swallowing(state, 'RET'))
        self.assertIs(key_guarded(self.key('RET', 'RELEASE'), state, lambda: None, rows(BEFORE), on_release=True), False)
        self.assertFalse(canvas_controls.releases(self.key('TAB', 'RELEASE'), state))
        self.assertEqual(key_guarded(self.key('SPACE', 'RELEASE'), state, lambda: None, rows(BEFORE), on_release=True),
                         ("welcome_connect", "codex_subscription"))
        # A modifier chord is the field's as before.
        state = {"focus": ("welcome_connect", "codex_subscription")}
        shift_enter = self.key('RET')
        shift_enter.shift = True
        self.assertIsNone(key_guarded(shift_enter, state, lambda: None, gone, on_release=True))

    def test_an_ordinary_lost_focus_hands_the_key_to_the_field_as_before(self):
        """A plan card's Go that ended under the focus: Return is the composer's again at once (only a Connect
        button's loss takes the key that finds it gone)."""
        state = {"focus": ("plan_go", ("c1", 0))}
        self.assertIsNone(key_guarded(self.key('RET'), state, lambda: None, rows(BEFORE)))
        self.assertIsNone(canvas_focus.key(self.key('RET'), {"focus": ("welcome_connect", "x")}, lambda: None,
                                           rows(BEFORE)))   # A surface with no guard: as before.

    def test_a_key_whose_control_went_away_does_nothing_not_the_fields(self):
        """Enter on a chip a late row clipped away must not fall through to the composer's send (None would)."""
        gone = rows(["team", "claude_subscription", "gemini_subscription", "api_key"])
        for name in ("RET", "SPACE", "NUMPAD_ENTER"):
            for loops in (False, True):   # A surface without wrap (the chat) and one with it.
                with self.subTest(key=name, wrap=loops):
                    state = {"focus": ("welcome_connect", "codex_subscription")}
                    self.assertIs(key_guarded(self.key(name), state, lambda: None, gone, wrap=loops), False)
        # The next key is the field's again.
        state = {"focus": ("welcome_connect", "codex_subscription")}
        key_guarded(self.key('RET'), state, lambda: None, gone)
        self.assertIsNone(key_guarded(self.key('RET'), state, lambda: None, gone))


class Sheets(unittest.TestCase):
    """Each opened sheet keeps its own paint history (the reuse box appearing pushes Connect down); a new sheet never
    inherits another's moves or action filter; card_host's other cards keep their ordinary presses."""

    @classmethod
    def setUpClass(cls):
        import angelo_agent
        from types import ModuleType
        from unittest import mock
        bpy = ModuleType("bpy")
        bpy.types = SimpleNamespace(Menu=object, Operator=object, Panel=object)
        bpy.props = SimpleNamespace(EnumProperty=lambda **_: None, StringProperty=lambda **_: None)
        bpy.utils = SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
        cls.package, cls.before = angelo_agent, dict(vars(angelo_agent))
        with mock.patch.dict(sys.modules, {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props}):
            sys.modules.pop("angelo_agent.providers_sheet", None)
            from angelo_agent import card_host_input, card_kit, providers_sheet
        cls.sheet, cls.card_input, cls.kit = providers_sheet, card_host_input, card_kit

    @classmethod
    def tearDownClass(cls):   # The stand-in-bpy imports leave the package as it was for later files.
        for name in [name for name in vars(cls.package) if name not in cls.before]:
            delattr(cls.package, name)
        for name, value in cls.before.items():
            setattr(cls.package, name, value)

    def test_a_sheet_press_where_a_control_just_moved_lands_on_nothing(self):
        card = self.kit.BaseCard()
        settle.tracker(card, settle.EVERY).drawn([((10, 10, 100, 30), "submit", None)])
        settle.tracker(card, settle.EVERY).drawn([((10, 50, 100, 30), "submit", None),   # The reuse box pushed it down.
                                                  ((10, 10, 100, 30), "reuse", None)])
        state = SimpleNamespace(card=card)
        self.assertFalse(self.card_input.lands(state, ("reuse", None), 50, 25))
        self.assertFalse(card.lands(50, 65))
        # Each opened sheet has its own history: a new one never inherits the last one's moves or action filter.
        self.assertTrue(self.kit.BaseCard().lands(50, 65))

    def test_every_other_card_keeps_its_release(self):
        card = self.kit.BaseCard()
        self.assertTrue(card.lands(5, 5))   # A card that records nothing takes every press.
        duck = SimpleNamespace()   # card_host also drives cards that are not BaseCards.
        self.assertTrue(self.card_input.lands.__code__.co_argcount >= 4)
        self.assertEqual(self.card_input.release_action(SimpleNamespace(card=duck), ("ok", 1), ("ok", 1)), ("ok", 1))


class PlusMenuCursor(unittest.TestCase):
    """The chat's + menu: Return acts on the row its keyboard cursor was put on, wherever rows that arrived moved it,
    or on nothing when that row went away."""

    @classmethod
    def setUpClass(cls):
        import angelo_agent
        from types import ModuleType
        from unittest import mock
        bpy = ModuleType("bpy")
        bpy.types = SimpleNamespace(Menu=object, Operator=object, Panel=object, SpaceView3D=object)

        class Props:   # Every property constructor an imported module names (IntProperty, BoolProperty, ...).
            def __getattr__(self, name):
                return lambda *args, **kwargs: None
        bpy.props = Props()
        bpy.utils = SimpleNamespace(register_class=lambda cls: None, unregister_class=lambda cls: None)
        gpu = ModuleType("gpu")
        cls.package, cls.before = angelo_agent, dict(vars(angelo_agent))
        with mock.patch.dict(sys.modules, {"bpy": bpy, "bpy.types": bpy.types, "bpy.props": bpy.props, "gpu": gpu}):
            for name in ("chat_welcome", "chat_add_nav"):
                sys.modules.pop("angelo_agent." + name, None)
            from angelo_agent import chat_add_nav, chat_welcome, providers_page_layout
        cls.welcome, cls.nav, cls.layout = chat_welcome, chat_add_nav, providers_page_layout

    @classmethod
    def tearDownClass(cls):
        for name in [name for name in vars(cls.package) if name not in cls.before]:
            delattr(cls.package, name)
        for name, value in cls.before.items():
            setattr(cls.package, name, value)

    def test_the_menu_returns_the_row_its_cursor_was_put_on(self):
        stops = [("popup_add_page", "apps", 0, 0), ("ai_providers", None, 1, 0), ("rules", None, 2, 0)]
        popup = {"stops": stops, "cursor": None, "keyboard": True, "query": ""}
        down = SimpleNamespace(type='DOWN_ARROW', value='PRESS', shift=False, ctrl=False, alt=False, oskey=False,
                               unicode="")
        self.nav.key(popup, down)
        self.nav.key(popup, down)
        self.assertEqual(popup["cursor_key"], tuple(popup["stops"][popup["cursor"]][:2]))
        aimed = popup["cursor_key"]
        # A late row (a team sign-in) is inserted above it; the index now names another row.
        popup["stops"] = [("popup_add_page", "apps", 0, 0), ("team_sign_in", None, 1, 0)] + [
            (a, v, r + 1, c) for a, v, r, c in stops[1:]]
        enter = SimpleNamespace(type='RET', value='PRESS', shift=False, ctrl=False, alt=False, oskey=False, unicode="")
        chosen = self.nav.key(popup, enter)
        self.assertEqual((chosen["action"], chosen["value"]), aimed)
        popup["stops"] = [stop for stop in popup["stops"] if tuple(stop[:2]) != aimed]   # Its row went away.
        self.assertIsNone(self.nav.key(popup, enter))


class EverySurfaceUsesIt(unittest.TestCase):
    """Source pins: each surface records its hits after layout and gates its press on them."""

    def calls(self, name, dotted):
        tree = ast.parse((ADDON / name).read_text(encoding="utf-8"))
        return [ast.unparse(node) for node in ast.walk(tree)
                if isinstance(node, ast.Call) and ast.unparse(node.func).endswith(dotted)]

    def test_the_chat_records_after_its_hits_are_final_and_gates_its_press(self):
        source = (ADDON / "chat_view.py").read_text(encoding="utf-8")
        final = source.index('state["hits"] = clipped_hits(state["hits"], (0, 0, width, height))')
        recorded = source.index("connect_settle.tracker(state, connect_settle.CHAT).drawn(state[\"hits\"])")
        self.assertLess(final, recorded)
        self.assertTrue(any(".lands(x, y, action=action)" in call for call in self.calls("chat_view.py", ".lands")))

    def test_ai_providers_records_each_layout_and_gates_its_press(self):
        self.assertTrue(self.calls("providers_page_layout.py", ".drawn"))
        self.assertTrue(self.calls("providers_page_host.py", "providers_page_layout.press_lands"))

    def test_the_menu_and_the_sheet_record_and_gate(self):
        self.assertTrue(self.calls("providers_menu.py", ".drawn"))
        self.assertTrue(self.calls("providers_sheet.py", ".drawn"))
        # The page's own press and the open menu's (its input moved to providers_menu_input with sheet-scroll).
        self.assertGreaterEqual(len(self.calls("providers_page_host.py", "providers_page_layout.press_lands"))
                                + len(self.calls("providers_menu_input.py", "providers_page_layout.press_lands")), 2)
        self.assertTrue(self.calls("providers_page_host.py", "card.lands"))   # The sheet: its own history.
        self.assertTrue(any("x, y" in call for call in self.calls("card_host.py", "card_input.lands")))



if __name__ == "__main__":
    unittest.main()
