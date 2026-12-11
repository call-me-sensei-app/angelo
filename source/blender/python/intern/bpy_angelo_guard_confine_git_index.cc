/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Git policy publication and dependency tracking. */

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <string_view>
#include <tuple>
#include <utility>
#include <vector>

#ifndef _WIN32
#  include <limits.h>
#endif

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_git_index.hh"
#include "bpy_angelo_guard_confine_git_policy.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_startup.hh"

namespace blender::angelo_guard {

using git_config::join;
using git_config::parent;
using git_config::separator;

EntryKind git_marker(const std::string_view directory)
{
  const std::string marker = join(directory, ".git");
  return names_a_remote_file(marker) ? EntryKind::Missing : path_info(marker, false).kind;
}

std::optional<std::string> resolve_git_path(const std::string &path, ResolveTrace *trace)
{
#ifdef _WIN32
  constexpr size_t path_bytes = 4 * 32767; /* Win32's UTF-16 length limit, before UTF-8 decoding. */
#else
  constexpr size_t path_bytes = PATH_MAX;
#endif
  if (path.empty() || path.size() >= path_bytes || names_a_remote_file(path)) {
    return std::nullopt;
  }
  const bool reached_network = resolve_reached_network;
  const bool unreadable = judged_unreadable;
  auto resolved = resolve(path, -1, trace, true);
  resolve_reached_network = reached_network;
  judged_unreadable = unreadable;
  return resolved && !names_a_remote_file(*resolved) ? std::move(resolved) : std::nullopt;
}

bool GitInputIndex::add(const std::string &path,
                         const bool directory,
                         const std::string &child,
                         const std::string &owner)
{
  /* Bound native descriptors and notification buffers independently of the number of owners. */
  constexpr size_t max_watches = 4096;
  const std::string name = key(path);
  auto node = nodes_.find(name);
  if (node == nodes_.end()) {
    const auto watch = nodes_.size() < max_watches ? watch_.add(path, directory) : std::nullopt;
    if (!watch) {
      return false;
    }
    node = nodes_.emplace(name, Node{*watch, {}}).first;
    by_watch_[*watch].insert(name);
  }
  node->second.children[child].insert(owner);
  subscriptions_[owner].emplace(name, child);
  return true;
}

bool GitInputIndex::add_path(const std::string &path, const bool watch_self, const std::string &owner)
{
  if (path.empty()) {
    return false;
  }
  bool complete = true;
  if (watch_self) {
    const PathInfo info = path_info(path, false);
    if (info.kind == EntryKind::Directory) {
      complete &= !info.offline && add(path, true, {}, owner);
    }
    else if (info.kind == EntryKind::File) {
#ifdef _WIN32
      /* An event in the file's directory need not name a write through an outside hard link. */
      complete &= !info.multiply_linked;
#else
      complete &= add(path, false, {}, owner);
#endif
    }
  }
  /* Watch each name in its existing parent. This covers missing tails and a renamed ancestor
   * without accepting notifications from unrelated children on platforms that supply the name. */
  std::string_view name(path);
  for (auto folder = parent(name); !folder.empty() && folder != name; folder = parent(name)) {
    const auto child = name.substr(folder.size() + (folder.back() == separator ? 0 : 1));
    const std::string spelling(folder);
    const PathInfo info = nodes_.contains(key(folder)) ? PathInfo{EntryKind::Directory} : path_info(spelling, false);
    if (info.kind == EntryKind::Directory && !info.offline) {
      complete &= add(spelling, true, key(child), owner);
    }
    else if (info.kind != EntryKind::Missing) {
      complete = false;
    }
    name = folder;
  }
  return complete;
}

void GitInputIndex::subscribe(const std::string &owner, const GitStartupPolicy &policy)
{
  bool complete = true;
  for (const auto &dep : policy.dependencies) {
    complete &= add_path(dep.observation.resolved, dep.watch_self, owner);
    for (const auto &link : dep.observation.links) {
      complete &= add_path(link, false, owner);
    }
  }
  if (!complete) {
    unobserved_.insert(owner);
  }
}

void GitInputIndex::remove(const std::string &owner)
{
  unobserved_.erase(owner);
  const auto found = subscriptions_.find(owner);
  if (found == subscriptions_.end()) {
    return;
  }
  for (const auto &[path, child] : found->second) {
    auto node = nodes_.find(path);
    auto &children = node->second.children;
    auto owner_set = children.find(child);
    if (owner_set->second.erase(owner) && owner_set->second.empty()) {
      children.erase(owner_set);
    }
    if (children.empty()) {
      const uint64_t watch = node->second.watch;
      auto list = by_watch_.find(watch);
      if (list->second.erase(path) && list->second.empty()) {
        by_watch_.erase(list);
      }
      watch_.remove(watch);
      nodes_.erase(node);
    }
  }
  subscriptions_.erase(found);
}

GitInputIndex::Updates GitInputIndex::take()
{
  auto events = watch_.take();
  Updates result;
  result.lost = events.lost;
  for (const std::string &owner : unobserved_) {
    result.owners.try_emplace(owner, false);
  }
  const auto mark = [&](const root_keys::Names &owners, const bool force) {
    for (const std::string &owner : owners) {
      result.owners[owner] |= force;
    }
  };
  for (const auto &event : events.changes) {
    if (const auto found = by_watch_.find(event.watch); found != by_watch_.end()) {
      for (const std::string &path : found->second) {
        const auto &children = nodes_.at(path).children;
        if (event.invalidated) {
          for (const auto &[child, owners] : children) {
            mark(owners, true);
          }
          continue;
        }
        if (const auto self = children.find(""); self != children.end()) {
          mark(self->second, true);
        }
        if (!event.child.empty()) {
          if (const auto child = children.find(key(event.child)); child != children.end()) {
            mark(child->second, true);
          }
        }
        else {
          for (const auto &[child, owners] : children) {
            if (!child.empty()) {
              mark(owners, false);
            }
          }
        }
      }
    }
  }
  return result;
}

void GitInputIndex::reset()
{
  watch_.reset();
  nodes_.clear();
  by_watch_.clear();
  subscriptions_.clear();
  unobserved_.clear();
}

bool GitStartupPolicy::exports_outside(const std::string_view worktree) const
{
  const auto outside = [&](const std::string &name) {
    return !root_keys::inside(name, worktree, separator);
  };
  /* Shared administrative Git names already have the native name rule. The resolved backing of
   * a linked include, hook or separate gitdir still has to keep its independent publication. */
  if (std::any_of(entries.begin(), entries.end(), [&](const auto &name) {
        return outside(name) && !startup_name(name);
      }) ||
      std::any_of(trees.begin(), trees.end(), [&](const auto &name) {
        return outside(name) && !(startup_name(name) && startup_name(join(name, "entry")));
      }))
  {
    return true;
  }
  for (const auto &[id, paths] : file_origins) {
    for (const auto &path : paths) {
      if (const auto resolved = resolve_git_path(path)) {
        const auto info = path_info(*resolved, false);
        if (info.kind == EntryKind::File && info.stamp.identity == id && info.multiply_linked) {
          return true;
        }
      }
    }
  }
  return false;
}

void GitStartupPolicy::drop_local_targets(const std::string_view worktree)
{
  const auto local = [&](const std::string_view path) { return root_keys::inside(path, worktree, separator); };
  std::erase_if(trees, local);
  std::erase_if(entries, local);
  std::erase_if(hook_parents, [&](const auto &entry) { return local(entry.first); });
  /* Preserve the administrative names shared by linked worktrees and the registered
   * identities. The path-based local rules are restored on a write inside this worktree. */
}

void GitStartupPolicy::retain_after_limit(const GitStartupPolicy &previous)
{
  if (!limited) {
    return;
  }
  /* Keep one complete publication. Consecutive partial scans cannot grow the retained state. */
  last_complete = previous.limited ? previous.last_complete : std::make_shared<GitStartupPolicy>(previous);
  if (!last_complete) {
    return;
  }
  tree_ids.insert(last_complete->tree_ids.begin(), last_complete->tree_ids.end());
  for (const auto &[name, ids] : last_complete->hook_parents) {
    hook_parents[name].insert(ids.begin(), ids.end());
  }
  entries.insert(last_complete->entries.begin(), last_complete->entries.end());
  trees.insert(last_complete->trees.begin(), last_complete->trees.end());
  for (const auto &[identity, paths] : last_complete->file_origins) {
    file_origins[identity].insert(paths.begin(), paths.end());
  }
  history.configs.insert(last_complete->history.configs.begin(), last_complete->history.configs.end());
  history.selectors.insert(last_complete->history.selectors.begin(), last_complete->history.selectors.end());
  history.readable_inputs.insert(last_complete->history.readable_inputs.begin(),
                                 last_complete->history.readable_inputs.end());
  /* Keep observing inputs of the retained targets, using current observations so an input
   * deliberately omitted by this scan does not by itself make every verdict retry the read. */
  std::set<std::tuple<std::string, bool, bool>> observed;
  for (const GitDependency &dep : dependencies) {
    observed.emplace(dep.path, dep.known_parent, dep.watch_self);
  }
  for (const GitDependency &dep : last_complete->dependencies) {
    if (observed.emplace(dep.path, dep.known_parent, dep.watch_self).second) {
      dependencies.push_back({dep.path, dep.known_parent, observe_git_input(dep), dep.watch_self});
    }
  }
  for (const auto &declaration : last_complete->relative) {
    if (std::find(relative.begin(), relative.end(), declaration) == relative.end()) {
      relative.push_back(declaration);
    }
  }
}

void GitTargetIndex::add(const std::string &owner, const GitStartupPolicy &policy)
{
  const auto insert = [&](auto &index, const auto &names) {
    for (const std::string &name : names) {
      index[name].insert(owner);
    }
  };
  insert(trees_, policy.trees);
  for (const Identity &id : policy.tree_ids) {
    tree_owners_[id].insert(owner);
  }
  insert(entries_, policy.entries);
  for (const std::string &path : policy.entries) {
    if (const auto parent = policy.hook_parents.find(git_config::parent(path)); parent != policy.hook_parents.end()) {
      const std::string leaf = path.substr(path.rfind(separator) + 1);
      for (const auto &id : parent->second) {
        entries_by_parent_[id][leaf].insert(owner);
      }
    }
  }
  for (const auto &[id, paths] : policy.file_origins) {
    insert(origins_[id], paths);
  }
}

void GitTargetIndex::remove(const std::string &owner, const GitStartupPolicy &policy)
{
  const auto erase = [&](auto &index, const auto &names) {
    for (const std::string &name : names) {
      const auto found = index.find(name);
      if (found->second.erase(owner) && found->second.empty()) {
        index.erase(found);
      }
    }
  };
  erase(trees_, policy.trees);
  for (const Identity &id : policy.tree_ids) {
    auto found = tree_owners_.find(id);
    found->second.erase(owner);
    if (found->second.empty()) {
      tree_owners_.erase(found);
    }
  }
  erase(entries_, policy.entries);
  for (const std::string &path : policy.entries) {
    if (const auto parent = policy.hook_parents.find(git_config::parent(path)); parent != policy.hook_parents.end()) {
      const auto leaf = path.substr(path.rfind(separator) + 1);
      for (const auto &id : parent->second) {
        auto indexed = entries_by_parent_.find(id);
        if (indexed != entries_by_parent_.end()) {
          erase(indexed->second, std::array{leaf});
          if (indexed->second.empty()) {
            entries_by_parent_.erase(indexed);
          }
        }
      }
    }
  }
  for (const auto &[id, paths] : policy.file_origins) {
    auto found = origins_.find(id);
    erase(found->second, paths);
    if (found->second.empty()) {
      origins_.erase(found);
    }
  }
}

bool GitTargetIndex::holds(const std::string_view resolved,
                           const ResolveTrace &trace,
                           const std::vector<Identity> &chain,
                           const std::optional<Identity> &file,
                           const bool whole,
                           const bool moving_from) const
{
  const auto named = [&](const std::string_view path,
                         const bool subtree,
                         const bool entry,
                         const std::optional<Identity> &parent) {
    if (path.empty()) {
      return false;
    }
#if defined(_WIN32) || defined(__APPLE__)
    const std::string name = key(path);
#else
    const std::string_view name = path;
#endif
    if (entry && entries_.contains(name)) {
      return true;
    }
    if (entry && parent && !entries_by_parent_.empty()) {
      const auto narrowed = entries_by_parent_.find(*parent);
      if (narrowed != entries_by_parent_.end() &&
          narrowed->second.contains(startup_leaf_key(name)))
      {
        return true;
      }
    }
    if (!trees_.empty() && root_keys::deepest(trees_, name, separator)) {
      return true;
    }
    if (!subtree) {
      return false;
    }
    const std::string prefix = join(name, {});
    const auto child = [&](const Names &index) {
      for (auto it = index.lower_bound(prefix); it != index.end() && it->first.starts_with(prefix); ++it) {
        if (!moving_from || std::any_of(it->second.begin(), it->second.end(), [&](const std::string &owner) {
              return owner.empty() || !root_keys::inside(owner, name, separator);
            }))
        {
          return true;
        }
      }
      return false;
    };
    return child(trees_) || child(entries_);
  };
  const auto in_tree = [&](const std::vector<Identity> &ids) {
    return !tree_owners_.empty() && std::any_of(ids.begin(), ids.end(), [&](const Identity &id) {
      return tree_owners_.contains(id);
    });
  };
  if (named(resolved, whole, true, trace.parent) || in_tree(chain) ||
      (trace.spelling != resolved && named(trace.spelling, whole, true, std::nullopt)) ||
      std::any_of(trace.links.begin(), trace.links.end(), [&](const UnfollowedEntry &link) {
        return named(link.path, false, link.leaf, link.parent) || in_tree(link.parents);
      }))
  {
    return true;
  }
  if (file) {
    if (const auto found = origins_.find(*file); found != origins_.end()) {
      return std::any_of(found->second.begin(), found->second.end(), [&](const auto &entry) {
        const auto origin = resolve_git_path(entry.first);
        return origin && entry_identity(*origin, false) == file;
      });
    }
  }
  return false;
}

}  // namespace blender::angelo_guard
