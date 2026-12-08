# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A job's staging denial is retired only when its folder's removal is proven, on every system. No Blender.

Regression (2.2.0 final candidate F' 9d43719f2e7, macOS only): the proof was the held descriptor's link count reaching
0. APFS keeps reporting 2 for a removed directory held open (measured), so every discard on macOS failed its own check
("The staging directory changed during cleanup"), the export said "Staging cleanup failed" and the denial outlived its
folder. The rule now (job_recovery_read.removal_proven and the guard's retire in the writable access module
directory_removed): a link count of 0 proves it; otherwise Angelo's own identity-checked removal must have succeeded
AND an exclusive create in the held directory must be refused with ENOENT. Doubt keeps the denial: an identity
mismatch, a failed rmdir, a removal Angelo did not make, a probe that is made or answers anything but ENOENT.

The macOS cases run on any POSIX host: an APFS stand-in reports a link count of 2 for the held descriptor. Cases from
guard-gaps-220's defensive review (its unpushed 17d55452f7d) are adapted to this module's names.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import errno
import os
import sys
import tempfile
import unittest
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "scripts/addons_core"), str(HERE)]
from angelo_agent import checkpoint_filesystem as cf  # noqa: E402
from angelo_agent import job_output_links, job_outputs  # noqa: E402
from angelo_agent import job_recovery_read as jrr  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402

STAGING = ".angelo-job-0123456789abcdef"
PROBE = ".angelo-removed-"


@unittest.skipIf(os.name == "nt", environment_skip("POSIX descriptors (Windows keeps its own handle rule)"))
class StagingRemovalProof(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name).resolve()
        self.path = self.root / STAGING
        self.path.mkdir()
        (self.path / "frame_0001.png").write_bytes(b"x")
        (self.path / job_outputs.MARKER).write_text("id")
        self.parent = os.open(self.root, os.O_RDONLY | os.O_DIRECTORY)
        self.folder = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY)
        self.retired = []

    def tearDown(self):
        os.close(self.folder)
        os.close(self.parent)
        self.tmp.cleanup()

    def record(self, path, descriptor, add, *, adopt=False, retire=False):
        self.retired.append((Path(path), descriptor, add, retire))
        return True

    def apfs(self):
        """APFS stand-in: macOS's rule, and the held directory reports a link count of 2, removed or not."""
        real = cf.directory_info

        def info(folder):
            result = real(folder)
            if folder == self.folder:
                fields = list(result)
                fields[3] = 2   # st_nlink
                return os.stat_result(fields)
            return result
        stack = ExitStack()
        stack.enter_context(patch.object(jrr, "_DARWIN", True))
        stack.enter_context(patch.object(cf, "directory_info", side_effect=info))
        return stack

    def dispose(self):
        with patch.object(jrr, "writer_staging", side_effect=self.record):
            jrr.dispose_staging(self.path, self.parent, self.folder, set())

    def leftovers(self):
        return [name for name in os.listdir(self.root) if not name.startswith(".angelo-cleanup-")]

    def test_apfs_link_count_still_proves_a_real_removal(self):
        # On F' 9d43719f2e7 this raised "The staging directory changed during cleanup" and nothing retired.
        with self.apfs():
            self.dispose()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.retired, [(self.path, self.folder, False, True)])
        self.assertEqual(self.leftovers(), [])

    def test_an_exported_staging_folder_is_disposed_of_on_apfs(self):
        # The same through a job's Staging, as an export disposes of it.
        workspace = self.root / "project"
        workspace.mkdir()
        output = job_outputs.admit_output(FileWorkspace(workspace), "renders/shot")
        staging = job_outputs.Staging(workspace, output, "apfs").create()
        (staging.path / "frame.png").write_bytes(b"x")
        real = cf.directory_info

        def info(folder):
            result = real(folder)
            fields = list(result)
            fields[3] = max(fields[3], 2)
            return os.stat_result(fields)
        with patch.object(jrr, "_DARWIN", True), patch.object(cf, "directory_info", side_effect=info):
            staging.discard()
        self.assertFalse(staging.path.exists())
        self.assertIsNone(staging.cleanup_error)

    def test_identity_mismatch_keeps_the_denial(self):
        real = jrr._same_directory
        calls = []

        def same(parent, name, held):
            calls.append(name)
            if len(calls) == 3:   # The entry in the private sibling, just before its rmdir.
                raise ValueError("The staging directory changed during cleanup")
            return real(parent, name, held)
        with self.apfs(), patch.object(jrr, "_same_directory", side_effect=same):
            with self.assertRaises(ValueError):
                self.dispose()
        self.assertEqual(self.retired, [])
        self.assertTrue(self.path.is_dir())   # Put back where it was.

    def test_a_failed_rmdir_keeps_the_denial(self):
        with self.apfs(), patch.object(job_output_links, "remove_entry", side_effect=OSError(errno.EBUSY, "busy")):
            with self.assertRaises(OSError):
                self.dispose()
        self.assertEqual(self.retired, [])
        self.assertTrue(self.path.is_dir())

    def test_without_its_own_removal_the_probe_proves_nothing(self):
        for name in os.listdir(self.path):
            os.unlink(self.path / name)
        os.rmdir(self.path)   # Removed by someone else: the probe alone would answer ENOENT.
        with self.apfs():
            self.assertFalse(jrr.removal_proven(self.folder, False))
            with self.assertRaises((ValueError, OSError)):
                self.dispose()
        self.assertEqual(self.retired, [])

    def test_a_present_folder_is_never_proven_removed_and_keeps_nothing_of_the_probe(self):
        with self.apfs():
            self.assertFalse(jrr.removal_proven(self.folder, True))
        self.assertEqual(sorted(os.listdir(self.path)), sorted(["frame_0001.png", job_outputs.MARKER]))

    def test_a_replaced_folder_is_judged_by_the_held_one(self):
        for name in os.listdir(self.path):
            os.unlink(self.path / name)
        os.rmdir(self.path)
        self.path.mkdir()   # Another folder at the same name.
        replacement = os.open(self.path, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, replacement)
        with self.apfs():
            self.assertTrue(jrr.removal_proven(self.folder, True))   # The held one is gone.
        with patch.object(jrr, "_DARWIN", True), patch.object(cf, "directory_info", side_effect=lambda folder:
                os.stat_result(list(os.fstat(folder))[:3] + [2] + list(os.fstat(folder))[4:])):
            self.assertFalse(jrr.removal_proven(replacement, True))   # The present one is not.
        self.assertEqual(os.listdir(self.path), [])

    def test_any_other_probe_answer_is_not_removal(self):
        for name in os.listdir(self.path):
            os.unlink(self.path / name)
        os.rmdir(self.path)
        real_open = os.open
        for answer in (PermissionError(errno.EACCES, "denied"), OSError(errno.EIO, "io"),
                       FileExistsError(errno.EEXIST, "exists")):
            def refused(name, flags, mode=0o777, *, dir_fd=None, answer=answer):
                if str(name).startswith(PROBE):
                    raise answer
                return real_open(name, flags, mode, dir_fd=dir_fd)
            with self.apfs(), patch.object(os, "open", side_effect=refused):
                with self.assertLogs(jrr.__name__, "WARNING"):
                    self.assertFalse(jrr.removal_proven(self.folder, True), answer)   # Even removed.

    def test_a_probe_that_cannot_be_taken_back_is_not_proof(self):
        real_unlink = os.unlink

        def stuck(name, *, dir_fd=None):
            if str(name).startswith(PROBE):
                raise PermissionError(errno.EPERM, "Operation not permitted", name)
            return real_unlink(name, dir_fd=dir_fd)
        with self.apfs(), patch.object(os, "unlink", side_effect=stuck):
            with self.assertLogs(jrr.__name__, "WARNING"):
                self.assertFalse(jrr.removal_proven(self.folder, True))

    @unittest.skipIf(sys.platform == "darwin", environment_skip("APFS reports a removed directory's link count as 2"))
    def test_linux_rule_is_unchanged(self):
        real_open = os.open

        def no_probe(name, flags, mode=0o777, *, dir_fd=None):
            if str(name).startswith(PROBE):
                raise AssertionError("Linux proves removal by the link count, without a probe")
            return real_open(name, flags, mode, dir_fd=dir_fd)
        with patch.object(jrr, "_DARWIN", False), patch.object(os, "open", side_effect=no_probe):
            self.assertFalse(jrr.removal_proven(self.folder, True))   # Still in place: link count above 0.
            self.dispose()
        self.assertFalse(self.path.exists())
        self.assertEqual(self.retired, [(self.path, self.folder, False, True)])

    def test_other_posix_systems_keep_the_link_count_alone(self):
        # Removed by Angelo but a link count above 0 off macOS: unproven, as before (no probe off macOS).
        real = cf.directory_info
        with patch.object(jrr, "_DARWIN", False), patch.object(cf, "directory_info", side_effect=lambda folder:
                os.stat_result(list(real(folder))[:3] + [2] + list(real(folder))[4:])):
            with self.assertRaises(ValueError):
                self.dispose()
        self.assertEqual(self.retired, [])


class NativeRuleMatches(unittest.TestCase):
    """The native retire applies the same rule, and only when retiring (Python asks only after its own removal)."""

    def test_native_rule(self):
        source = (ROOT / "source/blender/python/intern/bpy_angelo_guard_confine_writable_access.cc").read_text(
            encoding="utf-8")
        start = source.index("static bool directory_removed(")
        body = source[start:source.index("PyObject *writable::guard_writer_staging(")]
        self.assertIn("if (info.st_nlink == 0) {\n    return true;", body)
        self.assertIn(PROBE, body)
        self.assertIn("O_WRONLY | O_CREAT | O_EXCL | O_NOFOLLOW | O_CLOEXEC", body)
        self.assertIn("if (errno == ENOENT) {\n      return true;", body)
        self.assertIn("unlinkat(descriptor, name, 0)", body)
        self.assertEqual(body.count("return true;"), 2)   # Only the two proofs.
        self.assertIn("const bool unlinked = retire && directory_removed(descriptor, info);", source)


if __name__ == "__main__":
    unittest.main()
