/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 */

#pragma once

struct _object;

namespace blender {

/** `_bpy._angelo_uv_inspect`: the UV inspection's counts for scripts and the agent (doc/angelo/uv_inspect.rst). */
_object *BPY_angelo_uv_inspect_module();

}  // namespace blender
