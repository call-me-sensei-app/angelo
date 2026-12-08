# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Opening Fab's browser: the first failure stays the cause when the cleanup after it is unproved.

Published 2.1.0 on macOS 26 reported a start TIMEOUT only as the drain's DRAIN_UNPROVED. Every open path keeps the
first code, carries the cleanup's code and reason, and keeps the owner the host must still clean up.
Stand-in browsers only: no process, pipe or profile.
"""
import suite_isolation  # noqa: F401

from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
from angelo_agent import fab_browser_connection as connection
from angelo_agent.fab_browser_cause import kept_cause
from angelo_agent.fab_browser_process import BrowserUnavailable

import fab_posix_facts  # noqa: E402


def drain_refusal(owner):
    refused = BrowserUnavailable('DRAIN_UNPROVED', reason='HELPER_OWNERSHIP_UNKNOWN')
    refused.owner = owner
    return refused


class TimingOutBrowser:
    """Starts, then its first protocol call times out; its drain cannot be proved."""
    closes = 0

    def call(self, method, params=None, **options):
        raise BrowserUnavailable('TIMEOUT')

    def close(self, **options):
        self.closes += 1
        raise drain_refusal(self)


class KeptCauseTests(unittest.TestCase):
    def test_first_code_cleanup_code_reason_and_owner(self):
        owner = object()
        kept = kept_cause(BrowserUnavailable('TIMEOUT'), drain_refusal(owner), owner)
        self.assertEqual((kept.code, kept.reason, kept.cleanup_code, kept.cleanup_reason, kept.owner),
                         ('TIMEOUT', 'HELPER_OWNERSHIP_UNKNOWN', 'DRAIN_UNPROVED', 'HELPER_OWNERSHIP_UNKNOWN', owner))

    def test_first_reason_wins_over_the_cleanup_reason(self):
        kept = kept_cause(BrowserUnavailable('PROFILE_UNAVAILABLE', reason='PROFILE_BUSY'), drain_refusal(None), None)
        self.assertEqual((kept.code, kept.reason), ('PROFILE_UNAVAILABLE', 'PROFILE_BUSY'))

    def test_override_and_fallback_codes(self):
        self.assertEqual(kept_cause(OSError(), drain_refusal(None), None, fallback='START_FAILED').code, 'START_FAILED')
        self.assertEqual(kept_cause(BrowserUnavailable('CHROMIUM_CHANGED'), drain_refusal(None), None,
                                    code='CHROMIUM_CHANGED', fallback='START_FAILED').code, 'CHROMIUM_CHANGED')
        self.assertEqual(kept_cause(KeyboardInterrupt(), object(), None).cleanup_code, 'CLEANUP_UNPROVED')


class OpenPathTests(unittest.TestCase):
    def setUp(self):
        fab_posix_facts.require_posix()

    def test_connection_constructor_reports_the_timeout_not_the_drain(self):
        browser = TimingOutBrowser()
        with self.assertRaises(BrowserUnavailable) as caught:
            connection.Connection(browser_factory=lambda root: browser)
        error = caught.exception
        self.assertEqual((error.code, error.cleanup_code), ('TIMEOUT', 'DRAIN_UNPROVED'))
        self.assertIs(error.owner, browser)
        self.assertEqual(error.operation_failure['phase'], 'download_denial')

    def test_open_profile_connection_keeps_the_first_cause_through_its_own_cleanup(self):
        class Lease:
            def close(self):
                raise ValueError('modeled profile failure')
        lease = Lease()
        with patch.object(connection.platform_owner, '_platform_name', return_value='darwin'), \
                patch.object(connection, 'Connection', side_effect=BrowserUnavailable('TIMEOUT')):
            with self.assertRaises(BrowserUnavailable) as caught:
                connection._open_profile_connection(lease, '/fixture/Chrome', store=None, stop=None)
        error = caught.exception
        self.assertEqual((error.code, error.cleanup_code), ('TIMEOUT', 'PROFILE_CLEANUP_UNPROVED'))
        self.assertIs(error.owner, lease)

    def test_open_profile_connection_after_a_kept_constructor_failure(self):
        class Process(TimingOutBrowser):
            def __init__(self, root, *, program=None, profile_lease=None):
                pass
        with patch.object(connection.platform_owner, '_platform_name', return_value='darwin'), \
                patch.object(connection.platform_owner, 'browser_type', return_value=Process):
            with self.assertRaises(BrowserUnavailable) as caught:
                connection._open_profile_connection(object(), '/fixture/Chrome', store=None, stop=None)
        error = caught.exception
        self.assertEqual((error.code, error.cleanup_code), ('TIMEOUT', 'DRAIN_UNPROVED'))
        self.assertIsInstance(error.owner, Process)
        self.assertEqual(error.owner.closes, 2)   # The constructor's cleanup, then the factory's.


if __name__ == '__main__':
    unittest.main()
