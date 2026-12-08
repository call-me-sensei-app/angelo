/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * The authority's ledger: the standing consents and approvals
 * (`bpy_angelo_guard_authority_core.hh`). Split from the core (500-line rule) in 2.2.0.
 */

#include <algorithm>
#include <utility>

#include "bpy_angelo_guard_authority_core.hh"

namespace blender::angelo_guard {

static constexpr size_t MAX_VALUE_TEXT = 4096;

/** Longest text value the ledger keeps (a policy's list, a digest, a client name). */

bool Authority::define(const std::string &name, const Value &narrow)
{
  if (name.size() > MAX_TEXT) {
    return false;
  }
  std::lock_guard lock(mutex_);
  return ledger_.emplace(name, Namespace{narrow, {}}).second;
}

std::optional<Value> Authority::get(const std::string &name, const std::string &key) const
{
  std::lock_guard lock(mutex_);
  const auto ns = ledger_.find(name);
  if (ns == ledger_.end()) {
    return std::nullopt;
  }
  const auto value = ns->second.values.find(key);
  if (value == ns->second.values.end()) {
    return std::nullopt;
  }
  return value->second;
}

std::vector<std::pair<std::string, Value>> Authority::items(const std::string &name) const
{
  std::lock_guard lock(mutex_);
  std::vector<std::pair<std::string, Value>> result;
  const auto ns = ledger_.find(name);
  if (ns != ledger_.end()) {
    result.assign(ns->second.values.begin(), ns->second.values.end());
  }
  return result;
}

SetResult Authority::set(const std::string &name,
                         const std::string &key,
                         const Value &value,
                         const bool granting)
{
  const std::string *text = std::get_if<std::string>(&value);
  if (key.size() > MAX_TEXT || (text != nullptr && text->size() > MAX_VALUE_TEXT)) {
    return SetResult::Full;
  }
  std::lock_guard lock(mutex_);
  const auto ns = ledger_.find(name);
  if (ns == ledger_.end()) {
    return SetResult::UnknownNamespace;
  }
  auto &values = ns->second.values;
  const auto existing = values.find(key);
  if (existing != values.end() && existing->second == value) {
    return SetResult::Unchanged;
  }
  if (!(value == ns->second.narrow) && !granting) {
    return SetResult::Refused;
  }
  if (existing == values.end()) {
    if (ledger_keys_ >= MAX_LEDGER_KEYS) {
      return SetResult::Full;
    }
    ledger_keys_++;
    values.emplace(key, value);
  }
  else {
    existing->second = value;
  }
  return SetResult::Set;
}

bool Authority::remove(const std::string &name, const std::string &key)
{
  std::lock_guard lock(mutex_);
  const auto ns = ledger_.find(name);
  if (ns == ledger_.end() || ns->second.values.erase(key) == 0) {
    return false;
  }
  ledger_keys_--;
  return true;
}

void Authority::define_standard()
{
  define(APPROVED_SCRIPTS, Value());
  define(TRUSTED_CHATS, Value(false));
  define(ALWAYS_ALLOW, Value(false));
  define(CHAT_CLIENTS, Value());
  define(APPROVED_CALLS, Value());
  define(APPROVAL_MODES,
         Value(std::string("ASK"))); /* Ask narrows; Auto is set only in a scope. */
  define(REVIEWED_SCRIPTS, Value(false));
  define(CONTEXT_FOLDERS, Value());
  define(RULE_DECISIONS, Value(false));
  define(GLOBAL_RULES, Value());
}

bool Authority::admits(const std::string &call_id, const std::string &digest)
{
  if (digest.empty() || call_id.empty()) {
    return false;
  }
  std::lock_guard lock(mutex_);
  const auto space = [&](const char *name) -> std::map<std::string, Value> * {
    const auto ns = ledger_.find(name);
    return ns == ledger_.end() ? nullptr : &ns->second.values;
  };
  if (auto *approved = space(APPROVED_SCRIPTS)) {
    const auto found = approved->find(call_id);
    if (found != approved->end() && found->second == Value(digest)) {
      approved->erase(found); /* That exact text, once. */
      ledger_keys_--;
      return true;
    }
  }
  return false;
}

}  // namespace blender::angelo_guard
