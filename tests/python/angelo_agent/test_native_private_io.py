# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""private_io: Angelo's private folders are made only on a proved path, and its private files are opened without
following a link or blocking (review of fab-linux 63e4e2cc438, MUST 1 and 4, which reach release on macOS and
Windows too). Each case plants what another account could plant: a link where a level belongs, a ``..`` in the
path, a FIFO where a file belongs. A refused path leaves the target untouched; a refused file never blocks."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
from pathlib import Path
import sys
import tempfile
import threading
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))
from host_test_policy import environment_skip  # noqa: E402
from angelo_agent import private_io, private_roots, storage  # noqa: E402

POSIX = unittest.skipIf(os.name == "nt", environment_skip(
    "POSIX ownership, mode bits, symlinks owned by an account and FIFOs (Windows: junctions are refused instead)"))
BLOCK_S = 5   # A blocking open would still be waiting by then; a refusal takes milliseconds.


def without_blocking(test, call):
    """Run ``call`` on a thread; fail when it is still waiting after ``BLOCK_S`` (a blocking open), else its result."""
    out = {}

    def run():
        try:
            out["value"] = call()
        except BaseException as error:   # noqa: BLE001 - handed back to the test
            out["error"] = error
    thread = threading.Thread(target=run, daemon=True)
    thread.start()
    thread.join(BLOCK_S)
    test.assertFalse(thread.is_alive(), "the open blocked on a FIFO")
    return out


@POSIX
class PrivateDirs(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-private-io-")
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))   # The walk follows only proved links: start from the real path.
        self.target = self.base / "elsewhere"
        self.target.mkdir()

    def test_missing_levels_are_made_private(self):
        made = private_io.make_private_dir(self.base / "a" / "b" / "scratch")
        self.assertTrue(made.is_dir())
        for level in (self.base / "a", self.base / "a" / "b", made):
            self.assertEqual(level.stat().st_uid, os.getuid())
            self.assertEqual(level.stat().st_mode & 0o077, 0, level)
        self.assertEqual(private_io.make_private_dir(made), made)   # An existing private folder is accepted as is.

    def test_failed_mkdir_closes_the_exact_held_parent(self):
        parent = []

        def deny(name, mode, *, dir_fd):
            parent.append(dir_fd)
            self.assertEqual(os.fstat(dir_fd).st_ino, self.base.stat().st_ino)
            raise PermissionError('directory creation denied')

        with patch.object(private_io.os, 'mkdir', side_effect=deny), \
                patch.object(private_io.os, 'close', wraps=os.close) as close:
            with self.assertRaises(PermissionError):
                private_io.make_private_dir(self.base / 'missing' / 'scratch')
        self.assertEqual(len(parent), 1)
        # Earlier ancestors can reuse that descriptor number. Its last close belongs to the failed parent.
        self.assertEqual(close.call_args.args, (parent[0],))
        with self.assertRaises(OSError):
            os.fstat(parent[0])

    def test_a_folder_anyone_can_write_is_refused_before_a_link_in_it_is_followed(self):
        shared = self.base / "shared"
        shared.mkdir()
        os.chmod(shared, 0o777)   # A shared folder, not sticky: anyone could have made a link in it.
        self.addCleanup(os.chmod, shared, 0o700)
        (shared / "state").symlink_to(self.target)
        with self.assertRaises(private_io.PrivatePathRefused) as refused:
            private_io.make_private_dir(shared / "state" / "Angelo" / "scratch")
        self.assertEqual(refused.exception.code, "NOT_PRIVATE")
        self.assertEqual(list(self.target.iterdir()), [], "a level was made through the planted link")

    def test_another_accounts_link_in_a_sticky_shared_folder_is_refused_and_its_target_untouched(self):
        shared = self.base / "tmp"
        shared.mkdir()
        os.chmod(shared, 0o1777)   # As /tmp: anyone may add an entry, only its owner may change it.
        self.addCleanup(os.chmod, shared, 0o700)
        (shared / "state").symlink_to(self.target)
        real_stat = os.stat

        def planted(path, *args, **kwargs):   # The link reads as another account's (making one needs root).
            info = real_stat(path, *args, **kwargs)
            if path == "state" and kwargs.get("follow_symlinks") is False:
                values = list(info)
                values[4] = os.getuid() + 1   # st_uid
                return os.stat_result(values)
            return info
        with patch.object(private_io.os, "stat", planted), self.assertRaises(private_io.PrivatePathRefused) as refused:
            private_io.make_private_dir(shared / "state" / "Angelo" / "scratch")
        self.assertEqual(refused.exception.code, "LINK")
        self.assertEqual(list(self.target.iterdir()), [], "a level was made through the planted link")
        private_io.make_private_dir(shared / "state" / "scratch")   # The person's own link there is followed.
        self.assertTrue((self.target / "scratch").is_dir())

    def test_a_link_only_the_person_could_make_is_followed(self):
        own = self.base / "own"
        own.mkdir(mode=0o700)
        (own / "state").symlink_to(self.target)   # In the person's own folder: no other account could plant it.
        private_io.make_private_dir(own / "state" / "scratch")
        self.assertTrue((self.target / "scratch").is_dir())

    def test_a_parent_reference_is_refused_before_anything_is_made(self):
        for path in (self.base / "a" / ".." / "elsewhere" / "x", self.base / "new" / ".." / ".." / "x"):
            with self.subTest(path=path), self.assertRaises(private_io.PrivatePathRefused) as refused:
                private_io.make_private_dir(path)
            self.assertEqual(refused.exception.code, "PARENT_REFERENCE")
        self.assertFalse((self.base / "a").exists())
        self.assertFalse((self.base / "new").exists())
        self.assertEqual(list(self.target.iterdir()), [])

    def test_a_file_where_a_level_belongs_is_refused(self):
        (self.base / "file").write_text("x")
        with self.assertRaises(private_io.PrivatePathRefused) as refused:
            private_io.make_private_dir(self.base / "file" / "scratch")
        self.assertEqual(refused.exception.code, "NOT_A_DIRECTORY")

    def test_a_folder_others_can_write_is_not_private(self):
        loose = self.base / "loose"
        loose.mkdir()
        os.chmod(loose, 0o777)
        self.addCleanup(os.chmod, loose, 0o700)
        with self.assertRaises(private_io.PrivatePathRefused):
            private_io.make_private_dir(loose)
        with self.assertRaises(private_io.PrivatePathRefused):
            private_io.make_private_dir(loose / "scratch")
        self.assertFalse((loose / "scratch").exists())

    def test_scratch_root_never_makes_a_level_through_a_planted_link(self):
        shared = self.base / "shared"
        shared.mkdir()
        os.chmod(shared, 0o777)
        self.addCleanup(os.chmod, shared, 0o700)
        (shared / "state").symlink_to(self.target)
        with patch.object(storage, "data_directory", lambda environ=None: shared / "state" / "Angelo"):
            root = private_roots.scratch_root()
        self.assertEqual(root, Path(tempfile.gettempdir()))   # Refused: the system's temporary folder, as before.
        self.assertEqual(list(self.target.iterdir()), [])


@POSIX
class PrivateFiles(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(prefix="angelo-private-io-")
        self.addCleanup(temp.cleanup)
        self.base = Path(os.path.realpath(temp.name))

    def test_a_fifo_where_a_file_belongs_is_refused_without_blocking(self):
        fifo = self.base / "metadata.json"
        os.mkfifo(fifo, 0o600)
        out = without_blocking(self, lambda: private_io.open_regular(fifo))
        self.assertIsInstance(out.get("error"), private_io.PrivatePathRefused)
        self.assertEqual(out["error"].code, "NOT_A_FILE")
        folder = os.open(self.base, os.O_RDONLY)
        self.addCleanup(os.close, folder)
        out = without_blocking(self, lambda: private_io.open_regular("metadata.json", dir_fd=folder))
        self.assertIsInstance(out.get("error"), private_io.PrivatePathRefused)

    def test_a_link_where_a_file_belongs_is_never_followed(self):
        real = self.base / "real"
        real.write_text("secret")
        (self.base / "link").symlink_to(real)
        with self.assertRaises(OSError):
            private_io.open_regular(self.base / "link")

    def test_a_regular_file_opens_and_a_lock_file_is_made(self):
        (self.base / "data").write_bytes(b"ok")
        fd = private_io.open_regular(self.base / "data")
        try:
            self.assertEqual(os.read(fd, 8), b"ok")
        finally:
            os.close(fd)
        fd = private_io.open_regular(self.base / "lock", os.O_RDWR | os.O_CREAT)
        os.close(fd)
        self.assertEqual((self.base / "lock").stat().st_mode & 0o777, 0o600 & ~_umask())

    def test_the_fab_profiles_metadata_read_refuses_a_fifo_without_blocking(self):
        from angelo_agent import fab_browser_profile
        fifo = self.base / "fab-browser.json"
        os.mkfifo(fifo, 0o600)
        out = without_blocking(self, lambda: fab_browser_profile._read(fifo))
        self.assertIsInstance(out.get("error"), fab_browser_profile.ProfileUnavailable)
        self.assertEqual(out["error"].args[0], "PROFILE_METADATA_UNSAFE")


def _umask():
    mask = os.umask(0)
    os.umask(mask)
    return mask


if __name__ == "__main__":
    unittest.main()
