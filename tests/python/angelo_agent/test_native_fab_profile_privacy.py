# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's sign-in profile and its stores admit only effective owner-only access (review MUST 2).

The mode cases run on POSIX. The macOS cases set real access-control entries with ``/bin/chmod +a`` on real
folders and drive the real profile store: a store that is ``0755``, or carries another account's entry, refuses
before a profile is made; a profile that gains or inherited such an entry refuses at validation, resume and the
browser's claim, and is never erased for it. No browser, network or account sign-in.
"""
import suite_isolation  # noqa: F401
from contextlib import contextmanager
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / 'scripts/addons_core'))
import host_test_policy  # noqa: E402
from angelo_agent import fab_browser_privacy as privacy  # noqa: E402

MACOS = sys.platform == 'darwin'
SHORT_TMP = '/private/tmp' if MACOS else None
PROGRAM = '/Applications/Fixture.app/Contents/MacOS/Chrome'


def acl(path, entry):
    subprocess.run(['/bin/chmod', '+a', entry, str(path)], check=True)


def clear_acl(path):
    subprocess.run(['/bin/chmod', '-N', str(path)], check=True)


@unittest.skipUnless(os.name == 'posix', host_test_policy.environment_skip('POSIX ownership and mode bits'))
class ModeTests(unittest.TestCase):
    def test_only_a_folder_with_no_group_or_other_bits_is_owner_only(self):
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
            folder = Path(name) / 'store'
            folder.mkdir(mode=0o700)
            os.chmod(folder, 0o700)
            self.assertTrue(privacy.owner_only(folder))
            for mode in (0o755, 0o750, 0o705, 0o701, 0o710, 0o740, 0o704):
                with self.subTest(mode=oct(mode)):
                    os.chmod(folder, mode)
                    self.assertFalse(privacy.owner_only(folder))   # Before 2.2.0 a 0755 store passed.
            os.chmod(folder, 0o700)
            link = Path(name) / 'link'
            link.symlink_to(folder)
            self.assertFalse(privacy.owner_only(link))   # Never through a link.
            (Path(name) / 'file').write_text('x')
            os.chmod(Path(name) / 'file', 0o600)
            self.assertFalse(privacy.owner_only(Path(name) / 'file'))
            self.assertFalse(privacy.owner_only(Path(name) / 'missing'))

    def test_another_accounts_folder_is_never_owner_only(self):
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
            real = os.lstat(name)
            fake = os.stat_result((real.st_mode & ~0o077,) + tuple(real)[1:4] + (os.getuid() + 1,) + tuple(real)[5:])
            with patch.object(privacy.os, 'lstat', return_value=fake):
                self.assertFalse(privacy.owner_only(name))


@unittest.skipUnless(MACOS, host_test_policy.environment_skip(
    'macOS access-control entries (chmod +a); a Linux folder with no group bits has a zero ACL mask'))
class MacACLTests(unittest.TestCase):
    def folder(self, root):
        folder = Path(root) / 'profile'
        folder.mkdir(mode=0o700)
        os.chmod(folder, 0o700)
        return folder

    def test_any_allow_entry_for_someone_else_refuses_whatever_it_grants(self):
        entries = ('group:everyone allow list,search',                     # Traverse and list.
                   'group:staff allow read',                               # Read.
                   'group:everyone allow add_file,add_subdirectory',       # Write.
                   'group:everyone allow read,file_inherit,directory_inherit,only_inherit')   # Only inherited.
        for entry in entries:
            with self.subTest(entry=entry), tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
                folder = self.folder(name)
                self.assertTrue(privacy.owner_only(folder))
                acl(folder, entry)
                self.assertEqual(os.stat(folder).st_mode & 0o777, 0o700)   # The mode still reads 0700.
                self.assertFalse(privacy.owner_only(folder))

    def test_deny_entries_and_the_persons_own_entries_keep_it_private(self):
        import pwd
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
            folder = self.folder(name)
            try:
                acl(folder, 'group:everyone deny delete')
                acl(folder, 'user:%s allow list,search,read' % pwd.getpwuid(os.getuid()).pw_name)
                self.assertTrue(privacy.owner_only(folder))
            finally:
                clear_acl(folder)   # Before the folder is removed: the deny entry refuses that too.

    def test_an_inherited_entry_outlives_its_source_and_still_refuses(self):
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
            parent = Path(name) / 'scratch'
            parent.mkdir(mode=0o700)
            acl(parent, 'group:everyone allow list,search,read,file_inherit,directory_inherit')
            child = parent / 'profile'
            child.mkdir(mode=0o700)
            clear_acl(parent)   # The folder above lost it; the kept profile still has its copy.
            self.assertTrue(privacy.owner_only(parent))
            self.assertFalse(privacy.owner_only(child))

    def test_an_unreadable_acl_refuses(self):
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
            folder = self.folder(name)
            with patch.object(privacy, '_libc', side_effect=OSError('no libc')):
                self.assertFalse(privacy.owner_only(folder))


@unittest.skipUnless(MACOS, host_test_policy.environment_skip(
    'the macOS Fab profile store; Windows runs test_native_fab_windows_*, Linux has no Fab browser'))
class ProfileStorePrivacyTests(unittest.TestCase):
    @contextmanager
    def root(self):
        from angelo_agent import private_roots
        with tempfile.TemporaryDirectory(dir=SHORT_TMP) as name:
            yield Path(name)
            private_roots.prune()

    def store(self, root):
        from angelo_agent import fab_browser_profile as profile
        return profile.ProfileStore(root / 'connections', scratch=root / 'scratch')

    def process(self, lease):
        from angelo_agent.fab_browser_process import BrowserProcess
        process = BrowserProcess.__new__(BrowserProcess)
        process._lock = threading.RLock(); process._pid = None; process._read = process._write = None
        process._closed = False; process._profile_lease = lease; process._program = PROGRAM; process._owner = None
        process._managed_graceful_drained = True  # Already-drained stand-in.
        process._spawn_attempted = True   # A browser that ran: its close erases (ProfileLease.close_for).
        process._marker = 'a' * 32; process._leader_identity = None; process._record_failure = None
        process.profile = lease.claim(process, PROGRAM); process._profile_identity = lease.identity
        return process

    def test_a_shared_store_refuses_before_any_profile_is_made(self):
        from angelo_agent import fab_browser_profile as profile
        for store_name, code in (('connections', 'PROFILE_METADATA_UNSAFE'), ('scratch', 'PROFILE_ROOT_UNSAFE')):
            for shared in ('mode', 'acl'):
                with self.subTest(store=store_name, shared=shared), self.root() as root:
                    folder = root / store_name
                    folder.mkdir(mode=0o700)
                    if shared == 'mode':
                        os.chmod(folder, 0o755)
                    else:
                        os.chmod(folder, 0o700)
                        acl(folder, 'group:everyone allow list,search,file_inherit,directory_inherit')
                    with patch.object(profile, 'snapshot', return_value={}), \
                            self.assertRaises(profile.ProfileUnavailable) as caught:
                        self.store(root)
                    self.assertEqual(caught.exception.code, code)
                    scratch = root / 'scratch'
                    self.assertEqual([] if not scratch.exists() else
                                     [p.name for p in scratch.iterdir() if p.name.startswith('fab-')], [])

    def test_a_profile_that_gains_an_entry_refuses_validation_and_the_browser_claim(self):
        from angelo_agent import fab_browser_profile as profile
        with self.root() as root, patch.object(profile, 'snapshot', return_value={}):
            lease = self.store(root).create()
            acl(lease.path, 'group:everyone allow list,search')
            with patch.object(profile, '_read', wraps=profile._read) as read, \
                    self.assertRaises(profile.ProfileUnavailable) as caught:
                lease.validate()
            self.assertEqual(caught.exception.code, 'PROFILE_CHANGED')
            read.assert_not_called()
            with self.assertRaises(profile.ProfileUnavailable) as caught:
                lease.claim(object(), PROGRAM)
            self.assertEqual(caught.exception.code, 'PROFILE_CHANGED')
            self.assertTrue(lease.path.exists())   # Refused, never erased for it.
            clear_acl(lease.path)
            lease.cancel_pending(PROGRAM)

    def test_ancestor_acl_refuses_before_creating_missing_components(self):
        from angelo_agent import fab_browser_profile as profile
        with self.root() as root:
            acl(root, 'group:everyone allow add_subdirectory,directory_inherit')
            try:
                with self.assertRaises(profile.ProfileUnavailable):
                    profile.ProfileStore(root / 'missing' / 'connections', scratch=root / 'scratch')
                self.assertFalse((root / 'missing').exists())
                self.assertFalse((root / 'scratch').exists())
            finally:
                clear_acl(root)

    def test_store_acl_change_refuses_before_lock_or_binding_open(self):
        from angelo_agent import fab_browser_profile as profile
        with self.root() as root:
            store = self.store(root)
            acl(store.directory, 'group:everyone allow list,search')
            try:
                with patch.object(profile, '_open', wraps=profile._open) as opened, \
                        self.assertRaises(profile.ProfileUnavailable) as caught:
                    store.resume()
                self.assertEqual(caught.exception.code, 'PROFILE_METADATA_CHANGED')
                opened.assert_not_called()
            finally:
                clear_acl(store.directory)

    def test_landing_revalidates_acl_before_use_and_removal(self):
        from angelo_agent import fab_browser_download_file, private_roots
        from angelo_agent.fab_browser_process import BrowserUnavailable
        with self.root() as root, patch.object(private_roots, 'scratch_root', return_value=root):
            landing = fab_browser_download_file.Landing()
            acl(landing.path, 'group:everyone allow list,search')
            try:
                for operation in (landing.verify, landing.remove):
                    with self.assertRaisesRegex(BrowserUnavailable, 'DOWNLOAD_LANDING_CHANGED'):
                        operation()
                self.assertTrue(landing.path.exists())
            finally:
                clear_acl(landing.path)
                landing.remove()

    def test_scratch_fallback_needs_the_same_held_private_directory_proof(self):
        from angelo_agent import private_io, private_roots
        with self.root() as root:
            primary = root / private_roots.SCRATCH
            seen = []

            @contextmanager
            def prove(path, *, create):
                seen.append(path)
                self.assertTrue(create)
                raise private_io.PrivatePathRefused('NOT_PRIVATE', path)
                yield

            with patch.object(private_roots.storage, 'data_directory', return_value=root), \
                    patch.object(private_io, 'fab_directory', side_effect=prove), \
                    self.assertRaises(private_io.PrivatePathRefused):
                private_roots.scratch_root(fab=True)
            self.assertEqual(len(seen), 2)
            self.assertEqual(seen[0], primary)
            self.assertEqual(seen[1].parent, Path('/private/tmp'))
            self.assertTrue(seen[1].name.startswith(private_roots.FAB_BROWSER_PREFIX))

    def test_a_kept_profile_with_an_inherited_entry_is_never_resumed(self):
        from angelo_agent import fab_browser_profile as profile
        with self.root() as root, patch.object(profile, 'snapshot', return_value={}):
            store = self.store(root)
            lease = store.create(); path = lease.path
            self.process(lease).close(retain_profile=True)
            acl(path, 'group:everyone allow read,add_file,file_inherit,directory_inherit')
            with self.assertRaises(profile.ProfileUnavailable) as caught:
                store.resume()
            self.assertEqual(caught.exception.code, 'PROFILE_REOPEN_INCOMPLETE')
            self.assertEqual(store._binding()['state'], 'retained')
            self.assertTrue(path.exists())   # The person's kept sign-in stays; nothing reads or erases it.
            clear_acl(path)
            self.process(store.resume()).close()
            self.assertFalse(path.exists())


if __name__ == '__main__':
    unittest.main()
