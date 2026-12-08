/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include "bpy_rna.hh"

namespace blender {

/** Find the compiled base even if registering a class cleared the RNA type cache. */
PyTypeObject *angelo_exact_compiled_base(StructRNA *type);

/** The native walks use PointerRNA directly. Preserve the guard on reads that would otherwise
 * need a Python wrapper. Registration can clear the compiled RNA base's cached class, so the
 * metaclass of that cached class is not a reliable source of provenance. */
inline bool program_wrapper_slots_readable(PyTypeObject *wrapper, PyTypeObject *compiled)
{
  /* Blender's direct tp_alloc path bypasses the metaclass. Its capsule path calls the class,
   * where a metaclass can dispatch via tp_call or vectorcall. The bundled metaclasses inherit
   * the native type call. Class-creation hooks on a metaclass are outside instance dispatch. */
  const vectorcallfunc vectorcall = PyVectorcall_Function(reinterpret_cast<PyObject *>(wrapper));
  const auto same_hook = [&](const char *name) {
    PyObject *key = PyUnicode_InternFromString(name);
    if (!key) {
      return false;
    }
    const bool same = _PyType_Lookup(wrapper, key) == _PyType_Lookup(compiled, key);
    Py_DECREF(key);
    return same;
  };

  /* Python heap subclasses use subtype_dealloc even with no custom hooks. Its instance
   * finalizer dispatch uses tp_finalize and the legacy tp_del. */
  return Py_TYPE(wrapper)->tp_call == PyType_Type.tp_call &&
         (!vectorcall || vectorcall == PyType_Type.tp_vectorcall) &&
         wrapper->tp_new == pyrna_struct_Type.tp_new &&
         wrapper->tp_init == pyrna_struct_Type.tp_init && wrapper->tp_alloc == PyType_GenericAlloc &&
         (wrapper->tp_flags & Py_TPFLAGS_IS_ABSTRACT) == 0 && !wrapper->tp_getattr &&
         (wrapper->tp_getattro == pyrna_struct_Type.tp_getattro ||
          (wrapper->tp_getattro == compiled->tp_getattro && same_hook("__getattribute__") &&
           same_hook("__getattr__"))) &&
         !wrapper->tp_del &&
         (!wrapper->tp_finalize ||
          (wrapper->tp_finalize == compiled->tp_finalize && same_hook("__del__")));
}

}  // namespace blender
