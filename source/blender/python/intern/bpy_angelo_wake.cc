/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Lightweight thread-safe Python bindings for coalesced main-thread wakeup:
 * - `_bpy._angelo_wake_main()`: callable from any thread to wake Blender's main event loop and
 *   mark Angelo's registered pump timer due immediately.
 * - `_bpy._angelo_wake_set_timer(func_or_none)`: main-thread-only binding of the `bpy.app.timers`
 *   callback UUID woken on `_angelo_wake_main()`.
 */

#include <Python.h>

#include <cstdint>

#include "BLI_threads.hh"

#include "WM_angelo_wake.hh"

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_wake.hh"

namespace blender {

namespace {
/* Strong Python reference to the currently bound timer callable (main-thread-only access).
 * Prevents address reuse (ABA) while `WM_angelo_wake` holds `reinterpret_cast<uintptr_t>(fn)`. */
PyObject *g_bound_timer_callable = nullptr;
}  // namespace

const char BPY_angelo_wake_main_doc[] =
    ".. function:: _angelo_wake_main()\n"
    "\n"
    "   Coalesced, thread-safe wakeup of the main event loop and bound Angelo pump timer.\n";

PyObject *BPY_angelo_wake_main(PyObject * /*self*/, PyObject * /*ignored*/)
{
  WM_angelo_wake_main();
  Py_RETURN_NONE;
}

const char BPY_angelo_wake_set_timer_doc[] =
    ".. function:: _angelo_wake_set_timer(function)\n"
    "\n"
    "   Main-thread-only: bind (or clear with None) the bpy.app.timers callback woken on\n"
    "   ``_angelo_wake_main()``.\n";

PyObject *BPY_angelo_wake_set_timer(PyObject * /*self*/, PyObject *function)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError, "_angelo_wake_set_timer must be called on the main thread");
    return nullptr;
  }
  if (BPY_angelo_guard_confined()) {
    BPY_angelo_guard_raise("Angelo main-loop wakeup timer binding is not available to agent scripts",
                           "_bpy._angelo_wake_set_timer");
    return nullptr;
  }
  if (function == Py_None) {
    WM_angelo_wake_set_timer(0);
    Py_CLEAR(g_bound_timer_callable);
    Py_RETURN_NONE;
  }
  if (!PyCallable_Check(function)) {
    PyErr_SetString(PyExc_TypeError, "function must be callable or None");
    return nullptr;
  }
  Py_INCREF(function);
  PyObject *previous = g_bound_timer_callable;
  g_bound_timer_callable = function;
  WM_angelo_wake_set_timer(reinterpret_cast<uintptr_t>(function));
  Py_XDECREF(previous);
  Py_RETURN_NONE;
}

static const char BPY_angelo_wake_activity_doc[] =
    ".. function:: _angelo_wake_activity(active)\n"
    "\n"
    "   Main-thread-only: acquire (True) or release (False) one latency-critical active-work\n"
    "   reference (suppressing macOS App Nap while ref-count > 0).\n";

static PyObject *BPY_angelo_wake_activity(PyObject * /*self*/, PyObject *active_obj)
{
  if (!BLI_thread_is_main()) {
    PyErr_SetString(PyExc_RuntimeError,
                    "_angelo_wake_activity must be called on the main thread");
    return nullptr;
  }
  if (BPY_angelo_guard_confined()) {
    BPY_angelo_guard_raise("Angelo active-work activity guard is not available to agent scripts",
                           "_bpy._angelo_wake_activity");
    return nullptr;
  }
  const int active = PyObject_IsTrue(active_obj);
  if (active < 0) {
    return nullptr;
  }
  if (active) {
    WM_angelo_active_work_begin();
  }
  else {
    WM_angelo_active_work_end();
  }
  Py_RETURN_NONE;
}

static PyMethodDef g_wake_activity_method = {
    "_angelo_wake_activity",
    BPY_angelo_wake_activity,
    METH_O,
    BPY_angelo_wake_activity_doc,
};

int BPY_angelo_wake_register_extra(PyObject *bpy_mod)
{
  if (bpy_mod == nullptr) {
    return 0;
  }
  if (PyObject_HasAttrString(bpy_mod, "_angelo_wake_activity")) {
    return 0;
  }
  PyObject *fn = PyCFunction_New(&g_wake_activity_method, nullptr);
  if (fn == nullptr) {
    return -1;
  }
  const int status = PyModule_AddObjectRef(bpy_mod, "_angelo_wake_activity", fn);
  Py_DECREF(fn);
  return status;
}

}  // namespace blender
