/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file A confined shutil.move preflights its paths and uses a single rename when carrying startup entries. */

#include <Python.h>

#include <optional>
#include <string>

#include "bpy_angelo_guard_confine_hook_events.hh"
#include "bpy_angelo_guard_confine_intern.hh"

namespace blender::angelo_guard {

namespace {

PyObject *original_move = nullptr; /* CPython's own `shutil.move`, kept for the life of the process. */
PyObject *original_rename = nullptr;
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
    return PyObject_Call(original_move, args, kwargs);
  }
  static const char *keywords[] = {"src", "dst", "copy_function", nullptr};
  PyObject *source, *destination, *copy = nullptr;
  if (!PyArg_ParseTupleAndKeywords(args, kwargs, "OO|O:move", keywords, &source, &destination, &copy)) {
    return nullptr;
  }
  PyObject *from = as_path(source);
  PyObject *to = from ? as_path(destination) : nullptr;
  PyObject *paths = to ? PyTuple_Pack(2, from, to) : nullptr;
  PyObject *result = nullptr;
  std::optional<std::string> rename_to;
  if (paths && shutil_move_preflight(paths, rename_to) == 0) {
    if (rename_to) {
      const auto length = Py_ssize_t(rename_to->size());
      PyObject *target = PyBytes_Check(to) ? PyBytes_FromStringAndSize(rename_to->data(), length) :
                                            PyUnicode_DecodeFSDefaultAndSize(rename_to->data(), length);
      if (target) {
        PyObject *renamed = PyObject_CallFunctionObjArgs(original_rename, from, target, nullptr);
        if (renamed) {
          Py_DECREF(renamed);
          result = Py_NewRef(target);
        }
        Py_DECREF(target);
      }
    }
    else if (copy) {
      result = PyObject_CallFunctionObjArgs(original_move, from, to, copy, nullptr);
    }
    else {
      result = PyObject_CallObject(original_move, paths);
    }
  }
  Py_XDECREF(paths);
  Py_XDECREF(to);
  Py_XDECREF(from);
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
  PyObject *os = PyImport_ImportModule("os");
  original_rename = os ? PyObject_GetAttrString(os, "rename") : nullptr;
  Py_XDECREF(os);
  if (original_rename == nullptr) {
    Py_DECREF(current);
    return -1;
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
