/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Replace loaded references to guarded Python entry points. */

#include <Python.h>

#include <unordered_map>
#include <unordered_set>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"

namespace blender::angelo_guard {

/* `weakref.finalize(obj, func, *args)`: a confined thread's `func` (installed code too: the arguments are the
 * script's) runs confined when `obj` dies, and never at interpreter exit, where nothing could confine it. Its object
 * is too small for the allocation record (`__slots__ = ()`), so it is judged as it is made. */
static PyObject *original_finalize_init = nullptr;

static PyObject *wrapped_finalize_init(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  if (!confined_now() || PyTuple_GET_SIZE(args) < 3) {
    return PyObject_Call(original_finalize_init, args, kwargs);
  }
  PyObject *new_args = PyTuple_GetSlice(args, 0, PyTuple_GET_SIZE(args));
  if (new_args == nullptr) {
    return nullptr;
  }
  PyObject *function = PyTuple_GET_ITEM(new_args, 2);
  if (PyCallable_Check(function)) {
    PyObject *deferred = defer(function);
    if (deferred == nullptr) {
      Py_DECREF(new_args);
      return nullptr;
    }
    PyTuple_SET_ITEM(new_args, 2, deferred); /* Steals; the slice's reference goes. */
    Py_DECREF(function);
  }
  PyObject *result = PyObject_Call(original_finalize_init, new_args, kwargs);
  if (result != nullptr) {
    PyObject_SetAttrString(PyTuple_GET_ITEM(new_args, 0), "atexit", Py_False);
    PyErr_Clear();
  }
  Py_DECREF(new_args);
  return result;
}

static PyMethodDef finalize_init_definition = {
    "__init__", (PyCFunction)(void (*)(void))wrapped_finalize_init, METH_VARARGS | METH_KEYWORDS, nullptr};

void wrap_finalize()
{
  PyObject *weakref = PyImport_ImportModule("weakref");
  PyObject *finalize = weakref ? PyObject_GetAttrString(weakref, "finalize") : nullptr;
  PyObject *init = finalize && original_finalize_init == nullptr ? PyObject_GetAttrString(finalize, "__init__") :
                                                                    nullptr;
  PyObject *function = init ? PyCFunction_NewEx(&finalize_init_definition, nullptr, nullptr) : nullptr;
  PyObject *method = function ? PyInstanceMethod_New(function) : nullptr;
  if (method != nullptr && PyObject_SetAttrString(finalize, "__init__", method) == 0) {
    original_finalize_init = Py_NewRef(init);
  }
  Py_XDECREF(method);
  Py_XDECREF(function);
  Py_XDECREF(init);
  Py_XDECREF(finalize);
  Py_XDECREF(weakref);
  PyErr_Clear();
}

/** Every other reference to an original in a loaded module (a `from _thread import start_new_thread`, a
 * `functools.wraps` wrapper's `__wrapped__`: `signal.signal.__wrapped__` is `_signal.signal`) points to its
 * replacement too, so a script finds no original to call. One walk over every loaded module's namespace serves every
 * replacement made at install (`replace_references_begin`/`_end`), and every function's defaults and keyword
 * defaults and every class of Python source (an attribute, its methods' defaults) hold the wrapper too, so no captured
 * original is left to call (head-16 read): the install wraps dozens of entry points, and a
 * walk per entry point cost a quarter of a second of window start. Nothing is asked for an attribute it may lack: a
 * function's `__wrapped__` is read from its own dict, so no AttributeError is made and thrown away. */
static int batching = 0;
static std::vector<std::pair<PyObject *, PyObject *>> batched; /* (original, wrapper), strong references. */

static void walk_references(const std::unordered_map<PyObject *, PyObject *> &replace)
{
  PyObject *modules = PyImport_GetModuleDict();
  PyObject *snapshot = PyDict_Values(modules);
  if (snapshot == nullptr) {
    PyErr_Clear();
    return;
  }
  auto wrapper_of = [&](PyObject *value) -> PyObject * {
    const auto found = replace.find(value);
    return found == replace.end() ? nullptr : found->second;
  };
  /* An original a function captured as a default (`def _send(self, buf, write=_write)`, `_close=os.close`: every
   * multiprocessing.connection.Connection) or a keyword default (head-16 read: calling one skips every wrapper). */
  auto replace_in_defaults = [&](PyObject *function) {
    PyFunctionObject *code = (PyFunctionObject *)function;
    if (code->func_defaults != nullptr && PyTuple_Check(code->func_defaults)) {
      PyObject *defaults = code->func_defaults;
      bool changed = false;
      for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(defaults) && !changed; i++) {
        changed = wrapper_of(PyTuple_GET_ITEM(defaults, i)) != nullptr;
      }
      if (changed) {
        if (PyObject *fresh = PyTuple_New(PyTuple_GET_SIZE(defaults))) {
          for (Py_ssize_t i = 0; i < PyTuple_GET_SIZE(defaults); i++) {
            PyObject *item = PyTuple_GET_ITEM(defaults, i);
            PyObject *wrapper = wrapper_of(item);
            PyTuple_SET_ITEM(fresh, i, Py_NewRef(wrapper ? wrapper : item));
          }
          PyFunction_SetDefaults(function, fresh);
          Py_DECREF(fresh);
        }
      }
    }
    if (code->func_kwdefaults != nullptr && PyDict_Check(code->func_kwdefaults)) {
      PyObject *key, *item;
      Py_ssize_t at = 0;
      std::vector<std::pair<PyObject *, PyObject *>> found;
      while (PyDict_Next(code->func_kwdefaults, &at, &key, &item)) {
        if (PyObject *wrapper = wrapper_of(item)) {
          found.emplace_back(key, wrapper);
        }
      }
      for (auto &[name, wrapper] : found) {
        PyDict_SetItem(code->func_kwdefaults, name, wrapper);
      }
    }
    PyErr_Clear();
  };
  /* A class of Python source holding an original as an attribute (`_write = os.write`) or in a method's defaults. */
  std::unordered_set<PyObject *> visited_classes;
  auto replace_in_class = [&](PyObject *type) {
    PyObject *names = ((PyTypeObject *)type)->tp_dict;
    if (names == nullptr) {
      return;
    }
    PyObject *key, *item;
    Py_ssize_t at = 0;
    std::vector<std::pair<PyObject *, PyObject *>> found;
    while (PyDict_Next(names, &at, &key, &item)) {
      if (PyObject *wrapper = wrapper_of(item)) {
        found.emplace_back(Py_NewRef(key), Py_NewRef(wrapper));
      }
      else if (PyFunction_Check(item)) {
        replace_in_defaults(item);
      }
      else if (Py_IS_TYPE(item, &PyStaticMethod_Type) || Py_IS_TYPE(item, &PyClassMethod_Type)) {
        PyObject *inner = PyObject_GetAttrString(item, "__func__");
        if (inner != nullptr && PyFunction_Check(inner)) {
          replace_in_defaults(inner);
        }
        Py_XDECREF(inner);
      }
    }
    for (auto &[name, wrapper] : found) {
      PyObject_SetAttr(type, name, wrapper); /* A heap type's own: updates its slots too. */
      Py_DECREF(name);
      Py_DECREF(wrapper);
    }
    PyErr_Clear();
  };
  for (Py_ssize_t i = 0; i < PyList_GET_SIZE(snapshot); i++) {
    PyObject *module = PyList_GET_ITEM(snapshot, i);
    if (!PyModule_Check(module)) {
      continue;
    }
    PyObject *names = PyModule_GetDict(module); /* Borrowed. */
    if (names == nullptr) {
      PyErr_Clear();
      continue;
    }
    PyObject *key, *value;
    Py_ssize_t position = 0;
    std::vector<std::pair<PyObject *, PyObject *>> set_items; /* key -> new value, new references */
    while (PyDict_Next(names, &position, &key, &value)) {
      if (PyObject *wrapper = wrapper_of(value)) {
        set_items.emplace_back(Py_NewRef(key), Py_NewRef(wrapper));
      }
      else if (PyAnySet_Check(value)) {
        /* A set naming what supports a feature (`os.supports_dir_fd`), checked by identity (`os.open in …`):
         * the wrapper is in it too. */
        std::vector<PyObject *> added;
        if (PyObject *items = PyObject_GetIter(value)) {
          while (PyObject *item = PyIter_Next(items)) {
            if (PyObject *wrapper = wrapper_of(item)) {
              added.push_back(wrapper);
            }
            Py_DECREF(item);
          }
          Py_DECREF(items);
        }
        PyErr_Clear();
        if (added.empty()) {
          continue;
        }
        if (PyFrozenSet_Check(value)) {
          PyObject *grown = PySet_New(value);
          for (PyObject *wrapper : added) {
            if (grown != nullptr) {
              PySet_Add(grown, wrapper);
            }
          }
          if (PyObject *frozen = grown ? PyFrozenSet_New(grown) : nullptr) {
            set_items.emplace_back(Py_NewRef(key), frozen);
          }
          Py_XDECREF(grown);
        }
        else {
          for (PyObject *wrapper : added) {
            PySet_Add(value, wrapper);
          }
        }
        PyErr_Clear();
      }
      else if (PyFunction_Check(value)) {
        PyObject *own = ((PyFunctionObject *)value)->func_dict; /* `__wrapped__` lives there, if anywhere. */
        PyObject *wrapped = own != nullptr ? PyDict_GetItemString(own, "__wrapped__") : nullptr; /* Borrowed. */
        if (PyObject *wrapper = wrapped ? wrapper_of(wrapped) : nullptr) {
          PyDict_SetItemString(own, "__wrapped__", wrapper);
        }
        replace_in_defaults(value);
      }
      else if (PyType_Check(value) && PyType_HasFeature((PyTypeObject *)value, Py_TPFLAGS_HEAPTYPE) &&
               !PyType_HasFeature((PyTypeObject *)value, Py_TPFLAGS_IMMUTABLETYPE) &&
               visited_classes.insert(value).second)
      {
        replace_in_class(value);
      }
    }
    for (auto &[name, replacement] : set_items) {
      PyDict_SetItem(names, name, replacement);
      Py_DECREF(name);
      Py_DECREF(replacement);
    }
    PyErr_Clear();
  }
  Py_DECREF(snapshot);
  PyErr_Clear();
}

void replace_references_begin()
{
  batching++;
}

void replace_references_end()
{
  if (--batching > 0 || batched.empty()) {
    return;
  }
  std::unordered_map<PyObject *, PyObject *> replace;
  for (const auto &[original, wrapper] : batched) {
    replace[original] = wrapper;
  }
  for (auto &[original, wrapper] : replace) { /* A wrapper wrapped again: its original points to the last. */
    for (int hops = 0; hops < 8 && replace.count(wrapper); hops++) {
      wrapper = replace[wrapper];
    }
  }
  walk_references(replace);
  for (auto &[original, wrapper] : batched) {
    Py_DECREF(original);
    Py_DECREF(wrapper);
  }
  batched.clear();
}

void replace_references(PyObject *original, PyObject *wrapper)
{
  note_wrapped_owner(original); /* Its module is never made again while confined (guarded_imp). */
  if (batching > 0) {
    batched.emplace_back(Py_NewRef(original), Py_NewRef(wrapper));
    return;
  }
  walk_references({{original, wrapper}});
}

}  // namespace blender::angelo_guard
