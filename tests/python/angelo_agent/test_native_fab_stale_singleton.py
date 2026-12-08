# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Chrome's profile lock left by a crash or a force quit no longer blocks Fab for good (macOS, Linux:
fab_browser_profile_inactive.stale_singleton). QA 12-01: after Angelo and its Fab browser were killed, every later
connect refused with "Fab could not finish this action". No browser, network or account."""
import suite_isolation  # noqa: F401
from contextlib import contextmanager
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402,F401
import fab_posix_facts  # noqa: E402
fab_posix_facts.require_posix()
setUpModule, tearDownModule = fab_posix_facts.module_fixture()
from angelo_agent import fab_browser_profile as profile, fab_browser_profile_inactive as inactive, private_roots  # noqa: E402

SHORT_TMP = '/private/tmp' if sys.platform == 'darwin' else None
PROGRAM = '/Applications/Fixture.app/Contents/MacOS/Chrome'


def dead_pid():
    child = subprocess.Popen([sys.executable, '-c', 'pass'])
    child.wait()
    return child.pid


COOKIE = '14097482440240516311'


def socket_folder(folder, *, cookie=COOKIE, listening=False):
    """Chrome's socket folder: the socket and a SingletonCookie paired with the profile's. Returns (path, listener)."""
    where = os.path.join(folder, 'com.google.Chrome.fixture')
    os.mkdir(where, 0o700)
    os.symlink(cookie, os.path.join(where, 'SingletonCookie'))
    path = os.path.join(where, 'SingletonSocket')
    server = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    server.bind(path)
    if listening:
        server.listen(1)
        return path, server
    server.close()   # Nobody accepts on it, as a killed Chrome leaves it.
    return path, None


def refusing_socket(_profile=None):
    """In a short folder of its own, as Chrome keeps its socket in /tmp/com.google.Chrome.* (socket paths are short)."""
    return socket_folder(tempfile.mkdtemp(dir=SHORT_TMP))[0]


def lock(folder, target, *, socket_path=None, before_boot=False):
    os.symlink(target, os.path.join(folder, 'SingletonLock'))
    os.symlink(socket_path or os.path.join(folder, 'gone', 'SingletonSocket'), os.path.join(folder, 'SingletonSocket'))
    os.symlink(COOKIE, os.path.join(folder, 'SingletonCookie'))
    if before_boot:
        booted = inactive.boot_time() or time.time()
        os.utime(os.path.join(folder, 'SingletonLock'), (booted - 3600, booted - 3600), follow_symlinks=False)


class StaleSingletonTests(unittest.TestCase):
    def test_only_a_lock_proved_gone_on_this_machine_is_stale(self):
        """Reviews 39331e99301 and 53cf900829f MUST 1: a process number alone proves nothing (another PID namespace,
        a same-named machine on a shared home). The lock's own socket refusing, or (Linux and macOS) its socket folder
        gone with a lock older than this boot on a local filesystem, does; a socket that answers never falls through."""
        host = socket.gethostname()
        for name, pid, sock, before_boot, stale in (
                ('crash on this machine', 'gone', 'refusing', False, True),
                ('unpaired socket', 'gone', 'unpaired', False, False),
                ('socket answers', 'gone', 'listening', False, False),
                ('socket answers, old lock', 'gone', 'listening', True, False),
                ('restart: socket folder gone, lock before boot', 'gone', 'gone', True, True),   # macOS too.
                ('socket folder gone, this boot', 'gone', 'gone', False, False),
                ('process alive', 'alive', 'refusing', False, False),
                ('another host', 'other', 'refusing', False, False)):
            with self.subTest(name), tempfile.TemporaryDirectory(dir=SHORT_TMP) as folder:
                target = {'gone': '%s-%d' % (host, dead_pid()), 'alive': '%s-%d' % (host, os.getpid()),
                          'other': 'other-host-%d' % dead_pid()}[pid]
                listener, path = None, None
                if sock == 'refusing':
                    path, _ = socket_folder(folder)
                elif sock == 'unpaired':
                    path, _ = socket_folder(folder, cookie='1')
                elif sock == 'listening':
                    path, listener = socket_folder(folder, listening=True)
                try:
                    lock(folder, target, socket_path=path, before_boot=before_boot)
                    self.assertIs(inactive.stale_singleton(folder), stale)
                finally:
                    if listener is not None:
                        listener.close()

    def test_this_system_s_boot_time_and_local_disk_are_read(self):
        """The evidence a restart leaves, read for real on macOS (kern.boottime, statfs MNT_LOCAL) and Linux (btime,
        mountinfo): before 2.2.0's last fix macOS read neither, so a lock its restart left stayed in use for good."""
        booted = inactive.boot_time()
        self.assertIsNotNone(booted)
        self.assertLess(booted, time.time())
        self.assertGreater(booted, time.time() - 400 * 86400)
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as folder:
            self.assertTrue(inactive.local_filesystem(folder))

    def test_boot_time_and_filesystem_evidence_reject_what_they_cannot_prove(self):
        """Review 53cf900829f MUST 2: an unreadable or impossible boot time, or a network filesystem, is no evidence."""
        import io
        for text in (b'btime inf\n', b'btime -5\n', b'btime 99999999999\n', b'cpu 1 2\n', b'btime 12x\n'):
            with self.subTest(stat=text), patch('builtins.open', return_value=io.BytesIO(text)), \
                    patch.object(inactive.sys if hasattr(inactive, 'sys') else sys, 'platform', 'linux'):
                self.assertIsNone(inactive.boot_time())
        # Review 90317a40893 MUST 2: the mount is found by the device backing the folder, never by its path.
        mount = ('36 25 8:1 / / rw - ext4 /dev/sda1 rw\n'
                 '40 36 0:40 / /home/a\\134b rw - nfs4 server:/home rw\n')
        devices = {'/home/a\\b/profile': os.makedev(0, 40), '/var/lib/angelo/profile': os.makedev(8, 1),
                   '/srv/unknown': os.makedev(9, 9)}
        with patch('builtins.open', side_effect=lambda *a, **k: io.BytesIO(mount.encode())), \
                patch.object(sys, 'platform', 'linux'), \
                patch.object(inactive.os, 'stat', side_effect=lambda p: SimpleNamespace(st_dev=devices[p])):
            self.assertFalse(inactive.local_filesystem('/home/a\\b/profile'))
            self.assertTrue(inactive.local_filesystem('/var/lib/angelo/profile'))
            self.assertFalse(inactive.local_filesystem('/srv/unknown'), 'no mount found: not local')

    def test_the_other_entries_without_a_lock_stay_in_use(self):
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as folder:
            os.symlink('/tmp/x/SingletonSocket', os.path.join(folder, 'SingletonSocket'))
            self.assertFalse(inactive.stale_singleton(folder))

    @contextmanager
    def lease(self):
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as folder:
            root = Path(folder)
            with patch.object(profile, 'snapshot', return_value={}):
                store = profile.ProfileStore(root / 'connections', scratch=root / 'scratch')
                lease = store.create()
                try:
                    yield lease
                finally:
                    for name in inactive.SINGLETONS:
                        try:
                            os.unlink(lease.path / name)
                        except FileNotFoundError:
                            pass
                    lease.cancel_pending(PROGRAM)
            private_roots.prune()

    def test_a_crashed_browser_s_lock_no_longer_refuses_a_profile_nothing_uses(self):
        with self.lease() as lease:
            lock(lease.path, '%s-%d' % (socket.gethostname(), dead_pid()), socket_path=refusing_socket(lease.path))
            lease._inactive(PROGRAM)   # The process scan (none here) still decides.

    def test_a_live_browser_s_lock_still_refuses(self):
        with self.lease() as lease:
            lock(lease.path, '%s-%d' % (socket.gethostname(), os.getpid()))
            with self.assertRaises(profile.ProfileUnavailable) as caught:
                lease._inactive(PROGRAM)
            self.assertEqual(caught.exception.code, 'PROFILE_IN_USE')

    def test_a_stale_lock_with_a_browser_still_naming_the_profile_refuses(self):
        """The lock's process is gone but another process of the installation names the profile: in use."""
        with self.lease() as lease:
            lock(lease.path, '%s-%d' % (socket.gethostname(), dead_pid()), socket_path=refusing_socket(lease.path))
            row = {'program': '/Applications/Fixture.app/Contents/MacOS/Chrome', 'zombie': False, 'start': 1}
            with patch.object(profile, 'snapshot', return_value={4242: row}), \
                    patch.object(profile, 'browser_bundle', return_value='/Applications/Fixture.app/'), \
                    patch.object(profile, 'arguments_text', return_value={4242: '--user-data-dir=%s' % lease.path}), \
                    patch.object(profile, 'process', return_value=row), \
                    patch.object(profile, 'identity', side_effect=lambda r: (r['start'],)), \
                    patch.object(profile, 'names_profile', return_value=True):
                with self.assertRaises(profile.ProfileUnavailable) as caught:
                    lease._inactive(PROGRAM)
            self.assertEqual(caught.exception.code, 'PROFILE_IN_USE')


class HeldProfileMessageTests(unittest.TestCase):
    def test_a_held_profile_shows_the_support_message_not_the_generic_one(self):
        from angelo_agent import fab_host
        from angelo_agent.fab_browser_process import BrowserUnavailable
        for reason, shown in (('PROFILE_IN_USE', 'PROFILE_RECOVERY_REQUIRED'),
                              ('PROFILE_RECOVERY_REQUIRED', 'PROFILE_RECOVERY_REQUIRED'),
                              ('PROFILE_BUSY', 'SERVICE_UNAVAILABLE')):
            with self.subTest(reason=reason):
                self.assertEqual(fab_host._reason(BrowserUnavailable('PROFILE_UNAVAILABLE', reason=reason)), shown)


if __name__ == '__main__':
    unittest.main()
