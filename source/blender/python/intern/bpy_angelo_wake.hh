/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

struct _object;

namespace blender {

/** Thread-safe coalesced main-loop wakeup (`_bpy._angelo_wake_main()`). */
_object *BPY_angelo_wake_main(_object *self, _object *ignored);
extern const char BPY_angelo_wake_main_doc[];

/** Bind or clear the `bpy.app.timers` callback woken on `_angelo_wake_main()` (`_bpy._angelo_wake_set_timer`). */
_object *BPY_angelo_wake_set_timer(_object *self, _object *function);
extern const char BPY_angelo_wake_set_timer_doc[];

}  // namespace blender
