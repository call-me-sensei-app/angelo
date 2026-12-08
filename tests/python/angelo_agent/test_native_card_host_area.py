# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Where a card shows and who takes a press near it (split from ``test_native_card_rtl_corner``; doc/angelo/ui_kit.rst,
"Cards over the 3D view").

What is drawn over a view (``card_host_input.measure``, ``view_overlap``), who owns a press there (Blender's own
routing, ``Area.region_at``, else the regions' rectangles), the keys a card keeps over an overlapping region, which
area hosts a card (``card_host_area``: a 3D view or the chat, never an editor's buttons; the fallback when no view
has room) and how a shown card moves or is re-checked without being closed (2.2.0 card-rtl-corner reviews of
1d7aaec and e7d89c4).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2] / "scripts/addons_core"))
sys.path.insert(0, str(HERE))
# Imported here, before any test patches sys.modules: mock.patch.dict drops on exit every module first imported
# inside it, and a later import would then build a second live_windows that the agent's name no longer is.
from angelo_agent import card_host_area, card_host_input, card_kit as kit, card_room  # noqa: E402,F401
from angelo_agent import live_windows, view_overlap  # noqa: E402,F401


class MeasureTests(unittest.TestCase):
    def setUp(self):
        import angelo_agent
        asset_shelf_add = SimpleNamespace(places={})   # The real module imports bpy; its recorded pills only.
        for patch in (mock.patch.dict(sys.modules, {"angelo_agent.asset_shelf_add": asset_shelf_add}),
                      mock.patch.object(angelo_agent, "asset_shelf_add", asset_shelf_add, create=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.places = asset_shelf_add.places

        def region(kind, x, y, w, h):
            return SimpleNamespace(type=kind, x=x, y=y, width=w, height=h)
        self.view = region('WINDOW', 100, 50, 1000, 800)
        self.area = SimpleNamespace(as_pointer=lambda: 7, session_uid=7, type='VIEW_3D', regions=[
            self.view, region('TOOLS', 100, 50, 46, 776), region('HUD', 154, 200, 270, 150),
            region('UI', 1200, 50, 280, 800),   # Beside the view (no region overlap): covers nothing.
            region('HEADER', 100, 826, 1000, 24),   # The transparent header, drawn over the view's top.
            region('ASSET_SHELF', 100, 50, 1000, 90)])

    def test_the_host_reads_every_region_drawn_over_the_view(self):
        ui = kit.UiState()
        with mock.patch.dict(self.places, {7: (1, (("studio", (154, 146, 140, 28)),), True, "3d")}):
            card_host_input.measure(ui, self.area, self.view)   # Pills recorded in window pixels by asset_shelf_add.
        self.assertEqual(ui.bottom_inset, 90.0)
        self.assertEqual(ui.room, (46.0, 1000.0))
        self.assertEqual(sorted(ui.covers), [(0, 0, 1000, 90), (0, 776, 1000, 24), (54, 96, 140, 28),
                                             (54, 150, 270, 150)])

    def test_over_the_chat_a_card_stands_above_the_composer(self):
        """The composer stays the person's: a card the chat hosts is laid out above it (``bottom_inset``), whatever
        height the draft has grown to (review of e959718f024, MUST-1)."""
        composer = [(16, 12, 900, 84)]   # As chat_composer.draw records it (chat_view's views, read through here).
        chat = SimpleNamespace(as_pointer=lambda: 7, session_uid=7, type='CONSOLE', regions=[self.view])
        ui = kit.UiState()
        with mock.patch.object(card_host_input, "composer_rect", lambda area: composer[0]):
            card_host_input.measure(ui, chat, self.view)
            self.assertEqual(ui.bottom_inset, 96.0)
            composer[0] = (16, 12, 900, 200)   # A draft of several lines.
            card_host_input.measure(ui, chat, self.view)
            self.assertEqual(ui.bottom_inset, 212.0)
        card_host_input.measure(ui, self.area, self.view)
        self.assertEqual(ui.bottom_inset, 90.0, "over a 3D view: the shelf only")

    def test_the_composer_is_read_in_region_pixels_at_any_interface_scale(self):
        """chat_composer records the composer in the chat canvas's points; at interface scale 2 each is two region
        pixels, so a card handed to the chat stands above all of it (the merged kit's GUI run: at 2x the card covered
        the composer's text field)."""
        import angelo_agent
        for scale in (1.0, 2.0):
            views = {7: {"composer_card": (16, 12, 900, 84)}}
            chat_view = SimpleNamespace(_views=views, ui_scale=lambda scale=scale: scale)
            with mock.patch.dict(sys.modules, {"angelo_agent.chat_view": chat_view}), \
                    mock.patch.object(angelo_agent, "chat_view", chat_view, create=True):
                rect = card_host_input.composer_rect(SimpleNamespace(as_pointer=lambda: 7, session_uid=7))
                self.assertEqual(rect, (16 * scale, 12 * scale, 900 * scale, 84 * scale))
                self.assertIsNone(card_host_input.composer_rect(SimpleNamespace(as_pointer=lambda: 8, session_uid=8)))

    def test_a_press_over_a_region_drawn_over_the_view_is_that_regions(self):
        """Blender (and C's guard) give it to that region: the card's input never takes it (MUST-1)."""
        from angelo_agent import view_overlap
        self.assertTrue(view_overlap.owns(self.area, self.view, 600, 400))
        for x, y in ((120, 400), (600, 830), (200, 250), (600, 80)):   # Toolbar, header, Adjust Last Op., shelf.
            self.assertFalse(view_overlap.owns(self.area, self.view, x, y), (x, y))
        self.assertFalse(view_overlap.owns(self.area, self.view, 1300, 400), "outside the view")

    def test_over_such_a_region_only_a_field_being_typed_in_keeps_its_keys(self):
        """N, the header's menus and every other key reach Blender; a field the person is typing in keeps typing
        wherever the pointer rests (the UI kit gallery types with the pointer at the view's top right)."""
        typed = []
        state = SimpleNamespace(card=SimpleNamespace(key_event=lambda event, host: typed.append(event.type) or
                                                     event.type != 'N'), plan=None, ui=None)   # As the host's state.

        def key(kind, x=600, y=830, value='PRESS'):
            return SimpleNamespace(type=kind, value=value, mouse_x=x, mouse_y=y)
        pointer = frozenset({'LEFTMOUSE'})
        self.assertTrue(card_host_input.keeps_key(state, key('C'), None, self.view, pointer))
        self.assertFalse(card_host_input.keeps_key(state, key('N'), None, self.view, pointer), "not the field's")
        self.assertFalse(card_host_input.keeps_key(state, key('LEFTMOUSE'), None, self.view, pointer))
        self.assertFalse(card_host_input.keeps_key(state, key('C', value='RELEASE'), None, self.view, pointer))
        self.assertFalse(card_host_input.keeps_key(state, key('C', x=1300), None, self.view, pointer), "outside")
        self.assertFalse(card_host_input.keeps_key(SimpleNamespace(card=SimpleNamespace(), plan=None, ui=None), key('C'), None,
                                                   self.view, pointer), "a card without a field")

    def test_every_type_blender_overlaps_in_the_3d_view_is_listed(self):
        """ED_region_is_overlap (area.cc) for the 3D view, plus the floating Adjust Last Operation."""
        from angelo_agent import view_overlap
        source = (HERE.parents[2] / "source/blender/editors/screen/area.cc").read_text(encoding="utf-8")
        view3d = source.split("case SPACE_VIEW3D:", 1)[1].split("case SPACE_", 1)[0]
        import re
        named = {name for name in re.findall(r"RGN_TYPE_([A-Z_]+)", view3d)}
        self.assertEqual(named - set(view_overlap.OVERLAPPING), set())
        self.assertIn('HUD', view_overlap.OVERLAPPING)


class AreaTests(unittest.TestCase):
    """Where no span is left for the narrowest card, the card shows over the area with the widest free span."""

    def area(self, kind, width, height, strips=()):
        main = SimpleNamespace(type='WINDOW', x=0, y=0, width=width, height=height)
        regions = [main] + [SimpleNamespace(type=t, x=x, y=0, width=w, height=height) for t, x, w in strips]
        space = SimpleNamespace(language="angelo" if kind == 'CONSOLE' else None)   # A CONSOLE stand-in is the chat.
        return SimpleNamespace(type=kind, width=width, height=height, regions=regions,
                               spaces=SimpleNamespace(active=space))

    def test_only_a_3d_view_or_the_chat_hosts_a_card(self):
        """Never an editor whose buttons would sit under it (Properties, the Outliner, a plain Python console):
        hover and keys reached the hidden button (the review of e7d89c4, SHOULD-2)."""
        from angelo_agent import card_host_area
        view = self.area('VIEW_3D', 663, 671, [('TOOLS', 0, 92), ('UI', 103, 560)])
        props, outliner = self.area('PROPERTIES', 900, 1200), self.area('OUTLINER', 900, 1200)
        python = self.area('CONSOLE', 900, 1200)
        python.spaces.active.language = 'python'
        self.assertIs(card_host_area.choose([view, props, outliner, python], 2.0), view, "none of them: it stays")
        self.assertFalse(card_host_area.hosts(props))
        self.assertTrue(card_host_area.hosts(self.area('CONSOLE', 400, 400)))

    def test_the_3d_view_while_it_holds_the_narrowest_card(self):
        from angelo_agent import card_host_area
        view = self.area('VIEW_3D', 1245, 1051, [('TOOLS', 0, 46), ('UI', 965, 280)])
        chat = self.area('CONSOLE', 500, 1051)
        self.assertIs(card_host_area.choose([chat, view], 1.0), view)

    def test_the_threshold_is_the_narrowest_usable_card(self):
        from angelo_agent import card_host_area
        usable = card_room.min_span(2.0)
        chat = self.area('CONSOLE', 900, 1298)   # Room for the card at full scale.
        for span, host in ((usable, 'VIEW_3D'), (usable - 1, 'CONSOLE')):
            view = self.area('VIEW_3D', 1000, 900, [('TOOLS', 0, 92), ('UI', 92 + span, 1000 - 92 - span)])
            with self.subTest(span=span):
                self.assertEqual(card_host_area.choose([view, chat], 2.0).type, host)

    def test_a_view_whose_strips_meet_hands_the_card_on(self):
        """The narrow Arabic GUI run: toolbar 0..117, sidebar 117..659 (scale 2, 1024 x 700): no span at all."""
        from angelo_agent import card_host_area
        view = self.area('VIEW_3D', 659, 640, [('TOOLS', 0, 117), ('UI', 117, 542)])
        chat = self.area('CONSOLE', 520, 1300)
        self.assertEqual(card_host_area.free_span(view), 0.0)
        self.assertIs(card_host_area.choose([view, chat], 2.0), chat)

    def test_with_no_usable_area_the_widest_span_still_hosts_it(self):
        """A tiny window or interface scale 3: nothing holds the narrowest usable card; the widest free span hosts
        it (at the narrowest width, never smaller: FR-12), never undefined."""
        from angelo_agent import card_host_area
        view = self.area('VIEW_3D', 900, 900, [('TOOLS', 0, 138), ('UI', 160, 740)])   # 22 px.
        chat = self.area('CONSOLE', 400, 900)
        props = self.area('PROPERTIES', 300, 900)
        self.assertLess(card_host_area.free_span(chat), card_room.min_span(3.0))
        self.assertIs(card_host_area.choose([view, props, chat], 3.0), chat)

    def test_a_view_its_strips_leave_no_room_for_hands_the_card_to_the_widest_free_area(self):
        from angelo_agent import card_host_area
        view = self.area('VIEW_3D', 663, 671, [('TOOLS', 0, 92), ('UI', 103, 560)])   # 11 px between them.
        chat = self.area('CONSOLE', 527, 1298)
        timeline = self.area('TIMELINE', 1300, 80)   # Widest, but a strip: never a card's host.
        props = self.area('PROPERTIES', 356, 1060)
        self.assertIs(card_host_area.choose([view, timeline, props, chat], 2.0), chat)
        self.assertIs(card_host_area.choose([view, timeline], 2.0), view, "nothing better: it stays")
        self.assertIs(card_host_area.choose([view, chat], 2.0, chosen=view), view, "a card's own choice stands")


class MoveTests(unittest.TestCase):
    """A card whose area lost its room moves to the area with room as the same card, never closed (a review card's
    close is Cancel; a sheet would forget a typed key): its C regions leave the old area, the new editor draws it."""

    def test_the_shown_card_moves_with_its_state(self):
        import angelo_agent
        from angelo_agent import card_host_area, live_windows
        forgot = []
        card = SimpleNamespace(kind="review", undrag=lambda: forgot.append(True))
        state = SimpleNamespace(card=card, window=1, area=10, plan="old", plan_key="k", axis=42.0, rebase=True,
                                drag={"moved": True}, ui=SimpleNamespace(hover=("ok", None), pressed=None, pointer=(5, 5),
                                                                         scroll={"card": 120.0}))
        drawn = []

        class Space:
            @staticmethod
            def draw_handler_add(function, args, region, kind):
                drawn.append((region, kind))
                return "handler"
        redraws, released = [], []

        def area(pointer):
            return SimpleNamespace(as_pointer=lambda: pointer, session_uid=pointer, spaces=SimpleNamespace(active=Space()),
                                   tag_redraw=lambda: redraws.append(pointer), type='CONSOLE')
        old, new = area(10), area(20)
        window = SimpleNamespace(as_pointer=lambda: 1, session_uid=1)
        host = SimpleNamespace(_active=state, _handlers={}, _draw=lambda: None)
        host_input = SimpleNamespace(released=lambda w, a: released.append(a.as_pointer()))
        bpy = SimpleNamespace(context=SimpleNamespace(window_manager=None))
        with mock.patch.dict(sys.modules, {"bpy": bpy, "angelo_agent.card_host": host,
                                           "angelo_agent.card_host_input": host_input}), \
                mock.patch.object(angelo_agent, "card_host", host, create=True), \
                mock.patch.object(angelo_agent, "card_host_input", host_input, create=True), \
                mock.patch.object(live_windows, "areas", lambda w: [old, new]), \
                mock.patch.object(card_host_area, "target_area", lambda w, c, avoid=(): new):
            self.assertFalse(card_host_area.move(card, None), "the window is gone: nothing")
            self.assertTrue(card_host_area.move(card, window))
            self.assertFalse(card_host_area.move(SimpleNamespace(), window), "only the card still shown")
        self.assertIs(state.card, card)
        self.assertEqual((state.area, state.plan, state.plan_key, state.axis), (20, None, None, None))
        self.assertEqual((state.host, state.ui.scroll), ('CONSOLE', {}), "its new host; the old area's scroll gone")
        self.assertEqual(released, [10])
        self.assertEqual(drawn, [('WINDOW', 'POST_PIXEL')])
        self.assertEqual(sorted(redraws), [10, 20])
        self.assertIsNone(state.ui.hover)
        self.assertIsNone(state.ui.pointer, "a tooltip placed in the old area's pixels is gone")
        self.assertEqual((state.drag, state.rebase, forgot), (None, False, [True]),
                         "a drag in the old area's pixels is dropped and the card forgets where it was dragged")


class OwnershipTests(unittest.TestCase):
    """Who takes a press is Blender's own answer (``Area.region_at``): an overlapping region owns only what it draws,
    so the transparent header's empty middle and the toolbar column below its tools are the view's (the review of
    e7d89c4, SHOULD-1); the regions' rectangles only without it."""

    def setUp(self):
        self.view = SimpleNamespace(type='WINDOW', x=100, y=50, width=1000, height=800, as_pointer=lambda: 1, session_uid=1)
        self.header = SimpleNamespace(type='HEADER', x=100, y=826, width=1000, height=24, as_pointer=lambda: 2, session_uid=2,
                                      is_overlapping=True)
        self.tools = SimpleNamespace(type='TOOLS', x=100, y=50, width=46, height=776, as_pointer=lambda: 3, session_uid=3,
                                     is_overlapping=True)

    def test_blenders_routing_decides(self):
        from angelo_agent import view_overlap
        drawn = {"tools": (100, 600, 46, 226), "header_menu": (100, 826, 300, 24)}   # What each draws.

        def region_at(x, y):
            for name, (left, bottom, w, h) in drawn.items():
                if left <= x < left + w and bottom <= y < bottom + h:
                    return self.tools if name == "tools" else self.header
            return self.view if 100 <= x < 1100 and 50 <= y < 850 else None
        area = SimpleNamespace(regions=[self.view, self.header, self.tools], region_at=region_at)
        self.assertTrue(view_overlap.owns(area, self.view, 700, 838), "the header's empty middle is the view's")
        self.assertTrue(view_overlap.owns(area, self.view, 120, 80), "the toolbar column below its tools")
        self.assertFalse(view_overlap.owns(area, self.view, 120, 700), "a tool")
        self.assertFalse(view_overlap.owns(area, self.view, 200, 838), "a header menu")
        self.assertFalse(view_overlap.owns(area, self.view, 1300, 400), "outside the view")
        # Placement still keeps clear of the whole rectangles (conservative).
        self.assertEqual([kind for kind, _rect in view_overlap.over(area, self.view)], ['HEADER', 'TOOLS'])

    def test_the_regions_own_flag_decides_what_overlaps(self):
        """Region.is_overlapping (Blender's region->overlap): an opaque header (False) covers nothing, whatever its
        type; Adjust Last Operation always floats over the view."""
        from angelo_agent import view_overlap
        opaque = SimpleNamespace(type='HEADER', is_overlapping=False)
        self.assertFalse(view_overlap.overlapping(opaque))
        self.assertTrue(view_overlap.overlapping(SimpleNamespace(type='HEADER', is_overlapping=True)))
        self.assertTrue(view_overlap.overlapping(SimpleNamespace(type='HUD', is_overlapping=False)))
        self.assertTrue(view_overlap.overlapping(SimpleNamespace(type='TOOLS')), "a stand-in without the flag")
        area = SimpleNamespace(regions=[self.view, SimpleNamespace(type='HEADER', x=100, y=826, width=1000,
                                                                   height=24, is_overlapping=False)])
        self.assertEqual(view_overlap.over(area, self.view), [])


class RecheckTests(unittest.TestCase):
    """From a card's draw: a view that lost its room hands the card on, by a timer, once; a card that places itself
    moves only when its area cannot hold it whole, and never back to an area found too short; ``release_all`` frees
    the shown card's C regions wherever it is (unregister)."""

    def setUp(self):
        from angelo_agent import card_host_area
        card_host_area._moving[0], card_host_area._short[:] = None, [None, set()]

    @staticmethod
    def area(pointer, height=600, kind='VIEW_3D'):
        region = SimpleNamespace(type='WINDOW', height=height)
        return SimpleNamespace(as_pointer=lambda: pointer, session_uid=pointer, regions=[region], type=kind)

    def run_recheck(self, card, span_ok, better, plan=None, area=None, gone=False):
        from angelo_agent import card_host_area
        timers, asked = [], []
        register = SimpleNamespace(register=lambda f, first_interval: timers.append(f))
        prefs = SimpleNamespace(system=SimpleNamespace(ui_scale=1.0))
        # The timer is live_windows.deferred's own step: it finds window 1 itself (or nothing once it closed).
        live = SimpleNamespace(as_pointer=lambda: 1, session_uid=1, screen=object())
        wm = SimpleNamespace(windows=[] if gone else [live])
        bpy = SimpleNamespace(app=SimpleNamespace(timers=register),
                              context=SimpleNamespace(preferences=prefs, window_manager=wm))
        area = area or self.area(10)
        moved = []

        def target(window, card, avoid=()):
            asked.append(set(avoid))
            return better
        with mock.patch.dict(sys.modules, {"bpy": bpy}), \
                mock.patch.object(card_host_area, "free_span", lambda a: 1000 if span_ok else 0), \
                mock.patch.object(card_host_area, "target_area", target), \
                mock.patch.object(card_host_area, "move", lambda c, w, avoid=(): w is not None and moved.append(
                    (c, w.as_pointer(), set(avoid)))):
            state = self.state = SimpleNamespace(card=card, plan=plan)
            card_host_area.recheck(state, SimpleNamespace(as_pointer=lambda: 1, session_uid=1), area)
            card_host_area.recheck(state, SimpleNamespace(as_pointer=lambda: 1, session_uid=1), area)   # Not twice.
            for timer in timers:
                timer()
        self.moving_after = card_host_area._moving[0]   # What the step left (the reset below is for the next test).
        card_host_area._moving[0] = None
        self.asked = asked
        return timers, [m[:2] for m in moved]

    def test_a_view_that_lost_its_room_hands_the_card_on_once(self):
        card, chat = SimpleNamespace(), SimpleNamespace(as_pointer=lambda: 20, session_uid=20)
        timers, moved = self.run_recheck(card, False, chat)
        self.assertEqual(len(timers), 1)
        self.assertEqual(moved, [(card, 1)])

    def test_a_window_closed_before_the_step_moves_nothing_and_frees_the_card(self):
        card, chat = SimpleNamespace(), SimpleNamespace(as_pointer=lambda: 20, session_uid=20)
        timers, moved = self.run_recheck(card, False, chat, gone=True)
        self.assertEqual((len(timers), moved), (1, []))
        self.assertIsNone(self.moving_after, "a closed window's step still frees the card for the next recheck")

    def test_nothing_moves_with_room_or_for_a_self_placing_card(self):
        chat = SimpleNamespace(as_pointer=lambda: 20, session_uid=20)
        self.assertEqual(self.run_recheck(SimpleNamespace(), True, chat), ([], []))
        whole = SimpleNamespace(card=(0, 20, 380, 230))   # Inside a 600 px region: it stays where it chose.
        self.assertEqual(self.run_recheck(SimpleNamespace(target_area=lambda w: None), False, chat, whole), ([], []))
        self.assertEqual(self.run_recheck(SimpleNamespace(), False, SimpleNamespace(as_pointer=lambda: 10, session_uid=10)), ([], []))

    def test_a_self_placing_card_its_area_cannot_hold_moves_and_never_back(self):
        """The chat hint under the Chat button over a 168 px Outliner: 229 px tall at interface scale 1, its Got it
        stood below the region, where Blender gave the press to Properties (2.2.0 card-rtl-corner, the delta check
        of the e7d89c4 fixes). It moves to the largest 3D view, once, and a second short area never trades it back."""
        from angelo_agent import card_host_area
        hint, view = SimpleNamespace(target_area=lambda w: None), SimpleNamespace(as_pointer=lambda: 30, session_uid=30)
        cut = SimpleNamespace(card=(755, -73, 387, 229))
        timers, moved = self.run_recheck(hint, True, view, cut, self.area(10, 168))
        self.assertEqual((len(timers), moved), (1, [(hint, 1)]))
        self.assertEqual(self.asked[0], {10}, "the short area is left out")
        self.run_recheck(hint, True, self.area(10), cut, self.area(30, 150))   # The view is short too.
        self.assertEqual(self.asked[0], {10, 30}, "never back to the first: no hint traded between two areas")
        self.assertTrue(card_host_area.holds(None, self.area(1)))
        self.assertTrue(card_host_area.holds(SimpleNamespace(card=(0, 0, 10, 168)), self.area(1, 168)))
        self.assertFalse(card_host_area.holds(SimpleNamespace(card=(0, 0, 10, 169)), self.area(1, 168)))

    def test_a_view_with_no_band_above_its_covers_hands_the_card_on(self):
        """A short view at 2x with Adjust Last Operation open: no band for the card's title and a row above the HUD
        (``card_room.band``), so it moves rather than stand over the HUD (review of e959718f024, MUST-2)."""
        card, chat = SimpleNamespace(), SimpleNamespace(as_pointer=lambda: 20, session_uid=20)
        squeezed = SimpleNamespace(card=(0, 440, 300, 200), inset=600.0)   # 40 px between its floor and its top.
        timers, moved = self.run_recheck(card, True, chat, squeezed)
        self.assertEqual(moved, [(card, 1)])
        self.assertEqual(self.asked[0], {10}, "the view is never tried again for this card")
        roomy = SimpleNamespace(card=(0, 200, 300, 400), inset=200.0)
        self.assertEqual(self.run_recheck(card, True, chat, roomy), ([], []))

    def test_a_card_handed_to_the_chat_returns_to_the_view_once_it_has_room(self):
        card, view = SimpleNamespace(), SimpleNamespace(as_pointer=lambda: 30, session_uid=30)
        chat = self.area(10, kind='CONSOLE')
        timers, moved = self.run_recheck(card, True, view, None, chat)   # ``choose`` picks the view again.
        self.assertEqual((len(timers), moved), (1, [(card, 1)]))
        self.assertEqual(self.run_recheck(card, False, chat, None, chat), ([], []), "chat still the choice: stays")

    def test_a_card_with_no_area_to_go_to_is_marked_cramped_once(self):
        self.run_recheck(SimpleNamespace(), False, None)
        self.assertTrue(self.state.cramped)
        reports = []
        operator = SimpleNamespace(report=lambda kind, text: reports.append(text))
        for _ in range(3):
            card_host_input.tell_cramped(operator, self.state)
        self.assertEqual(reports, [card_host_input.rpt_(card_host_input.CRAMPED)], "said once, in the status bar")
        placed = SimpleNamespace(target_area=lambda w: None)   # A card that chose its area is never "cramped".
        self.run_recheck(placed, False, None)
        self.assertFalse(getattr(self.state, "cramped", False))

    def test_release_all_frees_the_shown_cards_regions(self):
        from angelo_agent import live_windows
        released, area = [], SimpleNamespace(as_pointer=lambda: 10, session_uid=10)
        window = SimpleNamespace(as_pointer=lambda: 1, session_uid=1)
        bpy = SimpleNamespace(context=SimpleNamespace(window_manager=None))
        with mock.patch.dict(sys.modules, {"bpy": bpy}), \
                mock.patch.object(live_windows, "every_window", lambda wm: [window]), \
                mock.patch.object(live_windows, "areas", lambda w: [area]), \
                mock.patch.object(card_host_input, "released", lambda w, a: released.append(a.as_pointer())):
            card_host_input.release_all(SimpleNamespace(window=1, area=10))
            card_host_input.release_all(None)
        self.assertEqual(released, [10])

    def test_a_press_elsewhere_ends_a_fields_typing(self):
        from angelo_agent.ui_kit_field import FieldState
        name, key = FieldState(text="a", editing=True), FieldState(editing=True)
        card = SimpleNamespace(name=name, extra={"key": key}, key_event=lambda event, host: True)
        view = SimpleNamespace(x=0, y=0, width=500, height=500)
        press = SimpleNamespace(type='LEFTMOUSE', value='PRESS', mouse_x=10, mouse_y=10)
        self.assertFalse(card_host_input.keeps_key(SimpleNamespace(card=card), press, None, view,
                                                   frozenset({'LEFTMOUSE'})))
        self.assertFalse(name.editing or key.editing, "N now reaches Blender, never the field")

    def test_a_wheel_turn_given_away_never_ends_the_typing(self):
        """Scrolling the sidebar while typing in a sheet's field keeps the field (review of e959718f024, N1)."""
        from angelo_agent.ui_kit_field import FieldState
        field = FieldState(text="a", editing=True)
        card = SimpleNamespace(name=field, key_event=lambda event, host: True)
        view = SimpleNamespace(x=0, y=0, width=500, height=500)
        pointer = frozenset({'LEFTMOUSE', 'WHEELUPMOUSE', 'WHEELDOWNMOUSE'})
        wheel = SimpleNamespace(type='WHEELUPMOUSE', value='PRESS', mouse_x=10, mouse_y=10)
        self.assertFalse(card_host_input.keeps_key(SimpleNamespace(card=card), wheel, None, view, pointer))
        self.assertTrue(field.editing)


class InputRuleTests(unittest.TestCase):
    """``card_host_input.takes``: the one rule card_host and every surface beside it ask (the break-it review of
    card-rtl e959718f024, MUST-1: a card handed to the chat took the whole chat's input, with no scrim)."""
    PLAN = SimpleNamespace(card=(100, 100, 300, 200))
    ON, OFF = (150, 150), (600, 500)

    def takes(self, card, host, at, kind):
        return card_host_input.takes(card, host, self.PLAN, at[0], at[1], kind)

    def test_over_the_chat_a_corner_card_takes_everything_on_itself_and_nothing_else(self):
        for card in (SimpleNamespace(modal=False), SimpleNamespace(modal=False, target_area=lambda w: None)):
            for kind in ("pointer", "move", "key"):
                self.assertTrue(self.takes(card, 'CONSOLE', self.ON, kind), kind)
                self.assertFalse(self.takes(card, 'CONSOLE', self.OFF, kind), kind)
                self.assertTrue(self.takes(card, 'OUTLINER', self.ON, kind), "a self-placed card: " + kind)

    def test_over_the_3d_view_a_corner_card_takes_only_presses_on_itself(self):
        corner = SimpleNamespace(modal=False)
        self.assertTrue(self.takes(corner, 'VIEW_3D', self.ON, "pointer"))
        for kind in ("move", "key"):
            self.assertFalse(self.takes(corner, 'VIEW_3D', self.ON, kind), kind)
        self.assertFalse(self.takes(corner, 'VIEW_3D', self.OFF, "pointer"))

    def test_a_modal_card_takes_all_over_any_host(self):
        for host in ('VIEW_3D', 'CONSOLE'):
            for kind in ("pointer", "move", "key"):
                self.assertTrue(self.takes(SimpleNamespace(modal=True), host, self.OFF, kind))
        self.assertFalse(card_host_input.takes(SimpleNamespace(modal=False), 'CONSOLE', None, 1, 1, "key"))
        self.assertFalse(card_host_input.takes(SimpleNamespace(modal=False), 'CONSOLE', self.PLAN, None, None, "key"))

    def test_a_field_being_typed_in_takes_its_keys_wherever_the_pointer_rests(self):
        from angelo_agent.ui_kit_field import FieldState
        field = FieldState(text="a", editing=False)
        state = SimpleNamespace(area=7, card=SimpleNamespace(modal=False, field=field), host='CONSOLE', plan=self.PLAN)
        self.assertFalse(card_host_input.takes_at(state, 7, *self.OFF, "key"))
        field.editing = True
        self.assertTrue(card_host_input.takes_at(state, 7, *self.OFF, "key"))
        self.assertFalse(card_host_input.takes_at(state, 7, *self.OFF, "pointer"), "a press there is the chat's")
        self.assertFalse(card_host_input.takes_at(state, 8, *self.ON, "pointer"), "another area")
        self.assertFalse(card_host_input.takes_at(None, 7, *self.ON, "pointer"))


if __name__ == "__main__":
    unittest.main()
