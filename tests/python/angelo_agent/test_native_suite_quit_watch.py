# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The runner samples a suite that outlives its own finish, once, and changes nothing else. Blender is never launched.

The attachment suite's quit hung intermittently in native code (recheck 2 and 5 of b6edc4dae33), where the suite's
own timers may never fire; the 2026-12-01 audit (#311) asked for a parent-side watchdog. These cases use a host Python
child that prints its marker and then never quits, and a recorded sampler.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import native_suite_process as process_mod  # noqa: E402
import native_suite_quit_watch as quit_watch  # noqa: E402

MARKER = "SUITE_DONE_MARKER"


class Clock:
    def __init__(self):
        self.now = 0.0

    def __call__(self):
        return self.now


class QuitWatchTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp(prefix="quit-watch-"))
        self.log = self.folder / "suite.log"
        self.log.write_text("starting\n", encoding="utf-8")
        self.calls = []

    def watch(self, marker=MARKER, report=None, grace=60.0, platform="darwin"):
        suite = SimpleNamespace(marker=marker, report="receipt" if report else None)
        plan = {"suite": suite, "log": self.log, "directory": self.folder, "report": report}
        self.clock = Clock()
        sample = None if platform == "win32" else (lambda pid, out, _platform: (["sampler", str(pid)], False))
        return quit_watch.QuitWatch(plan, time.time() - 1, grace=grace, clock=self.clock, platform=platform,
                                    run=lambda command, **options: self.calls.append(command),
                                    **({"command": sample} if sample else {}))

    def test_a_suite_still_running_after_its_marker_is_sampled_once(self):
        watch = self.watch()
        self.assertIsNone(watch.poll(42))
        with open(self.log, "a", encoding="utf-8") as log:
            log.write("result " + MARKER[:6])
        self.assertIsNone(watch.poll(42))
        with open(self.log, "a", encoding="utf-8") as log:
            log.write(MARKER[6:] + " {}\n")   # A marker split across two reads still counts.
        self.assertIsNone(watch.poll(42))
        self.assertIsNotNone(watch.finished_at)
        self.clock.now += 59
        self.assertIsNone(watch.poll(42))
        self.assertEqual(self.calls, [])
        self.clock.now += 2
        self.assertEqual(watch.poll(42), self.folder / quit_watch.SAMPLE_NAME)
        self.clock.now += 600
        self.assertIsNone(watch.poll(42))
        self.assertEqual(len(self.calls), 1)
        self.assertIn("42", self.calls[0])

    def test_the_note_goes_into_the_log_only_after_the_process_ended(self):
        watch = self.watch(platform="win32")
        with open(self.log, "a", encoding="utf-8") as log:
            log.write(MARKER + "\n")
        watch.poll(7)
        self.clock.now += 61
        watch.poll(7)
        self.assertNotIn("quit watchdog", self.log.read_text(encoding="utf-8"))
        watch.write_note()
        self.assertIn("no native sampler on this platform", self.log.read_text(encoding="utf-8"))
        self.assertEqual(self.calls, [])

    def test_a_receipt_counts_as_finished_and_a_suite_with_neither_is_not_watched(self):
        receipt = self.folder / "receipt.json"
        watch = self.watch(marker=None, report=receipt, platform="linux")
        watch.poll(9)
        self.assertIsNone(watch.finished_at)
        receipt.write_text("{}", encoding="utf-8")
        watch.poll(9)
        self.assertIsNotNone(watch.finished_at)
        self.assertFalse(self.watch(marker=None).watching())

    def test_linux_writes_its_stacks_through_stdout(self):
        found = {"eu-stack": "/usr/bin/eu-stack", "gdb": None}
        command, to_stdout = quit_watch.sampler(5, "out.txt", "linux", which=found.get)
        self.assertEqual((command, to_stdout), (["/usr/bin/eu-stack", "-p", "5"], True))
        command, _ = quit_watch.sampler(5, "out.txt", "linux", which={"gdb": "/usr/bin/gdb"}.get)
        self.assertEqual(command[:3], ["/usr/bin/gdb", "-p", "5"])
        self.assertEqual(quit_watch.sampler(5, "out.txt", "win32"), (None, False))


class WaitTests(unittest.TestCase):
    def test_the_runner_polls_a_live_child_and_still_times_it_out(self):
        folder = Path(tempfile.mkdtemp(prefix="quit-wait-"))
        log = folder / "suite.log"
        sampled = []
        suite = SimpleNamespace(marker=MARKER, report=None)
        plan = {"suite": suite, "log": log, "directory": folder, "report": None}
        watch = quit_watch.QuitWatch(plan, time.time() - 1, grace=0.3, platform="linux",
                                     run=lambda command, **options: sampled.append(command))
        script = "import time; print(%r, flush=True); time.sleep(60)" % MARKER
        with open(log, "w", encoding="utf-8") as out:
            child = subprocess.Popen([sys.executable, "-c", script], stdout=out, stderr=subprocess.STDOUT,
                                     **process_mod._session_options())
            code, timed_out = process_mod._wait(child, 2.0, watch, tick=0.1)
        self.assertTrue(timed_out)   # The watchdog never ends or excuses a suite: its own timeout does.
        self.assertIsNotNone(watch.finished_at)
        self.assertTrue(watch.sampled)

    def test_a_child_that_quits_is_never_sampled(self):
        folder = Path(tempfile.mkdtemp(prefix="quit-wait-"))
        log = folder / "suite.log"
        suite = SimpleNamespace(marker=MARKER, report=None)
        plan = {"suite": suite, "log": log, "directory": folder, "report": None}
        watch = quit_watch.QuitWatch(plan, time.time() - 1, grace=0.3, run=lambda *a, **k: self.fail("sampled"))
        with open(log, "w", encoding="utf-8") as out:
            child = subprocess.Popen([sys.executable, "-c", "print(%r)" % MARKER], stdout=out,
                                     **process_mod._session_options())
            self.assertEqual(process_mod._wait(child, 20.0, watch, tick=0.1), (0, False))
        self.assertFalse(watch.sampled)


if __name__ == "__main__":
    unittest.main()
