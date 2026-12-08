# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's navigations ride out Chrome's transient verifier and network changes, and nothing else (fab_browser_navigation).
No browser: a stand-in records each Page.navigate."""
import suite_isolation  # noqa: F401
from pathlib import Path
import sys
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import fab_browser_navigation as navigation  # noqa: E402


class Browser:
    def __init__(self, *errors):
        self.errors, self.calls = list(errors), []

    def call(self, method, params, **options):
        self.calls.append((method, params, options))
        error = self.errors.pop(0) if self.errors else None
        return {'frameId': 'f'} if error is None else {'errorText': error}


class NavigationTests(unittest.TestCase):
    def test_a_verifier_or_network_change_is_navigated_again(self):
        for error in sorted(navigation.TRANSIENT):
            with self.subTest(error=error):
                browser = Browser(error)
                self.assertEqual(navigation.navigate(browser, 'https://www.fab.com/', session='s'), {'frameId': 'f'})
                self.assertEqual(len(browser.calls), 2)
                method, params, options = browser.calls[1]
                self.assertEqual((method, params, options['session']), ('Page.navigate', {'url': 'https://www.fab.com/'}, 's'))
                self.assertLessEqual(options['seconds'], browser.calls[0][2]['seconds'], 'what is left of one deadline')

    def test_other_errors_and_a_lasting_change_return_as_they_are(self):
        browser = Browser('net::ERR_NAME_NOT_RESOLVED')
        self.assertEqual(navigation.navigate(browser, 'u', session='s')['errorText'], 'net::ERR_NAME_NOT_RESOLVED')
        self.assertEqual(len(browser.calls), 1)
        browser = Browser(*['net::ERR_NETWORK_CHANGED'] * 5)
        self.assertEqual(navigation.navigate(browser, 'u', session='s')['errorText'], 'net::ERR_NETWORK_CHANGED')
        self.assertEqual(len(browser.calls), navigation.ATTEMPTS)

    def test_a_stopped_caller_is_not_navigated_again(self):
        stop = threading.Event()
        stop.set()
        browser = Browser('net::ERR_CERT_VERIFIER_CHANGED')
        navigation.navigate(browser, 'u', session='s', stop=stop)
        self.assertEqual(len(browser.calls), 1)


class SharedDeadlineTests(unittest.TestCase):
    def test_attempts_share_one_deadline_and_never_sleep(self):
        clock = [100.0]
        browser = Browser(*['net::ERR_NETWORK_CHANGED'] * 5)
        original = browser.call

        def slow(method, params, **options):
            clock[0] += 4   # Each attempt takes 4 s of a 10 s budget.
            return original(method, params, **options)
        browser.call = slow
        with patch.object(navigation.time, 'monotonic', side_effect=lambda: clock[0]), \
                patch.object(navigation.time, 'sleep', side_effect=AssertionError('slept')):
            navigation.navigate(browser, 'u', session='s', seconds=10)
        self.assertEqual([round(call[2]['seconds'], 2) for call in browser.calls], [10, 6, 2])


if __name__ == '__main__':
    unittest.main()
