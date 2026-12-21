/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup wm
 *
 * Coalesced thread-safe main-loop wakeup (`WM_angelo_wake.hh`).
 */

#include <atomic>
#include <chrono>
#include <cmath>
#include <condition_variable>
#include <mutex>
#include <new>

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#endif

#include "BLI_assert.hh"
#include "BLI_threads.hh"
#include "BLI_timer.hh"

#include "WM_angelo_wake.hh"

#if defined(__APPLE__) && !defined(WITH_HEADLESS) && !defined(WITH_GHOST_SDL) && \
    !defined(WITH_GHOST_X11)
extern "C" void *GHOST_Cocoa_angelo_active_work_begin();
extern "C" void GHOST_Cocoa_angelo_active_work_end(void *token);
extern "C" bool GHOST_Cocoa_angelo_wait_event_us(int sleep_us);
extern "C" void GHOST_Cocoa_angelo_post_wake();
#endif

namespace blender {

namespace {

/* Intentional process-lifetime singleton allocated with std::nothrow (no guarded allocator), so
 * process teardown never destroys mutex/cv/HANDLE while detached daemon threads may still call
 * WM_angelo_wake_main(). */
struct AngeloWakeState {
  std::atomic<bool> pending{false};
  std::atomic<uintptr_t> timer_uuid{0};
#ifdef _WIN32
  HANDLE wake_event = nullptr;
  HANDLE waitable_timer = nullptr;
  bool waitable_timer_attempted = false;
  /* Auto-reset: a wait that returns for the event takes its signal with it. A manual-reset event
   * left signalled while nothing is pending made every wait return at once: a worker preempted
   * between `pending.exchange(true)` and `SetEvent` signalled it after the main thread had consumed
   * `pending` and reset it, and the main loop then spun at 100% CPU (2.3.0 Windows audit, AUD-W4-03).
   * A stray signal now costs one early wake, never more. */
  AngeloWakeState() : wake_event(CreateEventW(nullptr, FALSE, FALSE, nullptr)) {}
  ~AngeloWakeState()
  {
    if (waitable_timer != nullptr) {
      CloseHandle(waitable_timer);
      waitable_timer = nullptr;
    }
    if (wake_event != nullptr) {
      CloseHandle(wake_event);
      wake_event = nullptr;
    }
  }
#else
  std::mutex mutex;
  std::condition_variable cv;
#endif
  std::mutex activity_mutex;
  int active_work_count = 0;
  void *activity_token = nullptr;
};

#ifdef WITH_GTESTS
/* Test seams (`WM_angelo_wake_test_*`, WITH_GTESTS builds only). `wake_test_pause` runs between
 * publishing `pending` and signalling the main thread, so a GTest can consume the wakeup in that
 * gap, as a preempted worker lets it; `wake_test_waiting` runs as a sleep is about to block; the
 * last sleep's end is recorded; `wake_test_fallback` makes Windows sleep on the event alone. */
std::atomic<void (*)()> wake_test_pause{nullptr};
std::atomic<void (*)()> wake_test_waiting{nullptr};
std::atomic<WMAngeloWakeEnd> wake_test_end{WMAngeloWakeEnd::None};
std::atomic<bool> wake_test_fallback{false};
#  define WAKE_TEST_END(end) wake_test_end.store(end, std::memory_order_relaxed)
#  define WAKE_TEST_WAITING() \
    if (void (*waiting)() = wake_test_waiting.load(std::memory_order_relaxed)) { \
      waiting(); \
    } \
    ((void)0)
#else
#  define WAKE_TEST_END(end) ((void)0)
#  define WAKE_TEST_WAITING() ((void)0)
#endif

AngeloWakeState *wake_state()
{
  static AngeloWakeState *state = new (std::nothrow) AngeloWakeState();
  return state;
}

}  // namespace

void WM_angelo_wake_main()
{
  AngeloWakeState *state = wake_state();
  if (state == nullptr) {
    return;
  }
  /* Coalesce: rapid worker notifications while a wakeup is already pending take the lock-free
   * fast path and issue at most one OS wake per main-loop consumption. */
  if (state->pending.exchange(true, std::memory_order_acq_rel)) {
    return;
  }
#ifdef WITH_GTESTS
  if (void (*pause)() = wake_test_pause.load(std::memory_order_relaxed)) {
    pause();
  }
#endif
#ifdef _WIN32
  if (state->wake_event != nullptr) {
    SetEvent(state->wake_event);
  }
#else
  /* Brief lock ensures a main thread checking `pending` inside `cv.wait_for` cannot miss the
   * notification. */
  {
    std::lock_guard<std::mutex> lock(state->mutex);
  }
  state->cv.notify_one();
#  if defined(__APPLE__) && !defined(WITH_HEADLESS) && !defined(WITH_GHOST_SDL) && \
      !defined(WITH_GHOST_X11)
  GHOST_Cocoa_angelo_post_wake();
#  endif
#endif
}

#ifdef WITH_GTESTS
void WM_angelo_wake_test_pause(void (*pause)())
{
  wake_test_pause.store(pause, std::memory_order_relaxed);
}

void WM_angelo_wake_test_waiting(void (*waiting)())
{
  wake_test_waiting.store(waiting, std::memory_order_relaxed);
}

void WM_angelo_wake_test_fallback(const bool fallback)
{
  wake_test_fallback.store(fallback, std::memory_order_relaxed);
}

WMAngeloWakeEnd WM_angelo_wake_test_last_end()
{
  return wake_test_end.load(std::memory_order_relaxed);
}
#endif

void WM_angelo_wake_set_timer(const uintptr_t timer_uuid)
{
  BLI_assert(BLI_thread_is_main());
  if (AngeloWakeState *state = wake_state()) {
    state->timer_uuid.store(timer_uuid, std::memory_order_release);
  }
}

bool WM_angelo_wake_pending()
{
  AngeloWakeState *state = wake_state();
  return state != nullptr && state->pending.load(std::memory_order_acquire);
}

bool WM_angelo_wake_consume_for_timers()
{
  BLI_assert(BLI_thread_is_main());
  AngeloWakeState *state = wake_state();
  if (state == nullptr || !state->pending.exchange(false, std::memory_order_acq_rel)) {
    return false;
  }
  /* Windows: nothing to reset. The auto-reset event was taken by the wait that returned for it; a
   * signal set after that is taken by the next wait (one early wake), and a worker that sets
   * `pending` again after the exchange above signals it again itself. */
  const uintptr_t uuid = state->timer_uuid.load(std::memory_order_acquire);
  if (uuid != 0) {
    BLI_timer_wake_now(uuid);
  }
  return true;
}

bool WM_angelo_sleep_or_wake_us(const int sleep_us)
{
  BLI_assert(BLI_thread_is_main());
  AngeloWakeState *state = wake_state();
  if (state == nullptr) {
    return false;
  }
  if (sleep_us <= 0 || state->pending.load(std::memory_order_acquire)) {
    WAKE_TEST_END(WMAngeloWakeEnd::Pending);
    return state->pending.load(std::memory_order_acquire);
  }
  WAKE_TEST_WAITING();

#ifdef _WIN32
  auto fallback_sleep = [&]() {
    const DWORD duration_ms = DWORD(std::ceil(double(sleep_us) / 1000.0));
    if (state->wake_event != nullptr) {
      const DWORD wait_res = WaitForSingleObject(state->wake_event, duration_ms);
      WAKE_TEST_END(wait_res == WAIT_OBJECT_0  ? WMAngeloWakeEnd::Event :
                    wait_res == WAIT_TIMEOUT ? WMAngeloWakeEnd::Timeout :
                                               WMAngeloWakeEnd::None);
      (void)wait_res;
    }
    else {
      Sleep(duration_ms);
      WAKE_TEST_END(WMAngeloWakeEnd::Timeout);
    }
  };
#  ifdef WITH_GTESTS
  if (wake_test_fallback.load(std::memory_order_relaxed)) {
    fallback_sleep();
    return state->pending.load(std::memory_order_acquire);
  }
#  endif
  /* Lazily create a single persistent high-resolution waitable timer and reuse it across ticks
   * to avoid per-sleep kernel handle creation/destruction churn. */
  if (!state->waitable_timer_attempted) {
    state->waitable_timer_attempted = true;
    state->waitable_timer = CreateWaitableTimerExW(
        nullptr, nullptr, CREATE_WAITABLE_TIMER_HIGH_RESOLUTION, TIMER_ALL_ACCESS);
    if (state->waitable_timer == nullptr) {
      state->waitable_timer = CreateWaitableTimerW(nullptr, TRUE, nullptr);
    }
  }
  if (state->waitable_timer == nullptr) {
    fallback_sleep();
    return state->pending.load(std::memory_order_acquire);
  }

  LARGE_INTEGER wait_time;
  wait_time.QuadPart = -LONGLONG(sleep_us) * 10;
  if (SetWaitableTimer(state->waitable_timer, &wait_time, 0, nullptr, nullptr, 0)) {
    if (state->wake_event != nullptr) {
      HANDLE handles[2] = {state->wake_event, state->waitable_timer};
      const DWORD wait_res = WaitForMultipleObjects(2, handles, FALSE, INFINITE);
      if (wait_res == WAIT_OBJECT_0) {
        CancelWaitableTimer(state->waitable_timer);
      }
      WAKE_TEST_END(wait_res == WAIT_OBJECT_0       ? WMAngeloWakeEnd::Event :
                    wait_res == WAIT_OBJECT_0 + 1 ? WMAngeloWakeEnd::Timer :
                                                    WMAngeloWakeEnd::None);
    }
    else {
      const DWORD wait_res = WaitForSingleObject(state->waitable_timer, INFINITE);
      WAKE_TEST_END(wait_res == WAIT_OBJECT_0 ? WMAngeloWakeEnd::Timer : WMAngeloWakeEnd::None);
      (void)wait_res;
    }
  }
  else {
    fallback_sleep();
  }
  return state->pending.load(std::memory_order_acquire);
#else
#  if defined(__APPLE__) && !defined(WITH_HEADLESS) && !defined(WITH_GHOST_SDL) && \
      !defined(WITH_GHOST_X11)
  if (GHOST_Cocoa_angelo_wait_event_us(sleep_us)) {
    const bool woken = state->pending.load(std::memory_order_acquire);
    WAKE_TEST_END(woken ? WMAngeloWakeEnd::Event : WMAngeloWakeEnd::Timeout);
    return woken;
  }
#  endif
  std::unique_lock<std::mutex> lock(state->mutex);
  const bool woken = state->cv.wait_for(
      lock,
      std::chrono::microseconds(sleep_us),
      [&]() { return state->pending.load(std::memory_order_acquire); });
  WAKE_TEST_END(woken ? WMAngeloWakeEnd::Event : WMAngeloWakeEnd::Timeout);
  return woken;
#endif
}

void WM_angelo_active_work_begin()
{
  AngeloWakeState *state = wake_state();
  if (state == nullptr) {
    return;
  }
  std::lock_guard<std::mutex> lock(state->activity_mutex);
  if (state->active_work_count == 0) {
#if defined(__APPLE__) && !defined(WITH_HEADLESS) && !defined(WITH_GHOST_SDL) && \
    !defined(WITH_GHOST_X11)
    state->activity_token = GHOST_Cocoa_angelo_active_work_begin();
#endif
  }
  state->active_work_count++;
}

void WM_angelo_active_work_end()
{
  AngeloWakeState *state = wake_state();
  if (state == nullptr) {
    return;
  }
  std::lock_guard<std::mutex> lock(state->activity_mutex);
  if (state->active_work_count <= 0) {
    state->active_work_count = 0;
    return;
  }
  state->active_work_count--;
  if (state->active_work_count == 0) {
#if defined(__APPLE__) && !defined(WITH_HEADLESS) && !defined(WITH_GHOST_SDL) && \
    !defined(WITH_GHOST_X11)
    void *token = state->activity_token;
    state->activity_token = nullptr;
    if (token != nullptr) {
      GHOST_Cocoa_angelo_active_work_end(token);
    }
#endif
  }
}

int WM_angelo_active_work_count()
{
  AngeloWakeState *state = wake_state();
  if (state == nullptr) {
    return 0;
  }
  std::lock_guard<std::mutex> lock(state->activity_mutex);
  return state->active_work_count;
}

}  // namespace blender
