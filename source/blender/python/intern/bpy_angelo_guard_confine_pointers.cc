/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Blender data given to Python entries (doc/angelo/script_confinement.rst, "Native code"): an entry takes the object
 * itself (a `bpy_struct`, checked by RNA), and a number only outside a confined script: the older form some callers
 * still use (`thing.as_pointer()`). Handles an entry made itself (a render session, a Hydra engine) are accepted only while they
 * live (their own modules keep them). test_native_number_pointers lists every such entry in the source.
 */

#include <Python.h>

#include "bpy_angelo_guard_confine.hh"
#include "bpy_angelo_guard_confine_intern.hh"
#include "RNA_access.hh"

#include "bpy_rna.hh"

namespace blender {

bool BPY_angelo_guard_number_pointer_refused(const char *what)
{
  if (!angelo_guard::confined_now()) {
    return false;
  }
  angelo_guard::refuse(angelo_guard::NATIVE, what);
  return true;
}

void *BPY_angelo_guard_data_arg(PyObject *value, const StructRNA *type, const char *what)
{
  if (BPy_StructRNA_Check(value)) {
    const PointerRNA *ptr = pyrna_struct_as_ptr(value, type);
    if (ptr == nullptr) {
      return nullptr;
    }
    if (ptr->data == nullptr) {
      PyErr_Format(PyExc_ValueError, "%s: no data", what);
    }
    return ptr->data;
  }
  if (!PyLong_Check(value)) {
    PyErr_Format(PyExc_TypeError, "%s: expected a \"bpy.types.%.200s\"", what, RNA_struct_identifier(type));
    return nullptr;
  }
  if (BPY_angelo_guard_number_pointer_refused(what)) {
    return nullptr;
  }
  void *pointer = PyLong_AsVoidPtr(value);
  if (pointer == nullptr && !PyErr_Occurred()) {
    PyErr_Format(PyExc_ValueError, "%s: no data", what);
  }
  return pointer;
}

}  // namespace blender
