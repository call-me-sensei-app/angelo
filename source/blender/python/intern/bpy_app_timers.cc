/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#include "BLI_timer.hh"

#include <Python.h>

#include <algorithm>
#include <string>

#include "BLI_string.hh"
#include "BLI_string_ref.hh"

#include "bpy_angelo_fingerprint.hh"
#include "bpy_angelo_guard_confine.hh"
#include "bpy_app_timers.hh"

#include "../generic/py_capi_utils.hh"
#include "../generic/python_compat.hh" /* IWYU pragma: keep. */

namespace blender {

/** The key a timer is registered under: the function itself, or the function a confined script's trampoline runs
 * (doc/angelo/script_confinement.rst), so `unregister(function)` and `is_registered(function)` find a confined
 * script's timer as they find any other. The trampoline holds that function for as long as the timer lives, so the
 * key can't be reused meanwhile. Reading it runs nobody's code. */
static intptr_t timer_key(PyObject *function)
{
  PyObject *inner = BPY_angelo_guard_deferred_function(function);
  return intptr_t(inner ? inner : function);
}

/** Angelo: the value stored under the string key `name` in `dict`, read by walking its storage: no
 * key's `__eq__` or `__hash__` runs (a key that is no `str` never matches; a `str` subclass matches
 * by its characters). Borrowed; null when absent. */
static PyObject *timer_dict_find(PyObject *dict, const char *name)
{
  if (dict == nullptr || !PyDict_Check(dict)) {
    return nullptr;
  }
  Py_ssize_t position = 0;
  PyObject *key, *value;
  while (PyDict_Next(dict, &position, &key, &value)) {
    if (PyUnicode_Check(key) && PyUnicode_CompareWithASCIIString(key, name) == 0) {
      return value;
    }
  }
  return nullptr;
}

/** Angelo: `functools.partial`'s genuine C type and its `func` member descriptor, captured once when
 * `bpy.app.timers` is made (Blender's own startup, before any add-on or script runs), held for the
 * session: a later change to `_functools.partial` neither hides a genuine partial from the check
 * nor passes another class off as one, and `func` is read through the type's own member descriptor
 * (its slot), never by attribute lookup. */
static PyTypeObject *genuine_partial = nullptr;
static PyObject *genuine_partial_func = nullptr;

static void timer_partial_capture()
{
  PyObject *module = PyImport_ImportModule("_functools");
  PyObject *type = module && PyModule_Check(module) ? timer_dict_find(PyModule_GetDict(module), "partial") :
                                                      nullptr;
  if (type && PyType_Check(type) &&
      strcmp(reinterpret_cast<PyTypeObject *>(type)->tp_name, "functools.partial") == 0)
  {
    PyObject *names = PyType_GetDict(reinterpret_cast<PyTypeObject *>(type)); /* New reference. */
    PyObject *func = timer_dict_find(names, "func");
    if (func && PyObject_TypeCheck(func, &PyMemberDescr_Type) && Py_TYPE(func)->tp_descr_get) {
      genuine_partial = reinterpret_cast<PyTypeObject *>(Py_NewRef(type));
      genuine_partial_func = Py_NewRef(func);
    }
    Py_XDECREF(names);
  }
  Py_XDECREF(module);
  PyErr_Clear();
}

/** Angelo: the callable a timer's `function` runs in the end, through every wrapper Blender or Python composes in
 * any order: a confined script's trampoline (`Deferred`), a `functools.partial` (its genuine C type exactly,
 * `func` read through that type's own member descriptor) and a bound method. Each step reads stored fields only.
 * A new reference. */
static PyObject *timer_callback_target(PyObject *function)
{
  PyObject *callable = Py_NewRef(function);
  /* Every step goes one wrapper in, and wrappers never contain themselves; the bound only stops a runaway. */
  for (int step = 0; step < 4096; step++) {
    PyObject *inner = BPY_angelo_guard_deferred_function(callable);
    if (inner == nullptr && PyMethod_Check(callable)) {
      inner = PyMethod_GET_FUNCTION(callable);
    }
    PyObject *owned = nullptr;
    if (inner == nullptr && genuine_partial && Py_IS_TYPE(callable, genuine_partial)) {
      /* The genuine C type exactly: its own member descriptor reads the slot. */
      owned = Py_TYPE(genuine_partial_func)
                  ->tp_descr_get(genuine_partial_func, callable, reinterpret_cast<PyObject *>(genuine_partial));
      PyErr_Clear();
      inner = owned;
    }
    if (inner == nullptr) {
      break;
    }
    Py_SETREF(callable, owned ? owned : Py_NewRef(inner));
  }
  return callable;
}

/** A `str` object's UTF-8 text, or null (no code runs: a subclass's text is its storage). */
static const char *timer_text(PyObject *value)
{
  const char *text = (value && PyUnicode_Check(value)) ? PyUnicode_AsUTF8(value) : nullptr;
  PyErr_Clear();
  return text;
}

/**
 * Angelo: whether the registered `function` (through its wrappers: `timer_callback_target`) is Angelo's own: the
 * module a Python function was defined in (a callable object's: its class's) is `angelo_agent` or below it, an
 * `angelo_*` module or `_console_angelo*`. Read from the function's and the class's own storage, never by attribute
 * lookup, so inspecting a callable runs no code of its owner (doc/angelo/script_confinement.rst). Asked only for a
 * return that is no delay, so a valid return pays nothing. Writes the callable's qualified name.
 */
static bool timer_callback_is_angelos(PyObject *function, std::string &r_name)
{
  PyObject *callable = timer_callback_target(function);
  const char *module = nullptr, *qualname = nullptr;
  PyObject *type_dict = nullptr;
  if (PyFunction_Check(callable)) {
    PyFunctionObject *func = reinterpret_cast<PyFunctionObject *>(callable);
    module = timer_text(func->func_module);
    qualname = timer_text(func->func_qualname);
  }
  else if (PyType_HasFeature(Py_TYPE(callable), Py_TPFLAGS_HEAPTYPE)) {
    /* A callable object: its class's `__module__` (stored in the class's dictionary) and qualified name. */
    PyHeapTypeObject *type = reinterpret_cast<PyHeapTypeObject *>(Py_TYPE(callable));
    type_dict = PyType_GetDict(Py_TYPE(callable));
    module = (type_dict && PyDict_CheckExact(type_dict)) ?
                 timer_text(timer_dict_find(type_dict, "__module__")) :
                 nullptr;
    qualname = timer_text(type->ht_qualname);
  }
  PyErr_Clear();
  bool own = false;
  if (module) {
    const StringRef text = module;
    own = text == "angelo_agent" || text.startswith("angelo_agent.") || text.startswith("angelo_") ||
          text.startswith("_console_angelo");
    r_name = module;
  }
  if (qualname) {
    r_name += std::string(r_name.empty() ? "" : ".") + qualname;
  }
  Py_XDECREF(type_dict);
  Py_DECREF(callable);
  return own;
}

/** Angelo: an Angelo callback's return that would re-run it at once for ever (False, 0 by a bool, a
 * negative delay Blender clamps to 0) or once a second (True): reported, and the timer ends. `shown` is the return
 * as it was read (the Boolean, or the delay already converted), so reporting it runs no code. */
static double angelo_timer_refused(const std::string &shown, const char *type_name, const std::string &name)
{
  printf("Angelo: the timer callback %s returned %s (%s); it was ended. A timer callback returns None to "
         "end or the seconds until its next run.\n",
         name.c_str(),
         shown.c_str(),
         type_name);
  fflush(stdout); /* Seen at once, wherever the app's output goes. */
  return -1;
}

static double handle_returned_value(PyObject *function, PyObject *ret)
{
  if (ret == Py_None) {
    return -1;
  }

  std::string name;
  if (PyBool_Check(ret) && timer_callback_is_angelos(function, name)) {
    return angelo_timer_refused(ret == Py_True ? "True" : "False", Py_TYPE(ret)->tp_name, name);
  }

  double value = PyFloat_AsDouble(ret);
  if (value == -1.0f && PyErr_Occurred()) {
    PyErr_Clear();
    printf("Error: 'bpy.app.timers' callback ");
    if (PyObject_Print(function, stdout, Py_PRINT_RAW) < 0) {
      PyErr_Clear(); /* The callable's own repr failed: the message stands without it. */
    }
    printf(" did not return None or float.\n");
    return -1;
  }

  if (value < 0.0 && timer_callback_is_angelos(function, name)) {
    char shown[64];
    SNPRINTF(shown, "%g", value);
    return angelo_timer_refused(shown, Py_TYPE(ret)->tp_name, name);
  }

  value = std::max(value, 0.0);

  return value;
}

static double py_timer_execute(uintptr_t /*uuid*/, void *user_data)
{
  PyGILState_STATE gilstate = PyGILState_Ensure();
  const ScopedAngeloProgramReadPause program_reads;

  /* Held for the whole call: the callable may unregister its own timer (by the function it runs, `timer_key`),
   * which releases the registry's reference at once, before its return value is read. */
  PyObject *function = Py_NewRef(static_cast<PyObject *>(user_data));

  double ret;
  if (PyObject *py_ret = PyObject_CallObject(function, nullptr)) {
    ret = handle_returned_value(function, py_ret);
    Py_DECREF(py_ret);
  }
  else {
    PyErr_PrintEx(0);
    ret = -1;
  }
  Py_DECREF(function);

  PyGILState_Release(gilstate);

  return ret;
}

static void py_timer_free(uintptr_t /*uuid*/, void *user_data)
{
  PyGILState_STATE gilstate = PyGILState_Ensure();

  PyObject *function = static_cast<PyObject *>(user_data);
  Py_DECREF(function);

  PyGILState_Release(gilstate);
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_app_timers_register_doc,
    ".. function:: register(function, *, first_interval=0, persistent=False)\n"
    "\n"
    "   Add a new function that will be called after the specified amount of seconds.\n"
    "   The function gets no arguments and is expected to return either None or a float.\n"
    "   If ``None`` is returned, the timer will be unregistered.\n"
    "   A returned number specifies the delay until the function is called again.\n"
    "   ``functools.partial`` can be used to assign some parameters.\n"
    "\n"
    "   :param function: The function that should called.\n"
    "   :type function: Callable[[], float | None]\n"
    "   :param first_interval: Seconds until the callback should be called the first time.\n"
    "   :type first_interval: float\n"
    "   :param persistent: Don't remove timer when a new file is loaded.\n"
    "   :type persistent: bool\n");
static PyObject *bpy_app_timers_register(PyObject * /*self*/, PyObject *args, PyObject *kw)
{
  PyObject *function;
  double first_interval = 0;
  int persistent = false;

  static const char *_keywords[] = {"function", "first_interval", "persistent", nullptr};
  static _PyArg_Parser _parser = {
      "O"  /* `function` */
      "|$" /* Optional, keyword only arguments. */
      "d"  /* `first_interval` */
      "p"  /* `persistent` */
      ":register",
      _keywords,
      nullptr,
  };
  if (!_PyArg_ParseTupleAndKeywordsFast(
          args, kw, &_parser, &function, &first_interval, &persistent))
  {
    return nullptr;
  }

  if (!PyCallable_Check(function)) {
    PyErr_SetString(PyExc_TypeError, "function is not callable");
    return nullptr;
  }

  /* A confined agent script's timer runs confined when it fires (doc/angelo/script_confinement.rst). */
  function = BPY_angelo_guard_defer_if_confined(function);
  if (function == nullptr) {
    return nullptr;
  }
  BLI_timer_register(
      timer_key(function), py_timer_execute, function, py_timer_free, first_interval, persistent);
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_app_timers_unregister_doc,
    ".. function:: unregister(function)\n"
    "\n"
    "   Unregister timer.\n"
    "\n"
    "   :param function: Function to unregister.\n"
    "   :type function: Callable[[], float | None]\n");
static PyObject *bpy_app_timers_unregister(PyObject * /*self*/, PyObject *function)
{
  if (!BLI_timer_unregister(timer_key(function))) {
    PyErr_SetString(PyExc_ValueError, "function is not registered");
    return nullptr;
  }
  Py_RETURN_NONE;
}

PyDoc_STRVAR(
    /* Wrap. */
    bpy_app_timers_is_registered_doc,
    ".. function:: is_registered(function)\n"
    "\n"
    "   Check if this function is registered as a timer.\n"
    "\n"
    "   :param function: Function to check.\n"
    "   :type function: Callable[[], float | None]\n"
    "   :return: True when this function is registered, otherwise False.\n"
    "   :rtype: bool\n");
static PyObject *bpy_app_timers_is_registered(PyObject * /*self*/, PyObject *function)
{
  const bool ret = BLI_timer_is_registered(timer_key(function));
  return PyBool_FromLong(ret);
}

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic push
#    pragma clang diagnostic ignored "-Wcast-function-type"
#  else
#    pragma GCC diagnostic push
#    pragma GCC diagnostic ignored "-Wcast-function-type"
#  endif
#endif

static PyMethodDef M_AppTimers_methods[] = {
    {"register",
     reinterpret_cast<PyCFunction>(bpy_app_timers_register),
     METH_VARARGS | METH_KEYWORDS,
     bpy_app_timers_register_doc},
    {"unregister",
     static_cast<PyCFunction>(bpy_app_timers_unregister),
     METH_O,
     bpy_app_timers_unregister_doc},
    {"is_registered",
     static_cast<PyCFunction>(bpy_app_timers_is_registered),
     METH_O,
     bpy_app_timers_is_registered_doc},
    {nullptr, nullptr, 0, nullptr},
};

#ifdef __GNUC__
#  ifdef __clang__
#    pragma clang diagnostic pop
#  else
#    pragma GCC diagnostic pop
#  endif
#endif

static PyModuleDef M_AppTimers_module_def = {
    /*m_base*/ PyModuleDef_HEAD_INIT,
    /*m_name*/ "bpy.app.timers",
    /*m_doc*/ nullptr,
    /*m_size*/ 0,
    /*m_methods*/ M_AppTimers_methods,
    /*m_slots*/ nullptr,
    /*m_traverse*/ nullptr,
    /*m_clear*/ nullptr,
    /*m_free*/ nullptr,
};

PyObject *BPY_app_timers_module()
{
  PyObject *sys_modules = PyImport_GetModuleDict();
  timer_partial_capture();
  PyObject *mod = PyModule_Create(&M_AppTimers_module_def);
  PyC_Module_AddToSysModules(sys_modules, mod);
  return mod;
}

}  // namespace blender
