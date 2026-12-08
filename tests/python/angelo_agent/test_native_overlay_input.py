# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A drawn overlay takes every interaction inside it (2.2.0 final audit, overlay click-through), as pure rules:

* ``providers_menu_input.event``: while the AI Providers page's ⋯ menu is open, every key is the menu's (Tab moves its
  own focus, Return acts on that focus, any other key goes nowhere), every press and wheel inside it is its own, a
  press outside closes it, and only the wheel and moves off the menu are left to the page.
* ``markup_layout.covered``: the picture viewer's bar and palette panels, its recorded notice and hint chips and an
  open question's veil cover the picture.

The window suite ``test_blender_overlay_input_gui`` proves both by real window events, English and Arabic.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import card_kit as kit, markup_layout as ml, providers_menu_input as pmi  # noqa: E402

MENU = (100.0, 100.0, 200.0, 120.0)
ROWS = [((110.0, 180.0, 180.0, 30.0), "menu_check", "id"), ((110.0, 140.0, 180.0, 30.0), "menu_remove", "id")]


class Area:
    def tag_redraw(self):
        pass


class Window:
    def cursor_set(self, _kind):
        pass


def menu():
    plan = kit.Plan(card=MENU, hits=list(ROWS), focus_order=[(a, v) for _r, a, v in ROWS])
    return {"ui": kit.UiState(), "plan": plan}


def run(open_menu, kind, value='PRESS', x=150.0, y=150.0, shift=False, is_repeat=False):
    acted, closed = [], []
    result = pmi.event(open_menu, SimpleNamespace(type=kind, value=value, shift=shift, is_repeat=is_repeat), Window(),
                       Area(), x, y,
                       lambda action, value: acted.append((action, value)), lambda: closed.append(True))
    return result, acted, closed


class MenuInputTests(unittest.TestCase):
    def test_every_key_is_the_menus(self):
        m = menu()
        result, acted, _closed = run(m, 'TAB')
        self.assertEqual(result, {'RUNNING_MODAL'})
        self.assertEqual(m["ui"].focus, ("menu_check", "id"))
        self.assertTrue(m["keyboard"])
        run(m, 'TAB', shift=True)
        self.assertEqual(m["ui"].focus, ("menu_remove", "id"), "Shift+Tab steps back, wrapping")
        result, acted, _closed = run(m, 'RET')
        self.assertEqual((result, acted), ({'RUNNING_MODAL'}, [("menu_remove", "id")]))
        for kind in ('A', 'DEL', 'F5', 'RET', 'SPACE'):   # Release or press: never the page's.
            self.assertEqual(run(m, kind, 'RELEASE')[0], {'RUNNING_MODAL'})
        self.assertEqual(run(menu(), 'A')[0], {'RUNNING_MODAL'})

    def test_a_held_key_acts_once(self):
        m = menu()
        run(m, 'TAB')
        self.assertEqual(run(m, 'RET', is_repeat=True)[1], [], "a key's repeat acts on nothing")
        self.assertEqual(run(m, 'RET')[1], [("menu_check", "id")])

    def test_a_fast_second_click_is_a_press(self):
        result, _acted, closed = run(menu(), 'LEFTMOUSE', 'DOUBLE_CLICK', x=10.0, y=10.0)
        self.assertEqual((result, closed), ({'RUNNING_MODAL'}, [True]), "outside: a click-away")
        m = menu()
        run(m, 'LEFTMOUSE', 'DOUBLE_CLICK', x=150.0, y=195.0)   # On Refresh status.
        self.assertEqual(m["ui"].pressed, ("menu_check", "id"))

    def test_return_without_the_keyboard_acts_on_nothing(self):
        m = menu()
        m["ui"].focus = ("menu_check", "id")   # A pointer's hover, not the keyboard's focus.
        self.assertEqual(run(m, 'RET')[1], [])

    def test_escape_closes(self):
        self.assertEqual(run(menu(), 'ESC')[2], [True])

    def test_presses_and_wheel(self):
        for kind in ('LEFTMOUSE', 'RIGHTMOUSE', 'MIDDLEMOUSE'):
            result, acted, closed = run(menu(), kind, x=105.0, y=105.0)   # Its padding: its own, kept open.
            self.assertEqual((result, acted, closed), ({'RUNNING_MODAL'}, [], []), kind)
            result, _acted, closed = run(menu(), kind, x=10.0, y=10.0)   # Outside: a click-away, consumed.
            self.assertEqual((result, closed), ({'RUNNING_MODAL'}, [True]), kind)
        for kind in ('WHEELUPMOUSE', 'WHEELDOWNMOUSE', 'TRACKPADPAN', 'TRACKPADZOOM'):
            self.assertEqual(run(menu(), kind, 'NOTHING', x=105.0, y=105.0)[0], {'RUNNING_MODAL'}, kind)
            self.assertIsNone(run(menu(), kind, 'NOTHING', x=10.0, y=10.0)[0], kind + ": the page scrolls")
        self.assertIsNone(run(menu(), 'MOUSEMOVE', 'NOTHING', x=10.0, y=10.0)[0])

    def test_a_move_inside_is_its_own_but_a_refresh_passes(self):
        """A real move over the menu is its own; Blender's motionless hover refresh passes on (a quit waits for it)."""
        acts = []
        for moved, expected in ((True, {'RUNNING_MODAL'}), (False, {'PASS_THROUGH'})):
            event = SimpleNamespace(type='MOUSEMOVE', value='NOTHING', shift=False, mouse_x=150, mouse_y=150,
                                    mouse_prev_x=140 if moved else 150, mouse_prev_y=150)
            result = pmi.event(menu(), event, Window(), Area(), 150.0, 150.0, lambda *a: acts.append(a), lambda: None)
            self.assertEqual(result, expected)
        self.assertEqual(acts, [])


def measure(text, size):
    return len(text) * size * 0.55


class MarkupCoverTests(unittest.TestCase):
    def test_bar_and_palette_panels_cover_the_picture(self):
        plan = ml.layout(1400, 900, 1.0, "markup", True, measure)
        for rect in (plan["bar_rect"], plan["palette_rect"]):
            x, y, w, h = rect
            self.assertTrue(ml.covered(plan, {}, x + 1, y + h / 2))
        self.assertFalse(ml.covered(plan, {}, 700, 600), "the picture's middle is the picture's")

    def test_no_control_beneath_the_palette(self):
        """The palette takes every hit it is painted over (``canvas_focus.occlude``), at any size and scale."""
        for w, h, scale in ((1400, 900, 1.0), (700, 500, 1.0), (520, 420, 2.0)):
            plan = ml.layout(w, h, scale, "markup", True, measure)
            px, py, pw, ph = plan["palette_rect"]
            for (x, y, rw, rh), action, value in plan["hits"]:
                if action in ("colour", "width"):
                    continue
                self.assertFalse(x < px + pw and px < x + rw and y < py + ph and py < y + rh,
                                 (w, h, scale, action, value))

    def test_chips_the_draw_recorded_cover_too(self):
        plan = ml.layout(1400, 900, 1.0, "markup", False, measure)
        self.assertTrue(ml.covered(plan, {"chips": [(600, 300, 200, 28)]}, 700, 314))

    def test_an_open_question_covers_everything(self):
        plan = ml.layout(1400, 900, 1.0, "view", False, measure, card=2)
        for point in ((5, 5), (700, 450), (1395, 895)):
            self.assertTrue(ml.covered(plan, {}, *point), point)


if __name__ == "__main__":
    unittest.main()
