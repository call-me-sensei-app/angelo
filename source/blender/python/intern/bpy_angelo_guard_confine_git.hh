/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstdint>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_paths.hh"

#ifndef _WIN32
struct stat;
#endif

namespace blender::angelo_guard {

struct PathStamp {
  Identity identity;
  uint64_t modified;
  uint64_t size;
  bool operator==(const PathStamp &) const = default;
};

enum class EntryKind { Missing, Directory, File, Link, Other, Unreadable };

struct PathInfo {
  EntryKind kind;
  PathStamp stamp{};
  bool multiply_linked = false;
  bool executable = false; /* POSIX execute bits. Windows looks at the command's spelling. */
  uint64_t changed = 0; /* A metadata change can restore read permission without changing the mtime. */
  bool offline = false; /* A Windows file whose data needs recalling from another storage tier. */
  bool hidden = false;  /* Windows hidden or system attribute. Dot components are checked by name. */
  bool operator==(const PathInfo &) const = default;
};

/* Use the same metadata query that supplies the confinement's identities. Paths passed here have already had
 * their parents checked. `follow_last == false` can inspect a repository marker without following it. */
PathInfo path_info(const std::string &path, bool follow_last, bool inspect_changes = false);
#ifdef _WIN32
PathInfo path_info_from_handle(void *handle, bool follow_last, bool inspect_changes = false);
#else
PathInfo path_info_from_stat(const struct stat &info);
#endif

struct GitRepository {
  std::string worktree;
  EntryKind marker;
};

/** Collect repository markers from directory metadata the write judge already obtained. */
struct GitAncestors {
  std::vector<GitRepository> repositories;
  void observe(std::string_view directory, const PathStamp &stamp);
};

/** Observed directory membership of the document and verified attachments. */
struct GitInventory {
  std::vector<std::string> roots;
  std::vector<std::pair<std::string, std::string>> linked_roots;
  std::vector<std::pair<std::string, PathInfo>> directories;
  std::vector<std::string> repositories;
  bool readable = true;
  bool current(const std::vector<std::string> &paths) const;
};
GitInventory git_inventory(const std::vector<std::string> &roots);

}  // namespace blender::angelo_guard
