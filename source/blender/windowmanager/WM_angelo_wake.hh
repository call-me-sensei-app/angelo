/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup wm
 *
 * Thread-safe, coalesced main-loop wakeup for Angelo background worker and provider threads.
 *
 * Background threads call #WM_angelo_wake_main() (exposed to Python as `_bpy._angelo_wake_main()`)
 * after pushing events or tool calls onto thread-safe queues. It touches no Blender DNA, WM, GHOST,
 * or BLI_timer state from worker threads: it atomically coalesces a pending wakeup flag and signals
 * the main loop's idle sleep (#WM_angelo_sleep_or_wake_us()). On the main thread,
 * #WM_angelo_wake_consume_for_timers() clears the pending flag and marks Angelo's registered
 * `bpy.app.timers` pump due immediately via #BLI_timer_wake_now() so work is processed in <1 ms
 * instead of waiting for a 20-100 ms fallback timer interval.
 */

#include <cstdint>

namespace blender {

/** Signal the main event loop from any thread. Coalesced and lock-free when already pending. */
void WM_angelo_wake_main();

/** Test seams, defined only in `WITH_GTESTS` builds (declared for the GTest sources).
 * #WM_angelo_wake_test_pause: \a pause (none with nullptr) runs inside #WM_angelo_wake_main() between
 * publishing the pending flag and signalling the main thread, where a worker can be preempted.
 * #WM_angelo_wake_test_waiting: \a waiting runs as #WM_angelo_sleep_or_wake_us() is about to block.
 * #WM_angelo_wake_test_fallback: Windows sleeps on the wake event alone (its path when no waitable
 * timer can be made). #WM_angelo_wake_test_last_end: what ended the last sleep. */
enum class WMAngeloWakeEnd { None, Pending, Event, Timer, Timeout };
void WM_angelo_wake_test_pause(void (*pause)());
void WM_angelo_wake_test_waiting(void (*waiting)());
void WM_angelo_wake_test_fallback(bool fallback);
WMAngeloWakeEnd WM_angelo_wake_test_last_end();

/** Register (or clear with 0) the `BLI_timer` UUID to mark due immediately on wakeup.
 * Main thread only. */
void WM_angelo_wake_set_timer(uintptr_t timer_uuid);

/** Return whether a wakeup has been requested and not yet consumed by the main thread. */
bool WM_angelo_wake_pending();

/** Main thread only: consume any pending wakeup and mark the registered wake timer due now.
 * Returns true if a wakeup was pending. */
bool WM_angelo_wake_consume_for_timers();

/** Main thread only: sleep up to \a sleep_us microseconds; can return early if #WM_angelo_wake_main()
 * is called. Returns the pending flag as sampled on return: true when a wakeup is pending then (it woke the
 * sleep, was already pending, or was published just as a full timeout ended); false otherwise,
 * including when a late signal of a wakeup already consumed ended the sleep early (Windows; one
 * early return per such signal at most). */
bool WM_angelo_sleep_or_wake_us(int sleep_us);

/** Ref-counted latency-critical activity guard (suppresses macOS App Nap while count > 0).
 * Balanced with #WM_angelo_active_work_end(); cross-platform ref-counted no-op on non-Apple. */
void WM_angelo_active_work_begin();

/** Release one active-work reference acquired by #WM_angelo_active_work_begin().
 * Idempotent when count is already 0 (never underflows). */
void WM_angelo_active_work_end();

/** Return the current active-work reference count (for diagnostics and unit tests). */
int WM_angelo_active_work_count();

}  // namespace blender
