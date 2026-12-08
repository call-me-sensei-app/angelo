# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Host-only checks of the machine factor for absolute timing limits (qa_machine.py, qa_waits.machine_limit)."""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

from pathlib import Path
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import qa_machine
import qa_waits


def ran(stdout, code=0):
    return lambda *args, **kwargs: subprocess.CompletedProcess(args, code, stdout=stdout, stderr="")


class MachineLimitTests(unittest.TestCase):
    def test_outside_the_runner_a_limit_is_the_calibrated_one(self):
        self.assertEqual(qa_waits.machine_limit(1.5, environ={}), 1.5)

    def test_a_slower_machine_gets_exactly_its_measured_factor(self):
        self.assertAlmostEqual(qa_waits.machine_limit(1.5, environ={qa_waits.FACTOR_ENV: "4.25"}), 6.375)

    def test_a_faster_machine_keeps_the_calibrated_limit(self):
        self.assertEqual(qa_waits.machine_limit(2.0, environ={qa_waits.FACTOR_ENV: "0.5"}), 2.0)

    def test_a_malformed_factor_is_an_error(self):
        for raw in ("", "zero", "-1", "0", "nan", "inf"):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                qa_waits.machine_limit(1.0, environ={qa_waits.FACTOR_ENV: raw})


class FactorTests(unittest.TestCase):
    def test_the_factor_is_the_measured_ratio_never_padded_never_below_one(self):
        self.assertEqual(qa_machine.factor(2.0, reference=0.5), 4.0)
        self.assertEqual(qa_machine.factor(0.3, reference=0.5), 1.0)
        with self.assertRaises(ValueError):
            qa_machine.factor(1.0, reference=0)

    def test_measure_reads_the_workloads_line(self):
        out = 'Blender 5.2.2\nANGELO_QA_REFERENCE {"seconds": 1.25, "runs": [1.2, 1.25, 1.3]}\nBlender quit\n'
        self.assertEqual(qa_machine.measure("Angelo", run=ran(out)), 1.25)

    def test_resolve_off_given_and_measured(self):
        self.assertEqual(qa_machine.resolve("off", "Angelo")["factor"], 1.0)
        self.assertEqual(qa_machine.resolve("3", "Angelo")["factor"], 3.0)
        with mock.patch.object(qa_machine, "REFERENCE_SECONDS", 0.5):
            got = qa_machine.resolve("auto", "Angelo", run=ran('ANGELO_QA_REFERENCE {"seconds": 1.0}\n'))
        self.assertEqual((got["factor"], got["source"], got["reference"]), (2.0, "measured", 0.5))

    def test_a_failed_measurement_keeps_the_strict_calibrated_limits(self):
        with mock.patch.object(qa_machine, "REFERENCE_SECONDS", 0.5):
            got = qa_machine.resolve("auto", "Angelo", run=ran("no result\n", code=1))
        self.assertEqual(got["factor"], 1.0)
        self.assertIn("measurement failed", got["source"])

    def test_the_workload_creates_no_data_block(self):
        source = qa_machine.WORKLOAD.read_text(encoding="utf-8")
        self.assertNotIn("bpy.data", source)
        self.assertNotIn("bpy.ops", source)


class ThreadCpuClockTests(unittest.TestCase):
    """qa_waits.thread_cpu_clock: the calling thread's own CPU time, also where Python lacks time.thread_time
    (Blender's macOS build), so a perf check records main-thread CPU beside wall time on every platform; a clock that
    can't be read is None, never an error in the check."""

    WORK = 0.15   # Seconds of the process's CPU time each busy phase spends (time.process_time, independent of it).

    def spin(self):
        """Busy until the process has spent WORK of CPU time (or 10 s of wall time pass, on a starved host)."""
        start, deadline = time.process_time(), time.perf_counter() + 10
        while time.process_time() - start < self.WORK and time.perf_counter() < deadline:
            pass
        return time.process_time() - start

    def check(self, clock):
        import threading
        start = clock()
        spent = self.spin()
        busy = clock() - start
        start = clock()
        time.sleep(0.2)
        slept = clock() - start
        worker = []
        other = threading.Thread(target=lambda: worker.append(self.spin()))
        start = clock()
        other.start()
        other.join()
        elsewhere = clock() - start
        self.assertGreaterEqual(spent, self.WORK, "the host gave the busy phase its CPU time")
        self.assertGreater(busy, 0.6 * spent, "this thread's own work counts")
        self.assertLess(slept, 0.05, "sleeping is no CPU time")
        self.assertGreaterEqual(worker[0], self.WORK, "the other thread spent its CPU time")
        self.assertLess(elsewhere, 0.05, "another thread's work is not this thread's")

    def without_thread_time(self, platform=None):
        """``thread_cpu_clock`` as in a Python built without ``time.thread_time`` (Blender's macOS build)."""
        saved = getattr(qa_waits.time, "thread_time", None)
        try:
            if saved is not None:
                del qa_waits.time.thread_time
            return qa_waits.thread_cpu_clock(platform)
        finally:
            if saved is not None:
                qa_waits.time.thread_time = saved

    def test_the_clock_reads_this_threads_cpu(self):
        clock = qa_waits.thread_cpu_clock()
        self.assertIsNotNone(clock, "every platform Angelo ships on has a thread clock")
        self.check(clock)

    def test_without_time_thread_time_the_c_library_clock_is_used_where_there_is_one(self):
        clock = self.without_thread_time()
        if sys.platform in ("darwin", "linux"):
            self.assertIsNotNone(clock)
            self.check(clock)
        else:   # Windows has time.thread_time in every build; it has no C library clock to fall back on.
            self.assertIsNone(clock)
        self.assertIsNone(self.without_thread_time(platform="plan9"), "no known thread clock: None")

    def test_a_failed_read_is_none_never_an_error(self):
        readings = [1.5]

        def flaky():
            if readings:
                return readings.pop()
            raise OSError(22, "clock_gettime")
        read = qa_waits.guarded(flaky)
        self.assertEqual(read(), 1.5, "the probe")
        self.assertIsNone(read(), "a later read that fails")

        def broken():
            raise OSError(22, "clock_gettime")
        readings[:] = [2.5]   # Through the factory: the probe works, the next read fails.
        for reader, expected in ((flaky, None), (broken, "no clock")):
            saved = qa_waits.time.thread_time if hasattr(qa_waits.time, "thread_time") else None
            try:
                qa_waits.time.thread_time = reader
                clock = qa_waits.thread_cpu_clock()
            finally:
                if saved is None:
                    del qa_waits.time.thread_time
                else:
                    qa_waits.time.thread_time = saved
            if expected == "no clock":
                self.assertIsNone(clock, "a clock whose probe fails is no clock")
            else:
                self.assertIsNotNone(clock, "its probe worked")
                self.assertIsNone(clock(), "a read after the probe that fails is None")

    def test_a_clock_that_cannot_be_set_up_is_none(self):
        """ctypes' own import can raise SystemError (a native type size that disagrees with libffi): no clock."""
        import ctypes
        saved = ctypes.CDLL

        def refuse(*args, **kwargs):
            raise SystemError("ffi type size mismatch")
        ctypes.CDLL = refuse
        try:
            self.assertIsNone(qa_waits._c_thread_clock(sys.platform if sys.platform in ("darwin", "linux")
                                                       else "linux"))
            self.assertIsNone(self.without_thread_time("linux"), "through thread_cpu_clock")
        finally:
            ctypes.CDLL = saved

if __name__ == "__main__":
    unittest.main()
