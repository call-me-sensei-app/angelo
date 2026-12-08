/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "testing/testing.h"

#include <atomic>
#include <chrono>
#include <condition_variable>
#include <mutex>
#include <thread>

#include "BLI_threads.hh"
#include "BLI_timer.hh"
#include "WM_angelo_wake.hh"

namespace blender {

namespace {

static double test_timer_callback(uintptr_t /*uuid*/, void *user_data)
{
  int *count = static_cast<int *>(user_data);
  (*count)++;
  return 10.0;
}

/* Consume any pending wakeup, then take a signal it may have left latched (Windows' auto-reset event:
 * a consume without a sleep leaves it set) with one short sleep, so no case inherits another's. */
static void drain_wakeups()
{
  WM_angelo_wake_consume_for_timers();
  WM_angelo_sleep_or_wake_us(1000);
  WM_angelo_wake_consume_for_timers();
}

class WmAngeloWakeTest : public testing::Test {
 protected:
  void SetUp() override
  {
    BLI_threadapi_init();
    WM_angelo_wake_set_timer(0);
    drain_wakeups();
  }

  void TearDown() override
  {
    WM_angelo_wake_test_pause(nullptr);
    WM_angelo_wake_test_waiting(nullptr);
    WM_angelo_wake_test_fallback(false);
    WM_angelo_wake_set_timer(0);
    drain_wakeups();
    while (WM_angelo_active_work_count() > 0) {
      WM_angelo_active_work_end();
    }
  }
};

}  // namespace

/* Two threads meet here, never waiting more than 10 s (a case fails; it never hangs). */
struct Rendezvous {
  std::mutex mutex;
  std::condition_variable cv;
  bool arrived = false;
  bool released = false;

  /* False when it was never released (it went on after 10 s). */
  bool arrive_and_wait()
  {
    std::unique_lock<std::mutex> lock(mutex);
    arrived = true;
    cv.notify_all();
    return cv.wait_for(lock, std::chrono::seconds(10), [&]() { return released; });
  }
  bool wait_arrived()
  {
    std::unique_lock<std::mutex> lock(mutex);
    return cv.wait_for(lock, std::chrono::seconds(10), [&]() { return arrived; });
  }
  bool wait_released()
  {
    std::unique_lock<std::mutex> lock(mutex);
    return cv.wait_for(lock, std::chrono::seconds(10), [&]() { return released; });
  }
  void release()
  {
    {
      std::lock_guard<std::mutex> lock(mutex);
      released = true;
    }
    cv.notify_all();
  }
};
static Rendezvous *rendezvous = nullptr;
static std::atomic<bool> held_until_released{false}; /* The paused worker's own side of the meeting. */

/* Every seam cleared on every way out of a case (the fixture's tear-down does it again). */
struct Seams {
  ~Seams()
  {
    WM_angelo_wake_test_pause(nullptr);
    WM_angelo_wake_test_waiting(nullptr);
    WM_angelo_wake_test_fallback(false);
    rendezvous = nullptr;
  }
};

/* A worker that wakes the main thread once its sleep is about to block (`WM_angelo_wake_test_waiting`):
 * the sleep must end for the wake, whatever the scheduler does. */
TEST_F(WmAngeloWakeTest, WorkerThreadWakesMainSleepAndCoalesces)
{
  EXPECT_FALSE(WM_angelo_wake_pending());
  Seams seams;
  Rendezvous meet;
  rendezvous = &meet;
  WM_angelo_wake_test_waiting([]() { rendezvous->release(); });
  std::thread worker([]() {
    if (rendezvous->wait_released()) {
      /* Multiple rapid calls coalesce into a single pending wake. */
      WM_angelo_wake_main();
      WM_angelo_wake_main();
      WM_angelo_wake_main();
    }
  });
  const bool woken = WM_angelo_sleep_or_wake_us(10000000);
  const WMAngeloWakeEnd end = WM_angelo_wake_test_last_end();
  meet.release();
  worker.join();

  EXPECT_TRUE(woken);
  EXPECT_EQ(end, WMAngeloWakeEnd::Event);
  EXPECT_TRUE(WM_angelo_wake_consume_for_timers());
  EXPECT_FALSE(WM_angelo_wake_consume_for_timers());
}

/* The race of 2.3.0's Windows audit (AUD-W4-03), replayed: a worker publishes `pending` and is held
 * before it signals (`WM_angelo_wake_test_pause`); the main thread consumes the wakeup in that gap;
 * then the worker signals, with nothing pending. */
static void replay_late_signal()
{
  Rendezvous meet;
  rendezvous = &meet;
  held_until_released = false;
  WM_angelo_wake_test_pause([]() { held_until_released = rendezvous->arrive_and_wait(); });
  std::thread worker([]() { WM_angelo_wake_main(); });
  const bool arrived = meet.wait_arrived();
  WM_angelo_wake_test_pause(nullptr);
  const bool consumed = arrived && WM_angelo_wake_consume_for_timers(); /* In the gap. */
  meet.release();
  worker.join(); /* Its signal is now set, with nothing pending. */
  rendezvous = nullptr;
  EXPECT_TRUE(arrived) << "the worker never reached the pause";
  EXPECT_TRUE(held_until_released) << "Expected the worker to stay paused until release";
  EXPECT_TRUE(consumed);
  EXPECT_FALSE(WM_angelo_wake_pending());
}

/* That late signal ends one sleep for the event and no more: the next ends for its timer. With the
 * manual-reset event of 8a0afbf2fde every later sleep ended for the event at once (the 100% CPU
 * spin). Elsewhere a condition variable keeps no signal: both sleeps time out. */
static void expect_one_early_end(const WMAngeloWakeEnd later)
{
  WM_angelo_sleep_or_wake_us(30000);
  const WMAngeloWakeEnd first = WM_angelo_wake_test_last_end();
  WM_angelo_sleep_or_wake_us(30000);
  const WMAngeloWakeEnd second = WM_angelo_wake_test_last_end();
#ifdef _WIN32
  EXPECT_EQ(first, WMAngeloWakeEnd::Event);
  EXPECT_EQ(second, later) << "the late signal ended the next sleep too";
#else
  (void)later;
  EXPECT_EQ(first, WMAngeloWakeEnd::Timeout);
  EXPECT_EQ(second, WMAngeloWakeEnd::Timeout);
#endif
}

TEST_F(WmAngeloWakeTest, ALateSignalEndsOneSleepAtMost)
{
  Seams seams;
  replay_late_signal();
  expect_one_early_end(WMAngeloWakeEnd::Timer);
}

TEST_F(WmAngeloWakeTest, ALateSignalEndsOneSleepAtMostOnTheEventAlone)
{
  Seams seams;
  WM_angelo_wake_test_fallback(true); /* Windows' path when no waitable timer can be made. */
  replay_late_signal();
  expect_one_early_end(WMAngeloWakeEnd::Timeout);
}

TEST_F(WmAngeloWakeTest, AFreshRequestStillWakesASleepAfterALateSignal)
{
  Seams seams;
  replay_late_signal();
  WM_angelo_sleep_or_wake_us(1000); /* Takes the late signal, if one is latched. */
  /* Drained: an idle sleep now runs its whole time (a stale signal could otherwise end the fresh
   * wake's sleep for it). */
  WM_angelo_sleep_or_wake_us(1000);
#ifdef _WIN32
  ASSERT_EQ(WM_angelo_wake_test_last_end(), WMAngeloWakeEnd::Timer);
#else
  ASSERT_EQ(WM_angelo_wake_test_last_end(), WMAngeloWakeEnd::Timeout);
#endif
  Rendezvous meet;
  rendezvous = &meet;
  WM_angelo_wake_test_waiting([]() { rendezvous->release(); });
  std::thread fresh([]() {
    if (rendezvous->wait_released()) {
      WM_angelo_wake_main();
    }
  });
  const bool woken = WM_angelo_sleep_or_wake_us(10000000);
  const WMAngeloWakeEnd end = WM_angelo_wake_test_last_end();
  meet.release();
  fresh.join();
  EXPECT_TRUE(woken);
  EXPECT_EQ(end, WMAngeloWakeEnd::Event);
  EXPECT_TRUE(WM_angelo_wake_consume_for_timers());
}

TEST_F(WmAngeloWakeTest, ConsumeMarksRegisteredTimerDueImmediately)
{
  int calls = 0;
  const uintptr_t uuid = reinterpret_cast<uintptr_t>(&calls);
  BLI_timer_register(uuid, test_timer_callback, &calls, nullptr, 10.0, false);
  WM_angelo_wake_set_timer(uuid);

  /* Not due yet without a wakeup. */
  BLI_timer_execute();
  EXPECT_EQ(calls, 0);

  /* Wakeup makes the timer due on the very next execution pass. */
  WM_angelo_wake_main();
  EXPECT_TRUE(WM_angelo_wake_consume_for_timers());
  BLI_timer_execute();
  EXPECT_EQ(calls, 1);

  WM_angelo_wake_set_timer(0);
  BLI_timer_unregister(uuid);
  BLI_timer_execute();
}

TEST_F(WmAngeloWakeTest, ActiveWorkRefCountBalancedAndIdempotentUnderflow)
{
  EXPECT_EQ(WM_angelo_active_work_count(), 0);

  /* Extra end calls at 0 must remain idempotent and never underflow. */
  WM_angelo_active_work_end();
  WM_angelo_active_work_end();
  EXPECT_EQ(WM_angelo_active_work_count(), 0);

  /* Nested begin/end transitions track the exact reference count. */
  WM_angelo_active_work_begin();
  EXPECT_EQ(WM_angelo_active_work_count(), 1);
  WM_angelo_active_work_begin();
  EXPECT_EQ(WM_angelo_active_work_count(), 2);

  WM_angelo_active_work_end();
  EXPECT_EQ(WM_angelo_active_work_count(), 1);
  WM_angelo_active_work_end();
  EXPECT_EQ(WM_angelo_active_work_count(), 0);

  /* Repeated underflow remains safe and does not break subsequent cycles. */
  WM_angelo_active_work_end();
  EXPECT_EQ(WM_angelo_active_work_count(), 0);

  WM_angelo_active_work_begin();
  EXPECT_EQ(WM_angelo_active_work_count(), 1);
  WM_angelo_active_work_end();
  EXPECT_EQ(WM_angelo_active_work_count(), 0);
}

}  // namespace blender
