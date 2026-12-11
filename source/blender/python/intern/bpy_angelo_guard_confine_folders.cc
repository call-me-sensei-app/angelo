/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The confinement's folder sets and their judgement (bpy_angelo_guard_confine_paths.hh): private, startup,
 * tool-output, chat-folder parents and trusted roots, families and private names below a chat's own folder. A path is
 * resolved first
 * (bpy_angelo_guard_confine_paths.cc); the deepest root that holds it decides. No Python and no GIL.
 */

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <functional>
#include <mutex>
#include <optional>
#include <set>
#include <shared_mutex>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_root_keys.hh"
#include "bpy_angelo_guard_confine_startup.hh"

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

static bool inside(const std::string_view path_key, const std::string_view root)
{
  return root_keys::inside(path_key, root, SEP);
}

std::optional<std::string> Roots::add(const std::string &folder, const bool refusing)
{
  if (startup_ != Startup::None) {
    StartupRegistration().add(*this, folder, refusing);
    return resolve(folder);
  }
  note_connected_root(folder); /* Not chosen by a script: noted only before the first region (remote.hh). */
  const RootLinksNoted noting;
  const std::optional<std::string> resolved = resolve(folder);
  if (!resolved) {
    if (const std::optional<std::string> spelled = refusing ? unconnected_remote_spelling(folder) : std::nullopt) {
      std::unique_lock guard(lock());
      keys_.insert(trimmed_key(*spelled)); /* Held by its text: a key resolved onto it later matches. */
    }
    return std::nullopt;
  }
  const auto directory = folder_identity(*resolved);
  hold_path(*resolved, {}, directory, directory ? std::nullopt : entry_identity(*resolved));
  return resolved;
}

void Roots::hold_path(const std::string &resolved,
                      const std::string &spelling,
                      const std::optional<Identity> directory,
                      const std::optional<Identity> file)
{
  std::unique_lock guard(lock());
  auto &names = file && startup_ != Startup::None ? entries_ : keys_;
  names.insert(trimmed_key(resolved));
  if (!spelling.empty()) {
    names.insert(trimmed_key(spelling));
  }
  if (directory) {
    ids_.insert(*directory);
  }
  if (file) {
    file_origins_[*file].insert(resolved);
  }
}

void Roots::hold_entry(const std::string &path)
{
  std::unique_lock guard(lock());
  entries_.insert(trimmed_key(path));
}

void Roots::hold_loader_entries(const std::string &folder,
                                const std::string &spelling,
                                const Identity directory,
                                const std::set<std::string, std::less<>> &names)
{
  std::unique_lock guard(lock());
  auto &resolved = loader_folders_[trimmed_key(folder)];
  auto &identity = loader_folder_ids_[directory];
  for (const auto &name : names) {
    const auto leaf = key(name);
    resolved.insert(leaf);
    identity.insert(leaf);
    if (!spelling.empty()) {
      loader_folders_[trimmed_key(spelling)].insert(leaf);
    }
  }
}

void Roots::note_file_identity(const std::string &path, const Identity identity)
{
  std::unique_lock guard(lock());
  file_origins_[identity].insert(path);
}

void Roots::merge_startup(const Roots &other)
{
  std::unique_lock guard(lock());
  std::unique_lock commands(commands_mutex_);
  std::shared_lock other_commands(other.commands_mutex_);
  const auto merge = [](auto &dest, const auto &src) { dest.insert(src.begin(), src.end()); };
  merge(keys_, other.keys_);
  merge(entries_, other.entries_);
  for (const auto &[folder, selectors] : other.loader_folders_) {
    merge(loader_folders_[folder], selectors);
  }
  for (const auto &[identity, selectors] : other.loader_folder_ids_) {
    merge(loader_folder_ids_[identity], selectors);
  }
  merge(ids_, other.ids_);
  for (const auto &[folder, extensions] : other.command_folders_) {
    merge(command_folders_[folder], extensions);
  }
  for (const auto &[identity, extensions] : other.command_folder_ids_) {
    merge(command_folder_ids_[identity], extensions);
  }
  merge(command_extensions_, other.command_extensions_);
  merge(command_backings_, other.command_backings_);
  for (const auto &[identity, origins] : other.file_origins_) {
    merge(file_origins_[identity], origins);
  }
  for (const auto &[identity, origins] : other.command_origins_) {
    merge(command_origins_[identity], origins);
  }
  startup_generation_.fetch_add(1, std::memory_order_release);
}

void Roots::swap_startup(Roots &other)
{
  std::unique_lock guard(lock());
  std::unique_lock commands(commands_mutex_);
  std::unique_lock other_commands(other.commands_mutex_);
  keys_.swap(other.keys_);
  entries_.swap(other.entries_);
  loader_folders_.swap(other.loader_folders_);
  loader_folder_ids_.swap(other.loader_folder_ids_);
  ids_.swap(other.ids_);
  file_origins_.swap(other.file_origins_);
  command_folders_.swap(other.command_folders_);
  command_folder_ids_.swap(other.command_folder_ids_);
  command_extensions_.swap(other.command_extensions_);
  command_backings_.swap(other.command_backings_);
  command_origins_.swap(other.command_origins_);
  startup_generation_.fetch_add(1, std::memory_order_release);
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

bool Roots::holds(const std::string &resolved,
                  const std::vector<Identity> &chain,
                  const std::optional<Identity> &file,
                  const bool at_entry,
                  const std::optional<Identity> &parent_id) const
{
  const std::string path_key = key(resolved);
  std::vector<std::string> origins;
  {
    std::shared_lock guard(lock());
    if ((at_entry && entries_.contains(path_key)) ||
        (!keys_.empty() && root_keys::deepest(keys_, path_key, SEP)) ||
        (!ids_.empty() && std::any_of(chain.begin(), chain.end(), [&](const Identity &id) { return ids_.contains(id); })))
    {
      return true;
    }
    if (at_entry && !loader_folders_.empty()) {
      const std::string_view path = path_key;
      const auto parent = git_config::parent(path);
      const auto name = startup_leaf_key(path);
      const auto found = loader_folders_.find(parent);
      const auto origin = parent_id ? loader_folder_ids_.find(*parent_id) : loader_folder_ids_.end();
      if ((found != loader_folders_.end() && found->second.contains(name)) ||
          (origin != loader_folder_ids_.end() && origin->second.contains(name))) {
        return true;
      }
    }
    if (std::any_of(staging_.begin(), staging_.end(), [&](const auto &entry) {
          return inside(path_key, entry.first) ||
                 (entry.second && std::find(chain.begin(), chain.end(), *entry.second) != chain.end());
        }))
    {
      return true;
    }
    if (file) {
      if (const auto found = file_origins_.find(*file); found != file_origins_.end()) {
        origins.assign(found->second.begin(), found->second.end());
      }
    }
  }
  /* Named paths stay held. Only an identity hit checks its origin, outside the lock: the person
   * may have replaced the protected file and the filesystem may have reused its old identity. */
  return std::any_of(origins.begin(), origins.end(), [&](const std::string &origin) {
    const auto current = resolve(origin, -1, nullptr, true);
    return current && entry_identity(*current) == file;
  });
}

bool Roots::above(const std::string &resolved) const
{
  const std::string path_key = trimmed_key(resolved);
  std::shared_lock guard(lock());
  const std::string prefix = !path_key.empty() && path_key.back() == SEP ? path_key : path_key + SEP;
  const auto carries_loader = [&] {
    if (loader_folders_.empty()) {
      return false;
    }
    const auto next = loader_folders_.lower_bound(prefix);
    return loader_folders_.contains(path_key) || (next != loader_folders_.end() && next->first.starts_with(prefix));
  };
  if (root_keys::above(keys_, path_key, prefix) || root_keys::above(entries_, path_key, prefix) ||
      carries_loader() || commands_above(path_key, prefix))
  {
    return true;
  }
  return std::any_of(staging_.begin(), staging_.end(), [&](const auto &entry) {
    return inside(entry.first, path_key);
  });
}

std::optional<std::string> Roots::deepest(const std::string &resolved) const
{
  const std::string path_key = key(resolved);
  std::shared_lock guard(lock());
  const auto found = keys_.empty() ? std::nullopt : root_keys::deepest(keys_, path_key, SEP);
  return found ? std::optional<std::string>(std::in_place, *found) : std::nullopt;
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
  if (const auto root = root_keys::deepest(keys_, path_key, SEP); root && inside(*root, outer)) {
    return true;
  }
  for (const Identity &id : chain) {
    if (std::find(outer_chain.begin(), outer_chain.end(), id) == outer_chain.end() &&
        ids_.contains(id))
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
  return keys_.size() + entries_.size() + staging_.size();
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

Folders &folders()
{
  static Folders instance(true);
  return instance;
}

}  // namespace blender::angelo_guard
