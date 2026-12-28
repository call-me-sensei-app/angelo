/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

struct _object;

namespace blender {
/** Cross-platform C++ accelerator for Conform decal isometric surface unfolding (`_bpy._angelo_decal_unfold`). */
_object *BPY_angelo_decal_unfold_module();
}  // namespace blender
