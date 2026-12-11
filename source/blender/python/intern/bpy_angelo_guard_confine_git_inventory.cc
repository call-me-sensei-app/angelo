/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Find nested worktrees under the current document and attached folders at registration. */

#include <algorithm>
#include <cstddef>
#include <deque>
#include <filesystem>
#include <set>
#include <string>
#include <system_error>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_policy.hh"

namespace blender::angelo_guard {

bool GitInventory::current(const std::vector<std::string> &paths) const
{
  return readable && roots == paths &&
         std::all_of(linked_roots.begin(), linked_roots.end(), [](const auto &root) {
           return resolve_git_path(root.first) == root.second;
         }) &&
         std::all_of(directories.begin(), directories.end(), [](const auto &directory) {
           return path_info(directory.first, false, true) == directory.second;
         });
}

GitInventory git_inventory(const std::vector<std::string> &roots)
{
  namespace fs = std::filesystem;
  struct Folder {
    std::string path;
    Identity identity;
    unsigned depth;
  };
  constexpr size_t entry_limit = 4096;
  constexpr unsigned depth_limit = 12;
  GitInventory inventory;
  inventory.roots = roots;
  std::deque<Folder> pending;
  for (const auto &path : roots) {
    if (const auto resolved = resolve_git_path(path)) {
      const PathInfo info = path_info(*resolved, false);
      if (info.kind == EntryKind::Directory && !info.offline) {
        pending.push_back({*resolved, info.stamp.identity, 0});
        if (*resolved != path) {
          inventory.linked_roots.emplace_back(path, *resolved);
        }
        continue;
      }
    }
    inventory.readable = false;
  }
  std::set<Identity> visited;
  size_t entries = 0;
  while (!pending.empty()) {
    const Folder folder = std::move(pending.front());
    pending.pop_front();
    if (!visited.insert(folder.identity).second) {
      continue;
    }
    const auto path = resolve_git_path(folder.path);
    if (!path || *path != folder.path) {
      inventory.readable = false;
      continue; /* The directory changed or became a link since it was queued. */
    }
    const PathInfo current = path_info(*path, false, true);
    if (current.kind != EntryKind::Directory || current.offline || current.stamp.identity != folder.identity) {
      inventory.readable = false;
      continue;
    }
    inventory.directories.emplace_back(*path, current);
    const EntryKind marker = git_marker(*path);
    if (marker == EntryKind::File || marker == EntryKind::Directory || marker == EntryKind::Link) {
      inventory.repositories.push_back(*path);
    }
    if (folder.depth == depth_limit || entries >= entry_limit) {
      continue;
    }
#ifdef _WIN32
    std::wstring wide;
    if (!lookup_may_touch(*path) || !utf8_to_wide(*path, wide)) {
      continue;
    }
    const fs::path native(wide);
#else
    const fs::path native(*path);
#endif
    std::error_code error;
    for (fs::directory_iterator entry(native, error), end;
         !error && entry != end && entries < entry_limit;
         entry.increment(error))
    {
      entries++;
      if (entry->path().filename() == ".git") {
        continue;
      }
      const auto utf8 = entry->path().u8string();
      std::string name(utf8.begin(), utf8.end());
      const PathInfo info = path_info(name, false);
      if (info.kind == EntryKind::Directory && !info.offline && info.stamp.identity.first == folder.identity.first) {
        pending.push_back({std::move(name), info.stamp.identity, folder.depth + 1});
      }
    }
    inventory.readable &= !error;
  }
  return inventory;
}

}  // namespace blender::angelo_guard
