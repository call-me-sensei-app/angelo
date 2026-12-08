/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

struct _object;

namespace blender {
/** Whole texels written into an image as one native paint stroke (`_bpy._angelo_texels`). */
_object *BPY_angelo_texels_module();
}  // namespace blender
