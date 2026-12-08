# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's footer never offers an action whose note it could not draw whole (2.2.0 audit of F5final16).

Add to scene on an asset not yet in the person's Fab library also adds it there, accepting its license; at the
library's 380 px width the German, Dutch and Russian notes did not fit the two rows the footer allowed, were dropped,
and Add to scene stayed enabled. Here a wide stand-in font makes every note need several rows: the note must be drawn
whole (each row fitting its room, clear of the button) whenever the action is offered, and where it cannot be, the
action is not offered and the panel asks to be enlarged. test_blender_fab_notice_width.py checks the same with the
shipped font and catalogues in every shipped language.
"""

import suite_isolation  # noqa: F401
import team_library_fixtures  # noqa: F401  Puts the add-on on the path.
import unittest

from angelo_agent import fab_overlay, fab_overlay_footer as footer, fab_ui

ITEM = 'fab:00000000-0000-4000-8000-0000000000aa'
ACCEPT = 'Also adds it to your Fab library, accepting {license}.'
BUY = 'This asset is paid. Buy it on Fab, then add it here.'
ENLARGE = 'Enlarge the library to review this version.'


class Paint:
    """A wide stand-in font (``per`` px a character): longer than any shipped language's English source."""
    s = 1.0

    def __init__(self, per=9.0):
        self.per, self.texts = per, []

    def measure(self, text, size=11):
        return self.per * len(text)

    def text(self, value, x, y, size, color=None, width=None):
        self.texts.append((value, x, y, width))

    def shape(self, *args):
        pass

    picture = shape


def view(case, license='Fab Standard'):
    common = {'status': 'connected', 'lookup_status': 'ready', 'generation': 'a' * 32, 'request_id': 7}
    if case == 'buy':
        return dict(common, reason_code='PURCHASE_REQUIRED', selected_item=None, selected_item_id=None, variants=[],
                    items=[{'id': ITEM, 'title': 'Paid', 'price': '$12.99', 'paid': True, 'thumb': None}])
    variants = [{'id': 'v%d' % i, 'label': 'crate_%d' % i, 'format': 'glb', 'supported': True,
                 'size_bytes': 4_200_000 + i, 'maximum_bytes': 4_200_000 + i} for i in range(4)]
    item = {'id': ITEM, 'title': 'Crate', 'author': 'QA', 'license': license, 'access': 'acquisition_required',
            'import_ready': False}
    return dict(common, reason_code='ACQUISITION_REQUIRED', selected_item=item, selected_item_id=ITEM,
                selected_variant_id=None, variants=variants, items=[])


def draw(current, height, width=380.0, per=9.0):
    paint = Paint(per)
    state = {'hits': [], 'fab_requested_item': ITEM, 'fab_scroll': 0}
    rects = {'footer': (0.0, 0.0, width, 52.0), 'grid': (12.0, 52.0, width - 24.0, height)}
    fab_overlay._details(paint, state, rects, current)
    adds = [rect for rect, action, _value in state['hits'] if action == 'fab_add_scene']
    return paint, adds


def note_rows(paint, note):
    """The drawn rows that together are ``note`` (consecutive, in order), else None."""
    texts = [t for t in paint.texts]
    for start in range(len(texts)):
        joined = ''
        for end in range(start, len(texts)):
            joined = (joined + ' ' + texts[end][0]).strip()
            if joined == note:
                return texts[start:end + 1]
            if not note.startswith(joined):
                break
    return None


class NoteWidthTests(unittest.TestCase):
    def assert_whole_or_withheld(self, current, note, height, width=380.0, per=9.0):
        paint, adds = draw(current, height, width, per)
        rows = note_rows(paint, note)
        if adds:
            self.assertIsNotNone(rows, 'offered without its whole note: %r' % [t[0] for t in paint.texts])
            for value, x, _y, room in rows:
                self.assertLessEqual(paint.measure(value), room + 0.5, value)
                self.assertLessEqual(x + paint.measure(value), adds[0][0] + 0.5, 'under the button: %r' % value)
        return bool(adds), rows, paint

    def test_a_note_longer_than_two_rows_is_drawn_whole_and_the_action_offered(self):
        for license, name in (('Fab Standard', 'the Fab Standard License'), ('CC-BY-4.0', 'the CC BY 4.0 license')):
            with self.subTest(license=license):
                offered, rows, _paint = self.assert_whole_or_withheld(view('acquire', license),
                                                                      ACCEPT.format(license=name), 600)
                self.assertTrue(offered)
                self.assertGreater(len(rows), 2)   # More than the two rows the footer allowed before.
        offered, rows, _paint = self.assert_whole_or_withheld(view('buy'), BUY, 600)
        self.assertTrue(offered)
        self.assertGreater(len(rows), 2)

    def test_whenever_offered_its_note_is_whole_at_any_size(self):
        note = ACCEPT.format(license='the Fab Standard License')
        for per in (5.0, 9.0, 14.0, 30.0):
            for height in range(40, 700, 23):
                with self.subTest(per=per, height=height):
                    self.assert_whole_or_withheld(view('acquire'), note, height, per=per)
                    self.assert_whole_or_withheld(view('buy'), BUY, height, per=per)

    def test_a_note_that_cannot_fit_withholds_the_action_and_asks_for_room(self):
        note = ACCEPT.format(license='the Fab Standard License')
        for current, text in ((view('acquire'), note), (view('buy'), BUY)):
            with self.subTest(case=current['reason_code']):
                offered, _rows, paint = self.assert_whole_or_withheld(current, text, 60)   # Its rows need more room.
                self.assertFalse(offered)
                self.assertIn(ENLARGE, ' '.join(t[0] for t in paint.texts))
        paint = Paint(60.0)   # A glyph wider than the room beside the button: no layout, never a clipped row.
        rows, _height, _width = footer.layout(paint, (0.0, 0.0, 380.0, 52.0), note, 'Add to scene')
        self.assertIsNone(rows)

    def test_rows_never_elide(self):
        paint = Paint(9.0)
        rows = footer.note_rows(paint, BUY, 120.0)
        self.assertEqual(' '.join(rows), BUY)
        self.assertTrue(all(paint.measure(row) <= 120.0 for row in rows))
        self.assertIsNone(footer.note_rows(paint, BUY, 5.0))

    def test_the_notes_keep_their_translated_msgids(self):
        self.assertEqual(fab_overlay.BUY_NOTE, fab_ui.REASONS['PURCHASE_REQUIRED'])
        self.assertEqual(footer.ENLARGE, ENLARGE)


    def test_add_needs_its_version_drawn_whole(self):
        # Reviews c20323b5aa7 MUST 7 and 3910131d48d MUST 8: a long version name, elided in its row, is shown whole
        # in the footer's review (wrapped) before Add is offered; where even that cannot fit, Add is withheld.
        current = view('acquire')
        for row in current['variants']:
            row['label'] = 'crate_' + 'x' * 60 + row['id']   # Only its end tells the versions apart.
        paint, adds = draw(current, 600, per=6.0)
        self.assertTrue(adds)
        shown = ''.join(t[0] for t in paint.texts)
        self.assertIn('crate_' + 'x' * 60 + 'v0', shown)   # Whole across the review's rows.
        paint, adds = draw(current, 600, per=60.0)
        self.assertEqual(adds, [])

    def test_an_added_outcome_never_hides_the_unstated_bound(self):
        # Review e2ccbef71c4 MUST 1: a repeat add of an owned listing whose size Fab does not state.
        import time
        current = view('acquire')
        current.update(reason_code=None)
        current['selected_item'] = dict(current['selected_item'], access='owned', import_ready=True)
        for row in current['variants']:
            row['size_bytes'] = None
        paint = Paint(4.0)
        state = {'hits': [], 'fab_requested_item': ITEM, 'fab_scroll': 0, 'notice': ('Added Crate', time.monotonic())}
        fab_overlay._details(paint, state, {'footer': (0.0, 0.0, 380.0, 52.0), 'grid': (12.0, 52.0, 356.0, 600)},
                             current)
        adds = [rect for rect, action, _value in state['hits'] if action == 'fab_add_scene']
        self.assertTrue(adds)
        self.assertIn('at most', ' '.join(t[0] for t in paint.texts))

    def test_a_publisher_drawn_elided_withholds_the_acquisition(self):
        # Review ce3a73892c5 MUST 4: the CC BY credit (the publisher) must be read whole before it is accepted.
        current = view('acquire', 'CC-BY-4.0')
        current['selected_item'] = dict(current['selected_item'], author='A' * 160)   # Three rows at 380 px: not shown whole.
        paint, adds = draw(current, 600, per=5.0)
        self.assertEqual(adds, [])
        self.assertIn(ENLARGE, ' '.join(t[0] for t in paint.texts))
        current['selected_item'] = dict(current['selected_item'], author='A long publisher name ' * 2)
        self.assertTrue(draw(current, 600, per=5.0)[1])   # Wrapped whole on two rows: offered.

    def test_review_facts_under_a_card_withhold_add(self):
        # Review cdf40b7dbfb MUST 2: a card over the publisher (the footer clear) withholds Add.
        current = view('acquire', 'CC-BY-4.0')
        current['selected_item'] = dict(current['selected_item'], author='QA Studio')
        paint = Paint(5.0)
        state = {'hits': [], 'fab_requested_item': ITEM, 'fab_scroll': 0, 'covers': [(12.0, 560.0, 356.0, 40.0)]}
        fab_overlay._details(paint, state, {'footer': (0.0, 0.0, 380.0, 52.0), 'grid': (12.0, 52.0, 356.0, 600)},
                             current)
        self.assertEqual([r for r, a, _v in state['hits'] if a == 'fab_add_scene'], [])
        state.update(hits=[], covers=[])
        fab_overlay._details(Paint(5.0), state, {'footer': (0.0, 0.0, 380.0, 52.0), 'grid': (12.0, 52.0, 356.0, 600)},
                             current)
        self.assertTrue([r for r, a, _v in state['hits'] if a == 'fab_add_scene'])

    def test_a_publisher_with_a_joiner_is_kept(self):
        # Review cdf40b7dbfb MUST 5: ZWNJ/ZWJ shape names in joining scripts; dropped, Add compared it as missing.
        from pathlib import Path
        from angelo_agent import fab_host_state
        self.assertTrue(all(c.isprintable() or c in '\u200c\u200d' for c in 'Studio\u200cName'))
        source = Path(fab_host_state.__file__).read_text(encoding='utf-8')
        self.assertIn("JOINERS = '\\u200b\\u200c\\u200d'", source)

    def test_a_publisher_angelo_cannot_show_refuses_with_its_reason(self):
        # Orchestrator ruling (r8 #5): never a silent no-op; Add refuses with a reason the panel shows.
        from angelo_agent import fab_host_state
        result = {'item': {'id': 'fab:00000000-0000-4000-8000-0000000000aa', 'title': 'Crate', 'license': 'Fab Standard',
                           'author': 'Studio\x07', 'access': 'owned',
                           'variants': [{'id': 'v0', 'label': 'crate', 'format': 'glb', 'bytes': 1000}]},
                  'entitlement': 'download_available', 'download_permission': 'available', 'import_ready': True}
        selected, _choices, reason = fab_host_state.lookup(result)
        self.assertEqual((reason, selected['import_ready']), ('METADATA_UNAVAILABLE', False))
        self.assertIn('METADATA_UNAVAILABLE', fab_ui.REASONS)
        result['item']['author'] = 'Studio\u200dName'   # A joiner: shown and kept.
        selected, _choices, reason = fab_host_state.lookup(result)
        self.assertEqual((reason, selected['author']), (None, 'Studio\u200dName'))
        for invisible in ('\u200b\u200d', '\u200c', '\u034f', '   '):   # Nothing that draws (Codex r10 #5).
            result['item']['author'] = invisible
            selected, _choices, reason = fab_host_state.lookup(result)
            self.assertEqual((reason, 'author' in selected), ('METADATA_UNAVAILABLE', False), repr(invisible))

    def test_an_unstated_size_shows_its_bound_with_the_note(self):
        current = view('acquire')
        for row in current['variants']:
            row['size_bytes'] = None
        paint, adds = draw(current, 600, per=4.0)
        self.assertTrue(adds)
        self.assertIn('at most', ' '.join(t[0] for t in paint.texts))


class GenerateConfirmationTests(unittest.TestCase):
    """The same rule in Studio's Generate confirmations: the price the person confirms is wrapped whole
    (``ui_kit.paragraph`` or ``dialog_disclosure.Dialog``), never one native label that Blender clips at the dialog's
    width (the video dialog's was)."""
    def test_every_confirmation_wraps_its_price(self):
        import ast
        from pathlib import Path
        source = (Path(fab_overlay.__file__).parent / 'studio_ops.py').read_text(encoding='utf-8')
        prices = []
        for function in (node for node in ast.walk(ast.parse(source)) if isinstance(node, ast.FunctionDef)):
            prices += [(function, node) for node in ast.walk(function) if isinstance(node, ast.Call)
                       and any(isinstance(arg, ast.Subscript) and getattr(arg.slice, 'value', None) == 'price_line'
                               for arg in list(node.args) + [k.value for k in node.keywords])]
        self.assertEqual(len(prices), 2)   # The 3D and the video confirmation.
        for function, call in prices:   # ui_kit.paragraph, or the dialog_disclosure.Dialog this function draws.
            receiver = getattr(getattr(call.func, 'value', None), 'id', None)
            # media_disclosure.confirmation builds the opening sentences (the price among them) that this function adds
            # to its Dialog one by one.
            built = (getattr(call.func, 'attr', None) == 'confirmation' and receiver == 'media_disclosure'
                     and "dialog.add(text, icon)" in ast.unparse(function))
            self.assertTrue(getattr(call.func, 'id', None) == 'paragraph' or built
                            or (getattr(call.func, 'attr', None) == 'add' and receiver == 'dialog'), ast.unparse(call))
            if receiver in ('dialog', 'media_disclosure'):
                self.assertIn("dialog = dialog_disclosure.Dialog(", ast.unparse(function))
                self.assertIn("dialog.draw(", ast.unparse(function))

if __name__ == '__main__':
    unittest.main()
