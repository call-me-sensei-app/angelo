/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * What the grant authority's Python surface (`bpy_angelo_guard_authority.cc`) shares with its
 * ledger methods (`bpy_angelo_guard_authority_ledger_py.cc`): the clock, the agent-script test,
 * argument reading and refusals. Internal; split in 2.2.0 (500-line rule).
 */

#pragma once

#include <Python.h>

#include <string>

#include "BLI_time.hh"

#include "bpy_angelo_guard_authority_core.hh"
#include "bpy_angelo_guard_confine.hh"

namespace blender {

inline constexpr const char *SCRIPT_RUNS = "Not while an agent script is running.";
inline constexpr const char *NOT_CLICKED = "Only your own click in Angelo can do this.";

inline double now()
{
  return BLI_time_now_seconds();
}

inline bool confined()
{
  return BPY_angelo_guard_confined();
}

inline bool text_of(PyObject *object, std::string &r_text, const char *what)
{
  if (!PyUnicode_CheckExact(object)) {
    PyErr_Format(PyExc_TypeError, "%s must be a str", what);
    return false;
  }
  Py_ssize_t size = 0;
  const char *data = PyUnicode_AsUTF8AndSize(object, &size);
  if (data == nullptr) {
    return false;
  }
  r_text.assign(data, size_t(size));
  return true;
}

inline PyObject *refuse(const char *message)
{
  PyErr_SetString(PyExc_PermissionError, message);
  return nullptr;
}

inline bool two_texts(PyObject *args, const char *format, std::string &a, std::string &b)
{
  PyObject *first = nullptr, *second = nullptr;
  if (!PyArg_ParseTuple(args, format, &first, &second)) {
    return false;
  }
  return text_of(first, a, "first argument") && text_of(second, b, "second argument");
}

/** Whether a grant scope is open on this thread and no agent script runs. */
inline bool granting()
{
  return angelo_guard::Scope::active() && !confined();
}

/* The surface methods (`bpy_angelo_guard_authority_surfaces_py.cc`). */
PyObject *guard_window_state(PyObject *self, PyObject *args);
PyObject *guard_unarmed(PyObject *self, PyObject *args);
PyObject *guard_take_tab(PyObject *self, PyObject *args);
PyObject *guard_focus(PyObject *self, PyObject *args);
PyObject *guard_open_surface(PyObject *self, PyObject *args);
PyObject *guard_close_surface(PyObject *self, PyObject *args);
PyObject *guard_cover(PyObject *self, PyObject *args);
/* The ledger's methods (`bpy_angelo_guard_authority_ledger_py.cc`). */
PyObject *guard_define(PyObject *self, PyObject *args);
PyObject *guard_get(PyObject *self, PyObject *args);
PyObject *guard_items(PyObject *self, PyObject *args);
PyObject *guard_set(PyObject *self, PyObject *args);
PyObject *guard_remove(PyObject *self, PyObject *args);

}  // namespace blender
