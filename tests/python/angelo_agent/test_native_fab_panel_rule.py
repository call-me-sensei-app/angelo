# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The panel rule at the press (Codex r11 on ec4db035a74, under the orchestrator's panel-granularity ruling): an add
never trusts a proof drawn before a card or the shelf came over the panel; the line naming what to move is also drawn
where the panel is still in view; a card's placement is keyed by its region; a publisher with no visible glyph refuses.
Negative cases: with nothing over the panel the same press adds."""

import suite_isolation  # noqa: F401
import team_library_fixtures  # noqa: F401  Puts the add-on on the path.
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from angelo_agent import disclosure_gate, library_overlay_footer, library_overlay_ghost
import test_native_disclosure_gate as gate   # Its helpers; a module import keeps its tests its own.

CARD = 'Move or close the card over this panel to add this asset.'


class Recorder(gate.Paint):
    def __init__(self, per):
        super().__init__(per)
        self.rects = []

    def shape(self, rect, *args):
        self.rects.append(rect)
OVER, CLEAR = (300.0, 20.0, 200.0, 100.0), (600.0, 20.0, 200.0, 100.0)


def press(card, check):
    window, area, region, patches = gate.PanelBlockerTests('test_a_card_over_the_panel_withholds_and_says_so').scene(card)
    with patches[0], patches[1], patches[2]:
        return check(window, area, region)


def library_state():
    item = gate.LibraryDirectAddTests.item
    state = {'selected': 'crate', 'resolution': {}, 'hits': [], 'mirror': None,
             'rects': {'panel': (14.0, 14.0, 380.0, 500.0)}}
    state['disclosed'] = library_overlay_footer.disclosure(item, state)
    return item, state


class PressTests(unittest.TestCase):
    def test_a_card_that_arrived_after_the_proof_withholds_the_direct_add(self):
        item, state = library_state()
        self.assertFalse(press(OVER, lambda w, a, r: library_overlay_footer.proved(state, item, w, a, r)))
        self.assertEqual((state['blocked'], state['disclosed']), (CARD, None))   # Drawn next pass; proof gone.

    def test_nothing_over_the_panel_adds(self):
        item, state = library_state()
        self.assertTrue(press(CLEAR, lambda w, a, r: library_overlay_footer.proved(state, item, w, a, r)))
        self.assertTrue(press(None, lambda w, a, r: library_overlay_footer.proved(state, item, w, a, r)))

    def test_fab_add_to_scene_is_withheld_at_the_press(self):
        from angelo_agent import fab_overlay, fab_ui
        value = ('a' * 32, 7, 'fab:1', 'v0')
        for card, expected in ((OVER, 0), (CLEAR, 1)):
            state = {'fab_detail': True, 'fab_requested_item': 'fab:1', 'mirror': None, 'hits': [],
                     'rects': {'panel': (14.0, 14.0, 380.0, 500.0)}}
            with patch.object(fab_ui, 'add_to_scene', return_value=True) as add, \
                    patch.object(fab_ui, 'snapshot', return_value={}):
                press(card, lambda w, a, r: fab_overlay.click(w, a, r, state, 'fab_add_scene', value))
            self.assertEqual(add.call_count, expected, card)

    def banner(self, card, blocked=CARD):
        paint = Recorder(5.0)
        state = {'blocked': blocked, 'paint': paint, 'mirror': None,
                 'rects': {'panel': (14.0, 14.0, 380.0, 500.0), 'pill': (26.0, 470.0, 356.0, 32.0)},
                 'hits': [((26.0, 430.0, 60.0, 30.0), 'fab_back', None), ((26.0, 300.0, 80.0, 120.0), 'tile', 'a'),
                          ((280.0, 20.0, 100.0, 30.0), 'fab_add_scene', 'x')]}
        press(card, lambda w, a, r: library_overlay_ghost.banner(w, a, r, state, 1.0))
        return paint, state

    def test_the_line_is_drawn_where_nothing_stands_and_no_control_is(self):
        # r11 #4, r12 #1, r13 #1-#2: clear of the card it names, of Back and the footer; results keep their hits.
        for card in (None, (0.0, 300.0, 200.0, 180.0), (-100.0, -50.0, 230.0, 600.0)):   # None, top-left, tall left.
            paint, state = self.banner(card)
            self.assertEqual(' '.join(paint.texts), CARD, card)   # Whole, maybe wrapped beside the card.
            self.assertEqual(len(state['hits']), 3)   # Nothing under it loses its press.
            row = paint.rects[-1]
            avoid = [h[0] for h in state['hits'] if h[1] != 'tile']
            if card is not None:   # The card's rect in the layout: region at (100, 50) in the window.
                avoid.append((card[0], card[1], card[2], card[3]))
            self.assertTrue(disclosure_gate.clear_of(row, avoid), (card, row))

    def test_no_line_without_a_blocker(self):
        paint, state = self.banner(None, blocked=None)
        self.assertEqual((paint.texts, len(state['hits'])), ([], 3))


    def test_card_placement_binds_to_its_host_token_and_region(self):
        import sys
        from types import ModuleType
        import angelo_agent
        views = {1: {'disclosed': ('crate',), 'window': 1, 'rects': {'panel': (14.0, 14.0, 380.0, 500.0)},
                     'region_x': 100, 'region_y': 50}}
        overlay = ModuleType('angelo_agent.library_overlay')
        overlay._views, overlay._drag = views, {}
        first = SimpleNamespace(x=100, y=50, session_uid=11)
        second = SimpleNamespace(x=100, y=50, session_uid=12)   # Another view's region, same place.
        token, replacement = object(), object()
        with patch.dict(sys.modules, {'angelo_agent.library_overlay': overlay}), \
                patch.object(angelo_agent, 'library_overlay', overlay, create=True):
            library_overlay_ghost._card.clear()
            library_overlay_ghost.card_placed(1, token, first, OVER)
            views[1]['disclosed'] = ('crate',)
            library_overlay_ghost.card_placed(1, token, first, OVER)
            self.assertEqual(views[1]['disclosed'], ('crate',))
            library_overlay_ghost.card_placed(1, replacement, first, OVER)
            self.assertIsNone(views[1]['disclosed'])
            views[1]['disclosed'] = ('crate',)
            library_overlay_ghost.card_placed(1, replacement, second, OVER)
        self.assertIsNone(views[1]['disclosed'])
        source = Path(library_overlay_ghost.__file__).read_text(encoding='utf-8')
        self.assertIn('timers.register(edit_tool_hold.guarded(lambda: library_overlay.redraw_all()), first_interval=0.0)', source)


class PublisherTests(unittest.TestCase):
    def test_a_publisher_with_no_visible_glyph_refuses(self):
        from angelo_agent import fab_host_state
        result = {'item': {'id': 'fab:00000000-0000-4000-8000-0000000000aa', 'title': 'Crate', 'license': 'CC-BY-4.0',
                           'access': 'owned', 'variants': [{'id': 'v0', 'label': 'crate', 'format': 'glb'}]},
                  'entitlement': 'download_available', 'download_permission': 'available', 'import_ready': True}
        for author, shown in (('ㅤㅤ', False), ('ᅟ', False), ('️', False), ('\u2800', False), ('KimㅤStudio', True),
                              ('م‌ر', True), ('QA', True)):
            result['item']['author'] = author
            selected, _choices, reason = fab_host_state.lookup(result)
            self.assertEqual(('author' in selected, reason is None), (shown, shown), repr(author))
        result['item']['author'] = 'QA'
        for title, shown in (('\u200b', False), ('\u3164', False), ('\u2800', False), ('Crate', True)):   # r12/r13
            result['item']['title'] = title
            _selected, _choices, reason = fab_host_state.lookup(result)
            self.assertEqual(reason, None if shown else 'METADATA_UNAVAILABLE', repr(title))

    def test_a_blank_library_licence_is_never_a_disclosure(self):
        # Codex r14 #2: a catalogue licence of U+2800 alone reads as nothing: no direct-add proof.
        from angelo_agent import library_overlay_draw
        item = dict(gate.LibraryDirectAddTests.item, license='\u2800')
        state = {'selected': 'crate', 'resolution': {}, 'hits': []}
        library_overlay_draw._footer(gate.Paint(5.0), state, (0.0, 0.0, 380.0, 52.0), gate.Library(item), 1)
        self.assertIsNone(state['disclosed'])
        state = {'selected': 'crate', 'resolution': {}, 'hits': []}
        library_overlay_draw._footer(gate.Paint(5.0), state, (0.0, 0.0, 380.0, 52.0), gate.LibraryDirectAddTests.Lib(), 1)
        self.assertEqual(state['disclosed'][0], 'crate')   # Negative control: a readable licence.


class ScrolledVersionTests(unittest.TestCase):
    """2.2.0 Mac gate ('ar', 'accept-fab-standard-scrolled'): a details panel tall enough for all 24 versions shows
    them all, its scroll held at 0, so the version Add adds is in view and Add is offered; with less room the scroll
    holds and Add waits. Scale 2.0, as a Retina Mac; the layout is the same in a right-to-left language (mirrored at
    draw time)."""
    def details(self, height, language='ar'):
        from angelo_agent import ui_text
        with patch.object(ui_text, 'language', lambda: language):   # Right to left (the note's rows shaped so).
            return self._details(height)

    def _details(self, height):
        import test_native_fab_notice_width as width
        from angelo_agent import fab_overlay, fab_overlay_footer, fab_ui
        current = width.view('acquire')
        current['variants'] = [dict(current['variants'][0], id='v%d' % i, label='crate_%d' % i) for i in range(24)]
        paint = width.Paint(5.0)
        paint.s = 2.0
        state = {'hits': [], 'fab_requested_item': width.ITEM, 'fab_scroll': 20}
        fab_overlay._details(paint, state, {'footer': (0.0, 0.0, 760.0, 104.0), 'grid': (24.0, 104.0, 712.0, height)},
                             current)
        label = fab_overlay_footer.version_label(fab_ui.will_add(current))
        adds = [r for r, a, _v in state['hits'] if a == 'fab_add_scene']
        return state['fab_scroll'], bool(adds), any(t[0] == label for t in paint.texts)

    def test_all_versions_in_view_offer_add_with_its_version_drawn(self):
        for language in ('ar', 'en_US'):
            self.assertEqual(self.details(24 * 34 * 2 + 1200, language), (0, True, True), language)

    def test_the_version_scrolled_out_of_view_withholds_add(self):
        for language in ('ar', 'en_US'):
            scroll, offered, drawn = self.details(1100, language)
            self.assertGreater(scroll, 0, language)
            self.assertEqual((offered, drawn), (False, False), language)


if __name__ == '__main__':
    unittest.main()
