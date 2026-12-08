/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#pragma once

#include "BLI_vector.hh"

struct _object;

namespace blender {

/** `_bpy._angelo_scatter_paint`: Scatter's foliage paint brush on a scatter system's mesh. */
_object *BPY_angelo_scatter_paint_module();

/* Shared by the module's files: false with a Python error set off the main thread, or when `value` is no sequence
 * of numbers (`what` is the error's text). */
bool scatter_paint_main_thread();
bool scatter_paint_float_sequence(_object *value, const char *what, Vector<float> &r_values);
/** `cast(depsgraph, origins, directions, excluded, view=None, depths=None)`. */
_object *scatter_paint_cast(_object *self, _object *args);

}  // namespace blender
