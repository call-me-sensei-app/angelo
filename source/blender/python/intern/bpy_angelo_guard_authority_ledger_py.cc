/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The grant authority's ledger as Python methods of `_bpy._angelo_guard` (`define`, `get`,
 * `items`, `set`, `remove`). Split from `bpy_angelo_guard_authority.cc` (500-line rule) in 2.2.0.
 */

#include "BKE_global.hh"
#include "BLI_time.hh"
#include "WM_api.hh"
#include "WM_types.hh"
#include "bpy_angelo_guard_authority.hh"
#include "bpy_angelo_guard_authority_core.hh"
#include "bpy_angelo_guard_authority_py.hh"
#include "bpy_angelo_guard_confine.hh"
#include <Python.h>
#include <algorithm>
#include <cstring>
#include <iterator>
#include <string>
#include <vector>

namespace blender {

using angelo_guard::authority;
using angelo_guard::RegionSpec;
using angelo_guard::Scope;
using angelo_guard::SetResult;
using angelo_guard::Value;

/** Exactly None, bool, int, float or str: a subclass could answer differently each time it is
 * read. */
static bool value_of(PyObject *object, Value &r_value)
{
  if (object == Py_None) {
    r_value = Value();
  }
  else if (PyBool_Check(object)) {
    r_value = Value(object == Py_True);
  }
  else if (PyLong_CheckExact(object)) {
    int overflow = 0;
    const long long number = PyLong_AsLongLongAndOverflow(object, &overflow);
    if (overflow != 0 || (number == -1 && PyErr_Occurred())) {
      PyErr_SetString(PyExc_ValueError, "an int in the ledger fits 64 bits");
      return false;
    }
    r_value = Value(int64_t(number));
  }
  else if (PyFloat_CheckExact(object)) {
    r_value = Value(PyFloat_AS_DOUBLE(object));
  }
  else if (PyUnicode_CheckExact(object)) {
    std::string text;
    if (!text_of(object, text, "value")) {
      return false;
    }
    r_value = Value(std::move(text));
  }
  else {
    PyErr_SetString(PyExc_TypeError, "a ledger value is exactly None, bool, int, float or str");
    return false;
  }
  return true;
}

static PyObject *python_of(const Value &value)
{
  if (const bool *flag = std::get_if<bool>(&value)) {
    return PyBool_FromLong(*flag);
  }
  if (const int64_t *number = std::get_if<int64_t>(&value)) {
    return PyLong_FromLongLong(*number);
  }
  if (const double *real = std::get_if<double>(&value)) {
    return PyFloat_FromDouble(*real);
  }
  if (const std::string *text = std::get_if<std::string>(&value)) {
    return PyUnicode_FromStringAndSize(text->data(), Py_ssize_t(text->size()));
  }
  Py_RETURN_NONE;
}

PyObject *guard_define(PyObject * /*self*/, PyObject *args)
{
  PyObject *name_object = nullptr, *narrow_object = nullptr;
  if (!PyArg_ParseTuple(args, "UO:define", &name_object, &narrow_object)) {
    return nullptr;
  }
  if (confined()) {
    return refuse(SCRIPT_RUNS);
  }
  std::string name;
  Value narrow;
  if (!text_of(name_object, name, "namespace") || !value_of(narrow_object, narrow)) {
    return nullptr;
  }
  return PyBool_FromLong(authority().define(name, narrow));
}

PyObject *guard_get(PyObject * /*self*/, PyObject *args)
{
  PyObject *name_object = nullptr, *key_object = nullptr, *fallback = Py_None;
  if (!PyArg_ParseTuple(args, "UU|O:get", &name_object, &key_object, &fallback)) {
    return nullptr;
  }
  std::string name, key;
  if (!text_of(name_object, name, "namespace") || !text_of(key_object, key, "key")) {
    return nullptr;
  }
  const std::optional<Value> value = authority().get(name, key);
  return value ? python_of(*value) : Py_NewRef(fallback);
}

PyObject *guard_items(PyObject * /*self*/, PyObject *args)
{
  PyObject *name_object = nullptr;
  if (!PyArg_ParseTuple(args, "U:items", &name_object)) {
    return nullptr;
  }
  std::string name;
  if (!text_of(name_object, name, "namespace")) {
    return nullptr;
  }
  const auto items = authority().items(name);
  PyObject *result = PyTuple_New(Py_ssize_t(items.size()));
  if (result == nullptr) {
    return nullptr;
  }
  for (size_t i = 0; i < items.size(); i++) {
    PyObject *key = PyUnicode_FromStringAndSize(items[i].first.data(),
                                                Py_ssize_t(items[i].first.size()));
    PyObject *value = key ? python_of(items[i].second) : nullptr;
    PyObject *pair = value ? PyTuple_Pack(2, key, value) : nullptr;
    Py_XDECREF(key);
    Py_XDECREF(value);
    if (pair == nullptr) {
      Py_DECREF(result);
      return nullptr;
    }
    PyTuple_SET_ITEM(result, Py_ssize_t(i), pair);
  }
  return result;
}

PyObject *guard_set(PyObject * /*self*/, PyObject *args)
{
  PyObject *name_object = nullptr, *key_object = nullptr, *value_object = nullptr;
  if (!PyArg_ParseTuple(args, "UUO:set", &name_object, &key_object, &value_object)) {
    return nullptr;
  }
  std::string name, key;
  Value value;
  if (!text_of(name_object, name, "namespace") || !text_of(key_object, key, "key") ||
      !value_of(value_object, value))
  {
    return nullptr;
  }
  if (confined()) {
    return refuse(
        SCRIPT_RUNS); /* Either direction: narrowing would withdraw the person's consents. */
  }
  switch (authority().set(name, key, value, granting())) {
    case SetResult::Set:
      Py_RETURN_TRUE;
    case SetResult::Unchanged:
      Py_RETURN_FALSE;
    case SetResult::Refused:
      return refuse(confined() ? SCRIPT_RUNS : NOT_CLICKED);
    case SetResult::UnknownNamespace:
      PyErr_Format(PyExc_KeyError, "no ledger namespace %R", name_object);
      return nullptr;
    case SetResult::Full:
      PyErr_SetString(PyExc_ValueError, "the ledger is full or the text too long");
      return nullptr;
  }
  return nullptr;
}

PyObject *guard_remove(PyObject * /*self*/, PyObject *args)
{
  std::string name, key;
  if (!two_texts(args, "UU:remove", name, key)) {
    return nullptr;
  }
  if (confined()) {
    return refuse(SCRIPT_RUNS); /* Narrowing, yet the person's consents and approvals are theirs to
                                   withdraw. */
  }
  return PyBool_FromLong(
      authority().remove(name, key)); /* Narrowing: open to Angelo's own code. */
}

}  // namespace blender
