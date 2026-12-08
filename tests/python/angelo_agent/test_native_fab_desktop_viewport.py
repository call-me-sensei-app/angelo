# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's own Fab pages get Fab's desktop layout; the person's view of a listing gets their window's layout back
(fab_browser_navigation.desktop_viewport / window_viewport; QA 12-01: a 958 px window hid Fab's account button and the
account proof timed out on a signed-in account). No browser, network or account."""
import suite_isolation  # noqa: F401
from pathlib import Path
import sys
import threading
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402,F401
sys.path.insert(0, str(Path(__file__).resolve().parent))
import host_waits  # noqa: E402
from angelo_agent import (fab_browser_background as background, fab_browser_connection as connection,  # noqa: E402
                          fab_browser_identity as identity, fab_browser_transport as transport)
from angelo_agent.fab_browser_navigation import DESKTOP_VIEWPORT  # noqa: E402
from angelo_agent.fab_browser_process import BrowserUnavailable  # noqa: E402
from angelo_agent.fab_catalog import FabError  # noqa: E402


class Browser:
    def __init__(self, refuse=None):
        self.calls, self.refuse, self.closed, self._pid, self._closed = [], refuse, False, 4242, False

    def call(self, method, params=None, **options):
        self.calls.append((method, params, options.get('session')))
        if method == self.refuse:
            raise BrowserUnavailable('PROTOCOL')
        if method == 'Target.createTarget':
            return {'targetId': 'target'}
        if method == 'Target.attachToTarget':
            return {'sessionId': 'session'}
        if method == 'Target.closeTarget':
            return {'success': True}
        return {}

    def close(self, **_options):
        self.closed = True


class ViewportTests(unittest.TestCase):
    def test_a_refused_viewport_at_startup_closes_the_browser_before_fab_loads(self):
        browser = Browser(refuse='Emulation.setDeviceMetricsOverride')
        with self.assertRaises(BrowserUnavailable):
            connection.Connection(browser_factory=lambda root: browser)
        methods = [method for method, _params, _session in browser.calls]
        self.assertNotIn('Page.navigate', methods)
        self.assertTrue(browser.closed)
        self.assertEqual(browser._connection_failure['phase'], 'desktop_viewport')

    def test_a_refused_viewport_in_the_account_proof_closes_its_page_and_says_where(self):
        browser = Browser(refuse='Emulation.setDeviceMetricsOverride')
        owner = SimpleNamespace(_lock=threading.RLock(), _browser=browser, _user_auth_active=False,
                                _account_probe_target=None, _account_witness=None, _combined_stop=lambda stop: stop)
        owner.current_account = lambda stop: identity.read_current_account(owner, stop)
        stop = SimpleNamespace(check=lambda: None, is_set=lambda: False)
        with patch.object(identity.platform_owner, 'account_binding', return_value=(object(), 'a' * 64, 'b' * 32)), \
                self.assertRaises(FabError) as caught:
            transport.BrowserTransport.observe(owner, stop)
        self.assertEqual(caught.exception.producer_diagnostic['phase'], 'desktop_viewport')
        self.assertIn(('Target.closeTarget', {'targetId': 'target'}, None), browser.calls)
        self.assertIsNone(owner._account_probe_target)
        self.assertIsNone(owner._account_witness)
        self.assertNotIn('Page.navigate', [method for method, _params, _session in browser.calls])

    def test_a_listing_brought_forward_gets_the_window_s_layout_and_angelo_s_reads_get_the_desktop_one(self):
        """Review d47d4333746 MUST: Buy on Fab and Add to My Library bring Angelo's page forward for the person."""
        browser = Browser()
        owner = SimpleNamespace(_browser=browser, _session='session')
        with patch.object(background, 'foreground', return_value=True) as shown, \
                patch.object(background, 'background', return_value=True) as hidden:
            self.assertTrue(background.place(owner, True, 'abc'))
            self.assertEqual([call[:2] for call in browser.calls[:2]],
                             [('Emulation.clearDeviceMetricsOverride', {}),
                              ('Page.navigate', {'url': 'https://www.fab.com/listings/abc'})])
            shown.assert_called_once()
            browser.calls.clear()
            self.assertTrue(background.place(owner, False))
            self.assertEqual(browser.calls, [('Emulation.setDeviceMetricsOverride', DESKTOP_VIEWPORT, 'session')])
            hidden.assert_called_once()
            browser.calls.clear()
            self.assertTrue(background.place(owner, False))   # Nothing was in front: no layout call.
            self.assertEqual(browser.calls, [])

    def test_a_refused_restore_still_puts_the_browser_behind_angelo(self):
        browser = Browser(refuse='Emulation.setDeviceMetricsOverride')
        with patch.object(background, 'background', return_value=True) as hidden:
            self.assertTrue(background.place(SimpleNamespace(_browser=browser, _session='session', _window_layout=True),
                                             False))
        hidden.assert_called_once()

    def test_the_combined_and_probe_stops_wait_as_events_do(self):
        """Review d47d4333746 SHOULD: Windows' pipe pauses with ``stop.wait`` between would-block reads."""
        for make in (lambda flag: connection._CombinedStop(flag, None),
                     lambda flag: identity._ProbeStop(flag, time.monotonic() + 60)):
            with self.subTest(stop=make):
                flag = threading.Event()
                stop = make(flag)
                started = time.monotonic()
                self.assertFalse(stop.wait(0.05))
                self.assertGreaterEqual(time.monotonic() - started, 0.04)
                flag.set()
                self.assertTrue(stop.wait(host_waits.CAP_S))



class ListingHandoffTests(unittest.TestCase):
    """Review 39331e99301 MUST 1: the person's view of a listing ends with Angelo's layout restored, acknowledged,
    before Angelo reads the page again; on success, cancellation or error; a page that could not be prepared for the
    person is never waited on."""
    def transport(self, events, *, shown=True, bought=True, wait_error=None, listing_error=None):
        owner = SimpleNamespace(_evaluate=lambda *a: None)
        t = transport.BrowserTransport.__new__(transport.BrowserTransport)
        t._owner = owner
        reads = []

        def listing(identity, stop):
            reads.append(identity)
            events.append('read')
            if len(reads) == 1:
                raise FabError('PURCHASE_REQUIRED')
            if listing_error is not None:
                raise listing_error
            return SimpleNamespace(entitlement='download_available', download_permission='available'), {'id': identity}
        t._listing = listing
        t._metadata = staticmethod(lambda item: item)

        def wait(*_a, **_k):
            events.append('wait')
            if wait_error is not None:
                raise wait_error
            return bought
        patches = (patch.object(background, 'place', side_effect=lambda o, show, identity=None: events.append(
                       ('place', show)) or (shown if show else True)),
                   patch.object(background, 'restore_layout', side_effect=lambda o: events.append('restore')),
                   patch('angelo_agent.fab_browser_library_add.wait_bought', side_effect=wait))
        return t, patches

    def run_lookup(self, **options):
        events = []
        t, patches = self.transport(events, **options)
        with patches[0], patches[1], patches[2]:
            try:
                result = t.lookup('abc', SimpleNamespace(is_set=lambda: False), show='buy')
            except Exception as error:   # noqa: BLE001 - the test reads what was raised
                result = error
        return events, result

    def test_bought_restores_before_reading_again_and_ends_behind_angelo(self):
        events, result = self.run_lookup()
        self.assertEqual(events, ['read', ('place', True), 'wait', 'restore', 'read', ('place', False)])
        self.assertEqual(result['entitlement'], 'download_available')

    def test_a_page_that_could_not_be_prepared_is_not_waited_on(self):
        events, result = self.run_lookup(shown=False)
        self.assertEqual(events, ['read', ('place', True), ('place', False)])
        self.assertEqual(getattr(result, 'code', None), 'PURCHASE_REQUIRED')

    def test_cancellation_or_an_error_still_ends_behind_angelo_in_its_layout(self):
        for options in (dict(wait_error=FabError('CANCELLED')), dict(bought=False),
                        dict(listing_error=FabError('UNAVAILABLE'))):
            with self.subTest(options=options):
                events, result = self.run_lookup(**options)
                self.assertIsInstance(result, FabError)
                self.assertEqual(events[-1], ('place', False))
                if 'wait_error' not in options:
                    self.assertIn('restore', events)


class RoundTwoTests(unittest.TestCase):
    """Review 53cf900829f."""
    def test_a_listing_that_fails_to_load_is_not_waited_on(self):
        class Failing(Browser):
            def call(self, method, params=None, **options):
                reply = super().call(method, params, **options)
                return {'errorText': 'net::ERR_FAILED'} if method == 'Page.navigate' else reply
        owner = SimpleNamespace(_browser=Failing(), _session='session')
        with patch.object(background, 'foreground', return_value=True) as shown, \
                patch.object(background, 'background', return_value=True):
            self.assertFalse(background.place(owner, True, 'abc'))
        shown.assert_not_called()

    def test_a_page_left_in_the_person_s_layout_is_restored_before_any_managed_read(self):
        """MUST 4: _check restores (acknowledged) before every managed read; a refusal reads nothing."""
        for refuse, outcome in ((None, 'read'), ('Emulation.setDeviceMetricsOverride', 'UNAVAILABLE')):
            with self.subTest(refuse=refuse):
                browser = Browser(refuse=refuse)
                owner = SimpleNamespace(_browser=browser, _session='session', _window_layout=True,
                                        current_account=lambda stop: None)
                t = transport.BrowserTransport.__new__(transport.BrowserTransport)
                t._owner, t._revoked, t._account = owner, threading.Event(), None
                stop = SimpleNamespace(check=lambda: None)
                with patch.object(transport, 'current_account', return_value='account'):
                    try:
                        t._check(stop)
                        result = 'read'
                    except FabError as error:
                        result = error.code
                self.assertEqual(result, outcome)
                self.assertEqual(browser.calls[0][0], 'Emulation.setDeviceMetricsOverride')
                self.assertIs(owner._window_layout, refuse is not None)

    def test_library_search_restores_angelo_s_layout_first_and_refuses_without_it(self):
        """Review 90317a40893 MUST 3: the Library's Search (Connection.public_search) is gated like _check."""
        browser = Browser(refuse='Emulation.setDeviceMetricsOverride')
        owner = connection.Connection.__new__(connection.Connection)
        owner._lock, owner._browser, owner._session, owner._window_layout = threading.RLock(), browser, 'session', True
        owner._combined_stop = lambda stop: stop
        with self.assertRaises(BrowserUnavailable):
            owner.public_search('rock', 8, None)
        self.assertEqual([method for method, _p, _s in browser.calls], ['Emulation.setDeviceMetricsOverride'])
        self.assertTrue(owner._window_layout)

    def test_disconnect_ends_a_waiting_search_and_no_connecting_line_without_a_connection(self):
        from angelo_agent import fab_ui
        try:
            fab_ui._PENDING[:] = ['rock']
            self.assertIsNone(fab_ui.working({'status': 'cleanup_required'}))
            self.assertIsNone(fab_ui.working({'status': 'error', 'can_connect': True}))
            self.assertEqual(fab_ui.working({'status': 'disconnected'}), 'Connecting to Fab…')
            host = SimpleNamespace(fab_disconnect=lambda window: 3)
            view = {'status': 'connected', 'can_disconnect': True}
            with patch.dict(sys.modules, {'angelo_agent.library_host': host}), \
                    patch('angelo_agent.library_host', host, create=True), \
                    patch.object(fab_ui, 'snapshot', return_value=view), \
                    patch.object(fab_ui, 'epoch', return_value=('g' * 32, 1)):
                self.assertTrue(fab_ui.connection_action('fab_disconnect', None, ('g' * 32, 1)))
            self.assertEqual(fab_ui._PENDING, [])
        finally:
            fab_ui._PENDING.clear()


if __name__ == '__main__':
    unittest.main()
