# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A publication's claim on an output name is removed after a failure or named when it cannot be; never replaces a file.

Where a volume has no exclusive rename (exFAT on macOS, network shares), ``job_output_links._move`` first creates the
output name exclusively (an empty file, the claim), then renames the staged file over it. Before 2.2.0's fix, the
metadata probe right after the claim ran outside the clean-up that removes the claim, so a probe that raised (an
I/O error on a removable volume) left a zero-byte image at the person's final path, and a retried publication went to
a suffixed folder beside it (review of the bake quit fix, 2026-12-02).

Covered, on this host's file system with the exclusive rename refused: a one-off failure right after the claim and
in the rename itself leaves no claim; a metadata companion that appears at the name between the first check and the
claim is never replaced or taken along (2.2.0 audit P1-7: the name is checked again right before the claim; one that
appears with the claim itself is the claim's own, as macOS provenance on exFAT makes it); a claim the clean-up cannot remove (its handle
unreadable, the clean-up's probe failing, a companion beside it) stays and the failure names it (``ClaimLeft``); a
name already taken is refused (``FileExistsError``) and the person's file there is left exactly as it was; and the
move publishes when nothing fails. Not covered: the documented residual of another process replacing the empty
claim just before the rename (module docstring).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE.parents[2] / "scripts/addons_core"), str(HERE)]
from angelo_agent import exclusive_rename, job_output_links  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402


def _refused(*_args, **_kwargs):
    raise exclusive_rename.Unsupported()   # No exclusive rename on this volume (exFAT on macOS, a share).


@unittest.skipIf(os.name == "nt", environment_skip("POSIX descriptors; the Windows backend moves without a claim"))
class Claims(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.TemporaryDirectory()
        base = Path(self.root.name)
        (base / "staging").mkdir()
        (base / "output").mkdir()
        (base / "staging" / "Crate_AO.png").write_bytes(b"\x89PNG staged image")
        self.source = os.open(base / "staging", os.O_RDONLY)
        self.target = os.open(base / "output", os.O_RDONLY)
        self.output = base / "output"

    def tearDown(self):
        os.close(self.source)
        os.close(self.target)
        self.root.cleanup()

    def move(self, failing_probe=(), failing_replace=False, companion_from=None, failing_fstat=False):
        """``_move`` with the exclusive rename refused. ``failing_probe``: which companion probes of the output name
        raise, counted in order (1: right after the claim; then the one before the rename, or the clean-up's when the
        first failed); ``companion_from``:
        from that probe on, a companion is reported beside the output name; ``failing_fstat``: the claim's handle
        cannot be read. Records in ``self.fired`` whether the claim existed when each injected failure fired."""
        real_partner, real_fstat, calls, self.fired = job_output_links.partner, os.fstat, [], []

        def claim_exists():
            return (self.output / "Crate_AO.png").exists()

        def partner(folder, name):
            if folder == self.target:
                calls.append(name)
                if len(calls) in failing_probe:
                    self.fired.append(("probe", len(calls), claim_exists()))
                    raise OSError(5, "Input/output error")
                if companion_from is not None and len(calls) >= companion_from:
                    return os.stat(self.output)   # Any stat result: a companion's identity.
            return real_partner(folder, name)

        def replace(*_args):
            self.fired.append(("replace", 0, claim_exists()))
            raise OSError(5, "Input/output error")

        def fstat(fd):
            if failing_fstat and claim_exists() and not self.fired:
                self.fired.append(("fstat", 0, True))
                raise OSError(5, "Input/output error")
            return real_fstat(fd)
        with patch.object(exclusive_rename, "rename", _refused), \
                patch.object(job_output_links, "partner", partner), \
                patch.object(job_output_links.os, "fstat", fstat), \
                patch.object(job_output_links, "replace_in_held_folder",
                             replace if failing_replace else job_output_links.replace_in_held_folder):
            return job_output_links._move(self.source, "Crate_AO.png", self.target, "Crate_AO.png")

    def test_a_probe_that_fails_right_after_the_claim_leaves_no_claim(self):
        with self.assertRaises(OSError) as raised:
            self.move(failing_probe=(1,))
        self.assertEqual(str(raised.exception), "[Errno 5] Input/output error")
        self.assertEqual(self.fired, [("probe", 1, True)], "the failure fired while the claim existed")
        self.assertEqual(sorted(os.listdir(self.output)), [], "a zero-byte claim stayed at the final path")

    def test_a_probe_or_rename_that_fails_later_leaves_no_claim(self):
        for case, fired in (({"failing_probe": (2,)}, ("probe", 2, True)),
                            ({"failing_replace": True}, ("replace", 0, True))):
            with self.subTest(case=case):
                with self.assertRaises(OSError):
                    self.move(**case)
                self.assertEqual(self.fired, [fired])
                self.assertEqual(sorted(os.listdir(self.output)), [])

    def test_a_claim_that_cannot_be_removed_is_reported_by_name(self):
        """It cannot be identified (its handle unreadable), the clean-up's own probe fails, or a companion sits
        beside it (removing the file could take that along): the claim stays and the failure names it."""
        for case in ({"failing_fstat": True}, {"failing_probe": (1, 2)}, {"failing_probe": (1,), "companion_from": 2}):
            with self.subTest(case=case):
                with self.assertRaises(job_output_links.ClaimLeft) as raised:
                    self.move(**case)
                self.assertEqual(raised.exception.filename, "Crate_AO.png")
                self.assertTrue(self.fired and self.fired[0][2], "the failure fired while the claim existed")
                self.assertEqual((self.output / "Crate_AO.png").read_bytes(), b"")
                (self.output / "Crate_AO.png").unlink()

    def test_a_companion_that_appears_before_the_claim_is_never_replaced(self):
        """One that arrives after the destination check at the top, while the move's handles are opened: the name is
        checked again right before the claim, so the move refuses with nothing claimed, the staged file staged and the
        companion as it was (2.2.0 audit P1-7: it was taken for the claim's own and replaced)."""
        companion = self.output / "._Crate_AO.png"

        def refused_after_a_companion_arrives(*_args):
            companion.write_bytes(b"\x00\x05\x16\x07 someone else's")
            raise exclusive_rename.Unsupported()
        with patch.object(job_output_links, "_paired_platform", lambda folder: folder == self.target), \
                patch.object(exclusive_rename, "rename", refused_after_a_companion_arrives), \
                self.assertRaises(FileExistsError):
            job_output_links._move(self.source, "Crate_AO.png", self.target, "Crate_AO.png")
        self.assertFalse((self.output / "Crate_AO.png").exists(), "nothing claimed")
        self.assertTrue((Path(self.root.name) / "staging" / "Crate_AO.png").exists(), "the staged file stays")
        self.assertEqual(companion.read_bytes(), b"\x00\x05\x16\x07 someone else's")

    def test_a_removal_that_meets_a_vanished_companion_reports_the_claim_still_there(self):
        """Review of 8731a047d35: a FileNotFoundError from the removal itself (a companion gone between its stat and
        open) is not "the claim is gone": the name is checked again, and the claim still there is reported."""
        import errno

        def vanished(*_args):
            raise FileNotFoundError(errno.ENOENT, "companion vanished")
        with patch.object(job_output_links, "remove_entry", vanished), \
                self.assertRaises(job_output_links.ClaimLeft) as raised:
            self.move(failing_probe=(1,))
        self.assertEqual((raised.exception.errno, raised.exception.filename), (errno.EIO, "Crate_AO.png"))
        self.assertEqual(str(raised.exception.__cause__), "[Errno 5] Input/output error")
        self.assertEqual((self.output / "Crate_AO.png").read_bytes(), b"")

    def test_a_taken_name_is_refused_and_its_file_left_as_it_was(self):
        (self.output / "Crate_AO.png").write_bytes(b"the person's own file")
        with self.assertRaises(FileExistsError):
            self.move()
        self.assertEqual((self.output / "Crate_AO.png").read_bytes(), b"the person's own file")
        self.assertTrue((Path(self.root.name) / "staging" / "Crate_AO.png").exists(), "the staged file stays")

    def test_the_move_publishes_when_nothing_fails(self):
        self.move()
        self.assertEqual((self.output / "Crate_AO.png").read_bytes(), b"\x89PNG staged image")


if __name__ == "__main__":
    unittest.main()
