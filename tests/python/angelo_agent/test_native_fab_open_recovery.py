# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""A failed Fab open recovers at once instead of waiting for Disconnect (2.2.0, found on the Fab QA machine).

1. The host closes a failed open's exact partial owner on the worker right away (fab_host_state.closed_now): the next
   Search can run; an owner whose close is unproved is kept for Disconnect, as before.
2. The profile's in-use check re-runs a pass that ran out of time while its thread barely ran (it was waiting for
   Python's lock behind a long main-thread frame: 3.16 s wall, 0.07 s CPU measured), never one that did the work.
Stand-in owners and clocks only: no browser, profile folder or process scan.
"""
import suite_isolation  # noqa: F401

import threading
import unittest
from unittest.mock import patch

import team_library_fixtures  # noqa: F401
import fab_posix_facts  # noqa: E402
import host_waits  # noqa: E402
from angelo_agent import fab_host, fab_host_state
from angelo_agent.fab_browser_ownership import OwnershipUnavailable
from angelo_agent.fab_browser_process import BrowserUnavailable

profile = None   # fab_browser_profile, imported by StarvedInspectionTests.setUp where fcntl exists (POSIX).


class Owner:
    def __init__(self, fails=False):
        self.fails, self.closes = fails, 0

    def close(self):
        self.closes += 1
        if self.fails:
            raise BrowserUnavailable('DRAIN_UNPROVED')


def failing_factory(owner, code='PROFILE_UNAVAILABLE'):
    def factory(**_options):
        error = BrowserUnavailable(code)
        error.owner = owner
        raise error
    return factory


class HostRecoveryTests(unittest.TestCase):
    def test_closed_now(self):
        self.assertIsNone(fab_host_state.closed_now(None))
        closed = Owner()
        self.assertIsNone(fab_host_state.closed_now(closed))
        self.assertEqual(closed.closes, 1)
        kept = Owner(fails=True)
        self.assertIs(fab_host_state.closed_now(kept), kept)

    def test_a_cleanup_that_fails_right_away_is_kept_with_the_first_failure(self):
        """Review SHOULD: when the immediate close was where cleanup first failed, its reason was discarded."""
        first = BrowserUnavailable('TIMEOUT')
        kept = Owner(fails=True)
        self.assertIs(fab_host_state.closed_now(kept, first), kept)
        self.assertEqual((first.code, first.cleanup_code), ('TIMEOUT', 'DRAIN_UNPROVED'))

    def test_a_check_sign_in_reopen_failure_keeps_its_first_code_and_cleanup_detail(self):
        """Review SHOULD: TransitionFailed published UNAVAILABLE and kept the original only as a cause the reporter
        never read."""
        from angelo_agent import fab_failure_report, fab_login_transition as login
        from angelo_agent.fab_browser_cause import kept_cause
        cause = kept_cause(BrowserUnavailable('TIMEOUT'), BrowserUnavailable('DRAIN_UNPROVED', reason='HELPERS_SURVIVED'),
                           Owner())
        wrapped = login.TransitionFailed(Owner(), cause)
        self.assertEqual((wrapped.code, wrapped.cause_code, wrapped.cleanup_code, wrapped.cleanup_reason),
                         ('UNAVAILABLE', 'TIMEOUT', 'DRAIN_UNPROVED', 'HELPERS_SURVIVED'))
        with patch('builtins.print') as printed:
            fab_failure_report.reported(wrapped, 'UNAVAILABLE', 'SERVICE_UNAVAILABLE')
        lines = ' '.join(str(item) for call in printed.call_args_list for item in call.args)
        self.assertIn('Fab TIMEOUT: the cleanup after it is unproved (DRAIN_UNPROVED/HELPERS_SURVIVED', lines)

    def test_a_failed_open_is_cleaned_up_at_once_and_search_can_run_again(self):
        owner = Owner()
        driver = fab_host.Driver(failing_factory(owner), observe=None)
        with self.assertRaises(BrowserUnavailable) as caught:
            driver.connect(threading.Event(), False)
        self.assertEqual(caught.exception.code, 'PROFILE_UNAVAILABLE')   # The failure itself is still reported.
        self.assertEqual(owner.closes, 1)
        self.assertIsNone(driver.partial)
        driver.factory = failing_factory(Owner(), 'TIMEOUT')
        with self.assertRaises(BrowserUnavailable) as caught:   # Not refused as UNAVAILABLE: the open ran again.
            driver.connect(threading.Event(), False)
        self.assertEqual(caught.exception.code, 'TIMEOUT')

    def test_an_unproved_close_keeps_the_owner_for_disconnect(self):
        owner = Owner(fails=True)
        driver = fab_host.Driver(failing_factory(owner), observe=None)
        with self.assertRaises(BrowserUnavailable):
            driver.connect(threading.Event(), False)
        self.assertIs(driver.partial, owner)
        with self.assertRaises(Exception):
            driver.connect(threading.Event(), False)   # Refused until Disconnect proves the cleanup.


class ManualOwner(Owner):
    """A manual sign-in owner whose foreground proof fails (the window closed first, or the window manager refused)."""
    login_mode = 'manual'

    def begin_login(self, stop):
        raise BrowserUnavailable('MANUAL_WINDOW_NOT_READY')


class ManualProofTests(unittest.TestCase):
    """Review SHOULD: after a failed foreground proof the host kept the connection, and a retry reused that owner."""

    def driver(self, owner):
        driver = fab_host.Driver(lambda **_options: owner, observe=None)
        driver.is_windows = False
        return driver

    def test_a_failed_proof_closes_the_exact_owner_and_the_next_open_is_fresh(self):
        owner = ManualOwner()
        driver = self.driver(owner)
        with self.assertRaises(BrowserUnavailable) as caught:
            driver.connect(threading.Event(), False)
        self.assertEqual(caught.exception.code, 'MANUAL_WINDOW_NOT_READY')
        self.assertEqual(owner.closes, 1)
        self.assertIsNone(driver.connection)
        self.assertIsNone(driver.partial)
        fresh = ManualOwner()
        driver.factory = lambda **_options: fresh
        with self.assertRaises(BrowserUnavailable):
            driver.connect(threading.Event(), False)
        self.assertEqual(fresh.closes, 1, 'the retry opened a new owner, not the failed one')

    def test_an_unproved_close_after_a_failed_proof_is_kept_for_disconnect(self):
        owner = ManualOwner(fails=True)
        driver = self.driver(owner)
        with self.assertRaises(BrowserUnavailable):
            driver.connect(threading.Event(), False)
        self.assertIsNone(driver.connection)
        self.assertIs(driver.partial, owner)


class IdleCleanupDetailTests(unittest.TestCase):
    def test_an_idle_failure_whose_close_fails_keeps_both_reasons(self):
        """Review d7e47a601cb SHOULD: the idle path reported its failure without why its close failed."""
        class Waiting:
            login_mode = 'manual'
            def service_idle(self, stop=None, *, seconds=.25):
                raise BrowserUnavailable('MANUAL_OWNERSHIP_UNPROVED')
            def close(self, *, retain_profile=False):
                raise BrowserUnavailable('DRAIN_UNPROVED', reason='HELPERS_SURVIVED')
        driver = fab_host.Driver(None, observe=None)
        driver.connection = Waiting()
        self.assertFalse(driver.service_idle())
        self.assertTrue(driver.take_idle_failure())   # Cleanup required: the owner is kept for Disconnect.
        cause = driver._idle_cause
        self.assertEqual((cause.code, cause.cleanup_code, cause.cleanup_reason),
                         ('MANUAL_OWNERSHIP_UNPROVED', 'DRAIN_UNPROVED', 'HELPERS_SURVIVED'))

    def test_a_closed_sign_in_window_is_erased_and_said(self):
        """Coordinator ruling 12-01: an unconfirmed sign-in is never kept, and its loss is always said. The closed
        window's owner is closed (erased) like any failed open, and the Library shows SIGN_IN_WINDOW_CLOSED."""
        closed = []

        class Waiting:
            login_mode = 'manual'
            def service_idle(self, stop=None, *, seconds=.25):
                raise BrowserUnavailable('MANUAL_WINDOW_CLOSED')
            def close(self, **options):
                closed.append(options)
        driver = fab_host.Driver(None, observe=None)
        driver.connection = Waiting()
        self.assertFalse(driver.service_idle())
        self.assertEqual(closed, [{'retain_profile': False}], 'erased, never kept')
        self.assertFalse(driver.take_idle_failure(), 'its cleanup worked: Search can run again')
        self.assertEqual(fab_host._reason(driver._idle_cause), 'SIGN_IN_WINDOW_CLOSED')

    def test_the_library_says_what_happened_before_and_after(self):
        """The first Search's hint before the window opens, and once after a quit erased an open sign-in."""
        from angelo_agent import fab_overlay_notice as notice, fab_ui
        disconnected = dict(generation='0123456789abcdef' * 2, request_id=1, status='disconnected', reason_code=None,
                            can_connect=True)
        with patch.object(fab_ui, '_NO_KEPT_SIGN_IN', [True]), \
                patch('angelo_agent.fab_browser_presence.missing', return_value=False):
            self.assertEqual(notice.code(disconnected, {}), 'SIGN_IN_FIRST')
            self.assertEqual(notice.actions(disconnected, 'SIGN_IN_FIRST'), [], 'Search itself is the action')
            self.assertIn('Check Sign-in before closing', fab_ui.REASONS['SIGN_IN_FIRST'])
            unfinished = dict(disconnected, reason_code='SIGN_IN_UNFINISHED')
            self.assertEqual(notice.code(unfinished, {}), 'SIGN_IN_UNFINISHED')
            self.assertEqual([action[2] for action in notice.actions(unfinished, 'SIGN_IN_UNFINISHED')],
                             ['Sign in to Fab'])
        with patch.object(fab_ui, '_NO_KEPT_SIGN_IN', []), \
                patch('angelo_agent.fab_browser_presence.missing', return_value=False):
            self.assertIsNone(notice.code(disconnected, {}), 'a kept sign-in needs no hint')

    def test_a_closed_sign_in_window_says_nothing_was_kept(self):
        """QA 12-01: a sign-in whose window closed before Check Sign-in was discarded under "The Fab action stopped.",
        which never said the sign-in was gone or what to do; it now has its own reason and text."""
        from angelo_agent import fab_host_state, fab_overlay_notice, fab_ui
        self.assertEqual(fab_host_state.REASONS['MANUAL_WINDOW_CLOSED'], 'SIGN_IN_WINDOW_CLOSED')
        self.assertIn('Check Sign-in', fab_ui.REASONS['SIGN_IN_WINDOW_CLOSED'])
        self.assertIn('nothing was kept', fab_ui.REASONS['SIGN_IN_WINDOW_CLOSED'])
        self.assertEqual(fab_overlay_notice.NOTICES['SIGN_IN_WINDOW_CLOSED'][0], 'info')


class WindowsRecoveryTests(unittest.TestCase):
    """The same recovery on Windows (coordinator, 11-30: a visible UX defect in a release feature): a failed open or a
    failed sign-in-window proof is closed at once, the same close Disconnect runs; a profile that needs recovery
    (PROFILE_RECOVERY_REQUIRED) is still kept for its own recovery path."""

    def test_a_failed_open_is_closed_at_once(self):
        owner = Owner()
        driver = fab_host.Driver(failing_factory(owner, 'TIMEOUT'), observe=None, windows=True)
        with self.assertRaises(BrowserUnavailable):
            driver.connect(threading.Event(), False)
        self.assertEqual(owner.closes, 1)
        self.assertIsNone(driver.partial)
        self.assertFalse(driver.cleanup_required)

    def test_a_failed_sign_in_window_proof_is_closed_at_once(self):
        owner = ManualOwner()
        driver = fab_host.Driver(lambda **_options: owner, observe=None, windows=True)
        with self.assertRaises(BrowserUnavailable):
            driver.connect(threading.Event(), False)
        self.assertEqual(owner.closes, 1)
        self.assertIsNone(driver.connection)
        self.assertIsNone(driver.partial)

    def test_a_profile_that_needs_recovery_is_kept_for_it(self):
        owner = Owner()

        def factory(**_options):
            error = BrowserUnavailable('PROFILE_UNAVAILABLE', reason='PROFILE_RECOVERY_REQUIRED')
            error.owner = owner
            raise error
        driver = fab_host.Driver(factory, observe=None, windows=True)
        with self.assertRaises(BrowserUnavailable):
            driver.connect(threading.Event(), False)
        self.assertEqual(owner.closes, 0)
        self.assertIs(driver.partial, owner)
        self.assertEqual(driver.cleanup_reason, 'PROFILE_RECOVERY_REQUIRED')


class HostReportTests(unittest.TestCase):
    """The actual Host, Driver and Worker with synthetic owners: what the person and the console see after a failed
    open (review SHOULD and NIT: the old test drove Driver.connect twice and never reached the Library's Search)."""

    def run_open(self, factory):
        from test_native_fab_sign_in_again import settle
        host = fab_host.Host(factory, observe=None, session_factory=lambda value: None)
        self.addCleanup(lambda: (setattr(host.driver, 'partial', None), host.disconnect(), host.worker.join(host_waits.CAP_S),
                                 host.pump()))
        host.connect()
        settle(host)
        return host

    def test_a_failed_open_is_retried_by_the_librarys_search(self):
        from angelo_agent import fab_ui, library_host
        host = self.run_open(failing_factory(Owner(), 'TIMEOUT'))
        view = host.snapshot()
        self.assertEqual((view['status'], view['can_connect']), ('error', True))
        with patch.object(fab_ui, 'snapshot', return_value=view), \
                patch.object(library_host, 'fab_connect', return_value=view['request_id'] + 1) as connect:
            self.assertTrue(fab_ui.search(None, 'rock', fab_ui.epoch(view)))
        connect.assert_called_once()
        fab_ui._PENDING.clear()

    def test_the_first_failure_is_reported_even_when_its_cleanup_is_unresolved(self):
        """Review SHOULD: a startup failure whose owner can't drain went to CLEANUP_REQUIRED without the report."""
        from angelo_agent.fab_browser_cause import kept_cause
        owner = Owner(fails=True)

        def factory(**_options):
            raise kept_cause(BrowserUnavailable('TIMEOUT'), BrowserUnavailable('DRAIN_UNPROVED', reason='HELPERS_SURVIVED'),
                             owner)
        with patch('builtins.print') as printed:
            host = self.run_open(factory)
        self.assertEqual((host.view['status'], host.view['reason_code']), ('cleanup_required', 'CLEANUP_REQUIRED'))
        lines = [' '.join(str(item) for item in call.args) for call in printed.call_args_list]
        self.assertTrue(any('Fab TIMEOUT: the cleanup after it is unproved (DRAIN_UNPROVED/HELPERS_SURVIVED' in line
                            for line in lines), lines)
        owner.fails = False


class Clock:
    """Wall and thread-CPU clocks the test advances."""
    def __init__(self):
        self.wall = self.cpu = 100.0

    def monotonic(self):
        return self.wall

    def thread_time(self):
        return self.cpu


class StarvedInspectionTests(unittest.TestCase):
    def setUp(self):
        fab_posix_facts.require_posix()   # The POSIX profile store (fcntl); Windows has its own.
        global profile
        from angelo_agent import fab_browser_profile as profile

    def lease(self, outcomes, clock, cpu_share):
        """A stand-in lease whose check spends 3 s of wall time and ``cpu_share`` of it on the CPU per pass."""
        calls = []

        class Lease:
            def _inactive_checked(self, program):
                calls.append(program)
                clock.wall += 3.0
                clock.cpu += 3.0 * cpu_share
                outcome = outcomes[len(calls) - 1]
                if outcome is not None:
                    raise outcome
        return Lease(), calls

    def run_inactive(self, outcomes, cpu_share):
        clock = Clock()
        lease, calls = self.lease(outcomes, clock, cpu_share)
        from angelo_agent import fab_browser_profile_inactive as inactive   # ProfileLease._inactive's retry.
        with patch.object(inactive, 'time', clock), patch.object(inactive, '_thread_cpu', lambda: clock.cpu):
            try:
                profile.ProfileLease._inactive(lease, '/chrome')
                return None, calls
            except profile.ProfileUnavailable as error:
                return error.code, calls

    def test_a_starved_timeout_is_run_again(self):
        timeout = OwnershipUnavailable('Process inspection timeout')
        self.assertEqual(self.run_inactive([timeout, None], cpu_share=0.02), (None, ['/chrome'] * 2))

    def test_starvation_is_retried_at_most_twice(self):
        timeout = OwnershipUnavailable('Process inspection timeout')
        code, calls = self.run_inactive([timeout] * 3, cpu_share=0.02)
        self.assertEqual((code, len(calls)), ('PROFILE_INSPECTION_UNPROVED', 3))

    def test_a_timeout_that_used_the_cpu_is_not_retried(self):
        timeout = OwnershipUnavailable('Process inspection timeout')
        code, calls = self.run_inactive([timeout, None], cpu_share=0.9)
        self.assertEqual((code, len(calls)), ('PROFILE_INSPECTION_UNPROVED', 1))

    def test_the_check_runs_where_python_has_no_time_thread_time(self):
        # Angelo's bundled Python on macOS has no time.thread_time; calling it failed every macOS claim
        # (PROFILE_START_FAILED on Mac 1, fab-part2f). The thread clock comes from work_clock, or none at all.
        from types import SimpleNamespace
        from angelo_agent import fab_browser_profile_inactive as inactive, work_clock
        bare = SimpleNamespace(monotonic=Clock().monotonic, sleep=lambda seconds: None)
        lease, _calls = self.lease([None], Clock(), 0.0)
        with patch.object(inactive, 'time', bare):
            profile.ProfileLease._inactive(lease, '/chrome')
        with patch.object(work_clock, 'THREAD_CLOCK', None):
            self.assertIsNone(inactive._thread_cpu())
            self.assertFalse(inactive._starved(OwnershipUnavailable('Process inspection timeout'), 0.0, None))

    def test_other_refusals_are_never_retried(self):
        for error in (OwnershipUnavailable('Process inspection denied'), OSError('modeled'),
                      profile.ProfileUnavailable('PROFILE_IN_USE')):
            with self.subTest(error=error):
                code, calls = self.run_inactive([error, None], cpu_share=0.0)
                self.assertEqual(len(calls), 1)
                self.assertEqual(code, getattr(error, 'code', None) if isinstance(error, profile.ProfileUnavailable)
                                 else 'PROFILE_INSPECTION_UNPROVED')


if __name__ == '__main__':
    unittest.main()
