/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The confinement's folder sets and their judgement (bpy_angelo_guard_confine_paths.hh): private, startup,
 * tool-output, chat-folder parents and trusted roots, families and private names below a chat's own folder. A path is
 * resolved first
 * (bpy_angelo_guard_confine_paths.cc); the deepest root that holds it decides. No Python and no GIL.
 */

#include <cctype>
#include <algorithm>
#include <mutex>
#include <optional>
#include <shared_mutex>
#include <string>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"

namespace blender::angelo_guard {

#ifdef _WIN32
static const char SEP = '\\';
#else
static const char SEP = '/';
#endif

/* One lock for every root set: adds are rare (start-up, a new connection or worker folder), checks are many. */
static std::shared_mutex &lock()
{
  static std::shared_mutex mutex;
  return mutex;
}

static bool inside(const std::string &path_key, const std::string &root)
{
  if (path_key == root) {
    return true;
  }
  const std::string prefix = (!root.empty() && (root.back() == SEP)) ? root : root + SEP;
  return path_key.compare(0, prefix.size(), prefix) == 0;
}

std::optional<std::string> Roots::add(const std::string &folder, const bool refusing)
{
  note_connected_root(folder); /* Not chosen by a script: noted only before the first region (remote.hh). */
  const RootLinksNoted noting; /* A link of the person's on the way to a share they use: noted too, before a region. */
  const std::optional<std::string> resolved = resolve(folder);
  if (!resolved) {
    if (const std::optional<std::string> spelled = refusing ? unconnected_remote_spelling(folder) : std::nullopt) {
      const std::string root = trimmed_key(*spelled); /* Held by its text: a key resolved onto it later matches. */
      std::unique_lock guard(lock());
      if (std::find(keys_.begin(), keys_.end(), root) == keys_.end()) {
        keys_.push_back(root);
      }
    }
    return std::nullopt;
  }
  const std::string root = trimmed_key(*resolved);
  const std::optional<Identity> id = folder_identity(*resolved);
  std::unique_lock guard(lock());
  if (std::find(keys_.begin(), keys_.end(), root) == keys_.end()) {
    keys_.push_back(root);
  }
  if (id && std::find(ids_.begin(), ids_.end(), *id) == ids_.end()) {
    ids_.push_back(*id);
  }
  return resolved;
}

bool Roots::hold_staging(const std::string &folder_key,
                         const std::optional<Identity> identity,
                         const bool adopt)
{
  std::unique_lock guard(lock());
  const auto found = std::find_if(staging_.begin(), staging_.end(), [&](const auto &entry) {
    return entry.first == folder_key;
  });
  if (adopt && identity) {
    if (found != staging_.end() && found->second && found->second != identity) {
      return false;
    }
    if (found == staging_.end()) {
      staging_.emplace_back(folder_key, identity);
    }
    else {
      found->second = identity;
    }
    return true;
  }
  if (found == staging_.end()) {
    if (!identity) {
      staging_.emplace_back(folder_key, identity);
      return true;
    }
    return false;
  }
  if (identity && !found->second) {
    found->second = identity;
    return true;
  }
  return false;
}

bool Roots::remove_staging(const std::string &folder_key, const std::optional<Identity> removed)
{
  std::unique_lock guard(lock());
  const auto found = std::find_if(staging_.begin(), staging_.end(), [&](const auto &entry) {
    return entry.first == folder_key;
  });
  if (found == staging_.end() || (found->second && found->second != removed)) {
    return false;
  }
  /* An unbound reservation has no aliases. A bound one and all its aliases retire together. */
  if (found->second) {
    std::erase_if(staging_, [&](const auto &entry) { return entry.second == removed; });
  }
  else {
    staging_.erase(found);
  }
  return true;
}

bool Roots::holds(const std::string &resolved, const std::vector<Identity> &chain) const
{
  const std::string path_key = key(resolved);
  std::shared_lock guard(lock());
  for (const std::string &root : keys_) {
    if (inside(path_key, root)) {
      return true;
    }
  }
  for (const Identity &id : chain) {
    if (std::find(ids_.begin(), ids_.end(), id) != ids_.end()) {
      return true;
    }
  }
  return std::any_of(staging_.begin(), staging_.end(), [&](const auto &entry) {
    return inside(path_key, entry.first) ||
           (entry.second && std::find(chain.begin(), chain.end(), *entry.second) != chain.end());
  });
}

bool Roots::above(const std::string &resolved) const
{
  const std::string path_key = trimmed_key(resolved);
  std::shared_lock guard(lock());
  for (const std::string &root : keys_) {
    if (inside(root, path_key)) {
      return true;
    }
  }
  return std::any_of(staging_.begin(), staging_.end(), [&](const auto &entry) {
    return inside(entry.first, path_key);
  });
}

std::optional<std::string> Roots::deepest(const std::string &resolved) const
{
  const std::string path_key = key(resolved);
  std::optional<std::string> best;
  std::shared_lock guard(lock());
  for (const std::string &root : keys_) {
    if (inside(path_key, root) && (!best || root.size() > best->size())) {
      best = root;
    }
  }
  return best;
}

std::optional<std::string> Roots::child_holding(const std::string &resolved, const std::string &name) const
{
  if (name.empty()) {
    return std::nullopt;
  }
  const std::string path_key = key(resolved);
  std::shared_lock guard(lock());
  for (const std::string &root : keys_) {
    std::string child = (!root.empty() && root.back() == SEP) ? root : root + SEP;
    child += name;
    if (inside(path_key, child)) {
      return child;
    }
  }
  return std::nullopt;
}

bool Roots::parent_of(const std::string &folder_key) const
{
  const size_t cut = folder_key.find_last_of(SEP);
  if (cut == std::string::npos || cut + 1 >= folder_key.size()) {
    return false;
  }
  const std::string parent = cut == 0 ? folder_key.substr(0, 1) : folder_key.substr(0, cut);
  std::shared_lock guard(lock());
  return std::find(keys_.begin(), keys_.end(), parent) != keys_.end();
}

bool Roots::inside_of(const std::string &resolved,
                      const std::string &outer,
                      const std::vector<Identity> &chain,
                      const std::vector<Identity> &outer_chain) const
{
  const std::string path_key = key(resolved);
  std::shared_lock guard(lock());
  for (const std::string &root : keys_) {
    if (inside(root, outer) && inside(path_key, root)) {
      return true;
    }
  }
  for (const Identity &id : chain) {
    if (std::find(outer_chain.begin(), outer_chain.end(), id) == outer_chain.end() &&
        std::find(ids_.begin(), ids_.end(), id) != ids_.end())
    {
      return true;
    }
  }
  return false;
}

void Names::add(const std::string &name)
{
  const std::string folded = key(name);
  std::unique_lock guard(lock());
  if (!folded.empty() && std::find(names_.begin(), names_.end(), folded) == names_.end()) {
    names_.push_back(folded);
  }
}

bool Names::has(const std::string &name) const
{
  const std::string folded = key(name);
  std::shared_lock guard(lock());
  return !folded.empty() && std::find(names_.begin(), names_.end(), folded) != names_.end();
}

bool Names::below(const std::string &resolved, const std::string &outer) const
{
  const std::string path_key = key(resolved);
  if (!inside(path_key, outer) || path_key.size() <= outer.size()) {
    return false;
  }
  std::shared_lock guard(lock());
  size_t start = outer.size();
  while (start < path_key.size()) {
    while (start < path_key.size() && path_key[start] == SEP) {
      start++;
    }
    size_t end = path_key.find(SEP, start);
    if (end == std::string::npos) {
      end = path_key.size();
    }
    if (end > start && std::find(names_.begin(), names_.end(), path_key.substr(start, end - start)) != names_.end())
    {
      return true;
    }
    start = end;
  }
  return false;
}

size_t Roots::size() const
{
  std::shared_lock guard(lock());
  return keys_.size() + staging_.size();
}

void Families::add(const std::string &parent, const std::string &prefix)
{
  note_connected_root(parent); /* As in `Roots::add`. */
  const RootLinksNoted noting;
  /* A family is private: on a share nobody connected, its parent is held by its text (`Roots::add`). */
  std::optional<std::string> resolved = resolve(parent);
  if (!resolved) {
    resolved = unconnected_remote_spelling(parent);
  }
  if (!resolved || prefix.empty()) {
    return;
  }
  const std::pair<std::string, std::string> pair(trimmed_key(*resolved), key(prefix));
  const std::optional<Identity> id = folder_identity(*resolved); /* A move carries the family wherever it goes. */
  std::unique_lock guard(lock());
  if (std::find(pairs_.begin(), pairs_.end(), pair) == pairs_.end()) {
    pairs_.push_back(pair);
  }
  if (id && std::find(ids_.begin(), ids_.end(), *id) == ids_.end()) {
    ids_.push_back(*id);
  }
}

bool Families::holds(const std::string &resolved) const
{
  const std::string path_key = key(resolved);
  std::shared_lock guard(lock());
  for (const auto &[parent, prefix] : pairs_) {
    const std::string start = (!parent.empty() && parent.back() == SEP) ? parent : parent + SEP;
    if (path_key.compare(0, start.size(), start) == 0 &&
        path_key.compare(start.size(), prefix.size(), prefix) == 0)
    {
      return true;
    }
  }
  return false;
}

bool Families::parent_within(const std::string &resolved) const
{
  const std::string path_key = trimmed_key(resolved);
  std::shared_lock guard(lock());
  for (const auto &pair : pairs_) {
    if (inside(pair.first, path_key)) {
      return true;
    }
  }
  return false;
}

bool Families::parent_identity(const Identity &id) const
{
  std::shared_lock guard(lock());
  return std::find(ids_.begin(), ids_.end(), id) != ids_.end();
}

/** The identities of the folders strictly above `folder` (its own left out). */
static std::vector<Identity> folders_above(const std::string &folder)
{
  std::vector<Identity> chain = ancestors(folder);
  const std::optional<Identity> own = folder_identity(folder);
  if (own && !chain.empty() && chain.front() == *own) {
    chain.erase(chain.begin());
  }
  return chain;
}

thread_local bool judged_unrecorded = false;
thread_local bool resolve_reached_network = false; /* paths.hh */
thread_local bool judged_unreadable = false;       /* paths.hh */

Refusal Folders::judge(const std::string &path, bool write, int dir_fd, bool link_target, Change change) const
{
  judged_unrecorded = false;
  judged_unreadable = false;
  network_refusal_begin(path);
  if (names_a_remote_file(path)) {
    return Refusal::Network; /* By its text, before anything resolves (and so connects to) it. */
  }
  if (write && (change == Change::Moved || change == Change::Linked || change == Change::Metadata)) {
    links_changed(); /* What may move, appear or go: no thread trusts a folder it found plain before (M5). */
  }
  std::optional<std::string> resolved;
  const bool replaces = write && (change == Change::Moved || change == Change::Linked);
  const Refusal held = place(
      path, write, dir_fd, link_target, run_chat_key(), resolved, &judged_unreadable, true, replaces);
  if (held != Refusal::None) {
    return held;
  }
  if (write && !changes_note(trimmed_key(*resolved), change, [this](const std::string &folder) {
        return compactable(folder);
      }))
  { /* Code read from here later is the agent's (agent_made). */
    judged_unrecorded = true; /* `refuse` says why (bpy_angelo_guard_confine.cc). */
    return Refusal::Private;
  }
  return Refusal::None;
}

Refusal Folders::steered(const std::string &path, const int chat) const
{
  if (names_a_remote_file(path)) {
    return Refusal::Network;
  }
  std::optional<std::string> resolved;
  return place(path, true, -1, false, chat_key_of(chat), resolved, nullptr, false, false);
}

bool Folders::in_chat_folders(const std::string &path) const
{
  const std::optional<std::string> resolved = resolve(path, -1);
  return !resolved || chat_parents.holds(*resolved, ancestors(*resolved));
}

Refusal Folders::place(const std::string &path,
                       const bool write,
                       const int dir_fd,
                       const bool link_target,
                       const std::string &chat_key,
                       std::optional<std::string> &resolved,
                       bool *unreadable,
                       const bool by_code,
                       const bool replaces) const
{
#ifdef _WIN32
  /* A link on the way (a symbolic link, junction or mount point, the 8.3 name of one, a chain) whose target is a
   * share nobody connected: resolving the path would follow it, and connect. Walked without following anything
   * (bpy_angelo_guard_confine_links.hh); what can't be told is refused. With Strict script protection only
   * (`strict_lookups`): its cost is measurable against Angelo's own speed (Ruling 17). */
  if (std::wstring wide; strict_lookups() && utf8_to_wide(path, wide)) {
    switch (links_walk(wide, true)) {
      case links::Verdict::Network:
        return Refusal::Network;
      case links::Verdict::Unreadable:
        if (unreadable != nullptr) {
          *unreadable = true;
        }
        return Refusal::Private; /* Fail closed: where it leads can't be told. */
      case links::Verdict::Safe:
        break;
    }
  }
#endif
  resolved = resolve(path, dir_fd);
  if (!resolved) {
    /* Fail closed: what cannot be resolved is not opened while confined (through a link into /net: the network). */
    return resolve_reached_network ? Refusal::Network : Refusal::Private;
  }
  const std::vector<Identity> chain = ancestors(*resolved);
  /* The folder of the chat this region runs for is open here, and only here: every other chat's folder is still
   * inside the private folder that holds them all. No folder is open to every region. */
  std::optional<std::string> open = chat_parents.child_holding(*resolved, chat_key);
  if (open && by_code && !frames_belong(run_chat())) {
    open.reset(); /* Code of another chat (or of none) on the stack: this chat's folder is not open to it (MUST-1). */
  }
  if (open && replaces && key(*resolved) == *open) {
    /* Nothing a script moves or links takes the folder's own name (a link there would lead Angelo's own later writes
     * elsewhere: the break-it of 20b6e6f205f, NIT-8). Making it, emptying it, even removing it stays the chat's own
     * (Angelo makes it again); a writer ensuring its parent exists makes it (mkdir), never replaces it. */
    return Refusal::Private;
  }
  if (open) {
    /* Inside its chat's own folder (it lies in a private one): private only below it. */
    if (families.holds(*resolved) || open_private_names.below(*resolved, *open) ||
        private_roots.inside_of(*resolved, *open, chain, folders_above(*open)))
    {
      return Refusal::Private;
    }
  }
  else if (private_roots.holds(*resolved, chain) || families.holds(*resolved)) {
    return Refusal::Private;
  }
  if (link_target &&
      (private_roots.above(*resolved) || startup_roots.above(*resolved) || tool_roots.above(*resolved)))
  {
    return Refusal::Private;
  }
  if ((write || link_target) && startup_roots.holds(*resolved, chain)) {
    return Refusal::Startup;
  }
  if ((write || link_target) && tool_roots.holds(*resolved, chain)) {
    return Refusal::ToolOutput;
  }
  return Refusal::None;
}

bool Folders::trusted(const std::string &path) const
{
  if (path.rfind("<frozen ", 0) == 0) {
    return true;
  }
  if (path.empty() || path[0] == '<') {
    return false;
  }
  const std::optional<std::string> resolved = resolve(path);
  return resolved && trusted_roots.holds(*resolved, {});
}

Folders &folders()
{
  static Folders instance;
  return instance;
}

}  // namespace blender::angelo_guard
