# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Bake Maps card's options scroll and Cancel and Bake stay in view in the room the kit gives it (doc/angelo/
long_jobs.rst, "Texture sets"; 2.2.0 delta review S-B1).

Composing, its tallest state (every map listed, every mesh map, the custom packed map open) is taller than a
1024 x 700 window's 3D view. Its options are the card's scroll section; its heading, notices and buttons stay put. The
room is the kit's own (``card_room.place``): the headers drawn over the view's top (a tool header, a transparent
header), Adjust Last Operation over the view, the asset shelf. Only a view too small even for the heading and buttons
falls back to the kit's whole-card scroll, Bake at its end. With a real ``card_kit.Builder``, on ``card_gallery``'s
stand-in Blender, in both directions."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import contextlib
import sys
import unittest
from pathlib import Path
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
import card_gallery  # noqa: E402
from angelo_agent import bake_maps_spec as spec, card_kit as kit, ui_text  # noqa: E402
from test_native_scatter_card import VIEW  # noqa: E402

KEY = ("bake_maps_card", "BakeMapsCard")
VIEW_1024 = (663, 580)   # The 3D view of a 1024 x 700 window.
HEADERS = {"none": 0.0, "header": 26.0, "tool header": 52.0}   # A transparent header; with the tool header too.
REDO = (12.0, 12.0, 260.0, 190.0)   # Adjust Last Operation, bottom left of the view (after the card's own Unwrap).


def tallest(stack):
    """The card in its tallest state (the factory installs the stand-in Blender the card's module imports)."""
    card = card_gallery.FACTORIES[KEY](stack)
    card.auto, card.maps, card.mesh = False, set(spec.MATERIAL_CHANNELS), set(spec.MESH_CHANNELS)
    card.pack.expanded = True
    card.screen = ((), None, (0, 0, 0))
    return card


def laid_out(card, region, scale, rtl, **room):
    with mock.patch.object(ui_text, "is_rtl", lambda: rtl):
        return card.layout(VIEW, region[0], region[1], scale, kit.UiState(**room))


def options():
    return sys.modules["angelo_agent.bake_maps_card"].OPTIONS   # Imported by the factory, under its stand-in.


def actions(plan):
    return {action for _rect, action, _value in plan.hits}


class RoomTests(unittest.TestCase):
    def fixed(self, scale, rtl):
        """The card's height outside its options (heading, objects, notices, buttons, padding): its whole height in a
        view it fits, less its options' content."""
        with contextlib.ExitStack() as stack:
            whole = laid_out(tallest(stack), (VIEW_1024[0], 4000), scale, rtl).card[3]
        with contextlib.ExitStack() as stack:
            content = laid_out(tallest(stack), VIEW_1024, scale, rtl).scroll[options()]["content"]
        return whole - content

    def test_the_options_scroll_and_bake_stays_in_view_wherever_they_fit(self):
        from angelo_agent import card_kit_fit
        rooms = [dict(top_inset=top) for top in HEADERS.values()] + [
            dict(top_inset=HEADERS["tool header"], covers=(REDO,)), dict(bottom_inset=60.0),
            dict(top_inset=HEADERS["header"], bottom_inset=60.0, covers=(REDO,))]
        kept = 0
        for scale in (1.0, 1.25, 1.5):
            for rtl in (False, True):
                least = self.fixed(scale, rtl) + card_kit_fit.MIN_WINDOW * scale
                for room in rooms:
                    with self.subTest(scale=scale, room=room, rtl=rtl), contextlib.ExitStack() as stack:
                        plan = laid_out(tallest(stack), VIEW_1024, scale, rtl, **room)
                        x, y, w, h = plan.card
                        head = VIEW_1024[1] - room.get("top_inset", 0.0)
                        self.assertLessEqual(y + h, head + 1e-6)   # Below the headers drawn over the view.
                        self.assertGreaterEqual(y, room.get("bottom_inset", 0.0) - 1e-6)
                        if options() in plan.scroll:   # Its own section: Cancel and Bake in view.
                            kept += 1
                            self.assertTrue({"bake", "close"} <= actions(plan), sorted(actions(plan)))
                        else:   # The kit's whole-card scroll, only where the options could not keep a window.
                            self.assertLess(h, least, (h, least))
        self.assertGreater(kept, 0)

    def test_a_scroll_stays_where_the_wheel_left_it_while_a_control_has_the_keyboard(self):
        # Tab focused a control once (the kit brings it into view once); the wheel then scrolls it away and the
        # next layouts keep that, in a room the card fits only on its second attempt (the tool header shown).
        with contextlib.ExitStack() as stack:
            card = tallest(stack)
            first = laid_out(card, VIEW_1024, 1.0, False, top_inset=HEADERS["tool header"])
            focus = next((action, value) for _rect, action, value in first.hits if action in {"atlas", "auto"})
            ui = kit.UiState(top_inset=HEADERS["tool header"], focus=focus)
            with mock.patch.object(ui_text, "is_rtl", lambda: False):
                plan = card.layout(VIEW, VIEW_1024[0], VIEW_1024[1], 1.0, ui)
                box = plan.scroll[options()]
                end = box["content"] - box["visible"]
                ui.scroll[options()] = end   # The wheel, turned to the options' end.
                for _redraw in range(3):
                    plan = card.layout(VIEW, VIEW_1024[0], VIEW_1024[1], 1.0, ui)
                    self.assertAlmostEqual(plan.scroll[options()]["offset"], end, places=3)

    def test_a_view_too_small_for_its_buttons_scrolls_the_whole_card_to_bake(self):
        with contextlib.ExitStack() as stack:
            plan = laid_out(tallest(stack), (VIEW_1024[0], 260), 1.0, False)
            self.assertNotIn(options(), plan.scroll)   # The kit's whole-card scroll (unsection).
        box, = plan.scroll.values()
        self.assertGreater(box["content"], box["visible"])
        self.assertLessEqual(plan.card[1] + plan.card[3], 260)   # Bake is reached by scrolling to its end.


if __name__ == "__main__":
    unittest.main()
