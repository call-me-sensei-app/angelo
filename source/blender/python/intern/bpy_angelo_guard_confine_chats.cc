/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The chat a confined region runs for (bpy_angelo_guard_confine_paths.hh, doc/angelo/script_confinement.rst, "Each
 * chat's own folder"): chat ids interned as handles, and this thread's scope stack. No Python and no GIL: the file
 * gate reads it from any thread, a job's thread included.
 */

#include <atomic>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <shared_mutex>
#include <string>
#include <vector>

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

static std::shared_mutex &chats_lock()
{
  static std::shared_mutex mutex;
  return mutex;
}

struct Chat {
  std::string id;
  /** The first handle for this UUID. Data provenance keeps this identity through delete and restore. */
  int identity;
  bool retired;
};

/* Add-only: handle N is `chats()[N - 1]`. Old handles never regain authority to run code. */
static std::vector<Chat> &chats()
{
  static std::vector<Chat> entries;
  return entries;
}

/* This thread's scopes: the handle each one runs for (the last is current), and the current one's handle and key as
 * of the retire generation `seen` (a delete bumps it: every thread drops the chat at its next judgement, also one
 * whose scope began before the delete; the review of 84b94a1a65c, S1). */
static thread_local std::vector<int> scopes;
static thread_local int current_handle = 0;
static thread_local std::string current_key;
static thread_local uint64_t seen = 0;
static std::atomic<uint64_t> retire_generation{1};

static bool canonical_uuid(const std::string &text)
{
  if (text.size() != 36) {
    return false;
  }
  for (size_t i = 0; i < text.size(); i++) {
    const char c = text[i];
    if (i == 8 || i == 13 || i == 18 || i == 23) {
      if (c != '-') {
        return false;
      }
    }
    else if (!((c >= '0' && c <= '9') || (c >= 'a' && c <= 'f'))) {
      return false;
    }
  }
  return true;
}

int chat_handle(const std::string &chat_id)
{
  if (!canonical_uuid(chat_id)) {
    return 0; /* Never a path: no separator, no `..`, one spelling (str(uuid.UUID(...))). */
  }
  {
    std::shared_lock guard(chats_lock());
    const std::vector<Chat> &entries = chats();
    for (size_t i = 0; i < entries.size(); i++) {
      if (!entries[i].retired && entries[i].id == chat_id) {
        return int(i + 1);
      }
    }
  }
  std::unique_lock guard(chats_lock());
  std::vector<Chat> &entries = chats();
  int identity = int(entries.size() + 1);
  for (size_t i = 0; i < entries.size(); i++) {
    if (entries[i].id != chat_id) {
      continue;
    }
    if (!entries[i].retired) {
      return int(i + 1);
    }
    identity = entries[i].identity;
  }
  entries.push_back({chat_id, identity, false});
  return int(entries.size());
}

/** Requires `chats_lock`. */
static const Chat *live_chat(const int handle)
{
  const std::vector<Chat> &entries = chats();
  const size_t index = size_t(handle) - 1;
  return handle > 0 && index < entries.size() && !entries[index].retired ? &entries[index] : nullptr;
}

std::string chat_id_of(const int handle)
{
  std::shared_lock guard(chats_lock());
  const Chat *chat = live_chat(handle);
  return chat != nullptr ? chat->id : std::string();
}

int chat_identity_of(const int handle)
{
  if (handle <= 0) {
    return 0;
  }
  std::shared_lock guard(chats_lock());
  const Chat *chat = live_chat(handle);
  return chat != nullptr ? chat->identity : 0;
}

int chat_for_steered_write(const int steering, const int writing)
{
  return steering > 0 && steering == chat_identity_of(writing) ? writing : 0;
}

void chat_retire(const std::string &chat_id)
{
  std::unique_lock guard(chats_lock());
  for (Chat &chat : chats()) {
    if (chat.id == chat_id) {
      chat.retired = true;
    }
  }
  retire_generation.fetch_add(1, std::memory_order_seq_cst);
}

static void refresh_key();

static void refresh_if_retired()
{
  if (seen != retire_generation.load(std::memory_order_seq_cst)) {
    refresh_key();
  }
}

int run_chat()
{
  refresh_if_retired();
  return current_handle;
}

const std::string &run_chat_key()
{
  refresh_if_retired();
  return current_key;
}

std::string chat_key_of(const int handle)
{
  const std::string id = chat_id_of(handle);
  return id.empty() ? std::string() : key(id);
}

static void refresh_key()
{
  seen = retire_generation.load(std::memory_order_seq_cst); /* First: a retire meanwhile refreshes again. */
  const int top = scopes.empty() ? 0 : scopes.back();
  current_key = chat_key_of(top);
  current_handle = current_key.empty() ? 0 : top; /* A retired chat runs for none. */
}

void run_chat_enter(const int handle)
{
  scopes.push_back(chat_id_of(handle).empty() ? 0 : handle); /* An unknown handle runs for no chat. */
  refresh_key();
}

void run_chat_leave()
{
  finish_pending_writer_store();
  if (!scopes.empty()) {
    scopes.pop_back();
  }
  refresh_key();
}

int run_chat_for(const int captured, const bool already_confined)
{
  if (!already_confined) {
    return captured;
  }
  return captured == run_chat() ? captured : 0;
}

}  // namespace blender::angelo_guard
