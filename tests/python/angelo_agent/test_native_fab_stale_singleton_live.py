# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""A real Chrome killed on Fab's private profile (a crash or a force quit) leaves a lock that no longer blocks Fab
(fab_browser_profile_inactive.stale_singleton), with this system's own process facts: no stand-ins, so it runs only
where Chrome or Chromium is installed (macOS, Linux). No network or account."""
import suite_isolation  # noqa: F401
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import unittest
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402
import fab_posix_facts  # noqa: E402  Only its POSIX guard: this file runs with the system's own process facts.
fab_posix_facts.require_posix()   # Before the profile module, which needs fcntl (review 39331e99301 MUST 3).
from angelo_agent import fab_browser_profile as profile, fab_browser_profile_inactive as inactive, private_roots  # noqa: E402

SHORT_TMP = '/private/tmp' if sys.platform == 'darwin' else None

def installed_chrome():
    if not (sys.platform.startswith('linux') or sys.platform == 'darwin'):
        return None
    if sys.platform.startswith('linux'):
        from angelo_agent import fab_browser_linux
        return fab_browser_linux.chrome_program()
    from angelo_agent.fab_browser_process import MACOS_CHROME
    return MACOS_CHROME if os.access(MACOS_CHROME, os.X_OK) else None


CHROME = installed_chrome()


def settle(lease, seconds=15):
    """Until the killed browser's processes are gone: a pass that sees one exit refuses as unproved, by design."""
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        try:
            lease._inactive(CHROME)
            return
        except profile.ProfileUnavailable:
            time.sleep(0.2)


@unittest.skipUnless(CHROME, host_test_policy.environment_skip('Google Chrome or Chromium installed'))
class KilledChromeTests(unittest.TestCase):
    def test_a_killed_chrome_leaves_a_stale_lock_the_real_process_scan_accepts(self):
        """A real Chrome on the private profile, killed (as a crash or force quit does): its lock stays behind,
        stale by Chrome's rule, and the real process scan finds nothing naming the profile, so the profile is free."""
        import signal
        from angelo_agent.fab_browser_ownership import OwnershipUnavailable
        try:   # The scenario needs a system whose processes the scan can read (it refuses one it can't name).
            inactive.bundle_processes(profile.snapshot(time.monotonic() + 3), profile.browser_bundle(CHROME))
        except OwnershipUnavailable as error:
            if getattr(error, 'code', None) != 'HELPER_UNREADABLE':
                raise   # Only the condition the scan refuses by design skips; anything else is a failure.
            self.skipTest(host_test_policy.environment_skip(
                'a system whose processes the profile scan can read (one here has a program the kernel will not name)'))
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as folder:
            root = Path(folder)
            store = profile.ProfileStore(root / 'connections', scratch=root / 'scratch')
            lease = store.create()
            try:
                chrome = subprocess.Popen([CHROME, '--headless=new', '--no-first-run', '--no-default-browser-check',
                                           '--user-data-dir=' + str(lease.path), 'about:blank'],
                                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
                try:
                    deadline = time.monotonic() + 30
                    while not os.path.lexists(lease.path / 'SingletonLock') and time.monotonic() < deadline:
                        time.sleep(0.1)
                    self.assertTrue(os.path.lexists(lease.path / 'SingletonLock'), 'Chrome took its lock')
                    with self.assertRaises(profile.ProfileUnavailable) as caught:   # Alive: in use.
                        lease._inactive(CHROME)
                    self.assertEqual(caught.exception.code, 'PROFILE_IN_USE')
                finally:
                    os.killpg(chrome.pid, signal.SIGKILL)
                    chrome.wait()
                    settle(lease)   # Its helpers die with the group; the kernel reaps them.
                self.assertTrue(os.path.lexists(lease.path / 'SingletonLock'), 'the kill left the lock behind')
                self.assertTrue(inactive.stale_singleton(lease.path))
                lease._inactive(CHROME)   # Free: nothing raised.
            finally:
                settle(lease)
                lease.cancel_pending(CHROME)
            private_roots.prune()



if __name__ == '__main__':
    unittest.main()
