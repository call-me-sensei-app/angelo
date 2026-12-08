/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * How a gate sits in a class's dict (doc/angelo/script_confinement_pipeline.rst): as the library's own methods do, a
 * builtin function (here over a capsule naming the gate) inside an instance, static or class method. pybind11 reads
 * a class attribute that is no builtin function as something of the program's own: a subclass a later module binds
 * could not define a method of that name ("Cannot overload existing non-function object"), and a trampoline class
 * would take the gate for a Python override and call it back from inside its own original
 * (review-ocio-judge-r4-6c9ecaaf7f6, MUST-2). A builtin function of no pybind11 record is neither: pybind11 neither
 * chains a subclass's overloads onto it nor takes it for an override.
 */

#include <Python.h>

#include <cctype>
#include <cstdint>
#include <cstdio>
#include <deque>
#include <string>

#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

static const char *const CAPSULE = "angelo.pipeline_gate";

static PyObject *entry_call(PyObject *self, PyObject *args, PyObject *kwargs)
{
  Gate *gate = (Gate *)PyCapsule_GetPointer(self, CAPSULE);
  return gate != nullptr ? gate_call(*gate, args, kwargs) : nullptr;
}

/** The originals' docs, held for the process (each gate's method definition points into it). */
static std::deque<std::string> &docs()
{
  static std::deque<std::string> held;
  return held;
}

PyObject *class_entry(Gate &gate, PyObject *original)
{
  PyObject *doc = PyObject_GetAttrString(original, "__doc__");
  const char *utf8 = doc != nullptr && PyUnicode_Check(doc) ? PyUnicode_AsUTF8(doc) : nullptr;
  docs().push_back(utf8 ? utf8 : "");
  Py_XDECREF(doc);
  PyErr_Clear();
  gate.def = {gate.name, (PyCFunction)(void (*)(void))entry_call, METH_VARARGS | METH_KEYWORDS,
              docs().back().c_str()};
  PyObject *capsule = PyCapsule_New(&gate, CAPSULE, nullptr);
  PyObject *function = capsule != nullptr ? PyCFunction_NewEx(&gate.def, capsule, nullptr) : nullptr;
  Py_XDECREF(capsule);
  PyObject *held = function == nullptr                ? nullptr :
                   gate.kind == Kind::Static         ? PyStaticMethod_New(function) :
                   gate.kind == Kind::ClassMethod    ? PyClassMethod_New(function) :
                                                       PyInstanceMethod_New(function);
  Py_XDECREF(function);
  return held;
}

bool gated_entry(PyObject *raw)
{
  PyObject *function = nullptr;
  if (PyInstanceMethod_Check(raw)) {
    function = Py_NewRef(PyInstanceMethod_GET_FUNCTION(raw));
  }
  else if (Py_TYPE(raw) == &PyStaticMethod_Type || Py_TYPE(raw) == &PyClassMethod_Type) {
    function = PyObject_GetAttrString(raw, "__func__");
    PyErr_Clear();
  }
  else if (PyCFunction_Check(raw)) {
    function = Py_NewRef(raw);
  }
  const bool ours = function != nullptr && PyCFunction_Check(function) &&
                    ((PyCFunctionObject *)function)->m_ml->ml_meth == (PyCFunction)(void (*)(void))entry_call;
  Py_XDECREF(function);
  return ours;
}

/* -------------------------------------------------------------------- */
/** \name What the audit reads of an entry (pipeline_unclassified.cc; tests/python/angelo_agent/colour_enumeration.py
 * reads the same)
 * \{ */

static std::string text_or_empty(PyObject *value)
{
  const char *utf8 = value != nullptr && PyUnicode_Check(value) ? PyUnicode_AsUTF8(value) : nullptr;
  PyErr_Clear();
  return utf8 ? utf8 : "";
}

static std::string digest_of(PyObject *callable)
{
  PyObject *doc = callable ? PyObject_GetAttrString(callable, "__doc__") : nullptr;
  const char *utf8 = doc && PyUnicode_Check(doc) ? PyUnicode_AsUTF8(doc) : "";
  uint64_t hash = 1469598103934665603ull;
  /* The hex digits after "0x" are left out: pybind11 writes a default argument's repr, which can hold its address. */
  for (const unsigned char *c = (const unsigned char *)(utf8 ? utf8 : ""); *c; c++) {
    hash = (hash ^ *c) * 1099511628211ull;
    if (c[0] == '0' && c[1] == 'x') {
      hash = (hash ^ 'x') * 1099511628211ull;
      for (c++; isxdigit(c[1]); c++) {
      }
    }
  }
  Py_XDECREF(doc);
  PyErr_Clear();
  char hex[17];
  snprintf(hex, sizeof(hex), "%016llx", (unsigned long long)hash);
  return hex;
}

/** The function behind a class dict's entry, as the audit's builder reads it (a static or class method's
 * `__func__`, an instance method's function, a property's setter). */
static PyObject *described(PyObject *raw)
{
  if (PyObject_TypeCheck(raw, &PyProperty_Type)) {
    PyObject *setter = PyObject_GetAttrString(raw, "fset");
    PyErr_Clear();
    return setter;
  }
  if (Py_TYPE(raw) == &PyStaticMethod_Type || Py_TYPE(raw) == &PyClassMethod_Type) {
    PyObject *inner = PyObject_GetAttrString(raw, "__func__");
    PyErr_Clear();
    return inner;
  }
  return Py_NewRef(PyInstanceMethod_Check(raw) ? PyInstanceMethod_GET_FUNCTION(raw) : raw);
}

std::string entry_digest(PyObject *raw)
{
  PyObject *callable = described(raw);
  const std::string digest = digest_of(callable);
  Py_XDECREF(callable);
  return digest;
}

/** A module's version: its `__version__`, or for MaterialX's (which have none) the library's own
 * `getVersionString()`, read from its core module when that is gated (the rest import it first). */
std::string module_version(PyObject *module, const std::string &module_name)
{
  static std::string materialx;
  if (module_name == "MaterialX.PyMaterialXCore") {
    PyObject *function = PyDict_GetItemString(PyModule_GetDict(module), "getVersionString"); /* Borrowed. */
    PyObject *found = function != nullptr ? PyObject_CallNoArgs(function) : nullptr;
    materialx = text_or_empty(found);
    Py_XDECREF(found);
    PyErr_Clear();
  }
  PyObject *value = PyObject_GetAttrString(module, "__version__");
  const std::string own = text_or_empty(value);
  Py_XDECREF(value);
  PyErr_Clear();
  return !own.empty() || module_name.rfind("MaterialX.", 0) != 0 ? own : materialx;
}

/** \} */

thread_local bool pipeline_installing = false;

Gate &made_copy(const Gate &gate)
{
  Gate copy = gate;
  copy.original = copy.raw = copy.installed_in = copy.object = nullptr;
  copy.slot = nullptr;
  made_gates().push_back(copy);
  return made_gates().back();
}

}  // namespace blender::angelo_guard
