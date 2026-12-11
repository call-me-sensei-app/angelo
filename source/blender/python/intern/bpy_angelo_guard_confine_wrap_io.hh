/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <Python.h>

namespace blender::angelo_guard {

bool still_original(const char *module_name, const char *name, PyObject **original);
void install_io_wraps(bool strict);
void install_handle_wraps();
void install_overlapped_methods(bool strict);

}  // namespace blender::angelo_guard
