/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * An extension module's native initialization (bpy_angelo_guard_confine_native_init.cc): what its own C code sets up
 * then is its definition, not a script's change.
 */

#pragma once

#include <Python.h>

#include <cstdint>
#include <string>

namespace blender::angelo_guard {

/** An extension module's native initialization on this thread (bpy_angelo_guard_confine_native_init.cc). */
struct NativeInit {
  PyFrameObject *frame = nullptr; /* The innermost frame it began under (borrowed: compared, never used). */
  std::string package;            /* The module's package (its name up to the first dot). */
  uint64_t seal_mark = 0;         /* Classes sealed when it began (pipeline_sealed.cc). */
};
/** Begin one for the module `module_name` (a spec's name, or empty): the outer one, to restore. */
NativeInit native_init_begin(const std::string &module_name);
void native_init_end(const NativeInit &outer);
/** The name of the module `_imp.exec_*` fills (its first argument), or empty. */
std::string exec_module_name(PyObject *args);
/** An extension module's native initialization is running on this thread, and the innermost frame is still the one it
 * began under (no Python callback runs inside it now). */
bool native_initializing();
/** `native_initializing()` and `module_name` (a class's `__module__`) is of the package being initialized: a callback
 * made of C callables alone (no frame) can't pass a change to another package's class as a definition. */
bool native_initializing_package(PyObject *module_name);
/** The number of classes sealed when this thread's innermost initialization began (pipeline_sealed.cc). */
uint64_t native_init_seal_mark();
/** Classes sealed so far, in order (pipeline_sealed.cc). */
uint64_t sealed_class_count();

}  // namespace blender::angelo_guard
