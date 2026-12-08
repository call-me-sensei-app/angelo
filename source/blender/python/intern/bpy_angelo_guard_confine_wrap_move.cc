/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * `shutil.move` with its paths as text (doc/angelo/script_confinement.rst, "A script moves no protected folder").
 *
 * `shutil.move` raises its own audit event with the arguments as given, before its rename, and falls back to a copy
 * and a removal when the rename fails. The hook judges a move's source at that event (hook.cc `move_refused`), so a
 * refused move leaves no copy behind; a path object would not be readable there, and converting it inside the hook
 * would run its `__fspath__` where nothing is judged. So for a confined caller the wrapper converts both paths
 * (`os.fspath`, judged as any code the script runs) before calling the original, and the hook refuses a source it
 * can't read as text: only a call that bypassed this wrapper passes one. Other callers pass their arguments as
 * given.
 */

#include <Python.h>

#include "bpy_angelo_guard_confine_intern.hh"

namespace blender::angelo_guard {

namespace {

PyObject *original_move = nullptr; /* CPython's own `shutil.move`, kept for the life of the process. */
PyMethodDef move_definition;

/** `value` as `str` or `bytes` (a new reference), or null with Python's TypeError. */
PyObject *as_path(PyObject *value)
{
  if (PyUnicode_Check(value) || PyBytes_Check(value)) {
    return Py_NewRef(value);
  }
  return PyOS_FSPath(value);
}

PyObject *move_call(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  if (!confined_now()) {
    return PyObject_Call(original_move, args, kwargs); /* Unjudged: as given (the result keeps a Path a Path). */
  }
  PyObject *converted = PyTuple_New(PyTuple_GET_SIZE(args));
  if (converted == nullptr) {
    return nullptr;
  }
  for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(args); i++) {
    PyObject *item = PyTuple_GET_ITEM(args, i);
    PyObject *value = i < 2 ? as_path(item) : Py_NewRef(item);
    if (value == nullptr) {
      Py_DECREF(converted);
      return nullptr;
    }
    PyTuple_SET_ITEM(converted, i, value);
  }
  PyObject *named = nullptr;
  if (kwargs != nullptr) {
    named = PyDict_Copy(kwargs);
    for (const char *key : {"src", "dst"}) {
      PyObject *item = named ? PyDict_GetItemString(named, key) : nullptr; /* Borrowed. */
      PyObject *value = item ? as_path(item) : nullptr;
      if (named == nullptr || (item != nullptr && (value == nullptr || PyDict_SetItemString(named, key, value) < 0))) {
        Py_XDECREF(value);
        Py_XDECREF(named);
        Py_DECREF(converted);
        return nullptr;
      }
      Py_XDECREF(value);
    }
  }
  PyObject *result = PyObject_Call(original_move, converted, named);
  Py_XDECREF(named);
  Py_DECREF(converted);
  return result;
}

}  // namespace

bool move_argument_readable(PyObject *value)
{
  return value != nullptr && (PyUnicode_Check(value) || PyBytes_Check(value));
}

int install_wrappers_move()
{
  if (original_move != nullptr) {
    return 0; /* Once: never adopt what the attribute holds later. */
  }
  PyObject *module = PyImport_ImportModule("shutil");
  PyObject *current = module ? PyObject_GetAttrString(module, "move") : nullptr;
  Py_XDECREF(module);
  if (current == nullptr) {
    PyErr_Clear();
    return 0; /* No shutil (a stripped interpreter): no move to wrap. */
  }
  original_move = current;
  move_definition = {"move", (PyCFunction)(void (*)(void))move_call, METH_VARARGS | METH_KEYWORDS,
                     "shutil.move with its paths as text first (Angelo's confinement judges the source)."};
  PyObject *wrapper = PyCFunction_NewEx(&move_definition, nullptr, nullptr);
  if (wrapper == nullptr) {
    return -1;
  }
  put_in("shutil", "move", wrapper, original_move); /* And every other reference to it. */
  Py_DECREF(wrapper);
  return 0;
}

}  // namespace blender::angelo_guard
