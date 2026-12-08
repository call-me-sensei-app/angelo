# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Bound scan traversal on local fixture descriptors. There are no native tool calls."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login.

import io
import os
import stat
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from host_test_policy import environment_skip
import test_native_publish_bound_inputs  # noqa: F401  Adds the publisher directory to the fixture import path.

import builder_paths
import publisher_darwin_custody as darwin
import publisher_dmg_scan as dmg_scan
from published_files import PublishError


@unittest.skipUnless(os.name == "posix", environment_skip("disk admission uses POSIX descriptors"))
class SliceTests(unittest.TestCase):
    def test_mounted_block_slice_is_matched_to_the_held_raw_device(self):
        raw = SimpleNamespace(st_dev=3, st_rdev=9, st_ino=10, st_mode=stat.S_IFCHR | 0o400,
                              st_nlink=1, st_size=0, st_mtime_ns=1, st_ctime_ns=2)
        block = SimpleNamespace(**{**vars(raw), "st_mode": stat.S_IFBLK | 0o400, "st_ino": 11})
        path = "/dev/disk41s1"
        with mock.patch.object(dmg_scan.os, "open", return_value=42) as opened:
            self.assertEqual(dmg_scan._open_slice(path), 42)
            opened.assert_called_once_with("/dev/rdisk41s1", os.O_RDONLY | os.O_NONBLOCK | darwin.ABSOLUTE_NOFOLLOW)
        with mock.patch.object(dmg_scan, "_slice_entry", return_value=raw):
            with mock.patch.object(dmg_scan.os, "stat", side_effect=[raw, block]) as named:
                self.assertIs(dmg_scan._check_slice(42, path), raw)
                self.assertEqual(named.call_args_list, [mock.call("/dev/rdisk41s1", follow_symlinks=False),
                                                       mock.call(path, follow_symlinks=False)])
            for field, value in (("st_dev", 4), ("st_rdev", 23), ("st_mode", stat.S_IFLNK)):
                with self.subTest(field=field):
                    different = SimpleNamespace(**{**vars(block), field: value})
                    with mock.patch.object(dmg_scan.os, "stat", side_effect=[raw, different]):
                        with self.assertRaisesRegex(PublishError, "slices differ"):
                            dmg_scan._check_slice(42, path)


@unittest.skipUnless(os.name == "posix", environment_skip("rooted traversal needs POSIX descriptors"))
class RootedWalkTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.base = Path(temporary.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.root_fd = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        self.addCleanup(os.close, self.root_fd)
        self.root_entry = os.fstat(self.root_fd)
        self.mount = darwin.MountIdentity((41, 0), b"hfs", 0, b"/mount", b"/dev/disk41s1",
                                         731, dmg_scan.REQUIRED_FLAGS, 0)
        mount_identity = mock.patch.object(darwin, "mount_identity", return_value=self.mount)
        mount_identity.start()
        self.addCleanup(mount_identity.stop)
        self.nested = self.root / "tree" / "resources"
        self.nested.mkdir(parents=True)
        (self.root / "sibling").write_bytes(b"ordinary local fixture bytes")

    def scan(self):
        entry = self.root_entry
        with closing(dmg_scan._files(self.root_fd, "", entry.st_dev, self.mount, {entry.st_ino})) as files:
            return builder_paths.scan_payload(self.root, files, identity=[], folders=[])

    def test_shared_rules_scan_nested_payload_and_skip_symlink_targets(self):
        external = self.base / "external"
        external.mkdir()
        (external / "content").write_bytes(b"/home/fixture-outside/payload")
        (self.root / "link").symlink_to(external, target_is_directory=True)
        (self.nested / "content").write_bytes("/home/fixture-inside/content".encode("utf-16-le"))
        report = self.scan()
        self.assertEqual(report["files"], 2)
        self.assertEqual(set(report["hits"]), {"tree/resources/content"})
        self.assertEqual(report, builder_paths.scan(self.root, identity=[], folders=[]))

    def test_unreadable_nested_directory_refuses_even_with_a_readable_sibling(self):
        listdir = os.listdir
        blocked = darwin.identity(self.nested.stat())

        def enumerate_directory(fd):
            if darwin.identity(os.fstat(fd)) == blocked:
                raise PermissionError("fixture cannot enumerate the nested directory")
            return listdir(fd)

        with mock.patch.object(os, "listdir", side_effect=enumerate_directory):
            with self.assertRaisesRegex(PermissionError, "cannot enumerate the nested directory"):
                self.scan()

    def test_short_read_closes_the_file_and_open_ancestor_descriptors(self):
        open_file, fdopen = os.open, os.fdopen
        opened = []

        def open_entry(path, flags, *, dir_fd):
            fd = open_file(path, flags, dir_fd=dir_fd)
            if path != "sibling":
                opened.append(fd)
            return fd

        def streams(fd, mode, **options):
            if darwin.identity(os.fstat(fd)) == darwin.identity((self.nested / "content").stat()):
                return io.BytesIO(b"")
            return fdopen(fd, mode, **options)

        (self.nested / "content").write_bytes(b"nested payload")
        with mock.patch.object(os, "open", side_effect=open_entry), \
                mock.patch.object(os, "fdopen", side_effect=streams):
            with self.assertRaisesRegex(PublishError, "read differs from the recorded size"):
                self.scan()
        self.assertEqual(len(opened), 3)
        for fd in opened:
            with self.assertRaises(OSError):
                os.fstat(fd)

    def test_same_device_with_a_different_mount_identity_is_refused(self):
        crossing = darwin.identity(self.nested.stat())

        def mount_identity(fd):
            if darwin.identity(os.fstat(fd)) == crossing:
                return self.mount._replace(point=b"/mount/tree/resources")
            return self.mount

        with mock.patch.object(darwin, "mount_identity", side_effect=mount_identity):
            with self.assertRaisesRegex(PublishError, "crosses a mount at tree/resources"):
                self.scan()

    def test_special_entry_is_refused_without_opening_it(self):
        os.mkfifo(self.nested / "fifo")
        with self.assertRaisesRegex(PublishError, "unsupported entry at tree/resources/fifo"):
            self.scan()


if __name__ == "__main__":
    unittest.main()
