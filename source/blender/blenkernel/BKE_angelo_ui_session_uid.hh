/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo: a number that names one window, area or region for the rest of the session.
 *
 * Python code that must find "the same" window, area or region again later (in a timer, a modal operator's next
 * event, a draw handler) had only #bpy_struct.as_pointer. Blender hands a freed struct's memory to the next one it
 * makes, so an address kept across a free can name a different window, area or region. The number here is never 0
 * and never given twice in a session (like #ID::session_uid), and it is never written to a file.
 *
 * It is assigned on first read and remembers the address it was assigned at. A struct copied to another address
 * (a duplicate, a struct assignment, a swap of two areas' contents) carries the source's number and address, so the
 * copy's first read sees the address differ and takes a new number: every struct copy gets its own identity without
 * a hook at each place Blender copies one. A struct made at a freed one's address starts zeroed, so it gets a new
 * number too. Main thread only, like every RNA read of these structs. Numbers are 1 to 2^31 - 1 (an RNA int); a session
 * would have to make that many windows, areas and regions before one came round again.
 */

#include <cstdint>

namespace blender::bke {

/**
 * The number of the struct at `self`, kept in its `uid` and `owner` fields (all zero until the first read; `owner` is
 * the address the number was assigned at, as two 32-bit halves so DNA neither treats it as a pointer nor changes a
 * struct's alignment). Assigned now when there is none for this address.
 */
uint32_t ui_session_uid_ensure(uint32_t &uid, uint32_t (&owner)[2], const void *self);

/** The last number assigned (tests). */
uint32_t ui_session_uid_last();

}  // namespace blender::bke
