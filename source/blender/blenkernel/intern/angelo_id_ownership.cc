/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 */

#include <atomic>
#include <chrono>
#include <mutex>

#include "BKE_angelo_document_replacement.hh"
#include "BKE_angelo_id_ownership.hh"

#include "BLI_threads.hh"

namespace blender::bke::angelo {

namespace {
struct IDOwnershipSpan {
  uint64_t token = 0; /* 0: no span open. */
  int callback_depth = 0;
  const void *own_class = nullptr;
  const void *document_main = nullptr;
  bool document_cleared = false;
  bool main_touched = false;
  uint64_t departure_events = 0; /* Every departure from the document, repeats included (a monotonic count). */
  uint64_t birth_events = 0;     /* Every ID allocated in the document Main during the span (a monotonic count). */
  /* Every uid given in the span, with who made it; the first record wins. */
  Map<uint32_t, IDOwnership> born;
  /* Current uids of the IDs that left the document Main. */
  Set<uint32_t> departed;
};
thread_local IDOwnershipSpan span;

uint64_t next_token()
{
  /* Never 0, and a new span's token is never the last one's. Not a secret (the next one follows from the last): agent
   * code is refused before it reaches the span, and other code cannot know the open span's token. */
  static std::atomic<uint64_t> counter{
      uint64_t(std::chrono::steady_clock::now().time_since_epoch().count()) | 1};
  uint64_t token = 0;
  while (token == 0) {
    token = counter.fetch_add(0x9E3779B97F4A7C15ull) * 0xBF58476D1CE4E5B9ull;
  }
  return token;
}

bool is_open(const uint64_t token)
{
  return token != 0 && span.token == token;
}

std::mutex abandoned_mutex;
Vector<uint64_t> abandoned; /* Tokens whose owners were dropped off the main thread (guarded by the mutex). */
std::atomic<bool> any_abandoned{false};
}  // namespace

void id_ownership_abandon(const uint64_t token)
{
  std::lock_guard<std::mutex> lock(abandoned_mutex);
  abandoned.append(token);
  any_abandoned = true;
}

void id_ownership_reap_abandoned()
{
  if (!any_abandoned.load()) {
    return; /* The usual case: one atomic load. */
  }
  if (!BLI_thread_is_main()) {
    return; /* Only the main thread's spans have owners (the binding runs there): its queue is the main thread's. */
  }
  std::lock_guard<std::mutex> lock(abandoned_mutex);
  for (const uint64_t token : abandoned) {
    if (is_open(token)) {
      span.token = 0;
      span.document_main = nullptr;
      span.born.clear();
      span.departed.clear();
    }
  }
  abandoned.clear();
  any_abandoned = false;
}

/** The span as a holder of the document (BKE_angelo_document_replacement.hh): asked on the main thread, whose span
 * this reads. */
static const char *span_holds_document()
{
  id_ownership_reap_abandoned();
  return span.token != 0 ? document_replacement_busy_message() : nullptr;
}

uint64_t id_ownership_begin(const void *document_main)
{
  document_replacement_hold_register(&span_holds_document);
  id_ownership_reap_abandoned();
  if (span.token != 0 || document_replacement_in_progress()) {
    return 0; /* One span at a time; none while the document is being replaced (a load or undo pre handler). */
  }
  span.token = next_token();
  span.document_main = document_main;
  span.document_cleared = false;
  span.main_touched = false;
  span.departure_events = 0;
  span.birth_events = 0;
  span.born.clear();
  span.departed.clear();
  return span.token;
}

bool id_ownership_active()
{
  return span.token != 0;
}

bool id_ownership_owns(const uint64_t token)
{
  return is_open(token);
}

bool id_ownership_document_ok(const uint64_t token, const void *current_main)
{
  return is_open(token) && !span.document_cleared && current_main != nullptr &&
         current_main == span.document_main;
}

bool id_ownership_main_touched(const uint64_t token)
{
  return is_open(token) && span.main_touched;
}

IDOwnership id_ownership_lookup(const uint64_t token, const uint32_t session_uid)
{
  if (!is_open(token)) {
    return IDOwnership::None;
  }
  return span.born.lookup_default(session_uid, IDOwnership::None);
}

bool id_ownership_read_departed(const uint64_t token, Vector<uint32_t> &r_departed)
{
  if (!is_open(token)) {
    return false;
  }
  r_departed.clear();
  for (const uint32_t uid : span.departed) {
    r_departed.append(uid);
  }
  return true;
}

bool id_ownership_departure_events(const uint64_t token, uint64_t &r_events)
{
  if (!is_open(token)) {
    return false;
  }
  r_events = span.departure_events;
  return true;
}

bool id_ownership_journal_events(const uint64_t token, uint64_t &r_events)
{
  if (!is_open(token)) {
    return false;
  }
  r_events = span.departure_events + span.birth_events;
  return true;
}

bool id_ownership_sizes(const uint64_t token, int64_t &r_recorded, int64_t &r_departed)
{
  if (!is_open(token)) {
    return false;
  }
  r_recorded = span.born.size();
  r_departed = span.departed.size();
  return true;
}

bool id_ownership_end(const uint64_t token)
{
  if (!is_open(token)) {
    return false;
  }
  span.token = 0;
  span.document_main = nullptr;
  span.born.clear(); /* Map::clear destroys and rebuilds: its storage is released. */
  span.departed.clear();
  return true;
}

void id_ownership_note_freed(const void *main, const uint32_t session_uid)
{
  if (span.token != 0 && main != nullptr && main == span.document_main) {
    span.departed.add(session_uid);
    span.departure_events++;
    span.main_touched = true;
  }
}

void id_ownership_note_main_added(const void *main)
{
  if (span.token != 0 && main == span.document_main) {
    span.main_touched = true;
  }
}

void id_ownership_note_main_cleared(const void *main)
{
  if (span.token != 0 && main == span.document_main) {
    span.document_cleared = true;
    span.departure_events++;
  }
}

bool id_ownership_in_callback()
{
  return span.token != 0 && span.callback_depth > 0;
}

void id_ownership_note_created(const uint32_t session_uid, const bool in_main)
{
  if (span.token != 0) {
    span.born.add(session_uid, span.callback_depth > 0 ? IDOwnership::Callback : IDOwnership::Own);
    span.main_touched |= in_main;
    span.birth_events += in_main ? 1 : 0;
  }
}

void id_ownership_note_renewed(const uint32_t previous_uid, const uint32_t session_uid)
{
  if (span.token != 0) {
    const IDOwnership record = span.born.pop_default(previous_uid, IDOwnership::Existing);
    span.born.add_overwrite(session_uid, record);
    if (span.departed.remove(previous_uid)) {
      span.departed.add(session_uid); /* Still gone unless it is back in the document under its new uid. */
    }
  }
}

void id_ownership_callback_enter()
{
  span.callback_depth++;
}

void id_ownership_callback_exit()
{
  span.callback_depth--;
}

bool id_ownership_is_own_class(const void *py_class)
{
  /* Only outside every callback: the sealed class reached from inside a callback is still a callback. */
  return span.token != 0 && py_class != nullptr && py_class == span.own_class && span.callback_depth == 0;
}

ScopedIDOwnershipCallback::ScopedIDOwnershipCallback()
{
  id_ownership_callback_enter();
}

ScopedIDOwnershipCallback::~ScopedIDOwnershipCallback()
{
  id_ownership_callback_exit();
}

ScopedIDOwnershipOwnClass::ScopedIDOwnershipOwnClass(const void *py_class) : previous_(span.own_class)
{
  span.own_class = py_class;
}

ScopedIDOwnershipOwnClass::~ScopedIDOwnershipOwnClass()
{
  span.own_class = previous_;
}

}  // namespace blender::bke::angelo
