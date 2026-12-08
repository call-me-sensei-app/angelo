# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Every snapshot Angelo's own Undo captures in a transaction takes its window from the transaction. No Blender.

A snapshot records the scene of the window it is made in (BLO_UndoWindowScope); without one, the writer records the
OS-focused window's scene, and after that window closes Undo or Redo switches the chat's window to it. Review 10 of
21b0c4ee01b: a stock-asset Before capture could be handed no window and the GTest (which called the capture helper
directly) would still pass. Now each transaction capture goes through ``capture_transaction_memfile``, which uses the
window the transaction began in (pinned by AngeloCaptureWindowTest), and this checks no other capture site exists:
``capture_memfile`` is called only by that helper and the GTest hook, and ``capture_checkpoint_initial`` (a Restore's
own snapshot, not a transaction) only from its publisher, ``ED_angelo_undo_checkpoint_initial``, which records the
window the Restore was asked in while it is still live, else the context's window (review 13 of b0fb973ea98; pinned by
CheckpointInitialWindowTest and test_the_restore_snapshot_takes_the_window_the_restore_was_asked_in below).
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import re
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
UNDO = ROOT / "source/blender/editors/undo"
CALL = re.compile(r"\b(capture_memfile|capture_checkpoint_initial|capture_transaction_memfile)\s*\(")


def enclosing_functions(source):
    """``[(offset, name)]`` of each top-level function definition (a line starting at column 0 that opens one)."""
    found = []
    for match in re.finditer(r"^[A-Za-z][^\n;]*?\b(\w+)\s*\([^;{]*?\)\s*(?:const\s*)?\{", source, re.M | re.S):
        found.append((match.start(), match.group(1)))
    return found


def callers(source, name):
    """The functions in ``source`` that call ``name`` (definitions themselves excluded)."""
    functions = enclosing_functions(source)
    found = []
    for match in CALL.finditer(source):
        if match.group(1) != name:
            continue
        line_start = source.rfind("\n", 0, match.start()) + 1
        if re.match(r"static\s+MemFileUndoStep\s*\*\s*$", source[line_start:match.start()]):
            continue   # Its definition.
        owner = [fn for offset, fn in functions if offset <= match.start()]
        found.append(owner[-1] if owner else None)
    return found


class CaptureSiteTests(unittest.TestCase):
    def setUp(self):
        self.source = (UNDO / "angelo_undo.cc").read_text(encoding="utf-8")

    def test_only_the_transaction_helper_and_the_gtest_hook_capture_directly(self):
        self.assertEqual(sorted(callers(self.source, "capture_memfile")),
                         ["capture_transaction_memfile", "test_capture_memfile"])

    def test_every_transaction_capture_goes_through_the_helper(self):
        # The program commit's Before, the stock-asset Before and the published After of both.
        sites = callers(self.source, "capture_transaction_memfile")
        self.assertEqual(sorted(sites), sorted(["undo_begin_impl", "ED_angelo_undo_stock_asset_begin",
                                                "ED_angelo_undo_finish_prepare",
                                                "test_capture_transaction_memfile"]))

    def test_the_helper_takes_the_window_from_the_transaction(self):
        body = self.source[self.source.index("static MemFileUndoStep *capture_transaction_memfile("):]
        body = body[:body.index("\n}\n")]
        self.assertIn("capture.main, capture.window,", body)
        self.assertIn("capture.wm->windows", body)   # Still open, or refused.
        self.assertNotIn("CTX_", body)

    def test_only_the_restore_publisher_captures_the_restore_snapshot(self):
        self.assertEqual(callers(self.source, "capture_checkpoint_initial"), ["ED_angelo_undo_checkpoint_initial"])

    def test_the_restore_snapshot_takes_the_window_the_restore_was_asked_in(self):
        # Review 13 of b0fb973ea98: the file read leaves the context on the first window, so the Restore owner carries
        # the window it was asked in from the replacement (wm_files.cc) to the snapshot (angelo_undo.cc).
        entry = self.source[self.source.index("bool ED_angelo_undo_checkpoint_initial("):]
        entry = entry[:entry.index("\n}\n")]
        self.assertIn("capture_checkpoint_initial(*main, restore_window(*wm, C, owner), error)", entry)
        helper = self.source[self.source.index("static const wmWindow *restore_window("):]
        helper = helper[:helper.index("\n}\n")]
        self.assertIn("BKE_undosys_checkpoint_restore_window(owner)", helper)
        self.assertIn("wm.windows", helper)   # Only a live window of this window manager.
        files = (ROOT / "source/blender/windowmanager/intern/wm_files.cc").read_text(encoding="utf-8")
        begin = files.index("CheckpointCaptureOwner *owner = BKE_undosys_checkpoint_restore_begin(")
        self.assertIn("BKE_undosys_checkpoint_restore_window_set(owner, CTX_wm_window(C));", files[begin:begin + 900])

    def test_no_other_file_captures_a_memfile_of_its_own(self):
        # Held out: a capture added in another undo source would bypass the helper.
        for path in sorted(UNDO.glob("*.cc")):
            if path.name in ("angelo_undo.cc", "angelo_undo_capture_window_test.cc"):
                continue
            with self.subTest(file=path.name):
                self.assertIsNone(re.search(r"\bcapture_(?:memfile|transaction_memfile)\s*\(",
                                            path.read_text(encoding="utf-8")))

    def test_the_scan_finds_a_site_that_picks_its_own_window(self):
        # The scan itself: a capture_memfile call placed in another function is reported under that function.
        mutated = self.source.replace(
            "      capture_transaction_memfile(*capture, nullptr, false, error, &capture->before);",
            "      capture_memfile(capture->main, nullptr, nullptr, false, error, &capture->before);")
        self.assertNotEqual(mutated, self.source)
        self.assertIn("ED_angelo_undo_stock_asset_begin", callers(mutated, "capture_memfile"))


if __name__ == "__main__":
    unittest.main()
