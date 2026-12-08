/* SPDX-FileCopyrightText: 2023 Blender Authors
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#pragma once

#include <Python.h>
#include <cstdint>

namespace blender {

[[nodiscard]] PyObject *BPY_app_handlers_struct();
/** Under the GIL, observe handler failures even though ordinary handlers print/clear errors.
 * This grants no callback authority and changes no normal handler behavior. */
uint64_t BPY_app_handlers_error_count();
/** Whether a file load keeps handler entry `item` (Blender's keep rule, read through a confinement trampoline as
 * `BPY_app_handlers_reset` reads it): for code that takes handlers out and puts back what a load would keep. */
bool BPY_app_handlers_item_persistent(PyObject *item);

}  // namespace blender
