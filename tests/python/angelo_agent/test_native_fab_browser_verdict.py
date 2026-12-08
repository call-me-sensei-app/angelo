# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Chrome's full signature check reused while the bundle is unchanged, and run ahead after scripts
(fab_browser_verdict; break-it closing pass, part 2: the maintainer's (b)+(c)). Real files in a temporary bundle; the
full check itself is a stand-in (the real one runs in test_native_fab_chromium_macos on macOS)."""
import suite_isolation  # noqa: F401
import ast
import os
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import fab_posix_facts  # noqa: E402  The POSIX owners: macOS and Linux; Windows has its own.
import file_times  # noqa: E402  A stamp put back exactly, or an error (file_times.py).
from host_waits import CAP_S  # noqa: E402  A completion wait's cap: only a hang reaches it.
fab_posix_facts.require_posix()
from angelo_agent import fab_browser_launch as launch  # noqa: E402
from angelo_agent import fab_browser_signature as signature  # noqa: E402
from angelo_agent import fab_browser_verdict as verdict  # noqa: E402

ADDON = Path(__file__).resolve().parents[3] / 'scripts/addons_core/angelo_agent'
VERSION = (131, 0, 6778, 86)


def settle(app):
    """Wait until every entry's times have left their clock step, as an installed bundle's long have: a snapshot then
    sees every later write (a 16 ms tick on Linux's disk file systems, none on APFS)."""
    from angelo_agent import change_clock
    with change_clock.awaited():
        change_clock.settle_all([os.lstat(os.path.join(folder, name)) for folder, folders, files in os.walk(app)
                                 for name in folders + files] + [os.lstat(app)])


class Chrome:
    """A Chrome-shaped bundle in a resolved temporary folder, with a counting stand-in full check."""

    def __init__(self, test, flags=verdict.HARDENED, passed=True):
        folder = tempfile.TemporaryDirectory()
        test.addCleanup(folder.cleanup)
        self.app = Path(os.path.realpath(folder.name)) / 'Google Chrome.app'
        (self.app / 'Contents' / 'MacOS').mkdir(parents=True)
        (self.app / 'Contents' / 'Frameworks').mkdir()
        self.program = str(self.app / 'Contents' / 'MacOS' / 'Google Chrome')
        Path(self.program).write_bytes(b'chrome')
        (self.app / 'Contents' / 'Frameworks' / 'Helper').write_bytes(b'helper')
        settle(self.app)
        self.flags, self.passed, self.calls, self.during = flags, passed, 0, None
        for patcher in (patch.object(verdict.sys, 'platform', 'darwin'), patch.object(verdict, '_verdict', None),
                        patch.object(signature, '_floor', None),
                        patch.object(signature, '_static_facts', side_effect=self.full)):
            patcher.start()
            test.addCleanup(patcher.stop)

    def full(self, app, requirement):
        self.calls += 1
        assert requirement == signature.REQUIREMENT
        if self.during is not None:
            self.during()
        return (True, VERSION, self.flags) if self.passed else (False, None, 0)


class SnapshotTests(unittest.TestCase):
    def setUp(self):
        self.chrome = Chrome(self)
        self.helper = self.chrome.app / 'Contents' / 'Frameworks' / 'Helper'

    def test_equal_while_nothing_changes_and_different_after_any_change(self):
        app = self.chrome.app
        changes = {
            'write': lambda: self.helper.write_bytes(b'HELPER'),
            'same size and times put back': lambda: (
                lambda facts: (self.helper.write_bytes(b'HELPEr'),
                               file_times.set_path_times(self.helper, ns=(facts.st_atime_ns, facts.st_mtime_ns))))(
                    os.stat(self.helper)),
            'replace': lambda: (Path(str(self.helper) + '.n').write_bytes(b'helper'),
                                os.replace(str(self.helper) + '.n', self.helper)),
            'add': lambda: (app / 'Contents' / 'Frameworks' / 'New').write_bytes(b''),
            'remove': lambda: self.helper.unlink(),
            'mode': lambda: os.chmod(self.helper, 0o755),
            'link retarget': None,   # Below: made before the first snapshot, retargeted after it.
        }
        for name, change in changes.items():
            with self.subTest(change=name):
                if name == 'link retarget':
                    (app / 'Contents' / 'L').symlink_to('a')
                settle(app)   # As an installed bundle: every later write shows.
                before = verdict.bundle_snapshot(app, settled=True)
                self.assertIsNotNone(before)
                self.assertEqual(before, verdict.bundle_snapshot(app))
                if name == 'link retarget':
                    (app / 'Contents' / 'L').unlink()
                    (app / 'Contents' / 'L').symlink_to('b')
                else:
                    change()
                self.assertNotEqual(before, verdict.bundle_snapshot(app))
                for path in (app / 'Contents' / 'L', app / 'Contents' / 'Frameworks' / 'New'):
                    if path.is_symlink() or path.exists():
                        path.unlink()
                if not self.helper.exists():
                    self.helper.write_bytes(b'helper')

    def test_a_snapshot_whose_times_are_still_in_their_clock_step_vouches_for_nothing(self):
        from angelo_agent import change_clock
        with patch.object(change_clock, 'settled', return_value=False):
            self.assertIsNone(verdict.bundle_snapshot(self.chrome.app, settled=True))
            self.assertIsNotNone(verdict.bundle_snapshot(self.chrome.app), 'still a snapshot to compare with')
            self.assertTrue(verdict.google_signed(self.chrome.program))
        self.assertIsNone(verdict._verdict, 'a check on an unsettled bundle is never kept')

    def test_a_link_is_never_followed_and_a_missing_bundle_has_none(self):
        outside = tempfile.TemporaryDirectory()
        self.addCleanup(outside.cleanup)
        (self.chrome.app / 'Contents' / 'Out').symlink_to(outside.name)
        before = verdict.bundle_snapshot(self.chrome.app)
        (Path(outside.name) / 'file').write_bytes(b'x')   # Behind the link: not part of the bundle.
        self.assertEqual(before, verdict.bundle_snapshot(self.chrome.app))
        self.assertIsNone(verdict.bundle_snapshot(self.chrome.app / 'missing'))


class KeptVerdictTests(unittest.TestCase):
    def test_a_passing_check_is_reused_until_anything_changes(self):
        chrome = Chrome(self)
        self.assertTrue(verdict.google_signed(chrome.program))
        self.assertEqual(chrome.calls, 1)
        self.assertFalse(verdict.used_kept(), 'the first start checked the whole bundle')
        self.assertTrue(verdict.google_signed(chrome.program))
        self.assertEqual(chrome.calls, 1, 'reused')
        self.assertTrue(verdict.used_kept())
        (chrome.app / 'Contents' / 'Frameworks' / 'Helper').write_bytes(b'swapped')
        self.assertTrue(verdict.google_signed(chrome.program))
        self.assertEqual(chrome.calls, 2, 'any change: checked again')
        self.assertFalse(verdict.used_kept())

    def test_never_kept_without_hardened_runtime_and_library_validation(self):
        for flags in (0, verdict.RUNTIME, verdict.LIBRARY_VALIDATION):
            with self.subTest(flags=hex(flags)):
                chrome = Chrome(self, flags=flags)
                for _ in range(3):
                    self.assertTrue(verdict.google_signed(chrome.program))
                    self.assertFalse(verdict.used_kept())
                self.assertEqual(chrome.calls, 3, 'the full check at every start')

    def test_a_failed_check_or_a_bundle_changed_during_it_is_never_kept(self):
        chrome = Chrome(self, passed=False)
        self.assertFalse(verdict.google_signed(chrome.program))
        self.assertIsNone(verdict._verdict)
        chrome = Chrome(self)
        chrome.during = lambda: (chrome.app / 'Contents' / 'Frameworks' / 'Helper').write_bytes(b'mid-check')
        # Review MUST 5: admitting it would start a bundle no check passed on. Refused, and nothing kept.
        self.assertFalse(verdict.google_signed(chrome.program))
        self.assertIsNone(verdict._verdict, 'what was checked is not what is there now')
        chrome.during = None
        self.assertTrue(verdict.google_signed(chrome.program), 'unchanged since: the next start is admitted')

    def test_a_start_that_waited_for_the_background_check_judges_the_bundle_as_it_is_after_the_wait(self):
        """Review MUST 5: the snapshot was taken before waiting for the background check and reused after it, so a
        change made while the start waited was admitted by the verdict of the bundle as it was before."""
        from contextlib import contextmanager
        chrome = Chrome(self)
        before = verdict.bundle_snapshot(chrome.app)

        @contextmanager
        def background_finished_then_changed():
            verdict._verdict = {'program': chrome.program, 'snapshot': before, 'version': VERSION}
            (chrome.app / 'Contents' / 'Frameworks' / 'Helper').write_bytes(b'swapped while waiting')
            yield
        with patch.object(verdict, '_checking', background_finished_then_changed()):
            self.assertTrue(verdict.google_signed(chrome.program))
        self.assertFalse(verdict.used_kept(), 'the verdict of the earlier state was not used')
        self.assertEqual(chrome.calls, 1, 'the bundle as it is now had its own full check')

    def test_the_floor_still_applies_to_a_kept_verdict(self):
        chrome = Chrome(self)
        self.assertTrue(verdict.google_signed(chrome.program))
        with patch.object(signature, '_floor', (132,)):
            self.assertFalse(verdict.google_signed(chrome.program))
        self.assertEqual(chrome.calls, 1)

    def test_a_start_waits_for_the_background_check_and_reuses_it(self):
        chrome = Chrome(self)
        result = []
        verdict._checking.acquire()
        try:
            start = threading.Thread(target=lambda: result.append(verdict.google_signed(chrome.program)))
            start.start()
            time.sleep(0.2)   # The start is waiting for the check in progress.
            self.assertEqual(result, [])
            verdict._verdict = {'program': chrome.program, 'snapshot': verdict.bundle_snapshot(chrome.app),
                                'version': VERSION}
        finally:
            verdict._checking.release()
        start.join(CAP_S)
        self.assertEqual(result, [True])
        self.assertEqual(chrome.calls, 0, 'never repeated')

    def test_never_on_another_system(self):
        chrome = Chrome(self)
        with patch.object(verdict.sys, 'platform', 'linux'):
            self.assertFalse(verdict.google_signed(chrome.program))
        self.assertEqual(chrome.calls, 0)


class AheadTests(unittest.TestCase):
    def setUp(self):
        self.chrome = Chrome(self)
        from angelo_agent import fab_browser_process
        for patcher in (patch.object(fab_browser_process, 'MACOS_CHROME', self.chrome.program),
                        patch.object(verdict, '_windowed', return_value=True)):
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_the_background_check_runs_once_and_only_when_the_bundle_changed(self):
        verdict.check_ahead().join(CAP_S)
        self.assertEqual(self.chrome.calls, 1)
        self.assertIsNotNone(verdict._verdict)
        verdict.check_ahead().join(CAP_S)
        self.assertEqual(self.chrome.calls, 1, 'unchanged: nothing to check')
        self.assertTrue(verdict.google_signed(self.chrome.program))
        self.assertTrue(verdict.used_kept(), 'the start waited for nothing')
        self.assertEqual(self.chrome.calls, 1)

    def test_one_background_check_at_a_time(self):
        gate = threading.Event()
        self.chrome.during = gate.wait
        first = verdict.check_ahead()
        self.assertIsNone(verdict.check_ahead(), 'one is already running')
        gate.set()
        first.join(CAP_S)

    def test_never_in_a_worker_or_headless_or_another_system(self):
        with patch.object(verdict, '_windowed', return_value=False):
            self.assertIsNone(verdict.check_ahead())
        with patch.object(verdict.sys, 'platform', 'linux'):
            self.assertIsNone(verdict.check_ahead())
        self.assertEqual(self.chrome.calls, 0)

    def test_after_scripts_starts_it_when_the_script_ends_even_when_it_raised(self):
        with patch.object(verdict, 'check_ahead') as ahead:
            with verdict.after_scripts():
                ahead.assert_not_called()
            self.assertEqual(ahead.call_count, 1)
            with self.assertRaises(ValueError), verdict.after_scripts():
                raise ValueError('the script failed')
            self.assertEqual(ahead.call_count, 2)

    def test_the_executor_brackets_every_script_run_with_it(self):
        tree = ast.parse((ADDON / 'blender_tools.py').read_text(encoding='utf-8'))
        withs = [node for node in ast.walk(tree) if isinstance(node, ast.With)
                 and any(ast.unparse(item.context_expr) == 'agent_script()' for item in node.items)]
        self.assertEqual(len(withs), 1)
        items = [ast.unparse(item.context_expr) for item in withs[0].items]
        self.assertEqual(items[0], 'fab_browser_verdict.after_scripts()',
                         "entered first, so it exits last: after the script's region has ended")


class RunningHardenedTests(unittest.TestCase):
    def test_a_kept_admission_needs_library_validation_on_what_runs(self):
        program = '/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'
        for kept, running, refusal, forgot in ((True, True, None, False), (True, False, 'CHROME_UNVERIFIED', True),
                                               (False, False, 'CHROME_UNVERIFIED', False)):
            with self.subTest(kept=kept, running=running), patch.object(launch, '_checks_running', return_value=True), \
                    patch.object(verdict, 'used_kept', return_value=kept), \
                    patch.object(verdict, 'forget') as forget, patch.object(launch.os, 'kill'), \
                    patch.object(signature, 'running_signed', return_value=running) as checked:
                self.assertEqual(launch.refuse_running(4321, program), refusal)
                self.assertEqual(checked.call_args.kwargs['hardened'], kept)
                self.assertEqual(forget.called, forgot)

    def test_chromium_is_never_asked_for_library_validation(self):
        with patch.object(launch, '_checks_running', return_value=True), patch.object(verdict, 'used_kept',
                                                                                      return_value=True), \
                patch.object(signature, 'is_chromium', return_value=True), \
                patch.object(signature, 'running_signed', return_value=True) as checked:
            self.assertIsNone(launch.refuse_running(4321, signature.MACOS_CHROMIUM))
        self.assertFalse(checked.call_args.kwargs['hardened'])


if __name__ == '__main__':
    unittest.main()
