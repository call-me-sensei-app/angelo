/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Judging a gated call's arguments (`gate_check`; doc/angelo/script_confinement_pipeline.rst): every argument the
 * table names a file with is judged like `open`, and the call goes on with exactly what was judged, the script's own
 * object (an `os.PathLike`, a text subclass, an iterable of folders) never reaching the binding.
 */

#include <Python.h>

#include <cstring>
#include <string>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

/* -------------------------------------------------------------------- */
/** \name Judging a call's arguments
 * \{ */

static Py_ssize_t shift_of(const Gate &gate)
{
  return gate.kind == Kind::Function || gate.kind == Kind::Static ? 0 : 1;
}

/** A file argument judged: refused when it can't be read as a path (`gate_text`); -1 when refused. `recognised`:
 * whether it was read as a path (`gate_text`), so the call gets the text in its place, empty too. */
static int judge_value(PyObject *value, bool write, const char *what, std::string &text, bool &recognised)
{
  if (!gate_text(value, text, recognised)) {
    pending_refusal = UNREADABLE_PATH;
    return refuse(UNREADABLE_PATH, what);
  }
  return judge_text(text, write, what);
}

/* `put_argument` (pipeline.hh): always a new tuple or dict, published only when complete (a full `PyTuple_GetSlice` of a
 * tuple is that tuple: writing into it changed the caller's own arguments); -1 (an exception set) when it can't be
 * made, and the call is refused, never made with the script's object. */
int put_argument(PyObject **args, PyObject **kwargs, Py_ssize_t shift, const Arg &arg, PyObject *value,
                 bool insert_keyword)
{
  const Py_ssize_t index = arg.position >= 0 ? arg.position + shift : -1;
  if (index >= 0 && index < PyTuple_GET_SIZE(*args)) {
    PyObject *copy = PyTuple_New(PyTuple_GET_SIZE(*args));
    if (copy == nullptr) {
      return -1;
    }
    for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(*args); i++) {
      PyTuple_SET_ITEM(copy, i, Py_NewRef(i == index ? value : PyTuple_GET_ITEM(*args, i)));
    }
    Py_SETREF(*args, copy);
    return 0;
  }
  if (arg.keyword == nullptr || (*kwargs == nullptr && !insert_keyword)) {
    return 0;
  }
  PyObject *copy = *kwargs ? PyDict_Copy(*kwargs) : PyDict_New();
  if (copy == nullptr || PyDict_SetItemString(copy, arg.keyword, value) != 0) {
    Py_XDECREF(copy);
    return -1;
  }
  Py_XSETREF(*kwargs, copy);
  return 0;
}

static int replace_argument(PyObject **args, PyObject **kwargs, Py_ssize_t shift, const Arg &arg, PyObject *value)
{
  return put_argument(args, kwargs, shift, arg, value, false);
}

/** Whether a value is plain text the binding reads as it is (no Python code of the script's runs when it does). */
static bool plain_text(PyObject *value)
{
  return value == nullptr || value == Py_None || PyUnicode_CheckExact(value) || PyBytes_CheckExact(value);
}

/** The judged text of a path object as plain text for a binding that converts only strict UTF-8 (mantaflow's: a
 * surrogate-escaped name fails its conversion and crashes it): a new reference, or null (refused) when it isn't. */
static PyObject *strict_text(const std::string &path, const char *what)
{
  PyObject *plain = PyUnicode_DecodeUTF8(path.data(), Py_ssize_t(path.size()), "strict");
  if (plain == nullptr) {
    PyErr_Clear();
    pending_refusal = UNREADABLE_PATH;
    refuse(UNREADABLE_PATH, what);
  }
  return plain;
}

/** Refused (UNREADABLE_PATH) unless Mantaflow can read `value` as its text exactly: bytes that aren't strict UTF-8
 * would fail its conversion (and crash it); a keyword name that isn't an exact `str` of strict UTF-8 without a null
 * runs Python when compared, crashes its conversion, or is cut at the null. 0 when it can. */
static int mantaflow_text(PyObject *value, bool name, const char *what)
{
  bool readable = true;
  if (name) {
    Py_ssize_t size = 0;
    const char *utf8 = PyUnicode_CheckExact(value) ? PyUnicode_AsUTF8AndSize(value, &size) : nullptr;
    readable = utf8 != nullptr && strlen(utf8) == size_t(size);
  }
  else if (PyBytes_CheckExact(value)) {
    PyObject *text = PyUnicode_DecodeUTF8(PyBytes_AS_STRING(value), PyBytes_GET_SIZE(value), "strict");
    readable = text != nullptr;
    Py_XDECREF(text);
  }
  if (readable) {
    return 0;
  }
  PyErr_Clear();
  pending_refusal = UNREADABLE_PATH;
  return refuse(UNREADABLE_PATH, what);
}

/** Every text argument of a call whose signature the library doesn't publish (mantaflow's), judged; each one read as a
 * path that isn't plain text is put in place of the script's object, as `gate_check` does for a named argument. One
 * new tuple and one new dict at most, published when complete: the dict is made anew in the keywords' own order with
 * their exact `str` keys (each checked first), so no key's hash or equality runs while it is filled, and the keywords'
 * dict is never changed while it is walked. */
static int judge_every_string(PyObject **args, PyObject **kwargs, Py_ssize_t shift, bool write, const char *what)
{
  PyObject *new_args = nullptr;
  std::vector<std::pair<PyObject *, PyObject *>> replaced; /* A keyword's key (borrowed) and its text (owned). */
  std::string text;
  bool recognised = false;
  auto fail = [&]() {
    Py_XDECREF(new_args);
    for (auto &[key, plain] : replaced) {
      Py_DECREF(plain);
    }
    return -1;
  };
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (*kwargs != nullptr && PyDict_Next(*kwargs, &position, &key, &value)) {
    if (mantaflow_text(key, true, what) != 0) {
      return -1;
    }
  }
  for (Py_ssize_t i = shift; i < PyTuple_GET_SIZE(*args); i++) {
    value = PyTuple_GET_ITEM(*args, i);
    if (judge_value(value, write, what, text, recognised) != 0 || mantaflow_text(value, false, what) != 0) {
      return fail();
    }
    if (!recognised || plain_text(value)) {
      continue;
    }
    PyObject *plain = strict_text(text, what);
    if (plain == nullptr) {
      return fail();
    }
    if (new_args == nullptr && (new_args = PyTuple_New(PyTuple_GET_SIZE(*args))) != nullptr) {
      for (Py_ssize_t j = 0; j < PyTuple_GET_SIZE(*args); j++) {
        PyTuple_SET_ITEM(new_args, j, Py_NewRef(PyTuple_GET_ITEM(*args, j)));
      }
    }
    if (new_args == nullptr) {
      Py_DECREF(plain);
      return fail();
    }
    PyObject *old = PyTuple_GET_ITEM(new_args, i); /* The new tuple's own reference to the script's object. */
    PyTuple_SET_ITEM(new_args, i, plain);
    Py_DECREF(old);
  }
  position = 0;
  while (*kwargs != nullptr && PyDict_Next(*kwargs, &position, &key, &value)) {
    if (judge_value(value, write, what, text, recognised) != 0 || mantaflow_text(value, false, what) != 0) {
      return fail();
    }
    if (!recognised || plain_text(value)) {
      continue;
    }
    PyObject *plain = strict_text(text, what);
    if (plain == nullptr) {
      return fail();
    }
    replaced.emplace_back(key, plain);
  }
  PyObject *new_kwargs = nullptr;
  if (!replaced.empty()) {
    new_kwargs = PyDict_New();
    position = 0;
    size_t next = 0;
    while (new_kwargs != nullptr && PyDict_Next(*kwargs, &position, &key, &value)) {
      PyObject *put = value;
      for (size_t r = next; r < replaced.size(); r++) {
        if (replaced[r].first == key) {
          put = replaced[r].second;
          next = r + 1; /* Walked in the same order as above. */
          break;
        }
      }
      if (PyDict_SetItem(new_kwargs, key, put) != 0) { /* An exact str key (checked): no Python runs. */
        Py_CLEAR(new_kwargs);
      }
    }
    if (new_kwargs == nullptr) {
      return fail();
    }
  }
  for (auto &[replaced_key, plain] : replaced) {
    Py_DECREF(plain); /* The new dict holds its own reference now. */
  }
  if (new_args != nullptr) {
    Py_SETREF(*args, new_args);
  }
  if (new_kwargs != nullptr) {
    Py_SETREF(*kwargs, new_kwargs);
  }
  return 0;
}

/** The special case, then every argument the table names. */
int gate_check(Gate &gate, PyObject **args, PyObject **kwargs)
{
  if (!usd_confined && strncmp(gate.module, "pxr.", 4) == 0) {
    return refuse(NATIVE, gate.name);
  }
  if (special_before(gate, args, kwargs) != 0) {
    return -1;
  }
  const Py_ssize_t shift = shift_of(gate);
  for (const Arg &arg : gate.args) {
    PyObject *value = gate_argument(*args, *kwargs, shift, arg);
    int refused = 0;
    switch (arg.role) {
      case Role::None:
        break;
      case Role::Read:
      case Role::Write: {
        std::string text;
        bool recognised = false;
        refused = judge_value(value, arg.role == Role::Write, gate.name, text, recognised);
        if (refused == 0 && !plain_text(value) && recognised) {
          PyObject *judged = PyUnicode_DecodeFSDefaultAndSize(text.data(), Py_ssize_t(text.size()));
          const int replaced = judged ? replace_argument(args, kwargs, shift, arg, judged) : -1;
          Py_XDECREF(judged);
          if (replaced != 0) {
            return -1;
          }
        }
        break;
      }
      case Role::Folders: {
        std::vector<std::string> folders;
        if (!folder_list_checked(value, folders)) {
          pending_refusal = UNREADABLE_PATH;
          refused = refuse(UNREADABLE_PATH, gate.name);
          break;
        }
        for (const std::string &folder : folders) {
          if ((refused = judge_text(folder, false, gate.name)) != 0) {
            break;
          }
        }
        const bool materialx = value != nullptr && mx_originals.ready &&
                               (PyObject_TypeCheck(value, (PyTypeObject *)mx_originals.search_path) ||
                                PyObject_TypeCheck(value, (PyTypeObject *)mx_originals.file_path));
        if (refused == 0 && !plain_text(value) && !materialx) {
          /* Whatever the script handed over (an iterable, a list or tuple subclass whose `__getitem__` a binding's
           * caster reads instead of its `__iter__`) would be read again by the binding: the folders judged, as a
           * plain list. (A MaterialX search path stays: it was read with MaterialX's own `asString`, as its binding
           * reads it.) */
          PyObject *judged = PyList_New(0);
          for (const std::string &folder : folders) {
            PyObject *item = judged ? PyUnicode_DecodeFSDefaultAndSize(folder.data(), Py_ssize_t(folder.size())) :
                                      nullptr;
            if (item == nullptr || PyList_Append(judged, item) != 0) {
              Py_XDECREF(item);
              Py_XDECREF(judged);
              return -1;
            }
            Py_DECREF(item);
          }
          const int replaced = replace_argument(args, kwargs, shift, arg, judged);
          Py_DECREF(judged);
          if (replaced != 0) {
            return -1;
          }
        }
        break;
      }
      case Role::Native: {
        std::vector<std::string> native;
        if (!folder_list_checked(value, native)) {
          pending_refusal = UNREADABLE_PATH;
          refused = refuse(UNREADABLE_PATH, gate.name); /* Never "names nothing": a binding may read it. */
        }
        else if (!native.empty()) {
          refused = refuse(NATIVE, gate.name);
        }
        break;
      }
      case Role::AnyRead:
      case Role::AnyWrite:
        refused = judge_every_string(args, kwargs, shift, arg.role == Role::AnyWrite, gate.name);
        break;
    }
    if (refused != 0) {
      return -1;
    }
  }
  return 0;
}

/** \} */

}  // namespace blender::angelo_guard
