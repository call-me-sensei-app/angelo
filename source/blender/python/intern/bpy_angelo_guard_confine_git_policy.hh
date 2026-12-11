/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <functional>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <vector>

#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_root_keys.hh"

namespace blender::angelo_guard {

struct GitStartupSettings {
  std::vector<std::string> configs;
  std::string home;
  std::string home_spelling;
  root_keys::Names work_folders;
  root_keys::Names active_roots;
  bool operator==(const GitStartupSettings &) const = default;
};

/** The declarations last read successfully from each input. Keep them across parsed-policy eviction
 * so a temporarily unreadable input can retain its own previously known targets. */
struct GitConfigHistory {
  std::map<std::string, std::vector<git_config::PathDirective>, std::less<>> configs;
  std::map<std::string, std::string, std::less<>> selectors;
  std::map<std::string, PathInfo, std::less<>> readable_inputs;
};

struct GitPathObservation {
  PathInfo info{EntryKind::Unreadable};
  std::string resolved;
  std::string spelling;
  std::vector<std::string> links;
  bool operator==(const GitPathObservation &) const = default;
};

struct GitDependency {
  std::string path;
  bool known_parent;
  GitPathObservation observation;
  bool watch_self;
  bool operator==(const GitDependency &) const = default;
};

struct GitStartupPolicy {
  root_keys::Names trees;
  std::set<Identity> tree_ids;
  root_keys::Names entries;
  std::map<std::string, std::set<Identity>, std::less<>> hook_parents;
  std::map<Identity, root_keys::Names> file_origins;
  std::vector<GitDependency> dependencies;
  std::vector<git_config::PathDirective> relative;
  GitConfigHistory history;
  root_keys::Names unreadable;
  bool limited = false;
  std::shared_ptr<const GitStartupPolicy> last_complete;

  bool current() const;
  bool exports_outside(std::string_view worktree) const;
  void retain_after_limit(const GitStartupPolicy &previous);
  void drop_local_targets(std::string_view worktree);
};

GitPathObservation observe_git_input(const GitDependency &dependency);
std::optional<std::string> resolve_git_path(const std::string &path, ResolveTrace *trace = nullptr);
EntryKind git_marker(std::string_view directory);

/** Global configs are read once. Only their relative program paths depend on a consuming worktree. */
GitStartupPolicy read_git_policy(const GitStartupSettings &settings,
                                 const GitConfigHistory &previous,
                                 const GitRepository *repository = nullptr,
                                 const GitStartupPolicy *global = nullptr,
                                 bool reuse_inputs = false);

}  // namespace blender::angelo_guard
