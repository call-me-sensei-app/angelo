# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""disclosure_gate: an action that commits money, a licence or an account is offered only with its whole disclosure
drawn and visible (2.2.0 audits of F5final16 and Codex review f4481aef0f6).

* The gate itself: whole rows or none, visibility, a pass with nothing recorded offers nothing.
* Every listed commit site routes its action through the gate; ``PENDING`` is empty (every site converted for 2.2.0).
* A scan: a drawing function that shows commitment wording (licence, price, billing, credits, purchase, charges) and
  registers a clickable action uses the gate or is listed in ``EXEMPT`` with the reason it commits nothing.
  The scan reads one function at a time: wording a function draws from another module (a constant, a price line)
  is covered by the registry, not by this scan.
* The library's direct add and the motion setup's licence checkbox, with negative cases.
"""

import suite_isolation  # noqa: F401
import team_library_fixtures  # noqa: F401  Puts the add-on on the path.
import ast
import re
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from angelo_agent import card_kit_section, disclosure_gate, library_overlay_draw

ADDON = Path(disclosure_gate.__file__).parent
WORDING = re.compile(r"\b(accept\w*|licen[cs]e\w*|bill\w*|charge\w*|credits?|price\w*|paid|purchase\w*|buy)\b", re.I)
TRANSLATED = {'n_', 'iface_', 'tip_', 'rpt_', 'plural_'}
CLICKABLE = re.compile(r"(^|\.)(hit|button|_button|buttons|checkbox|operator)$")
# (module, function) -> why its clickable controls commit nothing the wording describes.
EXEMPT = {
    ('chat_card_draw', '_draw_preview'): 'Accept applies a scene preview as one Undo step: no money, licence or account',
    ('fab_overlay', '_details'): 'its buttons are Back and the version rows (choosing a version commits nothing); '
                                 'Add to scene is _use_footer, gated',
    ('ui', 'draw_ai_providers'): 'shows the provider balance; its buttons open the AI Providers page',
    ('studio_draw', 'create_panel'): 'Generate opens the confirmation dialog, where the price is confirmed '
                                     '(studio_ops, gated: studio_generate, studio_generate_video)',
    ('library_overlay_draw', '_footer'): 'Credits opens the credits page; the item and its direct add are '
                                         'library_overlay_footer.draw, gated (library_direct_add)',
    ('library_overlay_draw', 'draw_panel'): 'measures the Credits label to size the footer; commits nothing',
    ('providers_sheet', '_plan'): 'connects a provider account the person chose; the bill notice is information on '
                                  'that page, and every billed action confirms again where it runs',
    ('studio_asset_ops', 'draw'): 'shows details, export, and cancel/stop controls for an already-submitted asset; '
                                  'commits no new purchase or billing',
}


def gated(source):
    """Whether a function's source routes an action through the gate: ``disclosure_gate`` itself, a whole-only card
    control, or ``dialog_disclosure`` (the gate for a Blender confirmation dialog, which refuses its confirm)."""
    return 'disclosure_gate' in source or 'dialog_disclosure' in source or 'whole=True' in source


def functions():
    for path in sorted(ADDON.glob('*.py')):
        tree = ast.parse(path.read_text(encoding='utf-8'))
        for node in ast.walk(tree):
            if isinstance(node, ast.FunctionDef):
                yield path.stem, node


def commits_and_clicks(node):
    words = clicks = False
    for inner in ast.walk(node):
        if isinstance(inner, ast.Call):
            name = ast.unparse(inner.func)
            if name.split('.')[-1] in TRANSLATED and any(isinstance(a, ast.Constant) and isinstance(a.value, str)
                                                         and WORDING.search(a.value) for a in inner.args):
                words = True
            if CLICKABLE.search(name) or (name.endswith('append') and 'hits' in name):
                clicks = True
    return words and clicks


class GateTests(unittest.TestCase):
    def test_rows_are_whole_or_none(self):
        measure = lambda text: 7.0 * len(text)   # noqa: E731
        rows = disclosure_gate.rows('Also adds it to your Fab library, accepting its license.', measure, 140)
        self.assertEqual(' '.join(rows), 'Also adds it to your Fab library, accepting its license.')
        self.assertTrue(all(measure(row) <= 140 for row in rows))
        self.assertIsNone(disclosure_gate.rows('Licence', measure, 3))
        self.assertIsNone(disclosure_gate.rows('', measure, 300))

    def test_a_pass_offers_only_what_it_drew_whole_and_visible(self):
        gate = disclosure_gate.Gate('x')
        self.assertFalse(gate.offered())   # Nothing recorded: nothing offered.
        self.assertTrue(gate.part(True, rect=(0, 10, 50, 10), clip=(0, 0, 100, 100)))
        self.assertFalse(gate.part(True, rect=(0, 95, 50, 10), clip=(0, 0, 100, 100)))   # Partly scrolled away.
        self.assertFalse(gate.offered())
        self.assertFalse(disclosure_gate.Gate('y').part(False))


class RegistryTests(unittest.TestCase):
    def test_every_listed_commit_routes_through_the_gate(self):
        by_name = {}
        for module, node in functions():
            by_name.setdefault((module, node.name), []).append(ast.unparse(node))
        for action, (module, function) in disclosure_gate.COMMITS.items():
            with self.subTest(action=action):
                sources = by_name.get((module, function))
                self.assertTrue(sources, '%s.%s is gone: update COMMITS' % (module, function))
                self.assertTrue(any(gated(source) for source in sources),
                                '%s.%s offers %s without the gate' % (module, function, action))

    def test_pending_sites_name_real_modules(self):
        for action, (module, _function) in disclosure_gate.PENDING.items():
            with self.subTest(action=action):
                self.assertTrue((ADDON / (module + '.py')).is_file())

    def test_no_site_is_pending_for_the_merge(self):
        self.assertEqual(disclosure_gate.PENDING, {})

    def test_commitment_wording_beside_a_clickable_action_uses_the_gate(self):
        found = []
        for module, node in functions():
            if (module, node.name) in EXEMPT or module == 'disclosure_gate' or not commits_and_clicks(node):
                continue
            if not gated(ast.unparse(node)):
                found.append('%s.%s:%d' % (module, node.name, node.lineno))
        self.assertEqual(found, [], 'gate these, or list them in EXEMPT with why they commit nothing')

    def test_every_exemption_still_names_such_a_function(self):
        names = {(module, node.name) for module, node in functions() if commits_and_clicks(node)}
        self.assertEqual(sorted(set(EXEMPT) - names), [])


class Paint:
    s = 1.0

    def __init__(self, per):
        self.per, self.texts, self.drawn = per, [], []

    def picture(self, *args):
        pass

    def measure(self, text, size=11):
        return self.per * len(text)

    def text(self, value, x, y, size, color=None, width=None):
        self.texts.append(value)

    def shape(self, *args):
        pass


class Library:
    def __init__(self, item):
        self.item = item

    def get(self, identity):
        return self.item if identity == self.item['id'] else None

    def cached(self, item, resolution):
        return False


class LibraryDirectAddTests(unittest.TestCase):
    item = {'id': 'crate', 'title': 'Crate', 'source': 'angelo', 'license': 'CC BY 4.0', 'kind': 'model',
            'files': [], 'size_bytes': 1000}

    @classmethod
    def Lib(cls):
        return Library(cls.item)

    def footer(self, per, width=380.0):
        state = {'selected': 'crate', 'resolution': {}, 'hits': []}
        library_overlay_draw._footer(Paint(per), state, (0.0, 0.0, width, 52.0), Library(self.item), 1)
        return state

    def test_the_licence_drawn_whole_allows_the_direct_add(self):
        self.assertEqual(self.footer(5.0)['disclosed'], ('crate', 'angelo', 'CC BY 4.0', None, ()))   # Licence and files drawn.

    def test_a_status_keeps_the_licence_in_view(self):
        # Orchestrator 2.2.0 (c1): a download or "Added" status no longer replaces the licence, so add-again is open.
        state = {'selected': 'crate', 'resolution': {}, 'hits': []}
        paint = Paint(5.0)
        library_overlay_draw._footer(paint, state, (0.0, 0.0, 380.0, 52.0), Library(self.item), 1,
                                     status=(0.5, 'Downloading'))
        self.assertEqual(state['disclosed'], ('crate', 'angelo', 'CC BY 4.0', None, ()))
        self.assertTrue(any('CC BY 4.0' in text for text in paint.texts))

    def test_an_item_without_a_licence_is_never_added_directly(self):
        # Review e2ccbef71c4 MUST 6: "licence not stated" is shown, and no proof is recorded.
        state = {'selected': 'crate', 'resolution': {}, 'hits': []}
        paint = Paint(5.0)
        library_overlay_draw._footer(paint, state, (0.0, 0.0, 380.0, 52.0), Library(dict(self.item, license='')), 1)
        self.assertIsNone(state['disclosed'])
        self.assertTrue(any('licence not stated' in text for text in paint.texts))

    def test_a_refreshed_licence_needs_drawing_again(self):
        from angelo_agent import library_overlay_footer
        state = self.footer(5.0)
        for changed in (dict(self.item, license='CC0'), dict(self.item, files=[{'size': 9}])):   # Licence, files.
            self.assertNotEqual(state['disclosed'], library_overlay_footer.disclosure(changed, state))

    def test_return_adds_the_first_result_the_footer_shows(self):
        # Review ce3a73892c5 MUST 5: nothing selected, the footer shows Return's default with its licence.
        state = {'selected': None, 'shown': ['crate'], 'resolution': {}, 'hits': [], 'source': 'angelo'}
        library_overlay_draw._footer(Paint(5.0), state, (0.0, 0.0, 380.0, 52.0), Library(self.item), 1)
        self.assertEqual(state['disclosed'][0], 'crate')
        from angelo_agent import library_overlay_footer
        state.update(source='all')   # All: Return searches Fab until an item is chosen (review 3910131d48d MUST 10).
        self.assertIsNone(library_overlay_footer.subject(state, Library(self.item)))

    def test_a_licence_that_cannot_be_drawn_whole_withholds_it(self):
        self.assertIsNone(self.footer(400.0)['disclosed'])

    def test_double_click_and_return_add_only_a_disclosed_item(self):
        source = (ADDON / 'library_overlay.py').read_text(encoding='utf-8')   # bpy at import: read, not imported.
        self.assertEqual(source.count('library_overlay_footer.proved(state, item, window, '), 2)   # Double-click, Return.
        self.assertIn('state.get("disclosed") == disclosure(item, state)', (ADDON / 'library_overlay_footer.py').read_text())
        ghost = (ADDON / 'library_overlay_ghost.py').read_text(encoding='utf-8')
        self.assertIn('item["title"], licence,', ghost)   # A drop carries its (readable) licence on the ghost.
        self.assertIn('(left, 0.0, right, top)', ghost)   # Inside the view's visible span, clear of a sidebar.


class WholeOnlyHitTests(unittest.TestCase):
    """The motion setup's licence checkbox: never clickable with its words partly scrolled away."""
    def moved(self, offset):
        b = SimpleNamespace(items=[], hits=[(0, 100, 200, 60, 'accept', 'licence'), (0, 100, 200, 60, 'read', 'x')],
                            whole_only={('accept', 'licence')},
                            section={'top': 80, 'shown': 100, 'offset': offset, 'bottom': 400, 'items': 0,
                                     'items_end': 0, 'hits': 0, 'hits_end': 2})
        return [hit[4] for hit in card_kit_section.moved(b)[1]]

    def test_a_wholly_visible_acceptance_is_clickable(self):
        self.assertEqual(self.moved(0), ['accept', 'read'])

    def test_a_partly_visible_acceptance_is_not(self):
        self.assertEqual(self.moved(40), ['read'])   # 100-40 = 60 .. 120 inside 80..180: cut at the top.


class ReviewR3Tests(unittest.TestCase):
    """Codex review of c20323b5aa7: the acceptance covers its terms summary; no window hides a licence group; the
    drag ghost keeps its licence inside the region; a disclosure set only after it drew."""
    def test_a_licence_acceptance_covers_its_summary_and_its_window_holds_it(self):
        from angelo_agent import card_kit_rows
        b = SimpleNamespace(hits=[(0, 10, 200, 20, 'accept', 'mit'), (0, 10, 50, 20, 'read', 'mit')], y=70.0,
                            whole_only={('accept', 'mit'): 20}, s=2.0)
        card_kit_rows.covers(b, 'accept', 'mit')
        self.assertEqual(b.hits[0], (0, 10, 200, 20, 'accept', 'mit'))   # Its click: the box and label only (r9 #9);
        self.assertEqual(b.whole_only[('accept', 'mit')], 60.0)   # its group, the summary below included, for view.
        self.assertEqual(b.hits[1][3], 20)
        section = {'hits': 0, 'hits_end': 2}
        self.assertEqual(card_kit_section.whole_floor(b, section), 60.0 + card_kit_section.WHEEL * 2.0)   # + a notch.

    def test_a_licence_group_taller_than_any_window_is_withheld_and_drawn_so(self):
        b = SimpleNamespace(items=[('checkbox', 0, 100, 20, False, 'accept', 'mit', True)],
                            hits=[(0, 100, 200, 300, 'accept', 'mit')], whole_only={('accept', 'mit')},
                            s=1.0, inner=300, lines=lambda text, width, size: [text],
                            section={'top': 80, 'shown': 100, 'offset': 20, 'bottom': 400, 'items': 0, 'items_end': 1,
                                     'hits': 0, 'hits_end': 1})
        items, hits = card_kit_section.moved(b)
        self.assertEqual(hits, [])
        self.assertEqual(b.withheld, {('accept', 'mit')})
        self.assertFalse(items[0][7])   # Drawn as not available, never as a box that does nothing.

    def test_a_withheld_licence_says_how_to_make_room(self):
        from angelo_agent import card_kit
        plan = card_kit.Plan(withheld=frozenset({('accept', 'mit')}))
        b = SimpleNamespace(section={'top': 80, 'shown': 100, 'offset': 0, 'hits': 0, 'hits_end': 1}, s=1.0, pad=20,
                            inner=300, width=340, lines=lambda text, width, size: [text],
                            hits=[(0, 90, 200, 300, 'accept', 'mit')])
        card_kit_section.withheld_hint(b, plan, lambda x, top, w, h: (x, -top - h, w, h))
        texts = [op[1] for op in plan.ops if op[0] == 'text']
        self.assertEqual(texts, ['Enlarge this view to accept the license.'])
        none = card_kit.Plan()
        card_kit_section.withheld_hint(b, none, lambda x, top, w, h: (x, -top - h, w, h))
        self.assertEqual(none.ops, [])

    def test_the_wheel_never_skips_a_licence_group(self):
        # Review e2ccbef71c4 MUST 9: a group at 90..146 in a 65 px window is whole only at offsets 81..90; 54 px
        # notches from 0 (0, 54, 108) or from the end skip them. The turn stops at 81 instead.
        box = {'wholes': [(146 - 65, 90)]}
        self.assertEqual(card_kit_section.snap(box, 54.0, 108.0), 81)
        self.assertEqual(card_kit_section.snap(box, 162.0, 54.0), 90)
        self.assertEqual(card_kit_section.snap(box, 0.0, 54.0), 54.0)   # Not past it yet: the turn as it was.

    def test_a_checkbox_not_wholly_in_view_is_drawn_unavailable_and_dead_stops_leave_tab(self):
        b = SimpleNamespace(items=[('checkbox', 0, 100, 20, False, 'accept', 'mit', True)],
                            hits=[(0, 100, 200, 60, 'accept', 'mit')], whole_only={('accept', 'mit')},
                            section={'top': 80, 'shown': 100, 'offset': 40, 'bottom': 400, 'items': 0, 'items_end': 1,
                                     'hits': 0, 'hits_end': 1})
        items, hits = card_kit_section.moved(b)
        self.assertEqual((hits, items[0][7], b.withheld), ([], False, set()))   # Scrolled partly away: muted, Tab may.
        # Withheld stops leave Tab (with chat_covers' integration, covered ones too: canvas_focus.uncovered): the
        # layout hands its hits and focus order to card_kit_fit.apply_overlays, which drops them there.
        self.assertIn('card_kit_fit.apply_overlays(self, plan, rect, region, hits, copy_rects',
                      (ADDON / 'card_kit.py').read_text(encoding='utf-8'))
        source = (ADDON / 'card_kit_fit.py').read_text(encoding='utf-8')
        self.assertIn('if stop not in plan.withheld]', source)

    def test_a_withheld_stop_leaves_tab_with_its_copy_number(self):
        """A withheld acceptance ahead of a control the card lists twice (Cancel in two rows): Tab skips it, and each
        stop keeps its own copy number (``Plan.focus_copies`` stays parallel to ``focus_order``), so Tab reaches the
        second Cancel as the second copy, its ring on that copy. Orchestrator review of the integrated gate, NIT 1."""
        from angelo_agent import card_kit
        from test_native_notice_cards import FakeView
        accept, cancel, done = ('accept', 'mit'), ('cancel', None), ('done', None)
        b = card_kit.Builder(FakeView(), 1.0, 600)
        b.buttons([('accept', 'mit', 'Accept', 'primary', True), ('cancel', None, 'Cancel', 'secondary', True)])
        b.buttons([('cancel', None, 'Cancel', 'secondary', True), ('done', None, 'Done', 'primary', True)])

        def moved():   # The acceptance taller than any window here (card_kit_section.moved): withheld.
            b.withheld = {accept}
            return b.items, b.hits
        b._moved = moved
        ui = b.ui
        plan = b.place(100, 700, False, (900, 900))
        self.assertEqual(plan.withheld, frozenset({accept}))
        self.assertEqual(plan.focus_order, [cancel, cancel, done])
        self.assertEqual(plan.focus_copies, [0, 1, 0])
        seen = []
        for _ in range(3):
            card_kit.tab_step(plan, ui)
            seen.append((ui.focus, ui.focus_k))
        self.assertEqual(seen, [(cancel, 0), (cancel, 1), (done, 0)])

    def test_the_hint_never_covers_a_licence_still_offered(self):
        # Review ce3a73892c5 MUST 1: the hint goes over the withheld group only, never a short group still offered.
        from angelo_agent import card_kit
        b = SimpleNamespace(items=[], hits=[(0, 100, 200, 300, 'accept', 'long'), (0, 60, 200, 30, 'accept', 'mit')],
                            whole_only={('accept', 'long'), ('accept', 'mit')}, s=1.0, inner=300,
                            lines=lambda text, width, size: [text],
                            section={'top': 80, 'shown': 100, 'offset': 0, 'bottom': 400, 'items': 0, 'items_end': 0,
                                     'hits': 0, 'hits_end': 2})
        b.section['offset'] = 0
        _items, hits = card_kit_section.moved(b)
        plan = card_kit.Plan(withheld=frozenset(b.withheld))
        card_kit_section.withheld_hint(b, plan, lambda x, top, w, h: (x, top, w, h))   # Card-relative, y down here.
        shapes = [op[1] for op in plan.ops if op[0] == 'shape']
        self.assertEqual(len(shapes), 1)
        x, top, w, h = shapes[0]
        self.assertGreaterEqual(top, 100)   # Inside the withheld group (100..): clear of the offered one (60..90).
        self.assertLessEqual(top + h, 180)

    def test_the_ghost_moves_above_a_hud_or_refuses(self):
        # Review 3910131d48d MUST 6: a drop just above an expanded HUD: the ghost goes above the pointer instead.
        licence = 'Angelo Library · CC BY 4.0 · 2.1 MB'
        hud = [(0.0, 0.0, 1000.0, 250.0)]   # The HUD's rectangle at the view's foot.
        shown = library_overlay_draw.draw_ghost(Paint(6.0), 300.0, 270.0, None, 'Crate', licence,
                                                (0.0, 0.0, 1000.0, 600.0), hud)
        self.assertIsNotNone(shown)
        self.assertTrue(disclosure_gate.clear_of(shown, hud))
        self.assertIsNone(library_overlay_draw.draw_ghost(Paint(6.0), 300.0, 270.0, None, 'Crate', licence,
                                                          (0.0, 0.0, 1000.0, 600.0), [(0.0, 0.0, 1000.0, 600.0)]))

    def test_a_footer_under_a_hud_withholds_its_add(self):
        state = {'selected': 'crate', 'resolution': {}, 'hits': [], 'covers': [(0.0, 0.0, 400.0, 30.0)]}
        library_overlay_draw._footer(Paint(5.0), state, (0.0, 0.0, 380.0, 52.0), LibraryDirectAddTests.Lib(), 1)
        self.assertIsNone(state['disclosed'])

    def test_a_licence_under_a_side_strip_is_withheld(self):
        # Review 3910131d48d MUST 3: a card straddling the free span (a sidebar over its right part) never offers a
        # licence group that runs under the strip; one wholly inside the span stays offered.
        # The layout's hits pass through card_kit_fit.apply_overlays, which leaves the withheld ones out.
        self.assertIn('card_kit_fit.apply_overlays(self, plan, rect, region, hits, copy_rects',
                      (ADDON / 'card_kit.py').read_text(encoding='utf-8'))
        source, sect = ((ADDON / name).read_text(encoding='utf-8')
                        for name in ('card_kit_fit.py', 'card_kit_section.py'))
        self.assertIn('not span[0] - 0.5 <= x0 + x <= x0 + x + w <= span[1] + 0.5', sect)   # withheld_hint
        self.assertIn('if (action, value) not in plan.withheld:', source)

    def test_review_r7_ghost_and_covers(self):
        # Review a2ced042bb9 MUST 3: a narrow view wraps the ghost's licence to its width (400 px at 2x).
        paint = Paint(6.0)
        paint.s = 2.0
        licence = 'Angelo Library · CC0 · 2.1 MB'
        self.assertIsNotNone(library_overlay_draw.draw_ghost(paint, 100.0, 400.0, None, 'Crate', licence,
                                                             (0.0, 0.0, 400.0, 800.0)))
        ghost = (ADDON / 'library_overlay_ghost.py').read_text(encoding='utf-8')
        self.assertIn('card_host._active', ghost)   # MUST 2: Angelo's card drawn in the view is a cover too.
        self.assertIn('if kind in OPAQUE', ghost)   # Only regions that hide what lies under them.
        self.assertIn('(area.session_uid, region.session_uid)', ghost)   # MUST 4: the proof's own region only.
        source = (ADDON / 'library_overlay.py').read_text(encoding='utf-8')
        self.assertIn('region != main_region(area)', source)
        card = (ADDON / 'card_kit_section.py').read_text(encoding='utf-8')   # withheld_hint decides it.
        self.assertIn('for x, top, w, h, a, v in b.hits if span', card)   # MUST 5: from every group's bounds.

    def test_review_r8_covers(self):
        from angelo_agent import library_overlay_ghost
        # MUST 1: an expanded Asset Shelf hides what lies under it; its tab strip's buttons paint too (r9 #3).
        self.assertIn('ASSET_SHELF', library_overlay_ghost.OPAQUE)
        self.assertIn('ASSET_SHELF_HEADER', library_overlay_ghost.OPAQUE)
        # MUST 4: a card over only the footer's Credits end leaves the licence's direct add.
        state = {'selected': 'crate', 'resolution': {}, 'hits': [], 'covers': [(330.0, 0.0, 100.0, 52.0)]}
        library_overlay_draw._footer(Paint(5.0), state, (0.0, 0.0, 380.0, 52.0), LibraryDirectAddTests.Lib(), 1)
        self.assertEqual(state['disclosed'][0], 'crate')
        # r9 MUST 4: a card over the blank right side of the text column, the short licence wholly clear of it.
        state = {'selected': 'crate', 'resolution': {}, 'hits': [], 'covers': [(250.0, 0.0, 120.0, 52.0)]}
        library_overlay_draw._footer(Paint(5.0), state, (0.0, 0.0, 380.0, 52.0), LibraryDirectAddTests.Lib(), 1)
        self.assertEqual(state['disclosed'][0], 'crate')
        # MUST 3: a card's new place (its first frame too) clears the proof of a panel it meets in its window.
        import sys
        from types import ModuleType
        panel = {'panel': (14.0, 14.0, 380.0, 500.0)}
        views = {1: {'disclosed': ('crate',), 'window': 1, 'rects': panel, 'region_x': 100, 'region_y': 50},
                 2: {'disclosed': ('crate',), 'window': 1, 'rects': panel, 'region_x': 900, 'region_y': 50},
                 3: {'disclosed': ('crate',), 'window': 2, 'rects': panel, 'region_x': 100, 'region_y': 50}}
        overlay = ModuleType('angelo_agent.library_overlay')
        overlay._views, overlay._drag = views, {}
        region = SimpleNamespace(x=100, y=50, session_uid=11)
        with patch.dict(sys.modules, {'angelo_agent.library_overlay': overlay}):
            import angelo_agent
            with patch.object(angelo_agent, 'library_overlay', overlay, create=True):
                library_overlay_ghost._card.clear()
                library_overlay_ghost.card_placed(1, ('state', 'card'), region, (300, 20, 200, 100))
                self.assertEqual([v['disclosed'] for v in views.values()], [None, ('crate',), ('crate',)])  # r10 #3
                views[1]['disclosed'] = ('crate',)
                library_overlay_ghost.card_placed(1, ('state', 'card'), region, (300, 20, 200, 100))
                self.assertEqual(views[1]['disclosed'], ('crate',))   # The same card where it was: nothing new.
                library_overlay_ghost.card_placed(1, ('state 2', 'card'), region, (300, 20, 200, 100))
                self.assertIsNone(views[1]['disclosed'])   # A card shown again at the same bounds (r10 #2).

    def test_the_drag_ghost_keeps_its_licence_inside_the_region(self):
        paint = Paint(6.0)
        licence = 'Angelo Library · CC BY 4.0 · 2.1 MB'
        self.assertTrue(library_overlay_draw.draw_ghost(paint, 980.0, 20.0, None, 'Crate', licence, (0.0, 0.0, 1000.0, 600.0)))
        self.assertIn(licence, paint.texts)
        self.assertFalse(library_overlay_draw.draw_ghost(Paint(6.0), 10.0, 300.0, None, 'Crate', None, (0.0, 0.0, 1000.0, 600.0)))
        tiny = Paint(6.0)
        # A view with no width left for text (a 150 px view now wraps it: review a2ced042bb9 MUST 3).
        self.assertFalse(library_overlay_draw.draw_ghost(tiny, 10.0, 300.0, None, 'Crate', licence, (0.0, 0.0, 8.0, 600.0)))

    def test_a_drop_adds_only_with_its_licence_on_the_ghost_here(self):
        source = (ADDON / 'library_overlay.py').read_text(encoding='utf-8')
        flat = ' '.join(source.split())   # Whitespace-insensitive: the predicate may wrap.
        self.assertIn('disclosed != (item["id"], area.session_uid, region.session_uid, started)', flat)
        ghost = (ADDON / 'library_overlay_ghost.py').read_text(encoding='utf-8')
        self.assertIn('state.get("covers", ())', ghost)   # Clear of a HUD or sidebar drawn over the view.
        self.assertIn('view_overlap.over(area, region)', ghost)   # The cover list (library_overlay_ghost.covers).
        self.assertEqual(source.count('library_overlay_ghost.draw('), 2)   # Also where the panel has no room.
        self.assertIn('state.update(hits=[], window=window.session_uid, disclosed=None,', source)   # Each pass anew.


class PanelBlockerTests(unittest.TestCase):
    """Orchestrator ruling on Codex 34086d5bd1e: an Angelo card in the same window, or the Asset Shelf's body or tab
    strip, over the library panel withholds Fab's footer actions and the Library's direct add, and says what to move."""
    def scene(self, card_rect, mirror=None, shelf=(), window_ptr=1):
        import sys
        from types import ModuleType
        import angelo_agent
        from angelo_agent import view_overlap
        region = SimpleNamespace(type='WINDOW', x=100, y=50, session_uid=11)
        area = SimpleNamespace(regions=[region], session_uid=7)
        window = SimpleNamespace(session_uid=1, screen=SimpleNamespace(areas=[area]))
        host = ModuleType('angelo_agent.card_host')   # card_host's state only: the module itself needs bpy.
        host._active = card_rect and SimpleNamespace(plan=SimpleNamespace(card=card_rect), window=window_ptr, area=7)
        return window, area, region, [patch.dict(sys.modules, {'angelo_agent.card_host': host}),
                                      patch.object(angelo_agent, 'card_host', host, create=True),
                                      patch.object(view_overlap, 'over', lambda a, r: list(shelf))]

    def blocked(self, card_rect, panel=(14.0, 14.0, 380.0, 500.0), mirror=None, shelf=(), window_ptr=1):
        from angelo_agent import library_overlay_ghost
        window, area, region, patches = self.scene(card_rect, mirror, shelf, window_ptr)
        with patches[0], patches[1], patches[2]:
            return library_overlay_ghost.blocker(window, area, region, panel, mirror)

    def test_the_drag_ghost_keeps_clear_of_a_card_in_its_view(self):
        from angelo_agent import library_overlay_ghost
        _window, area, region, patches = self.scene((300.0, 20.0, 200.0, 100.0))
        with patches[0], patches[1], patches[2]:
            self.assertEqual(library_overlay_ghost.card_rect(area, region), (300.0, 20.0, 200.0, 100.0))
            self.assertIsNone(library_overlay_ghost.card_rect(SimpleNamespace(regions=[region], session_uid=8),
                                                              region))   # Another view: not its card.

    def test_a_card_over_the_panel_withholds_and_says_so(self):
        self.assertEqual(self.blocked((300.0, 20.0, 200.0, 100.0)),
                         'Move or close the card over this panel to add this asset.')

    def test_a_card_clear_of_the_panel_withholds_nothing(self):
        self.assertIsNone(self.blocked((600.0, 20.0, 200.0, 100.0)))
        self.assertIsNone(self.blocked((300.0, 20.0, 200.0, 100.0), window_ptr=2))   # Another window's card.
        self.assertIsNone(self.blocked(None))

    def test_right_to_left_both_ways(self):
        # Mirrored about 800: the panel (layout 14..394) is on screen at 406..786 of its region.
        self.assertIsNone(self.blocked((50.0, 20.0, 200.0, 100.0), mirror=800.0))   # Left: clear of the panel.
        self.assertEqual(self.blocked((600.0, 20.0, 150.0, 100.0), mirror=800.0),
                         'Move or close the card over this panel to add this asset.')   # Right: over it.

    def test_the_asset_shelf_over_the_panel(self):
        self.assertEqual(self.blocked(None, shelf=[('ASSET_SHELF', (0, 0, 800, 120))]),
                         'Collapse the Asset Shelf to add this asset.')
        self.assertIsNone(self.blocked(None, shelf=[('ASSET_SHELF', (0, 0, 800, 10))]))   # Below the panel.

    def test_blocked_withholds_both_adds_and_shows_the_line(self):
        # Fab: Add withheld, the line drawn in its footer.
        import test_native_fab_notice_width as width
        current = width.view('acquire')
        paint = width.Paint(5.0)
        state = {'hits': [], 'fab_requested_item': width.ITEM, 'fab_scroll': 0,
                 'blocked': 'Move or close the card over this panel to add this asset.'}
        from angelo_agent import fab_overlay
        fab_overlay._details(paint, state, {'footer': (0.0, 0.0, 380.0, 52.0), 'grid': (12.0, 52.0, 356.0, 600)},
                             current)
        self.assertEqual([r for r, a, _v in state['hits'] if a == 'fab_add_scene'], [])
        self.assertIn('Move or close the card', ' '.join(t[0] for t in paint.texts))
        # Library: no direct add, the line in the title's row.
        lib = {'selected': 'crate', 'resolution': {}, 'hits': [], 'blocked': 'Collapse the Asset Shelf to add this asset.'}
        painted = Paint(5.0)
        library_overlay_draw._footer(painted, lib, (0.0, 0.0, 380.0, 52.0), LibraryDirectAddTests.Lib(), 1)
        self.assertIsNone(lib['disclosed'])
        self.assertIn('Collapse the Asset Shelf to add this asset.', painted.texts)

    def test_review_r10_docked_strips_and_drawn_widths(self):
        from angelo_agent import library_overlay_ghost, view_overlap
        region = SimpleNamespace(type='WINDOW', x=0, y=0, width=800, height=600)
        strips = [('HEADER', (0, 0, 800, 26)), ('TOOL_HEADER', (0, 574, 800, 26)), ('FOOTER', (0, 26, 800, 20))]
        with patch.object(view_overlap, 'over', lambda a, r: list(strips)):
            self.assertEqual(library_overlay_ghost.shelf_top(None, region), 46)   # #1: bottom header, footer.
            self.assertEqual(library_overlay_ghost.covers(None, region, None), [(0, 0, 800, 26), (0, 26, 800, 20)])
        # #4: a cover over blank room beside the drawn text hides none of it.
        paint = Paint(6.0)
        self.assertIsNotNone(library_overlay_draw.draw_ghost(paint, 100.0, 400.0, None, 'Crate', 'CC0',
                                                             (0.0, 0.0, 800.0, 600.0), [(300.0, 0.0, 100.0, 600.0)]))
        state = {'selected': 'crate', 'resolution': {}, 'hits': [], 'progress': (0.5, 'Downloading'),
                 'covers': [(250.0, 0.0, 120.0, 52.0)]}
        library_overlay_draw._footer(Paint(5.0), state, (0.0, 0.0, 380.0, 52.0), LibraryDirectAddTests.Lib(), 1,
                                     status=(0.5, 'Downloading'))
        self.assertEqual(state['disclosed'][0], 'crate')   # A download's track is not the licence.

    def test_review_r10_fab_rows_as_drawn(self):
        import test_native_fab_notice_width as width
        from angelo_agent import fab_overlay
        current = width.view('acquire')
        for covers, offered in (([(330.0, 52.0, 50.0, 548.0)], True), ([(12.0, 52.0, 50.0, 548.0)], False)):
            state = {'hits': [], 'fab_requested_item': width.ITEM, 'fab_scroll': 0, 'covers': covers}
            fab_overlay._details(width.Paint(5.0), state, {'footer': (0.0, 0.0, 380.0, 52.0),
                                                           'grid': (12.0, 52.0, 356.0, 600)}, current)
            self.assertEqual(bool([r for r, a, _v in state['hits'] if a == 'fab_add_scene']), offered, covers)


if __name__ == '__main__':
    unittest.main()
