/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * An extension module's native initialization (`_imp.create_*`/`exec_*`, wrapped in
 * bpy_angelo_guard_confine_wrap.cc): what its own C code sets up then is its definition, not a script's change
 * (the class journal, types.cc; the namespace journal, journal.cc; the seal, pipeline_sealed.cc).
 *
 * It counts as the extension's own only while the innermost frame is the one the initialization began under, so a
 * Python callback run inside it (a `weakref.finalize` the collector calls) is judged as itself; only for classes of
 * the package being initialized, so a callback made of C callables alone (which pushes no frame) still can't pass a
 * change to another package's class as a definition; and never for a class sealed before the initialization began.
 */

#include <Python.h>

#include <string>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_native_init.hh"

namespace blender::angelo_guard {

thread_local int extension_initializing = 0;

namespace {

/* This thread's innermost initialization: the frame it began under (borrowed: compared, never used), its package
 * (the module name up to its first dot) and the number of classes sealed when it began. */
thread_local NativeInit current;

std::string package_of(const std::string &module_name)
{
  const size_t dot = module_name.find('.');
  return dot == std::string::npos ? module_name : module_name.substr(0, dot);
}

}  // namespace

NativeInit native_init_begin(const std::string &module_name)
{
  NativeInit outer = current;
  current.frame = PyEval_GetFrame();
  current.package = package_of(module_name);
  current.seal_mark = sealed_class_count();
  extension_initializing++;
  return outer;
}

void native_init_end(const NativeInit &outer)
{
  extension_initializing--;
  current = outer;
}

bool native_initializing()
{
  return extension_initializing > 0 && PyEval_GetFrame() == current.frame;
}

bool native_initializing_package(PyObject *module_name)
{
  if (!native_initializing() || current.package.empty() || module_name == nullptr || !PyUnicode_Check(module_name)) {
    return false;
  }
  const char *text = PyUnicode_AsUTF8(module_name);
  if (text == nullptr) {
    PyErr_Clear();
    return false;
  }
  return package_of(text) == current.package;
}

std::string exec_module_name(PyObject *args)
{
  PyObject *module = PyTuple_GET_SIZE(args) > 0 ? PyTuple_GET_ITEM(args, 0) : nullptr;
  const char *name = module != nullptr && PyModule_Check(module) ? PyModule_GetName(module) : nullptr;
  PyErr_Clear();
  return name ? std::string(name) : std::string();
}

uint64_t native_init_seal_mark()
{
  return current.seal_mark;
}

}  // namespace blender::angelo_guard
