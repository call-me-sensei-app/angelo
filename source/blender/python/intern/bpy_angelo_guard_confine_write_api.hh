/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <Python.h>

namespace blender::angelo_guard {

PyObject *guard_set_write_roots(PyObject *self, PyObject *args);
PyObject *guard_clear_write_roots(PyObject *self, PyObject *args);
PyObject *guard_set_write_roots_observer(PyObject *self, PyObject *callback);
PyObject *guard_writes_refused(PyObject *self, PyObject *args);
PyObject *guard_judge_path_keywords(PyObject *self, PyObject *args, PyObject *kwargs);

}  // namespace blender::angelo_guard
