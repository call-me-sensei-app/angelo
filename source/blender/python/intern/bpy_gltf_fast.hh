/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#pragma once

#include <Python.h>

namespace blender {

PyObject *BPY_gltf_fast_module();
PyObject *py_gltf_fast_encode_images_batch(PyObject *self, PyObject *args);

}  // namespace blender
