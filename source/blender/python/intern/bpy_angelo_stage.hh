/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

struct _object;

namespace blender {
struct ID;

/**
 * Private, main-thread-only ownership transfer for admitted native stages.
 * Detached stage capsules MUST be kept and released on Blender's main thread.
 */
_object *BPY_angelo_stage_module();
/** Whether \a id currently lives in a detached private stage Main rather than G_MAIN. */
bool BPY_angelo_stage_is_detached(const ID *id);
}  // namespace blender
