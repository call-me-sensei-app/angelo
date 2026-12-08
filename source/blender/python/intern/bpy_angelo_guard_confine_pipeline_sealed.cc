/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The classes of every module the confinement gates (doc/angelo/script_confinement_pipeline.rst): its judges call
 * their methods, so a confined change to one, other than the package's own import-time definition, is refused
 * (`type.__setattr__`, types.cc). Sealed when the module's gates are installed (pipeline_install.cc).
 */

#include <Python.h>

#include <cstring>
#include <string>
#include <unordered_map>
#include <unordered_set>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_native_init.hh"
#include "bpy_angelo_guard_confine_journal.hh"
#include "bpy_angelo_guard_confine_pipeline.hh"

namespace blender::angelo_guard {

/* A sealed class: the package it says it is from, and its place in the order classes were sealed. */
struct Sealed {
  PyObject *module;
  uint64_t number;
};

/* The classes of every gated module, and the metaclasses they are instances of (the judges call their methods and
 * construct them, and a class a script subclasses is never accepted in their place: pipeline_ocio.cc). Held for the
 * process. */
static std::unordered_map<PyObject *, Sealed> &sealed_classes()
{
  static std::unordered_map<PyObject *, Sealed> classes;
  return classes;
}

static uint64_t sealed_total = 0;

uint64_t sealed_class_count()
{
  return sealed_total;
}

static void seal(PyObject *type, PyObject *module)
{
  if (sealed_classes().count(type) == 0) {
    sealed_classes().emplace(Py_NewRef(type), Sealed{Py_NewRef(module), ++sealed_total});
  }
}

/** The metaclass a gated module's class is made by (pybind11's own, shared by every pybind11 module, or
 * Boost.Python's): its `__call__`, `__instancecheck__` and `__subclasses__` steer how the judges construct, check and
 * find those classes, so a confined change to it is refused too. `type` itself is immutable to Python already. */
static void seal_metaclass(PyObject *type)
{
  PyTypeObject *meta = Py_TYPE(type);
  if (meta != &PyType_Type && (meta->tp_flags & Py_TPFLAGS_HEAPTYPE)) {
    PyObject *own = PyDict_GetItemString(meta->tp_dict, "__module__"); /* Borrowed. */
    seal((PyObject *)meta, own != nullptr ? own : Py_None);
  }
}

static void seal_classes(PyObject *holder, const std::string &package, std::unordered_set<PyObject *> &seen)
{
  PyObject *names = PyModule_Check(holder) ? PyModule_GetDict(holder) :
                    PyType_Check(holder)   ? ((PyTypeObject *)holder)->tp_dict :
                                             nullptr; /* Borrowed. */
  PyObject *key, *value;
  Py_ssize_t position = 0;
  while (names != nullptr && PyDict_Next(names, &position, &key, &value)) {
    if (!PyType_Check(value) || !(((PyTypeObject *)value)->tp_flags & Py_TPFLAGS_HEAPTYPE) ||
        !seen.insert(value).second)
    {
      continue; /* A static type is immutable to Python already. */
    }
    PyObject *own = PyDict_GetItemString(((PyTypeObject *)value)->tp_dict, "__module__"); /* Borrowed. */
    const char *text = own != nullptr && PyUnicode_Check(own) ? PyUnicode_AsUTF8(own) : nullptr;
    if (text == nullptr || strncmp(text, package.c_str(), package.size()) != 0 ||
        (text[package.size()] != '\0' && text[package.size()] != '.'))
    {
      PyErr_Clear();
      continue; /* Another package's class it re-exports. */
    }
    seal(value, own);
    seal_metaclass(value);
    seal_classes(value, package, seen); /* Nested classes (an iterator a method returns). */
  }
  PyErr_Clear();
}

bool sealed_class_refused(PyObject *type)
{
  if (sealed_classes().empty() || !confined_now() || pipeline_installing) {
    return false; /* Not confined, or the confinement's own gates going in (a base's, for a subclass module). */
  }
  auto found = sealed_classes().find(type);
  if (found == sealed_classes().end()) {
    return false;
  }
  /* The package's own import-time definition (its native initialization, or its Python patching its C++ classes as
   * it loads, as the class journal allows: types.cc) is not a script's change. A class sealed before this
   * thread's initialization began is never its definition: classes are sealed once their own module is made, so a
   * change to one during another initialization is a callback's (one of C callables alone pushes no frame). */
  if (native_initializing() && found->second.number > native_init_seal_mark() &&
      native_initializing_package(found->second.module))
  {
    return false; /* Sealed during this initialization, by its own package's native code. */
  }
  PyObject *globals = installed_import_globals();
  if (globals != nullptr && package_of_import(globals, found->second.module)) {
    return false;
  }
  PyErr_Clear();
  refuse(GUARD, "changing a class of a module whose calls the confinement judges");
  return true;
}

/** Whether `type` is a sealed class or derives from one (by MRO). */
static bool of_sealed_class(PyObject *type)
{
  PyObject *mro = PyType_Check(type) ? ((PyTypeObject *)type)->tp_mro : nullptr;
  for (Py_ssize_t i = 0; mro != nullptr && i < PyTuple_GET_SIZE(mro); i++) {
    if (sealed_classes().count(PyTuple_GET_ITEM(mro, i)) != 0) {
      return true;
    }
  }
  return false;
}

/* `object.__class__`'s own definition, and its setter: an instance's class assigned to or from a gated module's class
 * would hand the library's native code an object laid out for another of its classes (their layouts match, so
 * Python allows it). */
static PyGetSetDef *object_class_original = nullptr;
static PyGetSetDef object_class_guarded = {};

static int guarded_set_class(PyObject *self, PyObject *value, void *closure)
{
  if (confined_now() && (of_sealed_class((PyObject *)Py_TYPE(self)) || (value && of_sealed_class(value)))) {
    refuse(GUARD, "changing the class of an object of a module whose calls the confinement judges");
    return -1;
  }
  return object_class_original->set(self, value, closure);
}

/** Once: `object.__class__`'s setter refuses a confined change to or from a gated module's class. */
static void guard_class_assignment()
{
  if (object_class_original != nullptr) {
    return;
  }
  PyObject *names = PyType_GetDict(&PyBaseObject_Type); /* A static builtin type's tp_dict is null since 3.12. */
  PyObject *descriptor = names ? PyDict_GetItemString(names, "__class__") : nullptr; /* Borrowed (kept alive by
                                                                                         * object's own dict). */
  Py_XDECREF(names);
  if (descriptor == nullptr || Py_TYPE(descriptor) != &PyGetSetDescr_Type) {
    PyErr_Clear();
    return;
  }
  PyGetSetDescrObject *getset = (PyGetSetDescrObject *)descriptor;
  object_class_original = getset->d_getset;
  object_class_guarded = *object_class_original;
  object_class_guarded.set = guarded_set_class;
  getset->d_getset = &object_class_guarded;
}

void seal_module_classes(PyObject *module, const char *module_name)
{
  guard_class_assignment();
  std::unordered_set<PyObject *> seen;
  const char *dot = strchr(module_name, '.');
  seal_classes(module, dot ? std::string(module_name, dot - module_name) : std::string(module_name), seen);
}

}  // namespace blender::angelo_guard
