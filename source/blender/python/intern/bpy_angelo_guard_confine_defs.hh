/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * Gating a native function or property where it is defined (bpy_angelo_guard_confine_defs.cc): the definition itself
 * (a module's or type's `PyMethodDef`, a type's `PyGetSetDef`) is changed in place to call a gate first, so every
 * object made from it, before or after, and however it is held (a bound method, a module attribute, a copy in another
 * module) goes through the gate. The original stays in C.
 */

#include <Python.h>

#include <cstdint>

namespace blender::angelo_guard {

/** What one call of a gated function carries from `before` to `after`: kept on that call's own stack, so a call
 * made inside it (on the same thread) never overwrites it. */
struct DefToken {
  bool held = false;
  uintptr_t number = 0;
  uint64_t generation = 0;
  bool confined = false;
};

/** What a gated function does around its original. */
struct DefPolicy {
  /** Before the original: 0 to go on, -1 (an exception set) to refuse. `first` is the call's first argument after
   * `self`, or null when it has none; `token` is this call's own (empty when it starts). */
  int (*before)(const PyMethodDef *def, PyObject *first, DefToken *token);
  /** After the original returned `result` (null when it raised), whatever it returned, with the call's token. Also
   * after a refusal by `before` (`result` null). Optional. */
  void (*after)(const PyMethodDef *def, PyObject *first, PyObject *result, const DefToken *token);
};

/** Gate `def` in place with `policy`; true when it is gated (now or already). False when its calling convention is
 * one this can't gate or the pool is full: the caller fails closed. */
bool gate_method_def(PyMethodDef *def, const DefPolicy *policy);
/** Gate a property definition in place: `before(self)` runs first for its getter and setter (0 go on, -1 refuse). */
bool gate_getset_def(PyGetSetDef *def, int (*before)(PyObject *self));
/** Whether `def` (a `PyMethodDef` or `PyGetSetDef`) is gated. */
bool def_gated(const void *def);

}  // namespace blender::angelo_guard
