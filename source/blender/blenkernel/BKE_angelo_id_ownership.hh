/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Angelo: who made each new data-block during a span (the wrapped-operations runner's mutation boundary,
 * doc/angelo/wrapped_ops.rst, "The runner"; audit AUD-PB-01).
 *
 * A span is owned: #id_ownership_begin returns a token, and reading or closing the span needs it, so no other code
 * can close it or read it as empty. While a span is open on the main thread, every ID that gets its session uid (in
 * Main or not: an embedded, evaluated or temporary one may join Main later) is recorded once, at that moment, with
 * who made it: the span's own code, or a callback. The span's own code is the code that opened it and the sealed
 * operator's own methods (#ScopedIDOwnershipOwnClass); everything Blender calls back meanwhile is a callback
 * (#ScopedIDOwnershipCallback): an application handler, a Python driver, any Python property callback (update, get,
 * set, poll, search, items) and any other registered class's method. So a Python entry point among those that nobody
 * listed defaults to a callback: the document's, never removed with the stage. Other native-to-Python entry points
 * (message-bus notifications, draw callbacks) are not scoped; no path from the three enabled operators reaches them
 * inside a call (stated limit: an operator added later is checked for it). While a span is open, the document is not
 * replaced (no file read, no checkpoint Restore, no undo step): the span is a holder of the one gate before that
 * (BKE_angelo_document_replacement.hh), registered when the first span opens.
 *
 * Provenance is decided once, when the uid is given, never by later Main membership: an ID that existed before the
 * span and leaves Main and comes back (a Main merge, a stage transfer) is never the span's, and the same ID under a
 * renewed uid (made local, reused by a file read or undo) keeps its record.
 *
 * The span is bound to the document Main it was opened on. Only that Main's departures are recorded (a free, or a
 * move out, #BKE_libblock_management_main_remove), keyed by the ID's current uid: a renewal moves the record to the
 * new uid. Readers count a departure as freed only if the ID was not made in the span and is not back in that Main.
 * A temporary Main's removals are never the document's. If the document Main is cleared (#BKE_main_clear) or is no
 * longer the current one, the span cannot account for it: readers refuse (#id_ownership_document_ok).
 */

#include <cstdint>

#include "BLI_map.hh"
#include "BLI_set.hh"
#include "BLI_vector.hh"

namespace blender::bke::angelo {

/** Who made an ID, as recorded in a span. */
enum class IDOwnership : uint8_t {
  /** Not given a uid in this span: it existed before (or the span is not the caller's). */
  None,
  /** The span's own code made it. */
  Own,
  /** A callback made it while the span was open. */
  Callback,
  /** It existed before the span and its uid was renewed during it (made local, reused by a file read). */
  Existing,
};

/** Open a span on this thread, bound to `document_main`; its token (never 0), or 0 when one is already open (spans do
 * not nest). */
uint64_t id_ownership_begin(const void *document_main);
/** Whether a span is open on this thread. */
bool id_ownership_active();
/** Whether the span with `token` is open on this thread. */
bool id_ownership_owns(uint64_t token);
/** Whether the span with `token` is open, `current_main` is its document Main, and that Main was never cleared. */
bool id_ownership_document_ok(uint64_t token, const void *current_main);
/** Whether the document Main may hold an ID the span recorded, or lost one: an ID made in Main, an ID added to it, or a
 * departure. False: nothing in the document Main needs reading (the IDs made were outside Main and stayed there). */
bool id_ownership_main_touched(uint64_t token);
/** Who made the ID with `session_uid`, as recorded in the span with `token` (#IDOwnership::None when not recorded or
 * the token is not the open span's). */
IDOwnership id_ownership_lookup(uint64_t token, uint32_t session_uid);
/** The current uids of the IDs that left the document Main in the span with `token` (copied, each once). False unless
 * it is open. */
bool id_ownership_read_departed(uint64_t token, Vector<uint32_t> &r_departed);
/** How many times an ID left the document Main (or it was cleared) in the span with `token`, counting every event,
 * the same ID leaving twice included: a reader compares it around any code that can run Python. False unless it is
 * open. */
bool id_ownership_departure_events(uint64_t token, uint64_t &r_events);
/** Every change to what the span's journal reads: its departures plus every ID allocated in the document Main (a
 * monotonic count). A reader compares it around code that can run Python. False unless it is open. */
bool id_ownership_journal_events(uint64_t token, uint64_t &r_events);
/** The span's record sizes (uids recorded, departures), for measurement. False unless it is open. */
bool id_ownership_sizes(uint64_t token, int64_t &r_recorded, int64_t &r_departed);
/** The owner of the span with `token` was dropped on another thread (any thread, any time): the main thread ends that
 * span the next time it opens a span or the gate asks (#id_ownership_reap_abandoned), so a lost owner never holds the
 * document. */
void id_ownership_abandon(uint64_t token);
/** On the main thread, end the span if its owner was abandoned (another thread never consumes the queue). */
void id_ownership_reap_abandoned();
/** Whether this thread's open span is in a callback now. */
bool id_ownership_in_callback();
/** Close this thread's span. False unless the span with `token` is open. */
bool id_ownership_end(uint64_t token);
/** Record a new uid in this thread's open span, if any (#BKE_lib_libblock_session_uid_ensure): the first record wins.
 * `in_main`: the ID is in a Main now. */
void id_ownership_note_created(uint32_t session_uid, bool in_main);
/** The same ID's uid renewed (#BKE_lib_libblock_session_uid_renew): the new uid keeps the previous one's record (or is
 * recorded as existing when the ID was not made in the span), and a departure recorded under the previous uid moves
 * to the new one. */
void id_ownership_note_renewed(uint32_t previous_uid, uint32_t session_uid);
/** An ID added to `main` (#BKE_libblock_management_main_add). */
void id_ownership_note_main_added(const void *main);
/** A Main ID with `session_uid` leaving `main` (freed or moved out): recorded when `main` is the span's document. */
void id_ownership_note_freed(const void *main, uint32_t session_uid);
/** `main` cleared as a whole (#BKE_main_clear): when it is the span's document, the span can no longer account. */
void id_ownership_note_main_cleared(const void *main);
/** Enter and leave a callback (the scoped class below, or a C begin/end pair that brackets one). */
void id_ownership_callback_enter();
void id_ownership_callback_exit();
/** Whether `py_class` is the class whose methods are the span's own now (#ScopedIDOwnershipOwnClass). */
bool id_ownership_is_own_class(const void *py_class);

/** While alive, what this thread allocates is a callback's. */
class ScopedIDOwnershipCallback {
 public:
  ScopedIDOwnershipCallback();
  ~ScopedIDOwnershipCallback();
  ScopedIDOwnershipCallback(const ScopedIDOwnershipCallback &) = delete;
  ScopedIDOwnershipCallback &operator=(const ScopedIDOwnershipCallback &) = delete;
};

/** While alive, the methods of `py_class` (the sealed operator being dispatched) are the span's own code, not a
 * callback. Restores the previous class. */
class ScopedIDOwnershipOwnClass {
 public:
  explicit ScopedIDOwnershipOwnClass(const void *py_class);
  ~ScopedIDOwnershipOwnClass();
  ScopedIDOwnershipOwnClass(const ScopedIDOwnershipOwnClass &) = delete;
  ScopedIDOwnershipOwnClass &operator=(const ScopedIDOwnershipOwnClass &) = delete;

 private:
  const void *previous_;
};

}  // namespace blender::bke::angelo
