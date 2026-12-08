# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Fab panel says a browser is missing before any Search (fab_browser_presence, fab_ui.shown_reason).

Stand-in browser discovery and clocks: no browser, no network. The probe runs off the calling thread, never blocks
the caller, refreshes a stale answer, and treats an unknown answer as "not missing".
"""
import suite_isolation  # noqa: F401

import threading
import unittest
from unittest.mock import patch

import host_waits  # noqa: E402
import team_library_fixtures  # noqa: F401
from angelo_agent import fab_browser_platform, fab_browser_presence as presence, fab_ui
from angelo_agent.fab_browser_process import BrowserUnavailable


def settle():
    def idle():
        with presence._lock:
            return not presence._state['running']
    host_waits.until(idle, what='the browser presence probe')


class PresenceTests(unittest.TestCase):
    def setUp(self):
        presence._state.update(missing=None, checked=None, running=False)

    def answer(self, outcome):
        def locate():
            if isinstance(outcome, BaseException):
                raise outcome
            return outcome
        with patch.object(fab_browser_platform, 'chrome_program', side_effect=locate):
            first = presence.missing()
            settle()
            return first, presence.missing()

    def test_first_call_never_blocks_and_the_answer_follows(self):
        self.assertEqual(self.answer('/opt/google/chrome/chrome'), (None, False))
        presence._state.update(missing=None, checked=None, running=False)
        self.assertEqual(self.answer(BrowserUnavailable('CHROME_REQUIRED')), (None, True))

    def test_unknown_is_never_missing(self):
        for outcome in (BrowserUnavailable('PLATFORM_UNVERIFIED'), RuntimeError('modeled')):
            with self.subTest(outcome=outcome):
                presence._state.update(missing=None, checked=None, running=False)
                self.assertEqual(self.answer(outcome), (None, None))

    def test_the_probe_runs_off_the_calling_thread(self):
        seen = []
        with patch.object(fab_browser_platform, 'chrome_program',
                          side_effect=lambda: seen.append(threading.current_thread()) or '/chrome'):
            presence.missing()
            settle()
        self.assertEqual(len(seen), 1)
        self.assertIsNot(seen[0], threading.current_thread())

    def test_a_stale_answer_is_refreshed_and_a_fresh_one_reused(self):
        calls = []
        with patch.object(fab_browser_platform, 'chrome_program', side_effect=lambda: calls.append(1) or '/chrome'):
            presence.missing(); settle()
            presence.missing(); settle()
            self.assertEqual(len(calls), 1)   # Fresh: reused.
            presence._state['checked'] -= presence.REFRESH_S
            presence.missing(); settle()
            self.assertEqual(len(calls), 2)   # Stale: asked again, so a browser installed meanwhile is noticed.


class WakeTests(unittest.TestCase):
    """Review SHOULD: the probe published into a cache without waking the Library, so a panel drawn before it finished
    kept its first state until another redraw. The Library's main-thread tick redraws once the answer changes."""

    def test_a_changed_answer_is_taken_once_and_probing_lasts_until_then(self):
        presence._state.update(missing=None, checked=None, running=False, changed=False)
        self.addCleanup(presence._state.update, missing=None, checked=None, running=False, changed=False)
        with patch.object(fab_browser_platform, 'chrome_program', return_value='/chrome'):
            presence.missing()
            self.assertTrue(presence.probing())
            settle()
        self.assertTrue(presence.probing(), 'answered, not yet shown')
        self.assertTrue(presence.take_changed())
        self.assertFalse(presence.take_changed())
        self.assertFalse(presence.probing())
        presence._state['checked'] -= presence.REFRESH_S
        with patch.object(fab_browser_platform, 'chrome_program', return_value='/chrome'):
            presence.missing(); settle()
        self.assertFalse(presence.take_changed(), 'the same answer again changes nothing')


class ShownReasonTests(unittest.TestCase):
    def setUp(self):
        patcher = patch.object(fab_ui, '_NO_KEPT_SIGN_IN', [])   # A kept sign-in: no hint (an earlier Host's close).
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_shown_reason(self):
        with patch.object(presence, 'missing', return_value=True):
            self.assertEqual(fab_ui.shown_reason({'status': 'disconnected'}), 'BROWSER_REQUIRED')
            self.assertEqual(fab_ui.shown_reason({'status': 'error', 'reason_code': 'TIMEOUT'}), 'TIMEOUT')
            self.assertIsNone(fab_ui.shown_reason({'status': 'connected'}))
        for answer in (False, None):
            with patch.object(presence, 'missing', return_value=answer):
                self.assertIsNone(fab_ui.shown_reason({'status': 'disconnected'}))


if __name__ == '__main__':
    unittest.main()
