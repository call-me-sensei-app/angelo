# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""On macOS Angelo's work clock reads the thread's CPU time without ctypes, so it works inside a reviewed script's
region. No Blender.

Since the script guard seals ctypes on confined threads (b792c522eac), a ctypes call made there by Angelo's own code is
refused like the script's (2.2.0 final candidate F' 9d43719f2e7, macOS): Blender's bundled Python on macOS has neither
``time.thread_time`` nor ``time.clock_gettime``, so ``WorkClock``'s thread reader was a ctypes call, and Boolean rows
went unmeasured. Angelo's C module now reads that clock (``_angelo_guard.thread_cpu_ns``, bpy_angelo_guard_thread_clock.cc)
and WorkClock prefers it on macOS; ctypes stays the next route, and a refused reader falls back to the upper bound
(bcfa933709d). The cases run on any host: macOS is a stand-in with no time.thread_time and no ctypes at all.
"""

import suite_isolation  # noqa: F401  First: this test never sees a real provider login (provider_isolation.py).

import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path[:0] = [str(ROOT / "scripts/addons_core"), str(HERE)]
from angelo_agent import work_clock  # noqa: E402
from host_test_policy import environment_skip  # noqa: E402


class Samples:
    """A native reader that answers the given nanosecond samples in turn (then the last one)."""

    def __init__(self, *samples):
        self.samples, self.calls = list(samples), 0

    def __call__(self):
        self.calls += 1
        return self.samples.pop(0) if len(self.samples) > 1 else self.samples[0]


def macos(reader):
    """macOS as Blender's bundled Python sees it: no time.thread_time, Angelo's C module answering with ``reader``, and
    no ctypes at all (an import of it fails), as inside a reviewed script's region."""
    bpy_module = types.ModuleType("_bpy")
    bpy_module._angelo_guard = types.SimpleNamespace(thread_cpu_ns=reader)
    clock_module = types.SimpleNamespace(**{name: getattr(time, name) for name in dir(time)
                                           if not name.startswith("_") and name != "thread_time"})
    return (patch.object(work_clock, "time", clock_module), patch.object(work_clock.sys, "platform", "darwin"),
            patch.dict(sys.modules, {"_bpy": bpy_module, "ctypes": None}))


class NativeThreadClock(unittest.TestCase):
    def test_macos_reads_the_thread_clock_natively_without_ctypes(self):
        reader = Samples(1_000_000_000, 1_000_000_000, 3_500_000_000)   # Probe, clock start, a later read.
        time_patch, platform, modules = macos(reader)
        with time_patch, platform, modules, patch.object(
                work_clock, "_darwin_thread_time", side_effect=AssertionError("ctypes route taken")):
            selected = work_clock._thread_clock()
            clock = work_clock.WorkClock(thread_clock=selected)
            spent = clock()
        self.assertAlmostEqual(spent, 2.5, places=9)
        self.assertIsNotNone(clock._thread_clock, "the native reader is never refused")
        self.assertEqual(reader.calls, 3)

    def test_without_the_native_clock_ctypes_is_the_next_route(self):
        time_patch, platform, modules = macos(lambda: None)
        fallback = (lambda: 0.0)
        with time_patch, platform, modules, patch.object(work_clock, "_darwin_thread_time",
                                                         return_value=fallback) as ctypes_route:
            self.assertIs(work_clock._thread_clock(), fallback)
        ctypes_route.assert_called_once_with()

    def test_a_refused_ctypes_setup_is_no_clock(self):
        """With no native reader and ctypes refused (here: absent), there is no thread clock, never an error."""
        time_patch, platform, modules = macos(lambda: None)
        with time_patch, platform, modules:
            self.assertIsNone(work_clock._darwin_thread_time())
            self.assertIsNone(work_clock._thread_clock())

    def test_a_native_sample_that_is_missing_later_is_none_for_direct_callers(self):
        """Fab reads THREAD_CLOCK directly and takes None as "no clock"; WorkClock falls back to the upper bound."""
        reader = Samples(1_000_000_000, 1_000_000_000, None)
        time_patch, platform, modules = macos(reader)
        with time_patch, platform, modules:
            selected = work_clock._thread_clock()
            clock = work_clock.WorkClock(thread_clock=selected)
            self.assertIsNone(selected())
            self.assertGreaterEqual(clock(), 0.0)
        self.assertIsNone(clock._thread_clock, "the clock fell back for the rest of its life")

    def test_other_systems_keep_python_thread_time(self):
        if getattr(time, "thread_time", None) is None:
            self.skipTest(environment_skip("this Python has no time.thread_time (macOS: the native reader's case)"))
        with patch.object(work_clock, "_native_thread_time", side_effect=AssertionError("native route taken")):
            self.assertIs(work_clock._thread_clock(), time.thread_time)

    READER = ROOT / "source/blender/python/intern/bpy_angelo_guard_thread_clock.cc"

    # The whole file, byte for byte. Nothing here reads C++, so nothing can be hidden from it: any edit, comments and
    # layout included, fails until a reviewer updates this copy. The file reads the calling thread's CPU clock once,
    # takes no argument (both parameters unnamed; METH_NOARGS rejects any) and converts through the shared saturating
    # seconds + nanoseconds conversion (BLI_file_time.hh).
    EXPECTED = r'''/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The calling thread's own CPU time, for Angelo's cooperative budgets (work_clock.py). Blender's bundled Python on
 * macOS has neither `time.thread_time` nor `time.clock_gettime`, and its other route (a ctypes call to libSystem) is
 * refused inside a reviewed script's region, where those budgets are measured. This reads one clock of the calling
 * thread and nothing else: no argument, no other thread, process, file or address.
 */

#include <Python.h>

#ifndef _WIN32
#  include <ctime>
#endif

#include "BLI_file_time.hh"

#include "bpy_angelo_guard_confine_intern.hh"

namespace blender::angelo_guard {

PyObject *guard_thread_cpu_ns(PyObject * /*self*/, PyObject * /*args*/)
{
#if defined(_WIN32) || !defined(CLOCK_THREAD_CPUTIME_ID)
  Py_RETURN_NONE; /* Windows: Python's own time.thread_time. */
#else
  struct timespec now;
  if (clock_gettime(CLOCK_THREAD_CPUTIME_ID, &now) != 0) {
    Py_RETURN_NONE;
  }
  /* Through the saturating conversion every Angelo source uses for a seconds + nanoseconds time
   * (test_native_file_time.py): no multiplication by hand can overflow. */
  return PyLong_FromLongLong(static_cast<long long>(
      file_time::nanoseconds_saturated(int64_t(now.tv_sec), int64_t(now.tv_nsec))));
#endif
}

}  // namespace blender::angelo_guard
'''

    def check_reader(self, source):
        self.assertEqual(source, self.EXPECTED)

    def test_the_native_reader_exposes_only_the_calling_threads_cpu_time(self):
        self.check_reader(self.READER.read_bytes().decode("utf-8"))
        table = (ROOT / "source/blender/python/intern/bpy_angelo_guard_confine_module.cc").read_text(encoding="utf-8")
        self.assertRegex(table, r'\{"thread_cpu_ns", guard_thread_cpu_ns, METH_NOARGS,')

    def test_the_reading_of_the_native_reader_finds_a_change(self):
        """Held out: each change the pinned text exists to catch makes the comparison fail."""
        source = self.READER.read_bytes().decode("utf-8")
        changes = (("&now) != 0", "&now) != 0 || clock_gettime(CLOCK_REALTIME, &now) != 0"),
                   ("PyObject * /*args*/", "PyObject *args"),
                   ("file_time::nanoseconds_saturated", "other::nanoseconds_saturated"),
                   ("CLOCK_THREAD_CPUTIME_ID, &now", "CLOCK_PROCESS_CPUTIME_ID, &now"),
                   ("Py_RETURN_NONE;\n  }", "Py_RETURN_NONE;\n  }\n  (void)getpid();"),
                   # Comment tricks that hide or reveal code (a "/*" inside a line comment, a padded line
                   # splice), a form feed in a directive, and a change of line endings.
                   ("Py_RETURN_NONE;\n  }", "Py_RETURN_NONE;\n  }\n  // a /* b\n  clock_gettime(CLOCK_REALTIME, &now);\n"
                    "  // */"),
                   ("struct timespec now;\n", "struct timespec now;\n  // a \\ \n  /* b\n  (void)getpid();\n  // */\n"),
                   ("#ifndef _WIN32\n", "#ifndef _WIN32\f\n"),
                   ("\n", "\r\n"))
        for old, new in changes:
            with self.subTest(new):
                self.assertIn(old, source)
                with self.assertRaises(AssertionError):
                    self.check_reader(source.replace(old, new, 1))

if __name__ == "__main__":
    unittest.main()
