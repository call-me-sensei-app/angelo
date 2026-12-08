/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

struct _object;

namespace blender {
/** Camera Look's file-wide driver scan, natively (`_bpy._angelo_driver_scan`). */
_object *BPY_angelo_driver_scan_module();
}  // namespace blender
