# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every listing the Download dialog reader admits also converts, reaches the Library's version list, and every version
in that list can be seen; Add to scene adds only the version the person saw.

QA 12-02 (Linux, a scanned rock): the reader admitted the dialog's 20 rows (FBX plus converted GLB/GLTF/USD at several
qualities), then the conversion refused anything over 16 files and the Library said Fab couldn't finish. The reader's
row bound and the catalog's variant bound are now one number. Review 96230c5f71d: a short list scrolled by 48 px over
34 px rows could skip a version, and Add to scene could add a version no row had shown. Synthetic names and identifiers.
"""
import suite_isolation  # noqa: F401
import re
import team_library_fixtures  # noqa: F401  Puts the add-on on the path.
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from angelo_agent import (fab_browser_listing_page as page, fab_browser_selected_control as control, fab_host_state,
                          fab_overlay, fab_provider, fab_ui)
from angelo_agent.fab_browser_listing_owner import listing_from_page
from angelo_agent.fab_browser_transport import BrowserTransport
from angelo_agent.fab_catalog import MAX_VARIANTS

ID = '12345678-1234-1234-1234-123456789abc'
GROUPS = (('FBX', 'fbx', 'zip'), ('Converted Files', 'glb', 'glb'), ('Converted Files', 'gltf', 'zip'),
          ('Converted Files', 'usdz', 'usdz'))
QUALITY = {'low': ('Low quality', 'This product is of _low. quality'),
           'high': ('High quality', 'This product is of _high. quality')}


def rows(count):
    """``count`` rows; the last has no quality label, as a plain per-format row of Fab's dialog."""
    out = []
    for ordinal in range(count):
        group, badge, ext = GROUPS[ordinal % 4]
        quality = None if ordinal == count - 1 else ('low', 'high')[(ordinal // 4) % 2]
        label, aria = QUALITY[quality] if quality else (None, None)
        out.append({'ordinal': ordinal, 'filename': 'rock_%d_%s.%s' % (ordinal, quality or 'any', ext), 'group': group,
                    'format': badge, 'quality_label': label, 'quality_aria': aria, 'display_size': '4.10 MB',
                    'button_type': 'button', 'button_aria': 'Download %s asset' % group, 'button_disabled': False})
    return out


def observed(count):
    return {'state': 'observed', 'listing_id': ID, 'title': 'Synthetic Scanned Rock', 'author': 'Synthetic Studio',
            'license_label': 'Standard License', 'library_state_label': 'Saved in My Library', 'rows': rows(count)}


class Transport:
    """Session.lookup's transport, answering with what BrowserTransport.lookup returns for an observed listing."""
    def __init__(self, count):
        self.listing = listing_from_page(page.parse_listing_observation(observed(count), expected_listing_id=ID))

    def lookup(self, identity, stop, show=False):
        return dict(item=BrowserTransport._metadata(self.listing.item()), download_permission='available',
                    entitlement='download_available')


def looked_up(count):
    with tempfile.TemporaryDirectory() as root:
        result = fab_provider.Session(root, 'account-a', Transport(count)).lookup('fab:' + ID)
    return fab_host_state.lookup(result)


class VariantCapTests(unittest.TestCase):
    def test_the_reader_the_click_and_the_catalog_share_one_bound(self):
        self.assertEqual(page.MAX_ROWS, MAX_VARIANTS)
        script = page.OBSERVE_LISTING_JS   # The page scripts spell the bound as a number; it must be the same one.
        self.assertEqual(re.findall(r'Math\.min\((\d+),rows\)', script), [str(MAX_VARIANTS)])
        self.assertEqual(re.findall(r'lis\.length>(\d+)\)throw', script), [str(MAX_VARIANTS)])
        self.assertEqual(re.findall(r'lis\.length>(\d+)\)return', control._CLICK), [str(MAX_VARIANTS)])

    def test_a_listing_of_every_admitted_size_reaches_the_version_list_through_the_session(self):
        for count in (1, 16, 17, 20, MAX_VARIANTS):
            with self.subTest(count=count):
                selected, choices, reason = looked_up(count)
                self.assertIsNone(reason)
                self.assertEqual(len(choices), count)
                self.assertEqual(len({c['id'] for c in choices}), count)
                self.assertEqual(len(fab_ui.variants({'variants': choices})), count)
                # The Session shows each observed file name; the quality-less row keeps its own name and its place
                # among its format's rows (GLB first, then the format table's order, then the listing's order).
                plain = [c for c in choices if c['label'].startswith('rock_%d_any' % (count - 1))]
                self.assertEqual(len(plain), 1)
                ranks = [fab_host_state.RANK[c['format']] for c in choices]
                self.assertEqual(ranks, sorted(ranks))

    def test_more_rows_than_the_reader_admits_are_still_refused(self):
        with self.assertRaises(page.ListingObservationUnavailable):
            page.parse_listing_observation(observed(MAX_VARIANTS + 1), expected_listing_id=ID)


class Views:
    def view(self, count=MAX_VARIANTS, chosen=None, reason=None, ready=True):
        selected, choices, _reason = looked_up(count)
        selected = dict(selected, import_ready=ready, access='owned' if ready else 'unverified')
        return {'status': 'connected', 'selected_item': selected, 'selected_item_id': selected['id'],
                'variants': choices, 'selected_variant_id': chosen, 'lookup_status': 'ready',
                'reason_code': reason, 'import_ready': ready, 'generation': 'a' * 32, 'request_id': 7}


class Place(SimpleNamespace):
    """A window, area or region as ``fab_ui`` keeps it: by pointer, resolved again on every tick (``_live_place``)."""
    def as_pointer(self):
        return id(self)


class VersionListTests(Views, unittest.TestCase):
    """Review 96230c5f71d MUST 1 and 2."""
    def setUp(self):
        # The add began in a window, area and region still open (its closing is test_native_fab_add_again's).
        self.places = (Place(scene=None), Place(), Place())
        live = {place.as_pointer(): place for place in self.places}
        resolved = patch.object(fab_ui, '_live_place', lambda *pointers: tuple(live[pointer] for pointer in pointers))
        resolved.start()
        self.addCleanup(resolved.stop)

    def click(self, view, wanted):
        window, area, region = (place.as_pointer() for place in self.places)
        return dict(item=view["selected_item_id"], window=window, area=area, region=region, wanted=wanted,
                    armed=False, facts=fab_ui._facts(fab_ui.selected(view)), scene=None, request=view["request_id"])

    def test_every_version_comes_into_view_one_row_at_a_time(self):
        state = {'fab_scroll': 0.0}
        for _ in range(3):
            fab_overlay.scroll_versions(state, 48.0, True, 1.0)   # A wheel notch is one row, whatever its pixels.
        self.assertEqual(state['fab_scroll'], 3)
        fab_overlay.scroll_versions(state, -48.0, True, 2.0)
        self.assertEqual(state['fab_scroll'], 2)
        for _ in range(4):
            fab_overlay.scroll_versions(state, 10.0, False, 1.0)   # A pan moves a row per row height panned.
        self.assertEqual(state['fab_scroll'], 3)
        for _ in range(40):
            fab_overlay.scroll_versions(state, -48.0, True, 1.0)
        self.assertEqual(state['fab_scroll'], 0)

    def test_add_to_scene_adds_the_version_it_named(self):
        view = self.view()
        first = fab_ui.will_add(view)
        self.assertEqual(first['id'], [r for r in view['variants'] if fab_ui.can_select(view, r)][0]['id'])
        for wanted, expect_select in ((first['id'], True), (view['variants'][-1]['id'], False)):
            with self.subTest(wanted=wanted), patch.object(fab_ui, 'snapshot', return_value=view), \
                    patch.object(fab_ui, 'select', return_value=True) as select:
                fab_ui._AUTO[:] = [self.click(view, wanted)]
                try:
                    fab_ui._carry_add(view)
                    self.assertEqual(select.called, expect_select)
                    self.assertEqual(bool(fab_ui._AUTO), expect_select)   # Another version: the person chooses again.
                finally:
                    fab_ui._AUTO.clear()

    def test_the_add_uses_exactly_the_version_it_named(self):
        view = self.view()
        first = fab_ui.will_add(view)['id']
        view['selected_variant_id'] = first
        with patch.object(fab_ui, 'snapshot', return_value=view), \
                patch.object(fab_ui, 'use', return_value=True) as use:
            fab_ui._AUTO[:] = [self.click(view, first)]
            try:
                fab_ui._carry_add(view)
            finally:
                fab_ui._AUTO.clear()
        self.assertEqual(use.call_args.args[3][3], first)

    def test_not_in_the_library_yet_it_names_the_version_the_add_will_choose(self):
        view = self.view(reason='ACQUISITION_REQUIRED', ready=False)
        self.assertFalse(any(fab_ui.can_select(view, r) for r in view['variants']))
        owned = self.view()
        self.assertEqual(fab_ui.will_add(view)['id'], fab_ui.will_add(owned)['id'])


class Paint:
    s = 1.0

    def measure(self, text, size=11):
        return 6.0 * len(text)

    def text(self, *args):
        pass

    shape = picture = text


class RenderedPanelTests(Views, unittest.TestCase):
    """The drawn panel: Add to scene is a click target only in a pass that drew its version's row (review dce148de1c1)."""
    def draw(self, view, height, scroll=0):
        """(Add to scene click values, the version ids of every row drawn, enabled or not)."""
        state, drawn = {'hits': [], 'fab_requested_item': view['selected_item_id'], 'fab_scroll': scroll}, []
        original = fab_overlay.button

        def button(paint, state, rect, label, action, value=None, **options):
            if action == 'fab_select':
                drawn.append(value[3])
            return original(paint, state, rect, label, action, value, **options)
        with patch.object(fab_overlay, 'button', button):
            fab_overlay._details(Paint(), state, {'grid': (0, 0, 470, height), 'footer': (0, 0, 470, 52)}, view)
        return [value for _rect, action, value in state['hits'] if action == 'fab_add_scene'], drawn

    def test_add_to_scene_is_offered_only_when_its_version_is_drawn(self):
        for reason, ready in ((None, True), ('ACQUISITION_REQUIRED', False)):
            view = self.view(reason=reason, ready=ready)
            wanted = fab_ui.will_add(view)['id']
            for height in range(100, 1000, 7):
                for scroll in (0, 5, 30):
                    with self.subTest(reason=reason, height=height, scroll=scroll):
                        adds, drawn = self.draw(view, height, scroll)
                        self.assertEqual([add[3] for add in adds], [wanted] if wanted in drawn else [])

    def test_a_shorter_panel_takes_the_offer_back_at_once(self):
        view = self.view()
        self.assertTrue(self.draw(view, 800)[0])
        self.assertEqual(self.draw(view, 150), ([], []))


class BuyOnFabTests(Views, unittest.TestCase):
    """Review a0f829b9ab7: nothing is added by itself after a purchase; Add to scene always names the version drawn."""
    def tearDown(self):
        fab_ui._AUTO.clear()
        fab_ui._PAYING.clear()

    def test_buy_opens_fab_and_adds_nothing_by_itself(self):
        view = self.view(reason='PURCHASE_REQUIRED', ready=False)
        item_id = view['selected_item_id']
        with patch.object(fab_ui, 'snapshot', return_value=view), patch.object(fab_ui, 'lookup', return_value=True):
            self.assertTrue(fab_ui.add_to_scene(None, 'area', 'region', fab_ui.ticket(view, item_id)))
        self.assertEqual((fab_ui._AUTO, fab_ui._PAYING), ([], {item_id}))
        loading = dict(view, lookup_status='loading')
        with patch.object(fab_ui, 'snapshot', return_value=loading):
            self.assertEqual(fab_ui.working(loading), 'This asset is paid. Buy it on Fab, then add it here.')
            fab_ui.resume_pending()
        self.assertEqual(fab_ui._PAYING, {item_id})   # Still buying.
        bought = self.view()
        with patch.object(fab_ui, 'snapshot', return_value=bought):
            fab_ui.resume_pending()
        self.assertEqual((fab_ui._AUTO, fab_ui._PAYING), ([], set()))   # Its details show; the person adds it.

    def test_add_to_scene_without_a_named_version_is_refused(self):
        view = self.view()
        with patch.object(fab_ui, 'snapshot', return_value=view), patch.object(fab_ui, 'lookup', return_value=True):
            self.assertFalse(fab_ui.add_to_scene(None, 'area', 'region', fab_ui.ticket(view, view['selected_item_id'])))
        self.assertEqual(fab_ui._AUTO, [])

    def test_the_buy_note_and_wait_reuse_the_translated_purchase_reason(self):
        self.assertEqual(fab_overlay.BUY_NOTE, fab_ui.REASONS['PURCHASE_REQUIRED'])
        self.assertEqual(fab_overlay.PAYING, fab_ui.REASONS['PURCHASE_REQUIRED'])


class PurchaseIntentTests(unittest.TestCase):
    """Review 095d1dd58de MUST: Buy on Fab never adds the listing to the person's Fab library; only Add to scene, whose
    note says so, does."""
    def lookup(self, show, first, then):
        from types import SimpleNamespace
        from angelo_agent import fab_browser_background as background, fab_browser_transport as transport
        from angelo_agent.fab_catalog import FabError
        t = transport.BrowserTransport.__new__(transport.BrowserTransport)
        t._owner = SimpleNamespace(_evaluate=lambda *a: None)
        reads = [first, then, then]

        def listing(identity, stop):
            entitlement = reads.pop(0)
            if entitlement == 'purchase_required':
                raise FabError('PURCHASE_REQUIRED')
            return SimpleNamespace(entitlement=entitlement, download_permission='available'), Listed(id=identity)
        t._listing, t._metadata = listing, staticmethod(lambda item: item)
        with patch.object(background, 'place', return_value=True), patch.object(background, 'restore_layout'), \
                patch('angelo_agent.fab_browser_library_add.wait_bought', return_value=True), \
                patch('angelo_agent.fab_browser_library_add.add_to_library', return_value=True) as added, \
                patch('angelo_agent.fab_browser_library_add.wait_saved', return_value=True):
            try:
                result = t.lookup(ID, SimpleNamespace(is_set=lambda: False), show=show)
            except FabError as error:
                result = error.code
        return result, added.called

    def test_buy_reads_it_again_and_never_adds_it_to_the_library(self):
        for after in ('acquisition_required', 'download_available'):
            with self.subTest(after=after):
                result, added = self.lookup('buy', 'purchase_required', after)
                self.assertEqual((result['entitlement'], added), (after, False))
        result, added = self.lookup('buy', 'acquisition_required', 'download_available')   # Free by the time it opened.
        self.assertEqual((result['entitlement'], added), ('acquisition_required', False))

    def test_only_add_to_scene_adds_it_and_never_waits_on_a_purchase(self):
        reviewed = ('add', Listed.license, Listed.title, Listed.author, 'v1')   # What Add to scene's note showed.
        self.assertEqual(self.lookup(reviewed, 'acquisition_required', 'download_available'),
                         ({'item': {'id': ID}, 'download_permission': 'available',
                           'entitlement': 'download_available'}, True))
        self.assertEqual(self.lookup(reviewed, 'purchase_required', 'download_available'), ('PURCHASE_REQUIRED', False))

    def test_the_add_accepts_only_the_license_the_person_reviewed(self):
        # Review f4481aef0f6 MUST 2: a license changed between the note and the read is shown again, never accepted.
        for show in (('add', 'CC-BY-4.0', Listed.title, Listed.author, 'v1'),   # Its license changed,
                     ('add', Listed.license, 'Another crate', Listed.author, 'v1'),   # its title,
                     ('add', Listed.license, Listed.title, 'Someone else', 'v1'),   # its author (CC BY credit),
                     ('add', Listed.license, Listed.title, Listed.author, 'v9'),   # the version is gone,
                     True, ('add', Listed.license)):   # or the click named none of it.
            with self.subTest(show=show):
                result, added = self.lookup(show, 'acquisition_required', 'acquisition_required')
                self.assertEqual((result['entitlement'], added), ('acquisition_required', False))


class Listed(dict):
    """A transport's listing item (here its metadata too): the facts and versions Fab shows."""
    license, title, author = 'Fab Standard', 'Crate', 'QA Studio'
    variants = (SimpleNamespace(identity='v1'),)


if __name__ == '__main__':
    unittest.main()
