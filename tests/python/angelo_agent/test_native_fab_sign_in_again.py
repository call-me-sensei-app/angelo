# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Sign in to Fab on an expired kept sign-in finishes inside the person's one ticketed click (review MUST 5).

Before 2.2.0 the click only disconnected; a timer then asked for the sign-in outside any grant, ``fab_connect``
refused it (-1) and the Library fell back to Disconnected with no sign-in and no failure. Here the click hands the
actual Host ONE worker job that closes the kept sign-in, then opens a fresh one, ending in the sign-in notice or a
closed failure. Synthetic owners on the actual Driver/Host/Worker; no browser, account or profile.
"""
import suite_isolation  # noqa: F401
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.
import sys
import threading
import time
import unittest
from types import SimpleNamespace
from unittest import mock
import team_library_fixtures  # noqa: F401
from angelo_agent import fab_browser_connection, fab_browser_platform, fab_host, fab_ui, grant_authority, library_host


class Kept:
    """A retained managed sign-in whose account no longer verifies (AUTH_REQUIRED at observe)."""
    login_mode = 'managed'
    def __init__(self, trace, fail=False): self.trace, self.fail = trace, fail
    def begin_login(self, stop): raise AssertionError('No implicit CDP sign-in on a kept sign-in')
    def service_idle(self, stop=None, *, seconds=.25): return None
    def close(self, *, retain_profile=False):
        self.trace.append(('kept-close', retain_profile, threading.get_ident()))
        if self.fail:
            raise RuntimeError('drain unproved')


class Fresh:
    login_mode = 'manual'
    def __init__(self, trace): self.trace = trace
    def begin_login(self, stop):
        stop.check(); self.trace.append(('sign-in-window', threading.get_ident()))
    def service_idle(self, stop=None, *, seconds=.25): return None
    def close(self, *, retain_profile=False): self.trace.append(('fresh-close', retain_profile, threading.get_ident()))


def settle(host):
    exact = host.job
    deadline = time.monotonic() + CAP_S
    while time.monotonic() < deadline:
        host.pump()
        if exact is None or exact.done.is_set():
            host.pump()
            return exact
        threading.Event().wait(.002)
    raise AssertionError('Synthetic actual worker did not finish')


class SignInAgainHostTests(unittest.TestCase):
    def expired_host(self, *, fail=False, backend=fab_host):
        trace = []
        owners = [Kept(trace, fail), Fresh(trace)]
        def factory(**kwargs):
            trace.append(('factory', kwargs['resume'], threading.get_ident())); return owners.pop(0)
        def observe(owner, stop): raise backend.FabError('AUTH_REQUIRED')
        host = backend.Host(factory, observe=observe, session_factory=lambda value: None)
        host.connect(); settle(host)
        self.assertEqual((host.view['status'], host.view['reason_code']), ('error', 'ACCOUNT_UNVERIFIED'))
        del trace[:]
        return host, trace

    def tearDown(self):
        host = getattr(self, 'host', None)
        if host is not None:
            host.driver.partial = None
            for owner in (host.driver.connection,):
                if isinstance(owner, Kept):
                    owner.fail = False
            host.disconnect(); self.assertTrue(host.worker.join(CAP_S)); host.pump()

    def test_one_job_closes_the_kept_sign_in_then_opens_the_sign_in_window(self):
        self.host, trace = self.expired_host()
        request = self.host.view['request_id']
        self.assertEqual(self.host.reconnect(), request + 1)
        self.assertEqual(self.host.view['status'], 'connecting')   # Working, never "Disconnected".
        settle(self.host)
        self.assertEqual(self.host.view['request_id'], request + 1)   # One job, not a close and a later connect.
        self.assertEqual([step[0] for step in trace], ['kept-close', 'factory', 'sign-in-window'])
        self.assertIs(trace[0][1], False)   # The expired sign-in is erased, as Disconnect erases it.
        self.assertIs(trace[1][1], False)
        self.assertEqual(len({step[-1] for step in trace}), 1)   # In order, on the one serialized worker.
        self.assertNotIn(threading.get_ident(), {step[-1] for step in trace})
        self.assertEqual((self.host.view['status'], self.host.view['reason_code']), ('sign_in_required', 'SIGN_IN_REQUIRED'))
        self.assertTrue(self.host.view['can_connect'])   # Check Sign-in is offered next.

    def test_a_close_that_fails_ends_in_a_closed_failure_and_opens_nothing(self):
        self.host, trace = self.expired_host(fail=True)
        self.assertIsNotNone(self.host.reconnect())
        settle(self.host)
        self.assertEqual([step[0] for step in trace], ['kept-close'])   # No second browser over an unproved one.
        self.assertEqual((self.host.view['status'], self.host.view['reason_code']), ('cleanup_required', 'CLEANUP_REQUIRED'))
        self.assertFalse(self.host.view['can_connect'])
        self.assertTrue(self.host.view['can_disconnect'])   # Disconnect retries the exact close.
        self.host.driver.connection.fail = False
        self.assertIsNotNone(self.host.disconnect())
        settle(self.host)
        self.assertEqual([step[0] for step in trace], ['kept-close', 'kept-close'])
        self.assertEqual(self.host.view['status'], 'disconnected')

    def test_reconnect_clears_populated_search_for_the_new_ticket(self):
        self.host, _ = self.expired_host()
        self.host.view.update(items=[{'id': 'previous'}], query='previous search',
                              search_status='ready', selected_item_id='previous')
        ticket = self.host.ticket()
        self.assertIsNotNone(self.host.reconnect())
        self.assertNotEqual(self.host.ticket()[0], ticket[0])
        settle(self.host)
        self.assertEqual((self.host.view['items'], self.host.view['query'], self.host.view['search_status']),
                         ([], '', 'idle'))
        self.assertIsNone(self.host.view['selected_item_id'])

    def test_inflight_search_cannot_publish_after_reconnect(self):
        self.host, _ = self.expired_host()
        started, release = threading.Event(), threading.Event()
        kept = self.host.driver.connection

        def searching(query, limit, stop):
            started.set()
            if not release.wait(CAP_S):
                raise AssertionError('Fixture did not release the search')
            stop.check()
            return {'items': []}

        with mock.patch.object(kept, 'public_search', side_effect=searching, create=True):
            self.assertIsNotNone(self.host.search('previous search'))
            search_job = self.host.job
            try:
                self.assertTrue(started.wait(CAP_S))
                self.assertIsNone(self.host.view['reason_code'])
                self.assertIsNotNone(self.host.reconnect())
                self.assertTrue(search_job.cancel.is_set())
            finally:
                release.set()
            settle(self.host)
        self.assertEqual(self.host.view['search_status'], 'idle')
        self.assertEqual(self.host.view['items'], [])

    def test_disconnecting_during_old_close_prevents_the_replacement_factory(self):
        self.host, trace = self.expired_host()
        started, release = threading.Event(), threading.Event()
        kept = self.host.driver.connection
        original = kept.close

        def closing(**kwargs):
            started.set()
            if not release.wait(CAP_S):
                raise AssertionError('Fixture did not release the worker')
            original(**kwargs)

        with mock.patch.object(kept, 'close', side_effect=closing):
            self.host.reconnect()
            reconnect = self.host.job
            try:
                self.assertTrue(started.wait(CAP_S))
                self.host.disconnect()
                self.assertTrue(reconnect.cancel.is_set())
            finally:
                release.set()
            settle(self.host)
        self.assertEqual([step[0] for step in trace], ['kept-close'])
        self.assertEqual(self.host.view['status'], 'disconnected')

    def test_competing_retained_binding_refuses_fresh_start_through_the_real_factory(self):
        class ProfileUnavailable(RuntimeError):
            code, owner = 'PROFILE_EXISTS', None

        store = mock.Mock()
        store.create.side_effect = ProfileUnavailable
        kept = Kept([])
        driver = fab_host.Driver(lambda **kwargs: fab_browser_connection.create_owned_connection(store=store, **kwargs),
                                 mock.Mock())
        driver.connection = kept
        with mock.patch.object(fab_browser_platform, '_platform_name', return_value='darwin'), \
                mock.patch.object(fab_browser_platform, 'browser_type', return_value=fab_browser_connection.BrowserProcess), \
                mock.patch.object(fab_browser_connection, 'chrome_program', return_value='fixture-program'), \
                mock.patch.object(fab_browser_platform, 'profile_types', return_value=(None, None, ProfileUnavailable)), \
                mock.patch.object(fab_browser_connection, '_open_profile_connection') as spawn:
            with self.assertRaises(fab_browser_connection.BrowserUnavailable) as caught:
                driver.reopen(threading.Event())
        self.assertEqual(caught.exception.reason, 'PROFILE_EXISTS')
        store.create.assert_called_once_with()
        store.resume.assert_not_called()
        spawn.assert_not_called()

    def test_only_an_expired_sign_in_is_reconnected(self):
        host = fab_host.Host(lambda **kwargs: None, observe=None, session_factory=lambda value: None)
        try:
            self.assertEqual(host.view['status'], 'disconnected')
            self.assertIsNone(host.reconnect())
            self.assertIsNone(host.job)
        finally:
            host.worker.join(CAP_S)


    def test_each_control_reconnects_during_search_and_after_search_and_lookup_feedback(self):
        from blender_stand_in import StandIn

        names = ('library_ui', 'fab_ui', 'fab_overlay', 'library_host', 'library_overlay',
                 'preferences_ui', 'fab_host', 'grant_authority')
        item = 'fab:70a71c9a-0230-4e01-a95c-725c77000107'
        with StandIn(names) as modules:
            ui, backend = modules['fab_ui'], modules['fab_host']
            facade, operator = modules['library_host'], modules['library_ui'].ANGELO_OT_fab_connection
            for surface in ('library', 'preferences'):
                for phase in ('searching', 'ready', 'lookup feedback'):
                    with self.subTest(surface=surface, phase=phase):
                        host, trace = self.expired_host(backend=backend)
                        kept = host.driver.connection
                        started, release = threading.Event(), threading.Event()

                        def searching(query, limit, stop):
                            started.set()
                            if not release.wait(CAP_S):
                                raise AssertionError('Fixture did not release the search')
                            stop.check()
                            return {'items': [{'id': item, 'title': 'Fixture item'}]}

                        with mock.patch.object(backend, '_host', host), \
                                mock.patch.object(kept, 'public_search', searching, create=True), \
                                mock.patch.object(modules['grant_authority'], 'granting', return_value=True), \
                                mock.patch.object(facade, '_wake'), \
                                mock.patch.object(modules['library_overlay'], 'redraw_all'), \
                                mock.patch.object(modules['preferences_ui'], 'redraw'):
                            try:
                                host.search('fixture')
                                self.assertTrue(started.wait(CAP_S))
                                if phase != 'searching':
                                    release.set()
                                    settle(host)
                                    self.assertEqual(host.view['search_status'], 'ready')
                                if phase == 'lookup feedback':
                                    host.lookup(item)
                                    self.assertEqual(host.view['reason_code'], 'AUTH_REQUIRED')
                                else:
                                    self.assertIsNone(host.view['reason_code'])
                                view = host.snapshot()
                                self.assertTrue(ui.expired(view))
                                self.assertIsNone(host.connect())
                                if surface == 'library':
                                    self.assertTrue(modules['fab_overlay'].click(
                                        None, None, None, {}, 'fab_signin', ui.epoch(view)))
                                else:
                                    button = ui.preferences_section(SimpleNamespace())['rows'][0]['buttons'][0]
                                    self.assertEqual(button[1], 'fab_reconnect')
                                    native = operator()
                                    native.request = button[2]
                                    self.assertEqual(native.execute(SimpleNamespace(window=None)), {'FINISHED'})
                                release.set()
                                settle(host)
                                self.assertFalse(ui.expired(host.snapshot()))
                                self.assertEqual(host.view['status'], 'sign_in_required')
                                self.assertEqual([step[0] for step in trace],
                                                 ['kept-close', 'factory', 'sign-in-window'])
                            finally:
                                release.set()
                                host.disconnect()
                                self.assertTrue(host.worker.join(CAP_S))
                                host.pump()


class SignInAgainGrantTests(unittest.TestCase):
    def test_overlay_click_and_native_preferences_operator_send_the_same_action(self):
        import angelo_guard_twin
        from blender_stand_in import StandIn

        names = ('library_ui', 'fab_ui', 'fab_overlay', 'library_host', 'library_overlay', 'preferences_ui')
        view = dict(version=1, generation='a' * 32, request_id=7, status='error',
                    expired_sign_in=True, reason_code=None, can_connect=True, can_disconnect=True)
        with StandIn(names) as modules:
            ui, host, overlay = (modules[name] for name in ('fab_ui', 'library_host', 'fab_overlay'))
            cls = modules['library_ui'].ANGELO_OT_fab_connection
            angelo_guard_twin.strict()
            # The ticket's life is measured on a clock the test drives, not the wall clock: a loaded CI leg once took 8 s
            # over this test and the 5 s ticket (TICKET_SECONDS) expired before the press was taken. Only the guard
            # twin reads it; the code under test keeps the real clock.
            now = [time.monotonic()]
            try:
                with mock.patch.object(angelo_guard_twin, 'time', SimpleNamespace(monotonic=lambda: now[0])), \
                        mock.patch.object(host, 'fab_snapshot', return_value=view), \
                        mock.patch.object(host, 'fab_reconnect', return_value=8) as reconnect, \
                        mock.patch.object(host, 'fab_connect') as connect, \
                        mock.patch.object(modules['library_overlay'], 'redraw_all'), \
                        mock.patch.object(modules['preferences_ui'], 'redraw'):
                    state = dict(fab_detail=True, fab_adding='previous', hits=[])
                    ui._PENDING.append('previous search')
                    ui._AUTO.append(('previous', None, None, None))
                    ui._PAYING.add('previous')
                    self.assertTrue(overlay.click(None, None, None, state, 'fab_signin', ui.epoch(view)))
                    self.assertFalse(state['fab_detail'])
                    self.assertNotIn('fab_adding', state)
                    self.assertFalse(ui._AUTO or ui._PAYING)
                    # The search the person asked for stays: it runs once the new sign-in connects (QA 12-01 run 3,
                    # the maintainer: "I had to click search again").
                    self.assertEqual(ui._PENDING, ['previous search'])
                    ui._PENDING.clear()

                    box = mock.Mock()
                    layout = mock.Mock()
                    layout.box.return_value = box
                    native_button = cls()
                    native_button.report = mock.Mock()
                    box.operator.side_effect = [native_button, mock.Mock()]
                    ui.draw_preferences(layout, SimpleNamespace())
                    self.assertEqual(box.operator.call_args_list[0].args, ('angelo.fab_connection',))
                    self.assertEqual(ui.preferences_section(SimpleNamespace())['rows'][0]['buttons'][0][1],
                                     'fab_reconnect')
                    guard = modules['library_ui'].grant_guard
                    # An expired ticket is refused (the expiry rule), and a fresh press then works (so the refusal was
                    # the expiry's, nothing else's).
                    angelo_guard_twin.press(cls.bl_idname, guard.UI_TICKET)
                    now[0] += angelo_guard_twin.TICKET_SECONDS + 0.01
                    self.assertEqual(native_button.execute(SimpleNamespace(window=None)), {'CANCELLED'})
                    self.assertEqual(reconnect.call_args_list, [mock.call(None)])
                    angelo_guard_twin.press(cls.bl_idname, guard.UI_TICKET)
                    self.assertEqual(native_button.execute(SimpleNamespace(window=None)), {'FINISHED'})
                    view['request_id'] += 1
                    angelo_guard_twin.press(cls.bl_idname, guard.UI_TICKET)
                    self.assertEqual(native_button.execute(SimpleNamespace(window=None)), {'CANCELLED'})
                    self.assertEqual(reconnect.call_args_list, [mock.call(None), mock.call(None)])
                    connect.assert_not_called()
            finally:
                angelo_guard_twin.reset()
                angelo_guard_twin.strict(False)

    def test_the_click_hands_one_reconnect_to_the_host_inside_its_grant(self):
        calls = []
        host = SimpleNamespace(fab_reconnect=lambda window: calls.append('reconnect') or 4,
                               fab_disconnect=lambda window: calls.append('disconnect') or 3,
                               fab_connect=lambda window: calls.append('connect') or 5)
        view = {'status': 'error', 'expired_sign_in': True}
        with mock.patch.dict(sys.modules, {'angelo_agent.library_host': host}), \
                mock.patch('angelo_agent.library_host', host, create=True), \
                mock.patch.object(fab_ui, 'snapshot', side_effect=lambda: view), \
                mock.patch.object(fab_ui, 'epoch', return_value=('g' * 32, 0)):
            self.assertFalse(fab_ui.sign_in_again(None, ('h' * 32, 0)))   # A stale ticket does nothing.
            self.assertTrue(fab_ui.sign_in_again(None, ('g' * 32, 0)))
            view.update(status='disconnected', expired_sign_in=False, can_connect=True)
            self.assertFalse(fab_ui.resume_pending())   # No later step: a timer has no grant.
        self.assertEqual(calls, ['reconnect'])

    def test_reconnect_starts_nothing_outside_a_grant_scope(self):
        with mock.patch.object(grant_authority, 'granting', return_value=False), \
                mock.patch.object(library_host, '_fab', side_effect=AssertionError('reached the host')):
            self.assertEqual(library_host.fab_reconnect(None), -1)
        with mock.patch.object(grant_authority, 'granting', return_value=True), \
                mock.patch.object(library_host, '_fab', return_value=7) as fab:
            self.assertEqual(library_host.fab_reconnect(None), 7)
        fab.assert_called_once_with('reconnect')

    def test_reconnect_is_a_grant_entry_like_connect(self):
        from angelo_agent import grant_guard
        for name in ('fab_connect', 'fab_reconnect'):   # Refused inside agent code, whatever a script passes.
            self.assertIs(grant_guard.ENTRIES['angelo_agent.library_host.' + name], getattr(library_host, name))


if __name__ == '__main__':
    unittest.main()
