# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""A browser whose running leader fails its signature check never stays open (break-it closing pass, part 1, item 1).

The leader is pinned before the check, SIGKILLed at once when refused (Angelo's own unreaped child), then drained and
reaped through close in both modes, and the refusal stays the cause even when the drain is unproved. Stand-in process
facts as in test_native_fab_browser_manual.py; no browser, signal or network."""
import suite_isolation  # noqa: F401
from contextlib import contextmanager
import os
from pathlib import Path
import signal
import sys
import tempfile
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import fab_posix_facts  # noqa: E402
fab_posix_facts.require_posix()
setUpModule, tearDownModule = fab_posix_facts.module_fixture()
from angelo_agent import fab_browser_launch as launch  # noqa: E402
from angelo_agent import fab_browser_process as process  # noqa: E402
from angelo_agent import fab_browser_profile as profile  # noqa: E402
from angelo_agent import fab_browser_signature as signature  # noqa: E402
from angelo_agent import private_roots  # noqa: E402
from angelo_agent.fab_browser_ownership import ProcessOwner  # noqa: E402

SHORT_TMP = '/private/tmp' if sys.platform == 'darwin' else None
PID = 100000001


class UnverifiedLeaderTests(unittest.TestCase):
    @contextmanager
    def start(self, manual, *, verified, drain_error=None):
        events = []
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
            root = Path(name)
            program = root / 'Fixture.app/Contents/MacOS/Chrome'
            program.parent.mkdir(parents=True)
            program.write_bytes(b'fixture-not-executed')
            row = dict(pid=PID, parent=os.getpid(), group=PID, start='fixture-start', program=str(program),
                       zombie=False)

            def drained(*args, **_kwargs):
                browser = args[0] if args and isinstance(args[0], process.BrowserProcess) else None
                events.append(('drain', browser))
                if drain_error is not None and len([event for event in events if event[0] == 'drain']) == 1:
                    raise drain_error   # The first drain only: a later close finishes it.

            def killed(pid, number):
                events.append(('kill', pid, number))
            with patch.object(private_roots, 'scratch_root', return_value=root / 'scratch'), \
                    patch.object(profile, 'snapshot', return_value={}), \
                    patch.object(process, 'process', return_value=row), \
                    patch.object(process.os, 'posix_spawn', return_value=PID), \
                    patch.object(ProcessOwner, 'drain', side_effect=lambda: drained()), \
                    patch('angelo_agent.fab_browser_manual_close.drain_manual', side_effect=drained), \
                    patch('angelo_agent.fab_browser_manual_close.retire_singletons', return_value=None), \
                    patch.object(process.os, 'waitpid', return_value=(PID, 0)), \
                    patch.object(process.BrowserProcess, '_record', return_value=None), \
                    patch.object(process, 'program_refusal', return_value=None), \
                    patch.object(launch, '_checks_running', return_value=True), \
                    patch.object(signature, 'running_signed', return_value=verified) as checked, \
                    patch.object(launch.os, 'kill', side_effect=killed):
                (root / 'scratch').mkdir(mode=0o700)
                store = profile.ProfileStore(root / 'connections', scratch=root / 'scratch') if manual else None
                lease = store.create() if manual else None
                try:
                    yield (lambda: process.BrowserProcess(program=str(program), profile_lease=lease,
                                                          manual_login=manual)), events, checked
                finally:
                    if store is not None and store._binding() is not None:
                        store.resume().cancel_pending(str(program))
            private_roots.prune()

    def test_a_refused_leader_is_killed_then_drained_in_both_modes(self):
        for manual in (True, False):
            with self.subTest(manual=manual), self.start(manual, verified=False) as (open_browser, events, checked):
                with self.assertRaises(process.BrowserUnavailable) as caught:
                    open_browser()
                self.assertEqual(caught.exception.code, 'CHROME_UNVERIFIED')
                checked.assert_called_once()
                self.assertEqual(checked.call_args.args[0], PID)
                self.assertEqual(events[0], ('kill', PID, signal.SIGKILL), 'killed before anything else')
                self.assertEqual([event[0] for event in events], ['kill', 'drain'], 'then drained and reaped')
                if manual:   # The leader was pinned before the check, so the manual drain can prove it.
                    browser = events[1][1]
                    self.assertIsNotNone(browser._leader_identity)
                    self.assertEqual(browser._owner.spawned, browser._leader_identity)   # Pinned at spawn.
                    self.assertIsNone(browser._pid, 'reaped')

    def test_the_refusal_stays_the_cause_when_the_drain_is_unproved(self):
        unproved = process.BrowserUnavailable('DRAIN_UNPROVED', reason='MANUAL_LEASE_UNPROVED')
        with self.start(True, verified=False, drain_error=unproved) as (open_browser, events, _checked):
            with self.assertRaises(process.BrowserUnavailable) as caught:
                open_browser()
            self.assertEqual((caught.exception.code, caught.exception.reason),
                             ('CHROME_UNVERIFIED', 'MANUAL_LEASE_UNPROVED'))
            self.assertIs(type(caught.exception.owner), process.BrowserProcess, 'its owner can still be closed')
            self.assertEqual(events[0], ('kill', PID, signal.SIGKILL))
            caught.exception.owner.close()   # The owner the refusal carries finishes the drain.
            self.assertIsNone(caught.exception.owner._pid, 'reaped')

    def test_a_verified_leader_is_kept(self):
        for manual in (True, False):
            with self.subTest(manual=manual), self.start(manual, verified=True) as (open_browser, events, _checked):
                browser = open_browser()
                self.assertEqual(events, [])
                browser.close()
                self.assertEqual([event[0] for event in events], ['drain'])

    def test_no_check_and_no_signal_where_the_running_check_does_not_apply(self):
        with patch.object(launch.sys, 'platform', 'linux'), patch.object(launch.os, 'kill') as kill, \
                patch.object(signature, 'running_signed') as checked:
            self.assertIsNone(launch.refuse_running(PID, '/opt/google/chrome/chrome'))
        kill.assert_not_called()
        checked.assert_not_called()


if __name__ == '__main__':
    unittest.main()
