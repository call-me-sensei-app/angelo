/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Direct command entries in PATH directories shared with ordinary work files. */

#include <cstddef>
#include <functional>
#include <mutex>
#include <optional>
#include <set>
#include <shared_mutex>
#include <string>
#include <string_view>
#include <vector>

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_root_keys.hh"
#include "bpy_angelo_guard_confine_startup.hh"

namespace blender::angelo_guard {
namespace {

bool command_suffix(const std::string_view name,
                    const std::set<std::string, std::less<>> &extensions)
{
#ifdef _WIN32
  const size_t dot = name.rfind('.');
  if (dot == std::string_view::npos) {
    return false;
  }
  const auto suffix = name.substr(dot);
  return windows_command_suffix(suffix) || extensions.contains(suffix);
#else
  (void)name;
  (void)extensions;
  return true;
#endif
}

bool can_change_command(const PathInfo &info, const Change change, const WriteIntent intent)
{
#ifdef _WIN32
  (void)change;
  return info.kind != EntryKind::Directory && info.kind != EntryKind::Other &&
         !(info.kind == EntryKind::Missing && intent == WriteIntent::Directory);
#else
  if (info.kind == EntryKind::Link || info.kind == EntryKind::Unreadable ||
      (info.kind == EntryKind::File && info.executable))
  {
    return true;
  }
  if (info.kind == EntryKind::Directory || info.kind == EntryKind::Other) {
    return false;
  }
  if (intent == WriteIntent::Executable || change == Change::Linked) {
    return true;
  }
  if (intent == WriteIntent::NonExecutable || intent == WriteIntent::Directory ||
      intent == WriteIntent::Remove || intent == WriteIntent::RemoveTree ||
      (intent == WriteIntent::UnchangedMode && info.kind == EntryKind::File))
  {
    return false;
  }
  return info.kind == EntryKind::Missing || change == Change::Metadata || change == Change::Moved;
#endif
}

}  // namespace

void Roots::hold_commands(const std::string &folder,
                           const std::string &spelling,
                           const std::optional<Identity> &directory,
                           const std::set<std::string, std::less<>> &extensions)
{
  std::unique_lock lock(commands_mutex_);
  const auto add_extensions = [&](auto &names) { names.insert(extensions.begin(), extensions.end()); };
  add_extensions(command_folders_[key(move_source_spelling(folder))]);
  if (directory) {
    add_extensions(command_folder_ids_[*directory]);
  }
  if (!spelling.empty()) {
    add_extensions(command_folders_[key(move_source_spelling(spelling))]);
  }
  add_extensions(command_extensions_);
}

bool Roots::command_name(const std::string_view name) const
{
  std::shared_lock lock(commands_mutex_);
  return command_suffix(key(std::string(name)), command_extensions_);
}

void Roots::note_command_backing(const std::string &path, const std::optional<Identity> &file)
{
  std::unique_lock lock(commands_mutex_);
  command_backings_.insert(key(path));
  if (file) {
    command_origins_[*file].insert(path);
  }
}

void Roots::note_command_origin(const std::string &path, const Identity file)
{
  std::unique_lock lock(commands_mutex_);
  command_origins_[file].insert(path);
}

bool Roots::commands_above(const std::string_view folder, const std::string_view prefix) const
{
  if (startup_ != Startup::System) {
    return false;
  }
  std::shared_lock lock(commands_mutex_);
  const auto child = command_folders_.lower_bound(prefix);
  return command_folders_.contains(folder) ||
         (child != command_folders_.end() && child->first.starts_with(prefix)) ||
         root_keys::above(command_backings_, folder, prefix);
}

bool Roots::holds_command(const std::string &resolved,
                           const std::optional<Identity> &parent,
                           const std::optional<Identity> &file,
                           const Change change,
                           const WriteIntent intent,
                           const PathInfo *opened_entry) const
{
  bool selected;
  std::vector<std::string> origins;
  {
    std::shared_lock lock(commands_mutex_);
    if (command_folders_.empty()) {
      return false;
    }
    const std::string name = key(move_source_spelling(resolved));
    const auto folder = git_config::parent(name);
    const auto named = command_folders_.find(folder);
    const auto verified = parent ? command_folder_ids_.find(*parent) : command_folder_ids_.end();
    selected = command_backings_.contains(name) ||
               (verified != command_folder_ids_.end() && command_suffix(name, verified->second)) ||
               (named != command_folders_.end() && command_suffix(name, named->second));
    if (!selected && file) {
      if (const auto found = command_origins_.find(*file); found != command_origins_.end()) {
        origins.assign(found->second.begin(), found->second.end());
      }
    }
  }
  if (selected) {
    return can_change_command(opened_entry ? *opened_entry : path_info(resolved, false), change, intent);
  }
  for (const std::string &origin : origins) {
    if (const auto current = resolve(origin, -1, nullptr, true)) {
      const PathInfo info = path_info(*current, false);
      if (info.kind == EntryKind::File && info.stamp.identity == file && can_change_command(info, change, intent)) {
        return true;
      }
    }
  }
  return false;
}

bool Roots::holds_startup(const std::string &resolved,
                          const std::vector<Identity> &chain,
                          const std::optional<Identity> &file,
                          const std::optional<Identity> &parent,
                          const bool at_entry,
                          const bool whole,
                          const Change change,
                          const WriteIntent intent,
                          const PathInfo *opened_entry) const
{
  return holds(resolved, chain, file, at_entry, parent) ||
         (at_entry && holds_command(resolved, parent, file, change, intent, opened_entry)) ||
         (whole && above(resolved));
}

}  // namespace blender::angelo_guard

