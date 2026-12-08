# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""A Fab sign-in attempt is one exact thing from its window opening to Check Sign-in (review 16549a8fe9b, MUST 1-4).

1. Check Sign-in acts only on the attempt the person saw: a click whose own pump applies the window's closure is
   refused; the worker never acknowledges without the open owner (never a fresh browser); and the hand-off proves the
   window still open under its lock, a proved closure being erased like a failed open and said (SIGN_IN_WINDOW_CLOSED).
2. macOS reads the recorded window's existence from the window server, as Linux asks X: Chrome left running with no
   window is a closed sign-in.
3. Only the person's own Quit (Blender's exit_pre) leaves the "unfinished sign-in" note, also when it stops a window
   still opening, and only after the erasure is proved; an add-on disable never does.
4. The hint before a sign-in opens follows the kept sign-in after every close (Disconnect erases one).
Stand-in owners only: no browser, profile folder, display or account.
"""
import suite_isolation  # noqa: F401

import os
import sys
import threading
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import team_library_fixtures  # noqa: F401
import host_test_policy  # noqa: E402
from host_waits import CAP_S  # noqa: E402
from angelo_agent import fab_host, fab_host_wiring, fab_login_transition as login, fab_ui
from angelo_agent import fab_browser_manual_connection as manual_module
from angelo_agent.fab_browser_process import BrowserUnavailable


class Manual:
    """A manual sign-in owner: begin_login shows the window; finish_manual_login is the hand-off."""
    login_mode = 'manual'

    def __init__(self, *, closed_at_check=False, fails_close=False, begin_error=None):
        self.closed_at_check, self.fails_close, self.begin_error = closed_at_check, fails_close, begin_error
        self.closes, self.idle_closed, self._store = [], threading.Event(), object()

    def begin_login(self, stop):
        if self.begin_error is not None:
            raise self.begin_error
        return dict(state='user_sign_in_pending')

    def service_idle(self, stop=None, *, seconds=.25):
        if self.idle_closed.is_set():
            raise BrowserUnavailable('MANUAL_WINDOW_CLOSED')

    def acknowledge_user_login(self, *, completed):
        return dict(state='user_reported_complete')

    def finish_manual_login(self, *, stop=None):
        if self.closed_at_check:
            error = BrowserUnavailable('MANUAL_WINDOW_CLOSED')
            error.owner = self
            raise error
        raise AssertionError('handed over a closed window')

    def close(self, **options):
        self.closes.append(options)
        if self.fails_close:
            raise BrowserUnavailable('DRAIN_UNPROVED')


def driver(owner, factory_calls=None):
    def factory(**_options):
        if factory_calls is not None:
            factory_calls.append(1)
        return owner
    made = fab_host.Driver(factory, observe=None)
    made.is_windows = False
    return made


class CheckSignInBindsTheAttemptTests(unittest.TestCase):
    def test_a_check_with_no_open_attempt_never_opens_a_browser(self):
        calls = []
        made = driver(Manual(), calls)
        with self.assertRaises(BrowserUnavailable) as caught:
            made.connect(threading.Event(), True)
        self.assertEqual(caught.exception.code, 'MANUAL_WINDOW_CLOSED')
        self.assertEqual(calls, [], 'no fresh sign-in window from a stale Check Sign-in')
        self.assertEqual(fab_host._reason(caught.exception), 'SIGN_IN_WINDOW_CLOSED')

    def test_a_window_closed_at_the_check_is_erased_and_said(self):
        owner = Manual(closed_at_check=True)
        made = driver(owner)
        made.connection = owner
        with self.assertRaises(BrowserUnavailable) as caught:
            made.connect(threading.Event(), True)
        self.assertEqual(caught.exception.code, 'MANUAL_WINDOW_CLOSED')
        self.assertEqual(owner.closes, [{}], 'erased through the same close as a failed open')
        self.assertIsNone(made.connection)
        self.assertIsNone(made.partial, 'its cleanup worked: Search can run again')
        self.assertFalse(made.cleanup_required)

    def test_an_unproved_erasure_at_the_check_is_kept_for_disconnect(self):
        owner = Manual(closed_at_check=True, fails_close=True)
        made = driver(owner)
        made.connection = owner
        with self.assertRaises(BrowserUnavailable):
            made.connect(threading.Event(), True)
        self.assertIs(made.partial, owner)

    def test_a_window_not_seen_open_keeps_the_same_attempt_for_another_check(self):
        """Review 9586101ad4b MUST 1: an unknown answer (a busy display) handed the attempt over; now only 'open'
        does, and unknown changes nothing."""
        owner = Manual()

        def finish(*, stop=None):
            error = BrowserUnavailable('MANUAL_WINDOW_UNPROVED')
            error.owner = owner
            raise error
        owner.finish_manual_login = finish
        made = driver(owner)
        made.connection = owner
        result = made.connect(threading.Event(), True)
        self.assertEqual((result['status'], result['reason_code']), ('sign_in_required', 'SIGN_IN_REQUIRED'))
        self.assertIs(made.connection, owner, 'the same sign-in stays open')
        self.assertEqual(owner.closes, [], 'nothing erased')
        self.assertIsNone(made.partial)

    def test_only_a_window_proved_open_is_handed_over(self):
        connection = manual_module.ManualConnection.__new__(manual_module.ManualConnection)
        retained = []
        browser = SimpleNamespace(_manual_auth_active=True, close=lambda **options: retained.append(options))
        connection.__dict__.update(_browser=browser, _store=None, _profile_store=None, _stop=None,
                                   _lock=threading.RLock(), _acknowledged=True, _transition_started=False,
                                   _replacement=None, _closed=False)
        with patch('angelo_agent.fab_browser_launch.display_changed', return_value=None), \
                patch('angelo_agent.fab_browser_platform._posix', return_value=True), \
                patch.object(manual_module.ManualConnection, '_window_state', return_value='unknown'), \
                self.assertRaises(BrowserUnavailable) as caught:
            connection.finish_manual_login()
        self.assertEqual(caught.exception.code, 'MANUAL_WINDOW_UNPROVED')
        self.assertEqual(retained, [])
        self.assertFalse(connection._transition_started, 'it can be checked again')

    def test_other_hand_off_failures_still_keep_the_exact_owner(self):
        owner = Manual()
        owner.finish_manual_login = lambda *, stop=None: (_ for _ in ()).throw(BrowserUnavailable('TIMEOUT'))
        made = driver(owner)
        made.connection = owner
        with self.assertRaises(login.TransitionFailed):
            made.connect(threading.Event(), True)
        self.assertTrue(made.cleanup_required)

    def test_the_hand_off_proves_the_window_open_under_its_lock(self):
        connection = manual_module.ManualConnection.__new__(manual_module.ManualConnection)
        retained = []
        browser = SimpleNamespace(_manual_auth_active=True, close=lambda **options: retained.append(options))
        connection.__dict__.update(_browser=browser, _store=None, _profile_store=None, _stop=None,
                                   _lock=threading.RLock(), _acknowledged=True, _transition_started=False,
                                   _replacement=None, _closed=False)
        with patch('angelo_agent.fab_browser_launch.display_changed', return_value=None), \
                patch('angelo_agent.fab_browser_platform._posix', return_value=True), \
                patch.object(manual_module.ManualConnection, '_window_state', return_value='closed'), \
                self.assertRaises(BrowserUnavailable) as caught:
            connection.finish_manual_login()
        self.assertEqual(caught.exception.code, 'MANUAL_WINDOW_CLOSED')
        self.assertIs(caught.exception.owner, connection)
        self.assertEqual(retained, [], 'nothing drained or retained')
        self.assertFalse(connection._transition_started)

    def test_a_stale_click_after_the_window_closed_is_refused_by_the_host(self):
        owner, calls = Manual(), []
        host = fab_host.Host(lambda **_options: calls.append(1) or owner, observe=lambda owner, stop: None,
                             session_factory=lambda observed: None)
        try:
            host.connect()
            self.assertTrue(host.job.done.wait(CAP_S))
            host.pump()
            self.assertEqual(host.view['status'], 'sign_in_required')
            owner.idle_closed.set()
            self.assertTrue(host.worker.join(CAP_S))
            for _ in range(int(CAP_S / .05)):   # The idle pass records the closure; only Main publishes it.
                if host.driver.connection is None:
                    break
                threading.Event().wait(.05)
            self.assertIsNone(host.connect(), 'the click was drawn for the open attempt, which is gone')
            self.assertEqual(host.view['reason_code'], 'SIGN_IN_WINDOW_CLOSED', 'the closure notice stays')
            self.assertEqual(calls, [1], 'no fresh sign-in window')
        finally:
            host.closed = True
            host.disconnect()
            host.worker.join(CAP_S)


class MacWindowPresenceTests(unittest.TestCase):
    def closed(self, present, *, linux=False, row=None, unreadable=False, others=()):
        connection = manual_module.ManualConnection.__new__(manual_module.ManualConnection)
        connection._browser, connection._window = SimpleNamespace(_pid=4242), 77
        self.connection = connection
        with patch('angelo_agent.fab_browser_platform._posix', return_value=True), \
                patch('angelo_agent.fab_browser_launch.display_changed', return_value=None), \
                patch('angelo_agent.fab_browser_ownership._linux', return_value=linux), \
                patch('angelo_agent.fab_browser_ownership.process',
                      return_value=None if unreadable else row if row is not None else {'pid': 4242, 'zombie': False}), \
                patch('angelo_agent.fab_browser_manual_window.browser_windows_macos',
                      return_value=None if others is None else list(others)), \
                patch('angelo_agent.fab_browser_manual_window.window_present_macos', return_value=present) as asked:
            return connection._window_state(.1), asked

    def test_check_sign_in_hands_over_a_moved_sign_in_and_refuses_when_no_window_is_left(self):
        """Check Sign-in needs a live window of the browser: the moved one counts, none left refuses (QA 12-01)."""
        for others, handed in (([88], True), ([], False)):
            with self.subTest(others=others):
                connection = manual_module.ManualConnection.__new__(manual_module.ManualConnection)
                drained = []
                browser = SimpleNamespace(_pid=4242, _manual_auth_active=True,
                                          close=lambda **options: drained.append(options) or (_ for _ in ()).throw(
                                              BrowserUnavailable('STOP_HERE')))
                connection.__dict__.update(_browser=browser, _store=None, _profile_store=None, _stop=None,
                                           _lock=threading.RLock(), _acknowledged=True, _transition_started=False,
                                           _replacement=None, _closed=False, _window=77)
                with patch('angelo_agent.fab_browser_platform._posix', return_value=True), \
                        patch('angelo_agent.fab_browser_platform.runtime_identity', return_value='old'), \
                        patch('angelo_agent.fab_browser_launch.display_changed', return_value=None), \
                        patch('angelo_agent.fab_browser_ownership._linux', return_value=False), \
                        patch('angelo_agent.fab_browser_ownership.process', return_value={'pid': 4242, 'zombie': False}), \
                        patch('angelo_agent.fab_browser_manual_window.window_present_macos', return_value=False), \
                        patch('angelo_agent.fab_browser_manual_window.browser_windows_macos', return_value=others), \
                        self.assertRaises(BrowserUnavailable) as caught:
                    browser._profile_lease = SimpleNamespace(identity=(1, 2), _row={'token': 't'})
                    connection.finish_manual_login()
                if handed:
                    self.assertEqual(drained, [{'retain_profile': True}], 'the moved sign-in is handed over')
                else:
                    self.assertEqual(caught.exception.code, 'MANUAL_WINDOW_CLOSED')
                    self.assertEqual(drained, [], 'nothing handed over')

    def test_only_windows_of_the_pinned_private_browser_are_followed_on_macos(self):
        """Coordinator 12-01: the followed window is only ever one of the private Chrome Angelo launched (its pinned
        leader PID; its own --user-data-dir is its own process), never the person's own browser or another Chrome
        profile. Linux's counterpart (only the relay's own connections of the pinned leader) is pinned in
        test_native_fab_linux_x11_relay (another relay's range, or a direct connection with the same PID: none)."""
        from angelo_agent import fab_browser_manual_window as mac
        rows = [(4242, 0, 11), (4243, 0, 12), (4242, 3, 13), (1, 0, 14), (4242, 0, 15)]   # (owner pid, layer, number)
        keys = {'kCGWindowOwnerPID': 'pid', 'kCGWindowLayer': 'layer', 'kCGWindowNumber': 'number'}
        items = [dict(pid=p, layer=l, number=n) for p, l, n in rows]

        class CF:
            def CFArrayGetCount(self, array): return len(items)
            def CFArrayGetValueAtIndex(self, array, index): return items[index]
            def CFDictionaryGetValue(self, item, key): return ('CFNumber', item[key])   # Never null, as CF is.
            def CFGetTypeID(self, value): return 1
            def CFNumberGetTypeID(self): return 1
            def CFNumberGetValue(self, value, kind, out):
                out._obj.value = value[1]
                return True
            def CFRelease(self, array): pass
        cg = SimpleNamespace(CGWindowListCopyWindowInfo=lambda option, window: object())
        with patch.object(mac, '_frameworks', return_value=(cg, CF(), keys)), \
                patch.object(mac.C, 'byref', side_effect=lambda value: SimpleNamespace(_obj=value)):
            self.assertEqual(mac.browser_windows_macos(4242), [11, 15], "the pinned leader's normal windows only")

    def test_linux_other_windows_are_proved_to_exist_and_an_incomplete_list_is_unknown(self):
        """Reviews f346746ec52 MUST 1-2 and 5e07d94fc23 MUST 1: a missing _NET_CLIENT_LIST (a window manager rebuilding
        it), even between two reads of it, read as "none left" and erased a live sign-in; a destroyed window still
        listed, its client's connection live, was followed and handed over. Through the real Connection.owned: the
        list is read once, every candidate must exist now and is never the window just proved gone."""
        import os
        from contextlib import contextmanager
        from angelo_agent import fab_browser_manual_window_linux as linux_window, fab_browser_x11 as x11
        relay = SimpleNamespace(proves=lambda display: True, client=lambda client: 42 if client > 1000 else None)
        for listed, alive, expected in ((None, {5, 6}, None),                  # No list: unknown, never closed.
                                        ([5, 6, 7, 8], {5, 6, 8}, [6, 8]),     # 7 listed but gone; 5 is "gone".
                                        ([5, 7], {5}, [])):                    # The last window really closed.
            with self.subTest(listed=listed):
                reads = []

                class Display:
                    owned = x11.Connection.owned

                    def listed(self, name, kind=33, *, required=False):
                        reads.append(required)   # The window manager drops the list right after the first read.
                        unset = listed is None or len(reads) > 1
                        return (None if required else []) if unset else list(listed)

                    def client(self, window):
                        return window + 1000, os.getpid()

                    def exists(self, window):
                        return window in alive   # The gone window 5 still answers: only ``gone`` drops it.

                @contextmanager
                def connect(environ=None, *, seconds=2):
                    yield Display()
                with patch.object(x11, 'connect', connect):
                    found = linux_window.browser_windows(42, relay=relay, gone=5)
                self.assertEqual(found, expected)
                self.assertEqual(reads, [True], 'one required read of the list')

    def test_macos_the_recorded_window_is_never_its_own_replacement(self):
        """Review 5e07d94fc23 SHOULD: the recorded window in the fallback list is dropped, whatever the list says."""
        state, _asked = self.closed(False, others=[77, 88])
        self.assertEqual((state, self.connection._window), ('open', 88))
        self.assertEqual(self.closed(False, others=[77])[0], 'closed', 'only the gone window listed: none left')

    def test_macos_an_unreadable_whole_list_is_unknown(self):
        from angelo_agent import fab_browser_manual_window as mac
        cf = SimpleNamespace(CFArrayGetCount=lambda array: 9000, CFRelease=lambda array: None)
        cg = SimpleNamespace(CGWindowListCopyWindowInfo=lambda option, window: object())
        with patch.object(mac, '_frameworks', return_value=(cg, cf, {})):
            self.assertIsNone(mac.browser_windows_macos(4242), 'past the cap: never "none left"')

    def test_a_sign_in_that_moves_to_another_window_of_the_browser_stays_open(self):
        """QA 12-01 (Epic's Google sign-in, Linux QA VM): "The Fab sign-in window closed" a minute in, twice, while the
        person was still signing in. The sign-in went on in another window of the same browser (Chrome's own new
        window, a tab dragged out, a popup left open). The recorded window is followed, never declared closed while
        the browser still has one; unknown stays unknown."""
        state, _asked = self.closed(False, others=[88])
        self.assertEqual(state, 'open')
        self.assertEqual(self.connection._window, 88, 'that window is the sign-in window now')
        self.assertEqual(self.closed(False, others=[])[0], 'closed', 'no window of the browser left')
        self.assertEqual(self.closed(False, others=None)[0], 'unknown')

    def test_macos_asks_the_window_server_for_the_recorded_window(self):
        state, asked = self.closed(False)
        self.assertEqual(state, 'closed', 'Chrome running with its sign-in window gone is a closed sign-in')
        asked.assert_called_once_with(4242, 77)
        self.assertEqual(self.closed(True)[0], 'open', 'a minimized or offscreen window is still there')
        self.assertEqual(self.closed(None)[0], 'unknown', 'unknown is never "closed" or "open"')
        self.assertEqual(self.closed(True, unreadable=True)[0], 'unknown', 'an unreadable process is no exit (4dcb MUST 4)')

    def test_an_exited_browser_is_closed_without_asking(self):
        state, asked = self.closed(True, row={'pid': 4242, 'zombie': True})
        self.assertEqual(state, 'closed')
        asked.assert_not_called()

    @unittest.skipUnless(sys.platform != 'darwin', host_test_policy.environment_skip(
        'the window server answers on macOS'))
    def test_elsewhere_the_window_server_is_unknown(self):
        from angelo_agent.fab_browser_manual_window import window_present_macos
        self.assertIsNone(window_present_macos(4242, 77))

    @unittest.skipUnless(sys.platform == 'darwin', host_test_policy.environment_skip(
        'the window server answers on macOS only'))
    def test_a_window_number_no_window_has_is_gone(self):
        from angelo_agent.fab_browser_manual_window import window_present_macos
        import os
        self.assertIs(window_present_macos(os.getpid(), 2 ** 32 - 2), False)


@unittest.skipIf(sys.platform == 'win32', host_test_policy.environment_skip(
    "the unfinished-sign-in note is macOS and Linux's (POSIX profile store)"))
class QuitNoteTests(unittest.TestCase):
    def test_quit_while_the_window_opens_leaves_the_note_after_the_erasure(self):
        for user_quit, fails_close, code, expected in (
                (True, False, 'CANCELLED', 1), (False, False, 'CANCELLED', 0), (True, True, 'CANCELLED', 0),
                (True, False, 'MANUAL_WINDOW_NOT_READY', 0)):   # Another failure overlapping the Quit: no note.
            with self.subTest(user_quit=user_quit, fails_close=fails_close, code=code):
                owner = Manual(begin_error=BrowserUnavailable(code), fails_close=fails_close)
                made = driver(owner)
                made.factory = lambda made=made, user_quit=user_quit, **_options: (   # The Quit during this attempt.
                    setattr(made, 'quit_cancelled', user_quit) or owner)
                with patch('angelo_agent.fab_browser_profile_allocation.note_unfinished') as note, \
                        self.assertRaises(BrowserUnavailable):
                    made.connect(threading.Event(), False)
                self.assertEqual(note.call_count, expected)
                if expected:
                    note.assert_called_once_with(owner._store)

    def test_quit_while_the_browser_starts_leaves_the_note(self):
        """Review 9586101ad4b MUST 2: Chrome can show its window before the factory returns; a Quit there erased the
        profile inside the factory and wrote nothing."""
        for spawned, expected in ((True, 1), (False, 0)):
            with self.subTest(spawned=spawned):
                store = object()

                def factory(**_options):
                    made.quit_cancelled = True   # The Quit lands while Chrome starts.
                    error = BrowserUnavailable('CANCELLED')
                    if spawned:
                        error.manual_store = store
                    raise error
                made = fab_host.Driver(factory, observe=None)
                made.is_windows = False
                with patch('angelo_agent.fab_browser_profile_allocation.note_unfinished') as note, \
                        self.assertRaises(BrowserUnavailable):
                    made.connect(threading.Event(), False)
                self.assertEqual(note.call_count, expected)

    def test_quit_while_a_spawned_open_proves_its_window_leaves_the_note_through_the_host(self):
        """Review 1e91e333a32 MUST 1: the worker saw the job cancelled and erased the attempt before Main recorded the
        Quit, so the note was skipped. The cause is recorded under the lock before either stop can be seen."""
        entered, notes, seen = threading.Event(), [], []

        class Opening(Manual):
            def begin_login(self, stop):
                entered.set()
                while not stop.is_set():   # Chrome's window is up; Angelo is still proving it.
                    threading.Event().wait(.001)
                seen.append(host.driver.quit_cancelled)   # At the first observable stop: the cause is already known.
                raise BrowserUnavailable('CANCELLED')
        owner = Opening()
        host = fab_host.Host(lambda **_options: owner, observe=lambda owner, stop: None,
                             session_factory=lambda observed: None)
        host.driver.is_windows = False
        try:
            with patch('angelo_agent.fab_browser_profile_allocation.note_unfinished',
                       side_effect=lambda store: notes.append(store)):
                host.connect()
                self.assertTrue(entered.wait(CAP_S))
                seen_at_set = []
                for event in (host.job.cancel, host.driver.lifetime):   # The cause at the very moment each is set.
                    event.set = (lambda original: lambda: (seen_at_set.append(host.driver.quit_cancelled),
                                                           original()))(event.set)
                host.driver.user_quit = True   # exit_pre: the person's own Quit.
                host.closed = True
                host._close(fab_host.CloseDisposition.QUIT)
                self.assertTrue(host.worker.join(CAP_S))
            self.assertTrue(seen_at_set and all(seen_at_set), 'recorded before any stop is set (106c SHOULD)')
            self.assertEqual(seen, [True], 'the Quit was recorded before the stop could be seen (5a95 SHOULD)')
            self.assertEqual(notes, [owner._store], 'said once at the next launch')
        finally:
            host.closed = True
            host.worker.join(CAP_S)

    def test_shutdown_passes_whether_the_person_quit(self):
        seen = []
        owner = Manual()
        owner.close_normal_shutdown = lambda **options: seen.append(options)
        for user_quit in (True, False):
            made = driver(owner)
            made.connection, made.quit_cancelled = owner, user_quit
            made.close(fab_host.CloseDisposition.QUIT)
        self.assertEqual(seen, [{'user_quit': True}, {'user_quit': False}])

    def test_an_add_on_disable_writes_no_note(self):
        connection = manual_module.ManualConnection.__new__(manual_module.ManualConnection)
        connection._browser, connection._transition_started, connection._store = (
            SimpleNamespace(_manual_auth_active=True), False, object())
        with patch.object(manual_module.ManualConnection, 'close', return_value=None), \
                patch('angelo_agent.fab_browser_platform._posix', return_value=True), \
                patch('angelo_agent.fab_browser_profile_allocation.note_unfinished') as note:
            connection.close_normal_shutdown(user_quit=False)
            note.assert_not_called()
            connection.close_normal_shutdown(user_quit=True)
            note.assert_called_once_with(connection._store)
            note.reset_mock()   # Quit after Chrome started, before its window was shown (review 4dcb6bc8026 MUST 1).
            connection._browser = SimpleNamespace(_manual_auth_active=False, _spawn_attempted=True)
            connection.close_normal_shutdown(user_quit=True)
            note.assert_called_once_with(connection._store)

    def test_the_first_cancellation_names_its_cause(self):
        """Review 4dcb6bc8026 MUST 1: a Disconnect that cancelled first was attributed to a later Quit."""
        made = driver(Manual())
        made.user_quit = True
        made.cancel(False)   # Disconnect first.
        made.cancel(True)    # Then Quit.
        self.assertFalse(made.quit_cancelled)
        made.lifetime = threading.Event()
        made.cancel(True)
        self.assertTrue(made.quit_cancelled)

    def test_exit_pre_marks_the_persons_quit(self):
        host = SimpleNamespace(driver=SimpleNamespace(user_quit=False, is_windows=False))
        with patch.object(fab_host, '_host', host):
            fab_host._exit_pre(True)
            self.assertTrue(host.driver.user_quit)
            fab_host._exit_pre(False)
            self.assertFalse(host.driver.user_quit)


class HintAfterCloseTests(unittest.TestCase):
    def test_the_hint_reads_the_kept_sign_in(self):
        # The store is given, so the profile module is only imported: a stand-in lets the POSIX branch run on a Windows
        # host too, where fab_browser_profile can't import (fcntl; vm-ci win-3 on 43a108ad9ea).
        profile = SimpleNamespace(ProfileStore=None)
        with patch('angelo_agent.fab_browser_platform._posix', return_value=True), \
                patch.dict(sys.modules, {'angelo_agent.fab_browser_profile': profile}):
            self.assertEqual(fab_host_wiring.kept_hint(SimpleNamespace(_binding=lambda: None)), [True])
            self.assertEqual(fab_host_wiring.kept_hint(SimpleNamespace(_binding=lambda: {'state': 'retained'})), [])
            self.assertIsNone(fab_host_wiring.kept_hint(SimpleNamespace(_binding=lambda: 1 / 0)), 'unreadable')
        with patch('angelo_agent.fab_browser_platform._posix', return_value=False):
            self.assertIsNone(fab_host_wiring.kept_hint(SimpleNamespace(_binding=lambda: None)))

    def test_disconnect_refreshes_the_hint(self):
        host = fab_host.Host(lambda **_options: Manual(), observe=lambda owner, stop: None,
                             session_factory=lambda observed: None)
        try:
            with patch.object(fab_ui, '_NO_KEPT_SIGN_IN', []), \
                    patch('angelo_agent.fab_host_wiring.kept_hint', return_value=[True]):
                host.disconnect()
                self.assertTrue(host.job.done.wait(CAP_S))
                host.pump()
                self.assertEqual(fab_ui._NO_KEPT_SIGN_IN, [True], 'Disconnect erased the kept sign-in')
                self.assertEqual(host.view['status'], 'disconnected')
        finally:
            host.closed = True
            host.worker.join(CAP_S)


class HintAfterReopenTests(unittest.TestCase):
    def test_every_connect_and_close_publishes_the_hint_read_after_it(self):
        """Review 9586101ad4b MUST 3, 4dcb6bc8026 MUST 2: a reopen, a failed open that erased, a Check Sign-in that
        erased a closed window: the hint is read on the worker after the job, even when it raised."""
        made = driver(Manual())

        def fails(_cancel):
            raise BrowserUnavailable('TIMEOUT')
        with patch('angelo_agent.fab_host_wiring.kept_hint', return_value=[True]):
            with self.assertRaises(BrowserUnavailable):
                fab_host._with_hint(fails, made)(threading.Event())
        self.assertEqual(made.take_hint(), [True])

    def test_the_newest_reading_wins_whatever_main_reads_first(self):
        """Review f9a96a81c71 MUST 3: an older job's reading overwrote a newer idle one in the pump."""
        owner = Manual()
        made = driver(owner)
        made.publish_hint([])   # The connect job read a pending binding.
        owner.idle_closed.set()
        made.connection = owner
        with patch('angelo_agent.fab_host_wiring.kept_hint', return_value=[True]):
            self.assertFalse(made.service_idle())   # The idle closure erased it, read after.
        self.assertFalse(made.take_idle_failure())
        self.assertEqual(made.take_hint(), [True])
        self.assertIsNone(made.take_hint(), 'taken once')
        made.publish_hint(None)
        self.assertIsNone(made.take_hint(), 'no reading changes nothing')

    def test_a_cancellation_before_the_lifetime_is_replaced_is_never_the_quits(self):
        """Review f9a96a81c71 MUST 1: Disconnect cancelled the job just before connect replaced the lifetime; a Quit
        during the erasure then claimed it."""
        made = driver(Manual())
        made.user_quit = True
        cancel = threading.Event()
        cancel.set()   # Disconnect's replacement cancelled this job first.
        with self.assertRaises(Exception):
            made.connect(cancel, False)
        made.cancel(True)   # Then Quit.
        self.assertFalse(made.quit_cancelled)


class StatedLimitsFailClosedTests(unittest.TestCase):
    """Review 16549a8fe9b MUST 10, a stated limit for 2.2.0 that must fail closed (coordinator ruling 12-01); MUST 5
    is pinned in test_native_fab_linux_private.py, MUST 6, 7 and 9 in test_native_fab_linux_owners.py and
    test_native_fab_linux_x11_relay.py."""

    def test_the_relay_admits_only_the_pinned_leader_and_its_installed_descendants(self):
        """Review 9586101ad4b MUST 6: kernel parentage up to the exact pinned leader, programs of its installation."""
        from angelo_agent import fab_browser_launch as launch
        bundle = '/opt/google/chrome/'
        rows = {10: dict(pid=10, parent=os.getpid(), group=10, start='1', zombie=False, program=bundle + 'chrome'),
                12: dict(pid=12, parent=10, group=10, start='2', zombie=False, program=bundle + 'chrome'),
                13: dict(pid=13, parent=12, group=10, start='3', zombie=False, program=bundle + 'chrome'),
                20: dict(pid=20, parent=1, group=20, start='4', zombie=False, program=bundle + 'chrome'),
                21: dict(pid=21, parent=10, group=10, start='5', zombie=False, program='/usr/bin/xterm'),
                22: dict(pid=22, parent=21, group=10, start='6', zombie=False, program=bundle + 'chrome')}
        owner = SimpleNamespace(leader=10, bundle=bundle, spawned=(10, '1', bundle + 'chrome'))
        with patch('angelo_agent.fab_browser_ownership.process', side_effect=lambda pid, deadline, **_: rows.get(pid)):
            admits = launch.relay_admits(owner)
            self.assertEqual([pid for pid in (10, 12, 13, 20, 21, 22, 99) if admits(pid)], [10, 12, 13])
            owner.spawned = (10, '1', bundle + 'other')
            self.assertFalse(admits(12), 'a leader that is no longer the pinned program admits no one')

    def test_a_relay_whose_close_raises_stays_the_browsers(self):
        from angelo_agent import fab_browser_launch as launch

        class Relay:
            def check(self):
                return None

            def close(self):
                raise OSError('teardown failed')
        relay = Relay()
        browser = SimpleNamespace(_relay=relay)
        with self.assertRaises(OSError):
            launch.close_relay(browser)
        self.assertIs(browser._relay, relay, 'kept to retry, never dropped')


if __name__ == '__main__':
    unittest.main()
