/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/* Angelo: #BLI_ticket_mutex_try_lock never waits and never disturbs the queue it refuses (the add-on's offscreen
 * pool binds the draw context through it: a render or its callbacks may hold the draw lock). */

#include "testing/testing.h"

#include <atomic>
#include <chrono>
#include <thread>

#include "BLI_threads.hh"

namespace blender {

TEST(ticket_mutex, try_lock_takes_a_free_ticket_and_refuses_a_held_one)
{
  TicketMutex *ticket = BLI_ticket_mutex_alloc();
  EXPECT_TRUE(BLI_ticket_mutex_try_lock(ticket));
  EXPECT_FALSE(BLI_ticket_mutex_try_lock(ticket)); /* This thread holds it: refused, never recursive. */
  BLI_ticket_mutex_unlock(ticket);
  EXPECT_TRUE(BLI_ticket_mutex_try_lock(ticket));
  BLI_ticket_mutex_unlock(ticket);
  BLI_ticket_mutex_free(ticket);
}

TEST(ticket_mutex, a_refused_try_lock_keeps_the_owner_and_the_queued_waiter)
{
  TicketMutex *ticket = BLI_ticket_mutex_alloc();
  std::atomic<bool> owner_holds = false, release = false, waiter_got = false;
  std::thread owner([&]() {
    BLI_ticket_mutex_lock(ticket);
    owner_holds = true;
    while (!release) {
      std::this_thread::sleep_for(std::chrono::milliseconds(1));
    }
    BLI_ticket_mutex_unlock(ticket);
  });
  while (!owner_holds) {
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
  std::thread waiter([&]() {
    BLI_ticket_mutex_lock(ticket); /* Queued behind the owner. */
    waiter_got = true;
    BLI_ticket_mutex_unlock(ticket);
  });
  while (BLI_ticket_mutex_outstanding(ticket) < 2) { /* The waiter has taken its ticket: really queued. */
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
  EXPECT_FALSE(BLI_ticket_mutex_try_lock(ticket));
  EXPECT_EQ(BLI_ticket_mutex_outstanding(ticket), 2u); /* The refused try took no ticket. */
  EXPECT_FALSE(waiter_got.load()); /* The owner still holds it. */
  release = true;
  owner.join();
  waiter.join(); /* The waiter's ticket still comes up after the refused try: no lost or doubled ticket. */
  EXPECT_TRUE(waiter_got.load());
  EXPECT_TRUE(BLI_ticket_mutex_try_lock(ticket)); /* Everything handed out came back. */
  BLI_ticket_mutex_unlock(ticket);
  BLI_ticket_mutex_free(ticket);
}

}  // namespace blender
