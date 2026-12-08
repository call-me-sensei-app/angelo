# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Atomic expected-row reopening; fake native I/O, no Windows persistence acceptance."""
import suite_isolation  # noqa: F401
from contextlib import contextmanager
import json
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
from unittest import mock
import unittest

from host_waits import CAP_S
import test_native_fab_windows_profile_session as fixtures

if Path(fixtures.__file__).resolve() != Path(__file__).with_name('test_native_fab_windows_profile_session.py').resolve():
    raise RuntimeError('Expected the frozen sibling native model fixture')

profile = fixtures.profile
finish = fixtures.finish
if Path(profile.__file__).resolve() != (Path(__file__).resolve().parents[3] /
        'scripts/addons_core/angelo_agent/fab_browser_profile_session_windows.py'):
    raise RuntimeError('Expected the composed runtime Windows profile module')


class WindowsExpectedProfileTests(unittest.TestCase):
    # Reuse the native model/setup without inheriting the other test cases.
    setUp = fixtures.WindowsProfileSessionTests.setUp
    store_new = fixtures.WindowsProfileSessionTests.store_new
    browser = fixtures.WindowsProfileSessionTests.browser
    drain = fixtures.WindowsProfileSessionTests.drain

    def retained(self):
        lease = self.store.create()
        browser = self.browser(lease)
        self.drain(browser)
        lease.finish_drained(browser, retain=True)
        return lease, dict(lease._row)

    def test_matching_row_reopens_same_full_identity_and_holds_lifetime_lock(self):
        old, expected = self.retained()
        store = self.store
        handoff = old._binding.handle
        opened = store.resume_expected(expected)
        self.assertIs(opened._binding.handle, handoff)
        self.assertEqual((opened.path, opened.identity, opened.generation),
                         (old.path, old.identity, old.generation))
        self.assertEqual(opened._row['state'], 'pending')
        self.assertEqual(expected['state'], 'retained')
        self.assertIn(str(opened.path) + '/' + profile.PROFILE_LOCK, self.model.locks)
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_RECOVERY_REQUIRED'):
            self.store_new().resume()

    def finish_path(self, name=finish.FINISH_FILE):
        return str(self.store.binding_directory) + '/' + name

    def cold_reservation_fixture(self):
        old, expected = self.retained()
        self.store.close()
        saved = {str(old.path) + '/browser-state/preferences': b'private profile fixture'}
        unrelated = str(self.directory.parent / 'another-profile')
        for name in (profile.private_roots.RETAINED_PROFILES, profile.private_roots.LAST_GOOD):
            saved[str(self.directory) + '/' + name] = json.dumps([str(old.path), unrelated]).encode()
        for path, data in saved.items():
            self.model.node(path)['data'] = data
        return old, expected, self.store_new(), saved

    def assert_preserved(self, saved):
        self.assertEqual({path: self.model.nodes[path]['data'] for path in saved}, saved)

    def legacy_reservation_fixture(self):
        old, expected, cold, saved = self.cold_reservation_fixture()
        legacy = dict(expected, version=1)
        del legacy['finish_attempt']
        self.model.nodes[self.finish_path(profile.BINDING)]['data'] = json.dumps(legacy, separators=(',', ':')).encode('ascii')
        del self.model.nodes[self.finish_path()]
        return old, legacy, cold, saved

    def assert_new_finish(self, cold, old, expected, spent):
        self.assertTrue(cold._closed)
        self.assertEqual(spent['data'], b'{}')
        new_witness = self.model.nodes[self.finish_path()]
        self.assertIsNot(new_witness, spent)
        self.assertNotEqual(new_witness['identity'], spent['identity'])
        binding = json.loads(new_witness['data'])['binding']
        self.assertNotEqual(binding['finish_attempt'], expected['finish_attempt'])
        self.assertEqual(dict(binding, finish_attempt=expected['finish_attempt']), expected)
        retry = self.store_new()
        resumed = retry.resume_expected(binding)
        self.assertEqual((resumed.path, resumed.identity), (old.path, old.identity))
        self.assertEqual(new_witness['data'], b'{}')
        resumed.cancel_pending()
        retry.close()

    def test_factory_cancel_after_reservation_issues_fresh_witness_without_launch(self):
        from angelo_agent import fab_browser_connection as connection, fab_browser_platform as platform
        from angelo_agent import fab_browser_process_windows as windows

        old, expected, cold, saved = self.cold_reservation_fixture()
        spent = self.model.nodes[self.finish_path()]
        stop = threading.Event()
        resume = cold.resume

        def reserve_and_cancel():
            lease = resume()
            stop.set()
            return lease

        with mock.patch.object(platform, '_platform_name', return_value='win32'), \
                mock.patch.object(windows, 'chrome_program', return_value='fixture-chrome.exe'), \
                mock.patch.object(cold, 'resume', side_effect=reserve_and_cancel), \
                mock.patch.object(windows.WindowsBrowserProcess, '__init__') as spawn, \
                self.assertRaisesRegex(connection.BrowserUnavailable, 'CANCELLED'):
            connection.create_owned_connection(store=cold, startup_stop=stop)
        spawn.assert_not_called()
        self.assert_new_finish(cold, old, expected, spent)
        self.assert_preserved(saved)

    def test_checked_claim_abort_reissues_only_after_store_closes_new_attempt(self):
        old, expected, cold, saved = self.cold_reservation_fixture()
        spent = self.model.nodes[self.finish_path()]
        lease = cold.resume()
        browser = self.browser(lease)
        browser._closed, browser._pipes, browser._process, browser._spawn_attempted = True, None, None, False
        lease.abort_claim_before_spawn(browser)
        self.assertNotIn(self.finish_path(), self.model.nodes)
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED'):
            cold.resume()
        competitor = self.store_new()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED') as caught:
            competitor.resume()
        caught.exception.owner.cancel_pending()
        competitor.close()
        cold.close()
        self.assert_new_finish(cold, old, expected, spent)
        self.assert_preserved(saved)

    def test_pending_reservation_with_new_browser_lockfile_holds_without_a_witness(self):
        _, _, cold, saved = self.cold_reservation_fixture()
        lease = cold.resume()
        self.model.node(str(lease.path) + '/lockfile')
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_IN_USE') as caught:
            lease.cancel_pending()
        self.assertIs(caught.exception.owner, lease)
        self.assertIs(cold._partial, lease)
        self.assertFalse(lease._released)
        self.assertNotIn(self.finish_path(), self.model.nodes)
        self.assert_preserved(saved)

    def test_known_drain_after_failed_activation_holds_cold_reservation(self):
        from angelo_agent import fab_browser_connection as connection, fab_browser_platform as platform

        _, _, cold, saved = self.cold_reservation_fixture()
        lease = cold.resume()
        browser = self.browser(lease)
        self.drain(browser)
        with mock.patch.object(platform, '_platform_name', return_value='win32'), \
                mock.patch.object(browser, 'call', side_effect=connection.BrowserUnavailable('PROTOCOL')), \
                self.assertRaises(connection.BrowserUnavailable) as caught:
            connection.Connection(browser_factory=lambda root: browser, _profile_store=cold)
        self.assertEqual(caught.exception.reason, 'PROFILE_RECOVERY_REQUIRED')
        self.assertIs(caught.exception.owner._browser, browser)
        self.assertIs(caught.exception.owner._profile_store, cold)
        self.assertIs(cold._partial, lease)
        self.assertIs(lease._browser, browser)
        self.assertFalse(lease._released)
        self.assertEqual(cold._binding()['state'], 'pending')
        self.assertNotIn(self.finish_path(), self.model.nodes)
        self.assert_preserved(saved)

    def test_unknown_reissue_publication_leaves_exact_store_and_preserves_bytes(self):
        _, _, cold, saved = self.cold_reservation_fixture()
        lease = cold.resume()
        lease.cancel_pending()
        api = cold._metadata._api

        def lose_rename_result(handle, parent, name):
            api._session_pending = (handle, parent, name)
            raise profile.ProfileUnavailable('PROFILE_FINISH_PUBLICATION_UNPROVED')

        with mock.patch.object(api, 'rename_finish', side_effect=lose_rename_result), \
                self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_FINISH_PUBLICATION_UNPROVED') as caught:
            cold.close()
        self.assertIs(caught.exception.owner, cold)
        self.assertIs(cold._partial, lease)
        self.assertNotIn(self.finish_path(), self.model.nodes)
        self.assertIn(self.finish_path(finish.FINISH_STAGING_FILE), self.model.nodes)
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED'):
            self.store_new().resume()
        self.assert_preserved(saved)

    def complete_connect_job(self, host, *, cancelled=False):
        from angelo_agent.fab_browser_account import AccountObservation
        from angelo_agent.fab_host_jobs import Job

        host.driver.is_windows = True
        account = AccountObservation('fixture-account', 'fixture-profile', 'fixture-runtime')
        transport = SimpleNamespace(_owner=host.driver.connection, _account=account, revoke=mock.Mock())
        host.driver.transport = transport
        job = host.job = Job(host.view['request_id'], 'connect', None)
        job.value = dict(transport=transport, status='connected', reason_code=None, can_search=True)
        if cancelled:
            job.cancel.set()
        job.done.set()
        host.pump()
        return account

    def request_disconnect(self, host):
        with mock.patch.object(host, '_start') as start:
            host.disconnect()
        self.assertEqual(start.call_args.args[0], 'close')
        start.call_args.args[1](threading.Event())

    def test_unverified_retained_account_cannot_authorize_disconnect_purge(self):
        from angelo_agent.fab_host import Host
        from angelo_agent.fab_host_jobs import Job

        host = Host(None, observe=None, session_factory=mock.Mock())
        host.driver.is_windows = True
        connection = host.driver.connection = SimpleNamespace(close=mock.Mock(), _disconnect=mock.Mock())
        job = host.job = Job(host.view['request_id'], 'connect', None)
        job.value = dict(transport=None, status='error', reason_code='ACCOUNT_UNVERIFIED', can_search=True)
        job.done.set()
        host.pump()
        self.assertEqual(host.view['reason_code'], 'ACCOUNT_UNVERIFIED')
        self.request_disconnect(host)
        host.session_factory.assert_not_called()
        connection._disconnect.assert_not_called()
        connection.close.assert_called_once_with(retain_profile=False)

    def test_windows_profile_finish_requires_exit_callback_and_activated_session(self):
        from angelo_agent import fab_host

        for user_exit, activated in ((None, True), (False, True), (True, False), (True, True)):
            with self.subTest(user_exit=user_exit, activated=activated):
                session = mock.Mock(active=True)
                host = fab_host.Host(None, observe=None, session_factory=lambda transport: session)
                host.driver.is_windows = True
                connection = host.driver.connection = SimpleNamespace(close=mock.Mock(), close_normal_shutdown=mock.Mock())
                if activated:
                    account = self.complete_connect_job(host)
                handlers = SimpleNamespace(exit_pre=[fab_host._exit_pre])
                with mock.patch.object(fab_host, '_host', host), \
                        mock.patch.dict(sys.modules, {'bpy.app': SimpleNamespace(handlers=handlers)}):
                    if user_exit is not None:
                        handlers.exit_pre[0](user_exit)
                    fab_host.unregister()
                self.assertEqual(handlers.exit_pre, [])
                if user_exit is True and activated:
                    connection.close_normal_shutdown.assert_called_once_with(activated_account=account)
                    connection.close.assert_not_called()
                else:
                    connection.close.assert_called_once_with(retain_profile=False)
                    connection.close_normal_shutdown.assert_not_called()

    def test_unpublished_connect_result_cannot_authorize_purge_on_disconnect(self):
        from angelo_agent.fab_host import Host

        for cancelled in (True, False):
            with self.subTest(cancelled=cancelled):
                session_factory = mock.Mock(side_effect=RuntimeError('fixture activation failure'))
                host = Host(None, observe=None, session_factory=session_factory)
                connection = host.driver.connection = SimpleNamespace(close=mock.Mock(), _disconnect=mock.Mock())
                self.complete_connect_job(host, cancelled=cancelled)
                self.assertEqual(session_factory.call_count, 0 if cancelled else 1)
                self.assertIsNone(host.session)
                self.request_disconnect(host)
                connection._disconnect.assert_not_called()
                connection.close.assert_called_once_with(retain_profile=False)

    def test_disconnect_cannot_transfer_explicit_purge_to_a_replacement_connection(self):
        from angelo_agent.fab_host import Host

        host = Host(None, observe=None, session_factory=lambda transport: mock.Mock(active=True))
        original = host.driver.connection = SimpleNamespace(close=mock.Mock(), _disconnect=mock.Mock())
        self.complete_connect_job(host)
        with mock.patch.object(host, '_start') as start:
            host.disconnect()
        replacement = host.driver.connection = SimpleNamespace(close=mock.Mock(), _disconnect=mock.Mock())
        start.call_args.args[1](threading.Event())
        original._disconnect.assert_not_called()
        replacement._disconnect.assert_not_called()
        replacement.close.assert_called_once_with(retain_profile=False)

    def test_explicit_disconnect_after_session_publication_purges_exact_cold_owner(self):
        from angelo_agent import fab_browser_connection as connection, fab_browser_platform as platform
        from angelo_agent.fab_host import Host

        old, _, cold, saved = self.cold_reservation_fixture()
        lease = cold.resume()
        browser = self.browser(lease)
        replies = {'Target.createTarget': {'targetId': 'target'}, 'Target.attachToTarget': {'sessionId': 'session'}}
        host = Host(None, observe=None, session_factory=lambda transport: mock.Mock(active=True))
        with mock.patch.object(platform, '_platform_name', return_value='win32'), \
                mock.patch.object(browser, 'call', side_effect=lambda method, *a, **kw: replies.get(method, {})):
            owner = host.driver.connection = connection.Connection(browser_factory=lambda root: browser, _profile_store=cold)
            account = self.complete_connect_job(host)
            self.assertIsNotNone(host.session)
            self.drain(browser)
            with mock.patch.object(owner, '_retention_witness', return_value=SimpleNamespace(record=account)), \
                    mock.patch.object(owner, 'close', side_effect=connection.BrowserUnavailable('PROFILE_CLEANUP_UNPROVED')), \
                    self.assertRaises(connection.BrowserUnavailable):
                self.request_disconnect(host)
            self.assertTrue(lease._purging)
            with mock.patch.object(owner, '_retention_witness', return_value=None):
                self.request_disconnect(host)
        self.assertTrue(cold._closed)
        self.assertNotIn(str(old.path), self.model.nodes)
        self.assertNotIn(self.finish_path(profile.BINDING), self.model.nodes)
        self.assertNotIn(self.finish_path(), self.model.nodes)
        for path in saved:
            if Path(path).parent == self.directory:
                self.assertEqual(json.loads(self.model.nodes[path]['data']),
                                 [str(self.directory.parent / 'another-profile')])

    def test_windows_quit_rechecks_the_published_account_under_the_connection_lock(self):
        from dataclasses import replace

        from angelo_agent import fab_browser_connection as connection, fab_browser_platform as platform
        from angelo_agent.fab_browser_account import AccountObservation

        owner = object.__new__(connection.Connection)
        owner._lock = threading.RLock()
        account = AccountObservation('fixture-account', 'fixture-profile', 'fixture-runtime')
        for latest in (account, replace(account, opaque_account='replacement-account')):
            with self.subTest(matching=latest == account), \
                    mock.patch.object(platform, '_platform_name', return_value='win32'), \
                    mock.patch.object(owner, '_retention_witness', return_value=SimpleNamespace(record=latest)), \
                    mock.patch.object(owner, 'close') as close:
                owner.close_normal_shutdown(activated_account=account)
                close.assert_called_once_with(retain_profile=latest == account)

    def test_changed_account_cannot_start_a_purge_or_gain_retry_authority(self):
        from dataclasses import replace

        from angelo_agent import fab_browser_connection as connection, fab_browser_platform as platform
        from angelo_agent.fab_host import Host

        _, _, cold, saved = self.cold_reservation_fixture()
        lease = cold.resume()
        browser = self.browser(lease)
        replies = {'Target.createTarget': {'targetId': 'target'}, 'Target.attachToTarget': {'sessionId': 'session'}}
        host = Host(None, observe=None, session_factory=lambda transport: mock.Mock(active=True))
        with mock.patch.object(platform, '_platform_name', return_value='win32'), \
                mock.patch.object(browser, 'call', side_effect=lambda method, *a, **kw: replies.get(method, {})):
            owner = host.driver.connection = connection.Connection(browser_factory=lambda root: browser, _profile_store=cold)
            account = self.complete_connect_job(host)
            self.drain(browser)
            for retry, latest in ((False, replace(account, opaque_account='replacement-account')), (True, account)):
                with self.subTest(retry=retry), \
                        mock.patch.object(owner, '_retention_witness', return_value=SimpleNamespace(record=latest)), \
                        self.assertRaises(connection.BrowserUnavailable) as caught:
                    self.request_disconnect(host)
                self.assertEqual(caught.exception.reason, 'PROFILE_RECOVERY_REQUIRED')
                self.assertFalse(lease._purging)
                self.assert_preserved(saved)

    def test_expired_sign_in_with_a_held_profile_exposes_recovery_instead_of_disconnect(self):
        from angelo_agent.fab_browser_connection import BrowserUnavailable
        from angelo_agent.fab_host import Host

        host = Host(None, observe=None, session_factory=mock.Mock())
        self.addCleanup(host.worker.join, CAP_S)
        host.driver.is_windows = True
        unavailable = BrowserUnavailable('PROFILE_CLEANUP_UNPROVED', reason='PROFILE_RECOVERY_REQUIRED')
        host.driver.connection = SimpleNamespace(close=mock.Mock(side_effect=unavailable))
        host.view.update(status='error', expired_sign_in=True)
        host.reconnect()
        self.assertTrue(host.job.done.wait(CAP_S))
        host.pump()
        self.assertEqual(host.view['reason_code'], 'PROFILE_RECOVERY_REQUIRED')
        self.assertFalse(host.view['expired_sign_in'])
        self.assertFalse(host.view['can_connect'])
        self.assertFalse(host.view['can_disconnect'])

    def test_cold_store_consumes_exact_witness_before_returning_the_original_profile(self):
        old, expected = self.retained()
        data_path = str(old.path) + '/fixture-browser-state'
        self.model.node(data_path)['data'] = b'kept'
        duplicate = old._binding.handle.value
        self.assertNotIn(self.finish_path(), self.model.nodes)
        self.store.close()
        witness = self.model.nodes[self.finish_path()]
        payload = witness['data']
        self.assertEqual(json.loads(payload)['binding'], expected)
        self.assertLess(self.model.events.index(('close', duplicate)),
                        next(i for i, event in enumerate(self.model.events) if event[0] == 'publish_finish'))
        cold = self.store_new()
        opened = cold.resume_expected(expected)
        self.assertEqual((opened.path, opened.identity), (old.path, old.identity))
        self.assertIsNot(opened._binding.handle, old._binding.handle)
        self.assertEqual(cold._binding()['state'], 'pending')
        self.assertNotIn(self.finish_path(), self.model.nodes)
        self.assertEqual(witness['data'], b'{}')
        self.assertEqual(self.model.nodes[data_path]['data'], b'kept')
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED'):
            self.store_new().resume()
        opened.cancel_pending()

    def test_incomplete_old_rows_are_preserved_without_a_cold_launch(self):
        old, expected = self.retained()
        self.store.close()
        del self.model.nodes[self.finish_path()]
        for state in ('pending', 'cleanup_required'):
            legacy = dict(expected, version=1, state=state)
            legacy.pop('finish_attempt')
            binding = self.finish_path(profile.BINDING)
            original = json.dumps(legacy, separators=(',', ':')).encode('ascii')
            self.model.nodes[binding]['data'] = original
            cold = self.store_new()
            with mock.patch.object(profile.WindowsProfileLease, '_initialize') as initialize, \
                    self.subTest(state=state), self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED'):
                cold.resume()
            initialize.assert_not_called()
            cold.close()
            self.assertEqual(self.model.nodes[binding]['data'], original)
        self.assertIn(str(old.path), self.model.nodes)

    def test_published_legacy_profile_reopens_in_place_and_earns_its_first_finish(self):
        old, legacy, cold, saved = self.legacy_reservation_fixture()
        lease = cold.resume()
        self.assertEqual((lease.path, lease.identity, lease.generation), (old.path, old.identity, old.generation))
        self.assertEqual(cold._binding(), dict(legacy, state='pending'))
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_RECOVERY_REQUIRED'):
            self.store_new().resume()
        lease.cancel_pending()
        cold.close()
        self.assertNotIn(self.finish_path(), self.model.nodes)
        self.assert_preserved(saved)

        retry = self.store_new()
        self.assertEqual(retry._binding(), legacy)
        lease = retry.resume()
        browser = self.browser(lease)
        self.drain(browser)
        lease.finish_drained(browser, retain=True)
        retry.close()
        finish_row = json.loads(self.model.nodes[self.finish_path()]['data'])['binding']
        self.assertEqual(finish_row['version'], 2)
        self.assertEqual(self.store_new().resume_expected(finish_row).path, old.path)
        self.assert_preserved(saved)

    def test_legacy_launch_failure_keeps_the_original_profile_and_registry(self):
        _, _, cold, saved = self.legacy_reservation_fixture()
        lease = cold.resume()
        browser = self.browser(lease)
        self.drain(browser)
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_RECOVERY_REQUIRED'):
            lease.finish_drained(browser)
        self.assertFalse(lease._purging)
        self.assertEqual(cold._binding()['state'], 'pending')
        self.assertNotIn(self.finish_path(), self.model.nodes)
        self.assert_preserved(saved)

    def test_uncertain_legacy_reservation_lists_recovery_and_preserves_its_owner(self):
        from angelo_agent import fab_browser_platform as platform
        from angelo_agent.fab_host import Host

        _, _, cold, saved = self.legacy_reservation_fixture()
        failure = profile.ProfileUnavailable('PROFILE_METADATA_CLOSE_UNPROVED')
        with mock.patch.object(profile.WindowsProfileLease, '_transition', side_effect=failure), \
                self.assertRaises(profile.ProfileUnavailable) as caught:
            cold.resume()
        with mock.patch.object(platform, '_platform_name', return_value='win32'):
            refused = platform.prelease_failure(cold, caught.exception)
        self.assertIs(refused.native_partial_owner, cold._partial)
        self.assertIs(refused.original_error, failure)
        host = Host(mock.Mock(side_effect=refused), observe=None, session_factory=mock.Mock())
        self.addCleanup(host.worker.join, CAP_S)
        host.driver.is_windows = True
        host.connect()
        self.assertTrue(host.job.done.wait(CAP_S))
        host.pump()
        self.assertEqual(host.view['reason_code'], 'PROFILE_RECOVERY_REQUIRED')
        self.assertFalse(host.view['can_disconnect'])
        self.assert_preserved(saved)

    def test_truncated_binding_after_restart_requires_recovery_without_replacing_the_profile(self):
        from angelo_agent import fab_browser_platform as platform, fab_ui
        from angelo_agent.fab_host import Host

        _, _, cold, saved = self.legacy_reservation_fixture()
        binding = self.finish_path(profile.BINDING)
        saved[binding] = b'{"state":"pending"'
        self.model.nodes[binding]['data'] = saved[binding]
        with mock.patch.object(profile.WindowsProfileLease, '_initialize') as initialize, \
                self.assertRaises(profile.ProfileUnavailable) as failure:
            cold.resume()
        self.assertEqual(failure.exception.code, 'PROFILE_RECOVERY_REQUIRED')
        self.assertEqual(failure.exception.__cause__.code, 'PROFILE_METADATA_SHAPE')
        initialize.assert_not_called()

        with mock.patch.object(platform, '_platform_name', return_value='win32'):
            refused = platform.prelease_failure(cold, failure.exception)
        host = Host(mock.Mock(side_effect=refused), observe=None, session_factory=mock.Mock())
        self.addCleanup(host.worker.join, CAP_S)
        host.driver.is_windows = True
        host.connect()
        self.assertTrue(host.job.done.wait(CAP_S))
        host.pump()
        self.assertEqual(host.view['reason_code'], 'PROFILE_RECOVERY_REQUIRED')
        self.assertEqual(fab_ui.status(host.view), 'Fab needs attention')
        self.assertFalse(host.view['can_connect'])
        self.assertFalse(host.view['can_disconnect'])
        self.assert_preserved(saved)

    def test_legacy_admission_refuses_chrome_using_the_profile(self):
        old, legacy, cold, saved = self.legacy_reservation_fixture()
        self.model.node(str(old.path) + '/lockfile')['data'] = b'Chrome is using this profile'
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_IN_USE') as caught:
            cold.resume()
        caught.exception.owner.cancel_pending()
        cold.close()
        self.assertEqual(self.store_new()._binding(), legacy)
        self.assert_preserved(saved)

    def test_legacy_admission_requires_both_existing_privacy_registrations(self):
        _, legacy, cold, saved = self.legacy_reservation_fixture()
        backup = str(self.directory) + '/' + profile.private_roots.LAST_GOOD
        saved[backup] = b'[]'
        self.model.nodes[backup]['data'] = saved[backup]
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_PRIVACY_REGISTRATION_FAILED') as caught:
            cold.resume()
        caught.exception.owner.cancel_pending()
        cold.close()
        self.assertEqual(self.store_new()._binding(), legacy)
        self.assert_preserved(saved)

    def test_old_witness_cannot_reserve_a_later_retention_of_the_same_profile(self):
        old, row = self.retained()
        self.store.close()
        key = self.finish_path()
        stale = self.model.nodes[key]['data']
        cold = self.store_new()
        lease = cold.resume()
        browser = self.browser(lease)
        self.drain(browser)
        lease.finish_drained(browser, retain=True)
        cold.close()
        self.assertNotEqual(lease._row['finish_attempt'], row['finish_attempt'])
        self.model.nodes[key]['data'] = stale
        rejected = self.store_new()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED') as caught:
            rejected.resume()
        caught.exception.owner.cancel_pending()
        rejected.close()
        self.assertIn(str(old.path), self.model.nodes)
        self.assertEqual(self.model.nodes[key]['data'], stale)

    def test_receipt_only_and_prepared_only_states_prevent_fresh_allocation(self):
        for name in (finish.FINISH_FILE, finish.FINISH_STAGING_FILE):
            key = self.finish_path(name)
            self.model.node(key)['data'] = b'{}'
            cold = self.store_new()
            for operation in (cold.resume, cold.create):
                with self.subTest(name=name, operation=operation.__name__), \
                        self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED'):
                    operation()
            self.assertIsNone(cold._partial)
            self.assertEqual(self.model.nodes.pop(key)['data'], b'{}')
            cold.close()

    def test_marker_replacement_with_original_bytes_cannot_spend_witness(self):
        old, _ = self.retained()
        self.store.close()
        witness = self.model.nodes[self.finish_path()]['data']
        marker = str(old.path) + '/' + profile.OWNER_MARKER
        self.model.node(marker)['data'] = self.model.nodes.pop(marker)['data']
        cold = self.store_new()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED') as caught:
            cold.resume()
        caught.exception.owner.cancel_pending()
        self.assertEqual(self.model.nodes[self.finish_path()]['data'], witness)
        self.assertIn(str(old.path), self.model.nodes)

    def test_uncertain_pending_write_cannot_restore_spent_witness_authority(self):
        old, expected = self.retained()
        self.store.close()
        cold = self.store_new()
        key = self.finish_path()
        spent = self.model.nodes[key]
        api = cold._metadata._api
        write = api.write

        def lose_pending_flush(handle, payload, *, rewrite=False):
            write(handle, payload, rewrite=rewrite)
            if json.loads(payload).get('state') == 'pending':
                api._session_pending = (handle,)
                raise profile.ProfileUnavailable('PROFILE_METADATA_FLUSH_UNPROVED')

        with mock.patch.object(api, 'write', side_effect=lose_pending_flush), \
                self.assertRaisesRegex(profile.ProfileUnavailable, 'FLUSH_UNPROVED'):
            cold.resume()
        self.assertTrue(cold._partial._cold_unadmitted)
        self.assertEqual(spent['data'], b'{}')
        # Model the surviving disk after process death, with the old row and a
        # retired directory entry restored independently of the flushed bytes.
        self.model.nodes[key] = spent
        self.model.nodes[self.finish_path(profile.BINDING)]['data'] = finish.encode_record(expected)
        self.model.file_handles.clear()
        self.model.locks.clear()
        rejected = self.store_new()
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'RECOVERY_REQUIRED'):
            rejected.resume()
        self.assertIn(str(old.path), self.model.nodes)

    def test_unknown_disposition_leaves_only_spent_bytes_and_does_not_write_pending(self):
        old, expected = self.retained()
        self.store.close()
        cold = self.store_new()
        api = cold._metadata._api

        def lose_disposition(handle):
            api._session_pending = (handle,)
            raise profile.ProfileUnavailable('PROFILE_METADATA_DELETE_UNPROVED')

        with mock.patch.object(api, 'mark_binding_delete', side_effect=lose_disposition), \
                self.assertRaisesRegex(profile.ProfileUnavailable, 'DELETE_UNPROVED'):
            cold.resume()
        self.assertTrue(cold._partial._cold_unadmitted)
        self.assertEqual(self.model.nodes[self.finish_path()]['data'], b'{}')
        self.assertEqual(self.model.nodes[self.finish_path(profile.BINDING)]['data'], finish.encode_record(expected))
        self.assertIn(str(old.path), self.model.nodes)

    def test_replacement_retained_binding_is_refused_before_any_lease_initialization(self):
        _, expected = self.retained()
        # Actual model-owned replacement, with a different token/root/fullidentity.
        remover = self.store.resume()
        remover.cancel_pending()
        replacement = self.store.create()
        browser = self.browser(replacement)
        self.drain(browser)
        replacement.finish_drained(browser, retain=True)
        store = self.store_new()
        before = dict(store._binding())
        with mock.patch.object(profile.WindowsProfileLease, '_initialize') as initialize:
            with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_CHANGED'):
                store.resume_expected(expected)
        initialize.assert_not_called()
        self.assertEqual(store._binding(), before)
        self.assertIsNone(store._partial)
        self.assertIn(str(replacement.path), self.model.nodes)

    def test_replacement_after_transaction_acquisition_is_checked_inside_that_lock(self):
        old, expected = self.retained()
        store = self.store
        transaction = store._transaction
        changed = dict(expected, volume=expected['volume'] + 1)
        @contextmanager
        def replace_under_lock():
            with transaction():
                self.assertIn(str(self.store.binding_directory) + '/connections.lock', self.model.locks)
                key = str(store.binding_directory) + '/' + profile.BINDING
                self.model.nodes[key]['data'] = finish.encode_record(changed)
                yield
        with mock.patch.object(store, '_transaction', replace_under_lock), \
                mock.patch.object(profile.WindowsProfileLease, '_initialize') as initialize:
            with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_CHANGED'):
                store.resume_expected(expected)
        initialize.assert_not_called()
        self.assertEqual(store._binding(), changed)
        self.assertIs(store._partial, old)

    def test_expected_row_is_detached_before_entering_transaction(self):
        old, expected = self.retained()
        store = self.store
        transaction = store._transaction
        @contextmanager
        def mutate_callers_dict():
            with transaction():
                expected['token'] = ('1' if old.generation[0] != '1' else '2') + old.generation[1:]
                yield
        with mock.patch.object(store, '_transaction', mutate_callers_dict):
            opened = store.resume_expected(expected)
        self.assertEqual(opened.generation, old.generation)
        self.assertNotEqual(opened.generation, expected['token'])
        self.assertEqual(opened.identity, old.identity)

    def test_malformed_expected_rows_refuse_before_metadata_transaction(self):
        _, expected = self.retained()
        class DictSubclass(dict):
            pass
        invalid = [None, DictSubclass(expected), dict(expected, extra=0),
                   dict(expected, version=True), dict(expected, volume=False),
                   dict(expected, volume=2**64), dict(expected, file_id='0' * 31),
                   dict(expected, token='G' * 32), dict(expected, state='pending'),
                   dict(expected, sid=1), dict(expected, path=object()), dict(expected, finish_attempt='0' * 31)]
        store = self.store_new()
        with mock.patch.object(store, '_transaction') as transaction:
            for row in invalid:
                with self.subTest(row_type=type(row).__name__), \
                        self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_METADATA_SHAPE'):
                    store.resume_expected(row)
        transaction.assert_not_called()
        self.assertIsNone(store._partial)

    def test_missing_binding_does_not_create_or_open_a_substitute(self):
        _, expected = self.retained()
        self.store.resume().cancel_pending()
        store = self.store_new()
        with mock.patch.object(profile.WindowsProfileLease, '_initialize') as initialize:
            with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_MISSING'):
                store.resume_expected(expected)
        initialize.assert_not_called()
        self.assertIsNone(store._binding())
        self.assertIsNone(store._partial)

    def test_native_identity_change_after_row_match_preserves_exact_partial_owner(self):
        old, expected = self.retained()
        node = self.model.nodes[str(old.path)]
        node['identity'] = (old.identity[0], bytes([old.identity[1][0] ^ 128]) + old.identity[1][1:])
        store = self.store
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_CHANGED') as caught:
            store.resume_expected(expected)
        partial = store._partial
        self.assertIs(caught.exception.owner, partial)
        self.assertIsNotNone(partial._root)
        self.assertFalse(partial._released)
        self.assertTrue(partial._root._handles[0].value)
        self.assertEqual(store._binding(), expected)
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_LEASE_STILL_OWNED'):
            store.close()

    def test_pending_publish_failure_keeps_lifetime_lock_and_partial_lease(self):
        _, expected = self.retained()
        store = self.store
        self.model.fail_binding_write = True
        with self.assertRaises(profile.ProfileUnavailable) as caught:
            store.resume_expected(expected)
        partial = store._partial
        self.assertIs(caught.exception.owner, partial)
        self.assertFalse(partial._released)
        self.assertIn(str(partial.path) + '/' + profile.PROFILE_LOCK, self.model.locks)
        self.assertEqual(store._binding(), expected)
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_LEASE_STILL_OWNED'):
            store.close()

    def test_definite_prewrite_refusal_can_purge_the_admitted_pre_spawn_owner(self):
        old, expected = self.retained()
        handoff = old._binding.handle
        api = self.store._metadata._api
        with mock.patch.object(api, 'write', side_effect=OSError('fixture before any write')):
            with self.assertRaises(OSError):
                self.store.resume_expected(expected)
        partial = self.store._partial
        self.assertIs(partial._binding.handle, handoff)
        self.assertEqual(self.store._binding(), expected)
        partial.cancel_pending()
        self.assertIsNone(handoff.value)
        self.assertTrue(partial._released)
        self.assertIsNone(self.store._binding())

    def test_metadata_lock_close_failure_does_not_lose_successfully_opened_lease(self):
        _, expected = self.retained()
        store = self.store
        transaction = store._transaction
        @contextmanager
        def fail_transaction_close():
            with transaction():
                yield
                self.model.fail_close_key = str(self.store.binding_directory) + '/connections.lock'
        with mock.patch.object(store, '_transaction', fail_transaction_close):
            with self.assertRaises(profile.ProfileUnavailable) as caught:
                store.resume_expected(expected)
        partial = store._partial
        self.assertIs(caught.exception.owner, partial)
        self.assertFalse(partial._released)
        self.assertTrue(store._uncertain)
        self.assertIn(str(partial.path) + '/' + profile.PROFILE_LOCK, self.model.locks)
        row = json.loads(self.model.nodes[str(self.store.binding_directory) + '/' + profile.BINDING]['data'])
        self.assertEqual(row['state'], 'pending')
        with self.assertRaisesRegex(profile.ProfileUnavailable, 'PROFILE_METADATA_CLOSE_UNPROVED'):
            store.close()


if __name__ == '__main__':
    unittest.main()
