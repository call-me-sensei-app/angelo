/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

struct _object;

namespace blender {
/** The updated objects an add-on keeps something for, found natively (`_bpy._angelo_updates`). */
_object *BPY_angelo_updates_module();
}  // namespace blender
