/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstdint>
#include <functional>
#include <map>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_git_policy.hh"
#include "bpy_angelo_guard_confine_git_watch.hh"

namespace blender::angelo_guard {

/** Reverse index from watched directory entries or inodes to published owners. */
class GitInputIndex {
 public:
  struct Updates {
    std::map<std::string, bool, std::less<>> owners; /* True if the input itself changed. */
    bool lost = false;
  };

  void subscribe(const std::string &owner, const GitStartupPolicy &policy);
  void remove(const std::string &owner);
  Updates take();
  void reset();

 private:
  using Subscription = std::pair<std::string, std::string>;
  struct Node {
    uint64_t watch;
    std::map<std::string, root_keys::Names, std::less<>> children;
  };

  bool add(const std::string &path, bool directory, const std::string &child, const std::string &owner);
  bool add_path(const std::string &path, bool watch_self, const std::string &owner);

  GitWatch watch_;
  std::map<std::string, Node, std::less<>> nodes_;
  std::map<uint64_t, root_keys::Names> by_watch_;
  std::map<std::string, std::set<Subscription>, std::less<>> subscriptions_;
  root_keys::Names unobserved_;
};

/** Published name, subtree and identity checks. An ordinary miss never visits the owner policies. */
class GitTargetIndex {
 public:
  void add(const std::string &owner, const GitStartupPolicy &policy);
  void remove(const std::string &owner, const GitStartupPolicy &policy);
  bool holds(std::string_view resolved,
             const ResolveTrace &trace,
             const std::vector<Identity> &chain,
             const std::optional<Identity> &file,
             bool whole,
             bool moving_from) const;

 private:
  using Names = std::map<std::string, root_keys::Names, std::less<>>;
  Names trees_;
  std::map<Identity, root_keys::Names> tree_owners_;
  Names entries_;
  std::map<Identity, Names> entries_by_parent_;
  std::map<Identity, Names> origins_;
};

}  // namespace blender::angelo_guard
