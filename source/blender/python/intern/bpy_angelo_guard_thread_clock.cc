/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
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
