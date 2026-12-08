/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <cstdint>

#include "atomic_ops.h"

#include "BLI_assert.hh"
#include "BLI_threads.hh"

#include "BKE_angelo_ui_session_uid.hh"

namespace blender::bke {

static uint32_t global_ui_session_uid = 0;

uint32_t ui_session_uid_ensure(uint32_t &uid, uint32_t (&owner)[2], const void *self)
{
  const uint64_t address = uint64_t(reinterpret_cast<uintptr_t>(self));
  const uint32_t low = uint32_t(address), high = uint32_t(address >> 32);
  if (uid == 0 || owner[0] != low || owner[1] != high) {
    /* The number is written into the struct here: RNA reads these structs on the main thread only. */
    BLI_assert(BLI_thread_is_main());
    uint32_t next = atomic_add_and_fetch_uint32(&global_ui_session_uid, 1);
    if (next > uint32_t(INT32_MAX)) [[unlikely]] {
      /* RNA reads it as an int: after 2^31 - 1 numbers in one session (far beyond any session's windows, areas
       * and regions) the count starts again at 1, never 0 or negative. */
      atomic_cas_uint32(&global_ui_session_uid, next, 1);
      next = 1;
    }
    uid = next;
    owner[0] = low;
    owner[1] = high;
  }
  return uid;
}

uint32_t ui_session_uid_last()
{
  return atomic_add_and_fetch_uint32(&global_ui_session_uid, 0);
}

}  // namespace blender::bke
