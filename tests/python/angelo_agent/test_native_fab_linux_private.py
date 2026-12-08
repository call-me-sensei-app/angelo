# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's private folders on Linux (review-fab-linux-63e4e2cc438, MUST 1 and 2): proved before anything is made,
owner-only where Fab keeps state, and nobody else's through a POSIX ACL or a shared group.

Each case plants what another account could: a link where a level of the shared XDG state path belongs, a ``..`` in
the unverified suffix, an existing 0755 store, a named-user ACL entry that may write, a group-writable folder whose
group has someone else in it. A refused path leaves its target untouched. Held out: the person's own private group
under umask 002 (Ubuntu) and a home reached through a system link (ostree's /home -> var/home) still work.
"""
import suite_isolation  # noqa: F401
from contextlib import contextmanager
import os
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402
from angelo_agent import private_io, private_roots  # noqa: E402

LINUX = sys.platform.startswith('linux')
LINUX_ONLY = unittest.skipUnless(LINUX, host_test_policy.environment_skip(
    "Fab's Linux private folders (POSIX ACL xattrs, Linux account groups); macOS runs test_native_fab_profile_privacy"))


def acl_bytes(*entries):
    """A ``system.posix_acl_access`` value: version 2, then (tag, perm, id) entries."""
    return struct.pack('<I', 2) + b''.join(struct.pack('<HHI', tag, perm, ident) for tag, perm, ident in entries)


class ForeignWriteTests(unittest.TestCase):
    """The ACL rule by itself, on modeled attribute values (every system)."""

    def judge(self, raw=None, error=None):
        def getxattr(fd, name):
            if error is not None:
                raise error
            return raw
        with patch.object(private_io.os, 'getxattr', side_effect=getxattr, create=True), \
                patch.object(private_io.os, 'getuid', return_value=1000, create=True):
            return private_io.linux_foreign_write(3)

    def test_no_acl_grants_no_one(self):
        import errno
        self.assertFalse(self.judge(error=OSError(errno.ENODATA, 'none')))
        self.assertFalse(self.judge(error=OSError(errno.EOPNOTSUPP, 'unsupported')))

    def test_a_named_user_or_group_that_may_write_refuses_and_the_mask_bounds_it(self):
        own, other = (0x01, 7, 0xFFFFFFFF), (0x20, 0, 0xFFFFFFFF)
        self.assertTrue(self.judge(acl_bytes(own, (0x02, 6, 1001), (0x10, 7, 0xFFFFFFFF), other)))
        self.assertTrue(self.judge(acl_bytes(own, (0x08, 2, 50), (0x10, 7, 0xFFFFFFFF), other)))
        self.assertFalse(self.judge(acl_bytes(own, (0x02, 6, 1001), (0x10, 5, 0xFFFFFFFF), other)),
                         'the mask takes the write away')
        self.assertFalse(self.judge(acl_bytes(own, (0x02, 7, 1000), (0x10, 7, 0xFFFFFFFF), other)),
                         "the person's own named entry")
        self.assertFalse(self.judge(acl_bytes(own, (0x02, 5, 1001), (0x10, 7, 0xFFFFFFFF), other)), 'read only')

    def test_an_unreadable_or_malformed_acl_refuses(self):
        import errno
        self.assertTrue(self.judge(error=OSError(errno.EACCES, 'denied')))
        self.assertTrue(self.judge(b'\x02\x00\x00\x00\x01'))


@unittest.skipIf(os.name == 'nt', host_test_policy.environment_skip("POSIX account groups (grp); Windows has none"))
class PrivateGroupTests(unittest.TestCase):
    """The person's own group may write their folders only when no one else is in it (umask 002 desktops)."""

    def decide(self, *, members=(), name='p', primary=500, accounts=None):
        import grp
        import pwd
        person = pwd.struct_passwd(('p', 'x', 1000, primary, '', '/h', '/bin/sh'))
        everyone = [person] if accounts is None else accounts
        with patch.object(grp, 'getgrgid', return_value=grp.struct_group((name, 'x', 500, list(members)))), \
                patch.object(pwd, 'getpwuid', return_value=person), patch.object(pwd, 'getpwall', return_value=everyone):
            return private_io._private_group(500, 1000)

    def test_the_persons_own_group_with_no_one_else_is_private(self):
        self.assertTrue(self.decide())
        self.assertTrue(self.decide(members=('p',)))

    def test_any_other_member_or_name_or_an_unlisting_directory_refuses(self):
        import pwd
        other = pwd.struct_passwd(('q', 'x', 1001, 500, '', '/q', '/bin/sh'))
        self.assertFalse(self.decide(members=('q',)), 'a supplementary member')
        self.assertFalse(self.decide(accounts=[pwd.struct_passwd(('p', 'x', 1000, 500, '', '/h', '/bin/sh')), other]),
                         "another account's primary group")
        self.assertFalse(self.decide(name='staff'), 'not named as the person')
        self.assertFalse(self.decide(primary=20), "not the person's primary group")
        self.assertFalse(self.decide(accounts=[]), "a directory that doesn't list the person (SSSD) vouches for no one")


@LINUX_ONLY
class LinuxStoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.mkdtemp(prefix='angelo-fab-linux-')
        self.addCleanup(lambda: (private_roots.prune(), shutil.rmtree(folder, ignore_errors=True)))
        self.root = Path(os.path.realpath(folder))
        os.chmod(self.root, 0o700)

    def store(self, connections=None, scratch=None):
        from angelo_agent import fab_browser_profile as profile
        return profile.ProfileStore(connections or self.root / 'connections', scratch=scratch or self.root / 'scratch')

    def test_an_existing_shared_store_refuses_and_nothing_is_made(self):
        """MUST 2: before 2.2.0 an existing 0755 connection or scratch folder passed the store checks."""
        from angelo_agent import fab_browser_profile as profile
        for name, code in (('connections', 'PROFILE_METADATA_UNSAFE'), ('scratch', 'PROFILE_ROOT_UNSAFE')):
            with self.subTest(store=name):
                shutil.rmtree(self.root / 'connections', ignore_errors=True)
                shutil.rmtree(self.root / 'scratch', ignore_errors=True)
                (self.root / name).mkdir(mode=0o755)
                os.chmod(self.root / name, 0o755)
                with patch.object(profile, 'snapshot', return_value={}), \
                        self.assertRaises(profile.ProfileUnavailable) as caught:
                    self.store()
                self.assertEqual(caught.exception.code, code)
                scratch = self.root / 'scratch'
                self.assertEqual([] if not scratch.exists() else [p.name for p in scratch.iterdir()], [])

    def test_a_profile_that_loses_its_privacy_refuses_validation_and_the_claim(self):
        """MUST 2 at resume and claim: the lease checks the profile folder itself every time."""
        from angelo_agent import fab_browser_profile as profile
        with patch.object(profile, 'snapshot', return_value={}), \
                patch.object(profile, 'browser_bundle', return_value='/opt/google/chrome/'):
            lease = self.store().create()
            os.chmod(lease.path, 0o750)
            with self.assertRaises(profile.ProfileUnavailable) as caught:
                lease.validate()
            self.assertEqual(caught.exception.code, 'PROFILE_CHANGED')
            with self.assertRaises(profile.ProfileUnavailable):
                lease.claim(object(), '/opt/google/chrome/chrome')
            self.assertTrue(lease.path.exists())   # Refused, never erased for it.
            os.chmod(lease.path, 0o700)
            lease.cancel_pending('/opt/google/chrome/chrome')

    def test_a_folder_reached_through_the_persons_or_the_systems_link_works(self):
        """Held out: an ostree system's /home -> var/home, a home an administrator moved."""
        from angelo_agent import fab_browser_profile as profile
        (self.root / 'real').mkdir(mode=0o700)
        (self.root / 'home').symlink_to(self.root / 'real')
        with patch.object(profile, 'snapshot', return_value={}), \
                patch.object(profile, 'browser_bundle', return_value='/opt/google/chrome/'):
            store = self.store(self.root / 'home' / 'connections', self.root / 'home' / 'scratch')
            lease = store.create()
            self.assertTrue((self.root / 'real' / 'scratch' / lease.path.name).is_dir())
            lease.cancel_pending('/opt/google/chrome/chrome')

    def test_a_group_writable_level_is_trusted_only_for_the_persons_private_group(self):
        """Held out (Ubuntu, umask 002): ~/.local/state is group-writable for the person's own group alone."""
        from angelo_agent import fab_browser_profile as profile
        state = self.root / 'state'
        state.mkdir()
        os.chmod(state, 0o775)
        for private, works in ((True, True), (False, False)):
            with self.subTest(private=private), patch.object(private_io, '_private_group', return_value=private), \
                    patch.object(profile, 'snapshot', return_value={}):
                shutil.rmtree(state / 'Angelo', ignore_errors=True)
                if works:
                    self.store(state / 'Angelo' / 'connections', state / 'Angelo' / 'scratch')
                    self.assertEqual((state / 'Angelo' / 'connections').stat().st_mode & 0o077, 0)
                else:
                    with self.assertRaises(profile.ProfileUnavailable):
                        self.store(state / 'Angelo' / 'connections', state / 'Angelo' / 'scratch')
                    self.assertFalse((state / 'Angelo').exists(), 'nothing made below a refused level')


PROGRAM = '/opt/google/chrome/chrome'


class FabRegistryStandIn:
    """C's Fab registry as both POSIX guards keep it (bpy_angelo_guard_confine_owned.cc): ``own_fab_directory`` holds a
    real descriptor of the exact open directory; ``fab_directory_owned`` and ``owned_path`` check the held identity
    is still that name's; ``retire_owned_directory`` closes it by identity only after the name is gone and the held
    directory has no links left (a removal), whatever the path says; no record retires as done."""

    def __init__(self):
        self.held = {}   # (device, inode) -> descriptor

    def own_fab(self, path, device, inode):
        try:
            fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            return False
        info = os.fstat(fd)
        if (info.st_dev, info.st_ino) != (device, inode) or (device, inode) in self.held:
            os.close(fd)
            return (info.st_dev, info.st_ino) == (device, inode)
        self.held[device, inode] = fd
        return True

    def _live(self, identity):
        fd = self.held.get(identity)
        return fd is not None and os.fstat(fd).st_nlink > 0

    def fab_owned(self, path, device, inode):
        try:
            info = os.lstat(path)
        except OSError:
            return False
        return (info.st_dev, info.st_ino) == (device, inode) and self._live((device, inode))

    def owned(self, path):
        try:
            info = os.lstat(path)
        except OSError:
            return False
        return self._live((info.st_dev, info.st_ino))

    def retire(self, path, device, inode):
        if os.path.lexists(path):
            return False
        fd = self.held.get((device, inode))
        if fd is None:
            return True
        if os.fstat(fd).st_nlink != 0 and not self._name_gone(fd):
            return False
        os.close(self.held.pop((device, inode)))
        return True

    @staticmethod
    def _name_gone(fd):
        """macOS: an APFS directory removed while held can keep a link count; its descriptor's path is then gone
        (C's directory_removed). Linux always reports zero links for a removed directory."""
        if sys.platform != 'darwin':
            return False
        import fcntl
        name = fcntl.fcntl(fd, fcntl.F_GETPATH, bytes(1024)).split(b'\0', 1)[0]
        return name.startswith(b'/') and not os.path.lexists(name)

    def release(self, device, inode):
        """C's release_owned_directory: the record of this exact identity ends, its folder kept."""
        fd = self.held.pop((device, inode), None)
        if fd is not None:
            os.close(fd)
        return True

    def disown(self, path):
        """C's forget_path: the record of the identity the name has now."""
        try:
            info = os.lstat(path)
        except OSError:
            return
        fd = self.held.pop((info.st_dev, info.st_ino), None)
        if fd is not None:
            os.close(fd)

    def close_all(self):
        for fd in self.held.values():
            os.close(fd)
        self.held.clear()


class NativeHoldsFlagTests(unittest.TestCase):
    def test_every_posix_system_holds_fab_profiles_in_c(self):
        from angelo_agent import owned_paths
        self.assertIs(owned_paths.FAB_NATIVE_HOLDS, os.name != 'nt')


@unittest.skipIf(os.name == 'nt', host_test_policy.environment_skip("POSIX Fab registry; Windows keeps file IDs"))
class NativeOwnershipTests(unittest.TestCase):
    """Fab's profile records in C on macOS and Linux alike (reviews 58e0cb1519c, d7e47a601cb and d15df002ae7 MUST 1).
    Before: Linux kept a path record that a removed name could no longer find, so an unpublished rollback or a purge
    after the scratch folder moved left C's descriptor held; and a busy cold resume took a Python hold before the
    lease's lock that outlived another Angelo's purge."""

    def setUp(self):
        from angelo_agent import owned_paths
        folder = tempfile.mkdtemp(prefix='angelo-fab-native-', dir='/private/tmp' if sys.platform == 'darwin' else None)
        self.addCleanup(lambda: (private_roots.prune(), shutil.rmtree(folder, ignore_errors=True)))
        self.root = Path(os.path.realpath(folder))
        os.chmod(self.root, 0o700)
        self.guard = FabRegistryStandIn()
        self.addCleanup(self.guard.close_all)
        for name, value in (('_GUARD', SimpleNamespace(release_owned_directory=self.guard.release)),
                            ('FAB_NATIVE_HOLDS', True), ('_MAKE_FAB_DIR', None),
                            ('_OWN_FAB_DIRECTORY', self.guard.own_fab), ('_FAB_DIRECTORY_OWNED', self.guard.fab_owned),
                            ('_OWNED', self.guard.owned), ('_RETIRE_DIRECTORY', self.guard.retire),
                            ('_DISOWN', self.guard.disown)):
            patcher = patch.object(owned_paths, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)
        for target, value in (('fab_browser_profile.snapshot', {}), ('fab_browser_process.chrome_program', PROGRAM),
                              ('fab_browser_profile.browser_bundle', '/opt/google/chrome/')):   # No browser running.
            patcher = patch('angelo_agent.' + target, return_value=value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def store(self):
        from angelo_agent import fab_browser_profile as profile
        return profile.ProfileStore(self.root / 'connections', scratch=self.root / 'scratch')

    def kept(self):
        """A kept sign-in, then a restart: the new process holds nothing (C's table and Python's holds are empty)."""
        store = self.store()
        lease = store.create()
        browser = type('Browser', (), {'_pid': None, '_closed': True, '_program': PROGRAM})()
        lease._browser = browser
        lease.finish_drained(browser, retain=True)
        # Review b44c1731c16 MUST 1: a kept profile's holds end with its lease, so another Angelo may purge it.
        self.assertEqual(self.guard.held, {}, 'C\'s record ends with the lease')
        self.assertFalse(private_roots.alive(lease.identity), 'and the Python hold')
        store.close()
        return lease.path, lease.identity

    def test_fresh_and_cold_resumed_leases_are_held_and_their_purge_retires(self):
        from angelo_agent import fab_browser_diagnostics as diagnostics
        lease = self.store().create()
        self.assertEqual(set(self.guard.held), {lease.identity}, 'a fresh profile is in C\'s table')
        diagnostics.write_record(lease.path, lease.identity, 'a' * 32, 1234, None, 'allocated')   # Needs owned().
        lease.cancel_pending(PROGRAM)
        self.assertFalse(lease.path.exists())
        self.assertEqual(self.guard.held, {}, 'retired by identity: no descriptor left')
        self.assertFalse(private_roots.alive(lease.identity))

        path, identity = self.kept()
        resumed = self.store().resume()
        self.assertEqual((resumed.path, resumed.identity), (path, identity))
        self.assertEqual(set(self.guard.held), {identity}, 'a resumed profile is held again, under its lock')
        diagnostics.write_record(resumed.path, resumed.identity, 'b' * 32, 1235, None, 'allocated')
        resumed.purge_retained()
        self.assertFalse(path.exists())
        self.assertEqual(self.guard.held, {}, 'every purge leaves C\'s table as it found it')
        self.assertFalse(private_roots.alive(identity))

    def test_an_unpublished_rollback_retires_the_removed_folder(self):
        """d15df002ae7 MUST 1: the binding write failed after registration; rollback removed the folder before C's
        path record could be found, so the descriptor stayed held while Python reported cleanup complete."""
        import errno
        from angelo_agent import fab_browser_profile as profile
        store = self.store()
        with patch.object(profile, '_replace_at', side_effect=OSError(errno.EIO, 'binding write refused')):
            with self.assertRaises(profile.ProfileUnavailable) as caught:
                store.create()
        lease = caught.exception.owner
        self.assertEqual(set(self.guard.held), {lease.identity})
        lease.cancel_pending(PROGRAM)
        self.assertFalse(lease.path.exists())
        self.assertEqual(self.guard.held, {})
        self.assertFalse(private_roots.alive(lease.identity))

    def test_a_purge_whose_scratch_folder_moves_after_removal_retires_by_identity(self):
        """d15df002ae7 MUST 1: the folder was removed through its held parent, then the parent was renamed; a record
        found by name was missed and its descriptor stayed held."""
        lease = self.store().create()
        real_rmdir = os.rmdir

        def rmdir_then_move(name, *, dir_fd=None):
            real_rmdir(name, dir_fd=dir_fd)
            if name == lease.path.name:
                (self.root / 'scratch').rename(self.root / 'scratch-moved')
        with patch.object(os, 'rmdir', side_effect=rmdir_then_move):
            lease.cancel_pending(PROGRAM)
        self.assertFalse((self.root / 'scratch-moved' / lease.path.name).exists())
        self.assertEqual(self.guard.held, {}, 'retired by identity, wherever the name went')
        self.assertFalse(private_roots.alive(lease.identity))

    def test_a_busy_kept_profile_takes_no_hold(self):
        """d15df002ae7 MUST 1: the Python hold came before the lease's lock, so a busy resume in a second Angelo kept
        the folder held after the first one's purge."""
        import fcntl
        from angelo_agent import fab_browser_profile as profile
        path, identity = self.kept()
        holder = os.open(path / profile.PROFILE_LOCK, os.O_RDWR)
        self.addCleanup(os.close, holder)
        fcntl.flock(holder, fcntl.LOCK_EX | fcntl.LOCK_NB)   # Another Angelo holds this kept sign-in.
        with self.assertRaises(profile.ProfileUnavailable) as caught:
            self.store().resume()
        self.assertIn(caught.exception.code, ('PROFILE_BUSY', 'PROFILE_REOPEN_INCOMPLETE'))
        self.assertEqual(self.guard.held, {})
        self.assertFalse(private_roots.alive(identity), 'no Python hold either')

    def test_a_refused_record_under_the_lock_leaves_no_hold(self):
        from angelo_agent import fab_browser_profile as profile, owned_paths
        path, identity = self.kept()
        with patch.object(owned_paths, '_OWN_FAB_DIRECTORY', lambda *args: False):
            with self.assertRaises(profile.ProfileUnavailable):
                self.store().resume()
        self.assertEqual(self.guard.held, {})
        self.assertFalse(private_roots.alive(identity))
        self.assertTrue(path.is_dir(), 'the kept sign-in is untouched')

    def test_a_kept_lease_whose_hold_release_is_unproved_stays_the_owner(self):
        """Review 91a73cd70ae MUST 1: the holds were released after the lock closed, by name, ignoring a lost close.
        They now end under the lock, by identity; when one can't be proved the lease keeps its lock as the owner."""
        from angelo_agent import fab_browser_profile as profile, owned_paths
        store = self.store()
        lease = store.create()
        browser = type('Browser', (), {'_pid': None, '_closed': True, '_program': PROGRAM})()
        lease._browser = browser
        lost = SimpleNamespace(release_owned_directory=lambda device, inode: False)   # Its close result was lost.
        with patch.object(owned_paths, '_GUARD', lost), \
                self.assertRaises(profile.ProfileUnavailable) as caught:
            lease.finish_drained(browser, retain=True)
        self.assertEqual(caught.exception.code, 'PROFILE_HOLD_RELEASE_UNPROVED')
        self.assertIsNotNone(lease._fd, 'the lock is still held: no other Angelo can purge it under this one')
        self.assertFalse(lease._released)

    def test_a_native_leaf_whose_rollback_failed_is_kept_with_its_owner_never_removed_by_name(self):
        """Review 91a73cd70ae MUST 1: a native allocation failing after mkdirat could leave a leaf no owner held; its
        owner is kept. Review 16549a8fe9b / 9586101ad4b MUST 5: what is at that name later may be a replacement (even
        an empty one), so it is never adopted or removed by name: cleanup refuses and the owner stays."""
        import errno
        from angelo_agent import fab_browser_profile as profile, owned_paths
        made = []

        def make(parent, prefix, parent_fd):
            name = prefix + 'unrolled'
            os.mkdir(name, 0o700, dir_fd=parent_fd)
            made.append(Path(parent) / name)
            raise OSError(errno.EIO, 'Fab allocation kept its leaf', name)
        store = self.store()
        with patch.object(owned_paths, '_MAKE_FAB_DIR', side_effect=make), \
                self.assertRaises(profile.ProfileUnavailable) as caught:
            store.create()
        lease = caught.exception.owner
        self.assertIsNotNone(lease, 'its owner is kept')
        os.rmdir(made[0])
        made[0].mkdir(mode=0o700)   # An empty replacement at the same name.
        with self.assertRaises(profile.ProfileUnavailable) as refused:
            lease.cancel_pending(PROGRAM)
        self.assertIs(refused.exception.owner, lease, 'still its owner')
        self.assertTrue(made[0].is_dir(), 'the replacement is left alone')
        os.rmdir(made[0])

    def test_the_unfinished_sign_in_note_is_said_once(self):
        from angelo_agent.fab_browser_profile_allocation import note_unfinished, take_unfinished
        store = self.store()
        self.assertFalse(take_unfinished(store))
        self.assertTrue(note_unfinished(store))
        self.assertTrue(take_unfinished(store))
        self.assertFalse(take_unfinished(store), 'said once')

    def test_erasing_removes_exactly_the_requests_own_profile(self):
        """Coordinator ruling 12-01, condition 3: the request's own profile, verified by identity; never a parent
        folder, never another profile, never what was put at its name."""
        from angelo_agent import fab_browser_profile as profile
        store = self.store()
        first = store.create()
        first.cancel_pending(PROGRAM)   # The first lease ends before the second (one lease of a store at a time).
        second = store.create()
        sibling = second.path.with_name(second.path.name + '-sibling')
        sibling.mkdir(mode=0o700)
        (sibling / 'keep').write_text('another profile')
        held = second.path.with_name(second.path.name + '-moved')
        second.path.rename(held)
        second.path.mkdir(mode=0o700)   # Something else at its name now.
        (second.path / 'keep').write_text('not the lease')
        with self.assertRaises(profile.ProfileUnavailable):
            second.cancel_pending(PROGRAM)
        self.assertEqual((second.path / 'keep').read_text(), 'not the lease', 'what was put at its name stays')
        self.assertEqual((sibling / 'keep').read_text(), 'another profile')
        self.assertTrue(held.is_dir() and store.scratch.is_dir(), 'neither the moved profile nor its parent is erased')

    def test_a_registration_the_guard_refuses_keeps_nothing_running(self):
        from angelo_agent import fab_browser_profile as profile, owned_paths
        with patch.object(owned_paths, '_OWN_FAB_DIRECTORY', lambda *args: False):
            with self.assertRaises(profile.ProfileUnavailable) as caught:
                self.store().create()
        self.assertIn(caught.exception.code, ('PROFILE_CREATION_INCOMPLETE', 'PROFILE_PRIVACY_REGISTRATION_FAILED'))
        self.assertEqual(self.guard.held, {})


@LINUX_ONLY
class LinuxScratchTests(unittest.TestCase):
    """MUST 1: scratch_root() made its folder before Fab checked the path, following a link planted in shared state."""

    def setUp(self):
        folder = tempfile.mkdtemp(prefix='angelo-fab-scratch-')
        self.addCleanup(lambda: shutil.rmtree(folder, ignore_errors=True))
        self.base = Path(os.path.realpath(folder))
        self.target, self.fallback = self.base / 'elsewhere', self.base / 'tmp'
        self.target.mkdir()
        self.fallback.mkdir()
        os.chmod(self.fallback, 0o1777)

    def test_a_planted_link_in_shared_state_is_refused_and_its_target_untouched(self):
        shared = self.base / 'shared'
        shared.mkdir()
        os.chmod(shared, 0o1777)   # A shared, sticky XDG state location.
        (shared / 'state').symlink_to(self.target)
        real_stat = os.stat

        def planted(path, *args, **kwargs):   # The link reads as another account's (making one needs root).
            info = real_stat(path, *args, **kwargs)
            if path == 'state' and kwargs.get('follow_symlinks') is False:
                values = list(info)
                values[4] = os.getuid() + 1
                return os.stat_result(values)
            return info
        with patch.object(private_io.os, 'stat', planted), \
                patch.object(private_roots, '_FAB_TMP', str(self.fallback)):
            found = private_roots.scratch_root(dict(XDG_STATE_HOME=str(shared / 'state')), fab=True)
        self.assertEqual(list(self.target.iterdir()), [], 'a level was made through the planted link')
        self.assertEqual(found.parent, self.fallback)
        self.assertEqual(found.stat().st_mode & 0o077, 0)

    def test_a_parent_reference_in_the_unverified_suffix_is_refused_before_anything_is_made(self):
        held = self.base / 'held'
        held.mkdir(mode=0o700)
        for path in (held / 'missing' / '..' / '..' / 'elsewhere' / 'x', held / '..' / 'elsewhere' / 'x'):
            with self.subTest(path=str(path)), self.assertRaises(private_io.PrivatePathRefused) as caught:
                with private_io.fab_directory(path, create=True):
                    pass
            self.assertEqual(caught.exception.code, 'PARENT_REFERENCE')
        self.assertEqual(list(held.iterdir()), [])
        self.assertEqual(list(self.target.iterdir()), [])

    def test_the_persons_own_link_in_a_shared_sticky_folder_is_refused_too(self):
        """Review MUST 4: a link the person owns in a sticky shared folder proves nothing about who put the name there
        (a hard link of their own link can be placed by anyone where the file system allows it)."""
        shared = self.base / 'shared'
        shared.mkdir()
        os.chmod(shared, 0o1777)
        (shared / 'state').symlink_to(self.target)
        with patch.object(private_roots, '_FAB_TMP', str(self.fallback)):
            found = private_roots.scratch_root(dict(XDG_STATE_HOME=str(shared / 'state')), fab=True)
        self.assertEqual(found.parent, self.fallback)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_the_fab_folder_itself_is_never_a_link(self):
        """Review MUST 4: a leaf alias passed validation against the original inode, then failed the recovery record's
        lstat or purge's no-follow open. Links above it still work (held out: test_a_folder_reached_through_...)."""
        held = self.base / 'held'
        held.mkdir(mode=0o700)
        (held / 'real').mkdir(mode=0o700)
        (held / 'alias').symlink_to(held / 'real')
        with self.assertRaises(private_io.PrivatePathRefused) as caught:
            with private_io.fab_directory(held / 'alias'):
                pass
        self.assertEqual(caught.exception.code, 'LINK')
        with private_io.fab_directory(held / 'alias' / 'inside', create=True):
            pass   # Above the Fab folder a link only the person could make is followed.
        self.assertTrue((held / 'real' / 'inside').is_dir())

    def test_the_primary_scratch_folder_is_used_when_its_path_is_proved(self):
        state = self.base / 'state'
        state.mkdir(mode=0o700)
        with patch.object(private_roots, '_FAB_TMP', str(self.fallback)):
            found = private_roots.scratch_root(dict(XDG_STATE_HOME=str(state)), fab=True)
        self.assertTrue(str(found).startswith(str(state)))
        self.assertEqual(found.stat().st_mode & 0o077, 0)


if __name__ == '__main__':
    unittest.main()
