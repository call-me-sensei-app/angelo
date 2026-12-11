# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""2.2.0 audit of F5final16, second pass: the Fab panel's add, purchase and agent-search state never sticks.

* P1-12: a second Add to scene on the same details hung in "Adding it to your scene…" forever: a finished add leaves
  its version chosen but no longer import-ready (``fab_host.use`` arms one import per choice and ``pump`` never re-arms
  it), and ``_carry_add`` waited for ``can_use`` without end. It now chooses that version again, and a choice that is
  refused or leaves it unusable ends the add.
* P2: a purchase wait (``_PAYING``) outlived its listing, so a free listing opened next read as paid; and Buy on Fab
  marked the panel as adding to the scene.
* P2: a listing behind Fab's licence prompt (TERMS_REQUIRED) aborted the agent's whole search batch, and the browser
  was never put back behind Angelo.

The host stand-in below makes exactly ``fab_host.FabHost``'s view changes for select, use and a finished import.
"""

import suite_isolation  # noqa: F401
import team_library_fixtures  # noqa: F401  Puts the add-on on the path.
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

from angelo_agent import fab_browser_background, fab_overlay, fab_ui, library_host
from angelo_agent.fab_browser_transport import BrowserTransport
from angelo_agent.fab_catalog import FabError

ITEM = 'fab:00000000-0000-4000-8000-0000000000aa'
FREE = 'fab:00000000-0000-4000-8000-0000000000bb'


class Host:
    """``FabHost``'s view transitions: select arms an import (import_ready), use takes it and the finished import clears
    only its reason (fab_host.select / use / pump)."""
    def __init__(self):
        variants = [{'id': 'v%d' % i, 'label': 'crate_%d' % i, 'format': 'glb', 'supported': True,
                     'size_bytes': 1000 + i, 'maximum_bytes': 1000 + i} for i in range(3)]
        item = {'id': ITEM, 'title': 'Crate', 'license': 'Fab Standard', 'access': 'owned', 'import_ready': True}
        self.view = {'version': 1, 'status': 'connected', 'generation': 'a' * 32, 'request_id': 7,
                     'items': [{'id': ITEM, 'title': 'Crate'}, {'id': FREE, 'title': 'Free'}],
                     'selected_item': item, 'selected_item_id': ITEM, 'variants': variants,
                     'selected_variant_id': None, 'import_ready': False, 'lookup_status': 'ready',
                     'reason_code': None}
        self.pending, self.uses, self.lookups = None, [], []

    def select(self, item_id, variant_id, **_ticket):
        if self.pending is not None or not self.view['selected_item']['import_ready']:
            return False
        self.view.update(selected_variant_id=variant_id, import_ready=True, reason_code=None,
                         request_id=self.view['request_id'] + 1)   # FabHost.select: self._next().
        return True

    def use(self, window, area, region, item_id, variant_id, **_ticket):
        if not self.view['import_ready'] or self.pending is not None or variant_id != self.view['selected_variant_id']:
            return None
        self.pending = variant_id
        self.view.update(import_ready=False, request_id=self.view['request_id'] + 1)   # FabHost.use: self._next().
        self.uses.append(variant_id)
        return len(self.uses)

    def finish(self):
        self.pending = None
        self.view['reason_code'] = None   # pump: import done; import_ready and the choice stay as they were.

    def lookup(self, item_id, show=False):
        self.lookups.append((item_id, show))
        self.view.update(selected_item_id=item_id, lookup_status='loading', reason_code=None,
                         request_id=self.view['request_id'] + 1)   # FabHost._start: a new request.
        return self.view['request_id']


class Place(SimpleNamespace):
    """A window, area or region as ``fab_ui`` keeps it: by session number, resolved again on every tick (``_live_place``)."""
    @property
    def session_uid(self):
        return id(self)

    def as_pointer(self):
        return id(self)


class Fixture(unittest.TestCase):
    def setUp(self):
        self.host = host = Host()
        self.window, self.area, self.region = Place(scene=SimpleNamespace(session_uid=1)), Place(), Place()
        self.live = {place.session_uid: place for place in (self.window, self.area, self.region)}

        def live_place(*pointers):   # live_windows' answer: all three still open, or Nones.
            found = tuple(self.live.get(pointer) for pointer in pointers)
            return found if None not in found else (None, None, None)
        patches = [patch.object(library_host, 'fab_snapshot', lambda: host.view, create=True),
                   patch.object(library_host, 'fab_select', lambda window, item_id, variant_id, **ticket:
                                host.select(item_id, variant_id, **ticket), create=True),
                   patch.object(library_host, 'fab_use', host.use, create=True),
                   patch.object(fab_ui, '_live_place', live_place),
                   patch.object(library_host, 'fab_lookup', lambda window, item_id, show=False:
                                host.lookup(item_id, show), create=True)]
        for one in patches:
            one.start()
            self.addCleanup(one.stop)
        fab_ui._AUTO.clear()
        fab_ui._PAYING.clear()
        self.addCleanup(fab_ui._AUTO.clear)
        self.addCleanup(fab_ui._PAYING.clear)

    def click(self, variant='v0'):
        return fab_ui.add_to_scene(self.window, self.area, self.region, fab_ui.ticket(self.host.view, ITEM, variant))

    def ticks(self, count=40):
        for _ in range(count):
            if not fab_ui._AUTO:
                return True
            fab_ui.resume_pending()
        return not fab_ui._AUTO


class AddAgainTests(Fixture):
    def test_a_second_add_to_scene_adds_again(self):
        for round_ in (1, 2, 3):
            with self.subTest(round=round_):
                self.assertTrue(self.click())
                self.assertTrue(self.ticks(), 'Add to scene never finished: %r' % (fab_ui._AUTO,))
                self.assertEqual(self.host.uses, ['v0'] * round_)
                self.assertIsNone(fab_ui.working(self.host.view))   # No "Adding it to your scene…" left behind.
                self.host.finish()

    def test_an_add_that_cannot_be_armed_ends_instead_of_waiting(self):
        self.assertTrue(self.click())
        self.assertTrue(self.ticks())
        self.host.view['selected_item']['import_ready'] = False   # Its access changed: select refuses now.
        self.host.finish()
        self.assertTrue(self.click())
        self.assertTrue(self.ticks(3))
        self.assertEqual(self.host.uses, ['v0'])

    def test_a_choice_that_stays_unusable_ends_the_add(self):
        self.assertTrue(self.click())
        with patch.object(library_host, 'fab_select', lambda *a, **k: True, create=True):   # Accepted, never ready.
            self.assertTrue(self.ticks(4))
        self.assertEqual(self.host.uses, [])

    def test_an_add_ends_when_anything_moves_under_it(self):
        # Review cbdf2457b24 MUST: a replacement request, another scene or changed listing facts end the deferred add;
        # the person presses Add to scene again on what is shown then.
        for change in ('request', 'scene', 'license', 'title'):
            with self.subTest(change=change):
                self.setUp()
                window, view = self.window, self.host.view
                self.assertTrue(fab_ui.add_to_scene(window, self.area, self.region, fab_ui.ticket(view, ITEM, 'v0')))
                if change == 'request':
                    view['request_id'] += 1    # Another lookup or other work replaced what the click saw.
                elif change == 'scene':
                    window.scene = SimpleNamespace(session_uid=2)
                else:
                    view['selected_item'] = dict(view['selected_item'], **{change: 'Changed'})
                self.assertTrue(self.ticks(3))
                self.assertEqual(self.host.uses, [])
                window.scene = SimpleNamespace(session_uid=1)

    def test_an_add_ends_when_its_window_area_or_region_closes(self):
        # The review of 6254b053a1c, MUST-2's class: the add keeps pointers, and a place closed during the wait ends it
        # (nothing is added into a window, view or region that is gone).
        for closed in ('window', 'area', 'region'):
            with self.subTest(closed=closed):
                self.setUp()
                self.assertTrue(self.click())
                del self.live[getattr(self, closed).session_uid]
                self.assertTrue(self.ticks(3))
                self.assertEqual(self.host.uses, [])


class PurchaseWaitTests(Fixture):
    def test_a_free_listing_opened_after_buy_never_reads_as_paid(self):
        view = self.host.view
        view.update(selected_item=None, selected_item_id=None, reason_code='PURCHASE_REQUIRED')
        self.assertTrue(self.click(None))          # Buy on Fab on the paid listing.
        self.assertEqual(fab_ui._PAYING, {ITEM})
        self.assertTrue(fab_ui.lookup(object(), fab_ui.ticket(view, FREE)))   # The person opens a free one instead.
        self.assertEqual(view['lookup_status'], 'loading')
        self.assertEqual(fab_ui._PAYING, set())
        self.assertEqual(fab_ui.working(view), 'Getting asset details…')

    def test_the_paid_wait_shows_only_for_its_own_listing(self):
        view = self.host.view
        fab_ui._PAYING.add(ITEM)
        view.update(lookup_status='loading', selected_item_id=FREE)
        self.assertEqual(fab_ui.working(view), 'Getting asset details…')
        fab_ui.resume_pending()
        self.assertEqual(fab_ui._PAYING, set())

    def test_buy_on_fab_never_marks_the_panel_as_adding(self):
        view = self.host.view
        view.update(selected_item=None, selected_item_id=None, reason_code='PURCHASE_REQUIRED')
        state = {'fab_detail': True, 'fab_requested_item': ITEM}
        self.assertTrue(fab_overlay.click(object(), object(), object(), state, 'fab_add_scene',
                                          fab_ui.ticket(view, ITEM)))
        self.assertNotIn('fab_adding', state)


class AgentAdmissionTests(unittest.TestCase):
    """Review cbdf2457b24 MUST: agent work that took the worker slot of a finished, not yet published lookup replaced it,
    and the person's view stayed on "loading" for ever (with Add to scene or Buy on Fab waiting on it)."""
    def test_a_finished_lookup_is_published_before_agent_work_takes_the_worker(self):
        from angelo_agent import fab_host, fab_host_jobs
        host = fab_host.Host.__new__(fab_host.Host)
        host.view = {'request_id': 5, 'selected_item_id': ITEM, 'lookup_status': 'loading', 'reason_code': None,
                     'status': 'connected'}
        host.retired_import = host.active_import = None
        host.dirty = False
        lookup = fab_host_jobs.Job(5, 'lookup', None)
        lookup.value = {'listing': 'read'}
        lookup.done.set()
        host.job = lookup
        host.current_session = lambda: object()
        host.worker = SimpleNamespace(submit=lambda job, **_options: None)
        read = ({'id': ITEM, 'title': 'Crate'}, [], None)
        with patch.object(fab_host.records, 'lookup', return_value=read):
            host.submit_agent(lambda session, stop: None)
        self.assertEqual(host.view['lookup_status'], 'ready')
        self.assertEqual(host.view['selected_item']['id'], ITEM)


class AgentAcquisitionTests(unittest.TestCase):
    """Review f4481aef0f6 MUST 2/3: an agent import adds a listing to the person's Fab library only when its approval
    said so, and only after every fact the person approved still holds; any difference adds nothing."""
    def authorize(self, approved_access, now, *, entitlement='acquisition_required', keep_variant=True, acquire=True):
        from angelo_agent import fab_browser_library_add
        from angelo_agent.fab_catalog import Item
        variant = SimpleNamespace(browser_choice=object())
        approved = Item('i', 'Crate', 'QA', 'Fab Standard', (variant,), approved_access, ())
        current = Item('i', now.get('title', 'Crate'), 'QA', now.get('license', 'Fab Standard'),
                       (variant,) if keep_variant else (), 'unknown', ())
        reads = [(SimpleNamespace(entitlement=entitlement, download_permission='unknown'), current),
                 (SimpleNamespace(entitlement='download_available', download_permission='available'),
                  Item('i', 'Crate', 'QA', 'Fab Standard', (variant,), 'owned', ()))]
        transport = BrowserTransport.__new__(BrowserTransport)
        transport._owner = SimpleNamespace(_evaluate=lambda *a: None)
        transport._listing = lambda identity, stop: reads.pop(0)
        with patch.object(fab_browser_library_add, 'add_to_library', return_value=True) as added, \
                patch.object(fab_browser_background, 'place', return_value=True):
            try:
                result = transport.authorize(approved, variant, Stop(), acquire=acquire)
            except FabError as error:
                result = error.code
        return result, added.called

    def test_an_approved_acquisition_adds_it_then_imports(self):
        result, added = self.authorize('unknown', {})
        self.assertTrue(added)
        self.assertEqual((result.identity, result.license, result.access), ('i', 'Fab Standard', 'owned'))

    def test_the_download_checks_the_listing_as_fab_shows_it_after_the_approved_add(self):
        # Review c20323b5aa7 MUST 2: the download compared the pre-add listing (access unknown) with Fab's saved one
        # (owned) and refused it, leaving the asset in the person's Fab library but not in the scene.
        import threading
        from angelo_agent import fab_cache, fab_provider
        from angelo_agent.fab_catalog import Item
        variant = SimpleNamespace(browser_choice=None)
        approved = Item('i', 'Crate', 'QA', 'Fab Standard', (variant,), 'unknown', ())
        saved = Item('i', 'Crate', 'QA', 'Fab Standard', (variant,), 'owned', ())
        changed = Item('i', 'Crate', 'QA', 'CC-BY-4.0', (variant,), 'owned', ())
        for authorized, expect in ((saved, saved), (True, approved), (changed, 'ACQUISITION_REQUIRED')):
            with self.subTest(authorized=getattr(authorized, 'license', authorized)):
                seen = []
                session = SimpleNamespace(selection=lambda item_id, variant_id: (approved, variant),
                                          _transport=SimpleNamespace(authorize=lambda *a: authorized),
                                          _closed=threading.Event(), _root=None, _scope=None)

                def prepare(root, scope, item, *rest):
                    seen.append(item)
                    raise FabError('CANCELLED')   # Enough: the item the download would check.
                with patch.object(fab_cache, 'prepare', prepare):
                    try:
                        fab_provider.Session.prepare(session, 'fab:i', 'v', expected=(approved, variant))
                    except FabError as error:
                        code = error.code
                self.assertEqual(seen[0] if seen else code, expect)

    def test_an_owned_listing_hands_the_download_the_listing_it_checked(self):
        # Review e2ccbef71c4 MUST 4: authorize returned True for an owned listing, so the download compared the
        # approval item (with its search card's thumb) against the live page (none) and refused it.
        from angelo_agent import fab_browser_library_add
        from angelo_agent.fab_catalog import Item
        variant = SimpleNamespace(browser_choice=object())
        approved = Item('i', 'Crate', 'QA', 'Fab Standard', (variant,), 'owned', (), thumb='https://media.fab.com/x.jpg')
        live = Item('i', 'Crate', 'QA', 'Fab Standard', (variant,), 'owned', ())
        transport = BrowserTransport.__new__(BrowserTransport)
        transport._owner = SimpleNamespace(_evaluate=lambda *a: None)
        transport._listing = lambda identity, stop: (SimpleNamespace(entitlement='download_available',
                                                                     download_permission='available'), live)
        with patch.object(fab_browser_library_add, 'add_to_library') as added:
            self.assertIs(transport.authorize(approved, variant, Stop()), live)
        self.assertFalse(added.called)

    def test_a_person_import_never_acquires_at_download(self):
        # Review 3910131d48d MUST 2: an agent search swapped an unowned record under a person's owned listing; their
        # import (no acquisition authority) must refuse rather than add it to their Fab library.
        self.assertEqual(self.authorize('unknown', {}, acquire=False), ('ACQUISITION_REQUIRED', False))

    def test_a_listing_approved_as_theirs_is_never_added_silently(self):
        self.assertEqual(self.authorize('owned', {}), ('ACQUISITION_REQUIRED', False))

    def test_changed_facts_add_nothing(self):
        for now in ({'license': 'CC-BY-4.0'}, {'title': 'Another crate'}):
            with self.subTest(now=now):
                self.assertEqual(self.authorize('unknown', now), ('EXPIRED', False))
        self.assertEqual(self.authorize('unknown', {}, keep_variant=False), ('EXPIRED', False))

    def test_the_approval_card_says_it_adds_it_to_the_library(self):
        from angelo_agent import library_approvals
        facts = dict(title='Crate', version='crate.glb', license='Fab Standard', access='unknown', attribution=None,
                     size_bytes=1000, maximum_bytes=4000)
        note = 'Also adds it to your Fab library, accepting the Fab Standard License.'
        body = library_approvals._fab_message({'item_id': ITEM, '_fab_review': facts})['body']
        self.assertIn(note, body)
        owned = library_approvals._fab_message({'item_id': ITEM, '_fab_review': dict(facts, access='owned')})['body']
        self.assertNotIn(note, owned)


class ReviewedRecordTests(unittest.TestCase):
    def test_a_record_refreshed_under_open_details_is_reviewed_again(self):
        # Review a2ced042bb9 MUST 1: an agent search refreshed the Session's record (its license or publisher) while
        # the details still showed the old one; choosing it refuses (EXPIRED) and the person reviews it again.
        from angelo_agent import fab_host_state
        from angelo_agent.fab_catalog import Item
        shown = {'selected_item': {'title': 'Crate', 'license': 'Fab Standard', 'author': 'QA'}}
        fab_host_state.reviewed(shown, Item('i', 'Crate', 'QA', 'Fab Standard', (), 'owned', ()))
        for changed in (Item('i', 'Crate', 'QA', 'CC-BY-4.0', (), 'owned', ()),
                        Item('i', 'Crate', 'Someone else', 'Fab Standard', (), 'owned', ())):
            with self.subTest(changed=changed), self.assertRaises(FabError) as caught:
                fab_host_state.reviewed(shown, changed)
            self.assertEqual(caught.exception.code, 'EXPIRED')


class Stop:
    def check(self):
        pass


class SearchBatchTests(unittest.TestCase):
    def transport(self, codes):
        transport = BrowserTransport.__new__(BrowserTransport)
        transport._revoked, transport._session = threading.Event(), None
        rows = [{'id': 'fab:0000000%d-0000-4000-8000-000000000000' % i, 'title': 'Row %d' % i} for i in range(len(codes))]
        transport._owner = SimpleNamespace(public_search=lambda query, limit, stop: {'items': rows})

        def listing(identity, stop):
            code = codes[int(identity[7])]
            if code:
                raise FabError(code)
            return None, SimpleNamespace(identity=identity, title='Row', author='A', license='Fab Standard',
                                         access='owned', offers=[], variants=[],
                                         needs_purchase_suggestion=lambda: False)
        transport._listing = listing
        transport._check = lambda stop: None   # The account proof is not this test's subject.
        return transport

    def search(self, codes):
        placed = []
        with patch.object(fab_browser_background, 'place', lambda owner, show, identity=None: placed.append(show)):
            transport = self.transport(codes)
            try:
                return [row['id'] for row in transport.search('crate', len(codes), False, Stop())], placed
            except FabError as error:
                return error.code, placed

    def test_a_listing_behind_fabs_licence_prompt_never_aborts_the_batch(self):
        found, placed = self.search([None, 'TERMS_REQUIRED', None])
        self.assertEqual(len(found), 2)
        self.assertEqual(placed, [False])

    def test_the_browser_goes_back_behind_angelo_on_every_way_out(self):
        code, placed = self.search([None, 'UNAVAILABLE'])
        self.assertEqual(code, 'UNAVAILABLE')
        self.assertEqual(placed, [False])


if __name__ == '__main__':
    unittest.main()
