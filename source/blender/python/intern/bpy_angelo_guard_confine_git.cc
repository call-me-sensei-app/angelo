/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Publish indexed Git policies and refresh their changed inputs. */

#include <algorithm>
#include <array>
#include <cstddef>
#include <cstdint>
#include <map>
#include <memory>
#include <mutex>
#include <optional>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "CLG_log.h"

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_git_index.hh"
#include "bpy_angelo_guard_confine_git_policy.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_root_keys.hh"

namespace blender::angelo_guard {
namespace {

constexpr size_t owner_limit = 512;
static CLG_LogRef LOG = {"angelo.confinement.git"};

bool is_repository(const EntryKind marker)
{
  return marker == EntryKind::Directory || marker == EntryKind::File || marker == EntryKind::Link;
}

void note_work_folder(root_keys::Names &names, const std::string &path, const GitStartupSettings &settings)
{
  ResolveTrace trace;
  trace.parent_identities = false;
  const auto real = resolve_git_path(path, &trace);
  if (!real) {
    return;
  }
  const std::string resolved = key(move_source_spelling(*real));
  const std::string declared = key(move_source_spelling(trace.spelling));
  const auto usable = [&](const std::string &folder) {
    using git_config::parent;
    using git_config::separator;
    return !parent(folder).empty() && parent(folder) != folder &&
           !root_keys::inside(key(settings.home), folder, separator) &&
           !root_keys::inside(key(settings.home_spelling), folder, separator);
  };
  if (usable(resolved) && (declared.empty() || usable(declared))) {
    names.insert(resolved);
    if (!declared.empty()) {
      names.insert(declared);
    }
  }
}

struct GitOwner {
  GitRepository repository;
  GitStartupPolicy policy;
  uint64_t published = 0;
  bool external = false;
  bool retired = false;
};

}  // namespace

class GitStartupCache {
 public:
  void configure(const std::vector<std::string> &paths,
                 const std::string &home,
                 const std::vector<std::string> &work_folders,
                 const std::vector<std::string> &active_roots,
                 bool replace_active);
  void refresh_active_roots(const std::vector<std::string> &paths);
  std::vector<std::string> active_root_keys();
  void seed(const std::vector<std::string> &paths, bool activate_retired = true);
  void seed_inventory(const std::vector<std::string> &paths);
  bool holds(const std::string &resolved,
             const ResolveTrace &trace,
             const GitAncestors &git,
             const std::vector<Identity> &chain,
             const std::optional<Identity> &file,
             bool whole,
             bool moving_from);
  void note_watch_loss();

 private:
  void refresh();
  void refresh_all(bool reuse_inputs = false);
  void observe(const GitRepository &repository, bool activate_retired = true);
  void reload(const std::string &owner, GitStartupPolicy &previous, const GitRepository *repository, bool reuse_inputs);
  void reload_owner(const std::string &name, GitOwner &owner, bool requested, bool reuse_inputs = false);
  void retire_oldest_local();

  std::mutex mutex_;
  std::mutex inventory_mutex_;
  GitInventory inventory_;
  GitStartupSettings settings_;
  GitStartupPolicy global_;
  std::map<std::string, GitOwner, std::less<>> owners_;
  GitInputIndex inputs_;
  GitTargetIndex targets_;
  root_keys::Names unsettled_;
  root_keys::Names logged_;
  uint64_t publications_ = 0;
  size_t resident_ = 0;
  bool lost_watches_ = false;
};

void GitStartupCache::configure(const std::vector<std::string> &paths,
                                const std::string &home,
                                const std::vector<std::string> &work_folders,
                                const std::vector<std::string> &active_roots,
                                const bool replace_active)
{
  GitStartupSettings next;
  next.configs = paths;
  next.home = home;
  ResolveTrace trace;
  trace.parent_identities = false;
  if (const auto real = resolve_git_path(home, &trace)) {
    next.home = *real;
    next.home_spelling = std::move(trace.spelling);
  }
  for (const std::string &folder : work_folders) {
    note_work_folder(next.work_folders, folder, next);
  }
  if (!home.empty()) {
    for (const char *name : {"Documents", "Desktop", "Downloads", "Projects", "Workspaces"}) {
      note_work_folder(next.work_folders, git_config::join(home, name), next);
    }
  }
  for (const std::string &folder : active_roots) {
    note_work_folder(next.active_roots, folder, next);
  }
  std::lock_guard lock(mutex_);
  if (!replace_active) {
    next.active_roots.insert(settings_.active_roots.begin(), settings_.active_roots.end());
  }
  if (settings_ != next) {
    const bool same_inputs = settings_.configs == next.configs && settings_.home == next.home &&
                             settings_.home_spelling == next.home_spelling;
    settings_ = std::move(next);
    refresh_all(same_inputs);
  }
}

void GitStartupCache::refresh_active_roots(const std::vector<std::string> &paths)
{
  {
    std::lock_guard lock(mutex_);
    root_keys::Names observed;
    for (const std::string &path : paths) {
      note_work_folder(observed, path, settings_);
    }
    const size_t before = settings_.active_roots.size();
    settings_.active_roots.merge(observed);
    if (settings_.active_roots.size() != before) {
      refresh_all(true);
    }
  }
  seed(paths);
}

std::vector<std::string> GitStartupCache::active_root_keys()
{
  std::lock_guard lock(mutex_);
  return {settings_.active_roots.begin(), settings_.active_roots.end()};
}

void GitStartupCache::reload(const std::string &owner,
                              GitStartupPolicy &previous,
                              const GitRepository *repository,
                              const bool reuse_inputs)
{
  const auto subscribe = [&](const GitStartupPolicy &next) {
    inputs_.remove(owner);
    inputs_.subscribe(owner, next);
  };
  const auto scan = [&](const GitConfigHistory &history, const bool reuse) {
    auto next = read_git_policy(settings_, history, repository, &global_, reuse);
    next.retain_after_limit(previous);
    if (!reuse || next.dependencies != previous.dependencies) {
      subscribe(next);
    }
    return next;
  };
  auto next = scan(previous.history, reuse_inputs);
  /* Close the interval between reading the inputs and arming the notifications. */
  if (!next.current()) {
    next = scan(next.history, false);
    if (!next.current()) {
      unsettled_.insert(owner);
      if (!next.limited) {
        next.limited = true;
        next.retain_after_limit(previous);
        subscribe(next);
      }
    }
    else {
      unsettled_.erase(owner);
    }
  }
  else {
    unsettled_.erase(owner);
  }
  targets_.remove(owner, previous);
  targets_.add(owner, next);
  for (const std::string &path : next.unreadable) {
    if (logged_.size() < owner_limit && logged_.insert(key(path)).second) {
      CLOG_WARN(&LOG, "A Git startup input could not be read within the local scan limits");
    }
  }
  previous = std::move(next);
}

void GitStartupCache::reload_owner(const std::string &name,
                                    GitOwner &owner,
                                    const bool requested,
                                    const bool reuse_inputs)
{
  reload(name, owner.policy, &owner.repository, reuse_inputs);
  owner.external = owner.policy.exports_outside(name);
  if (owner.retired) {
    if (requested || owner.external || owner.policy.limited) {
      if (owner.policy.limited) {
        unsettled_.insert(name);  /* The retired cache might no longer have all local targets to retain. */
      }
      owner.retired = false;
      resident_++;
    }
    else {
      targets_.remove(name, owner.policy);
      owner.policy.drop_local_targets(name);
      targets_.add(name, owner.policy);
    }
  }
}

void GitStartupCache::refresh_all(bool reuse_inputs)
{
  if (reuse_inputs) {
    const auto updates = inputs_.take();
    reuse_inputs = !lost_watches_ && !updates.lost &&
                   std::none_of(updates.owners.begin(), updates.owners.end(), [](const auto &owner) {
                     return owner.second;
                   });
  }
  if (!reuse_inputs) {
    inputs_.reset();
  }
  reload({}, global_, nullptr, reuse_inputs);
  for (auto &[name, owner] : owners_) {
    const auto path = resolve_git_path(owner.repository.worktree);
    owner.repository.marker = path && *path == owner.repository.worktree ? git_marker(*path) : EntryKind::Missing;
    if (owner.external && !is_repository(owner.repository.marker)) {
      inputs_.subscribe(name, owner.policy); /* Retain published external names over a temporary disappearance. */
    }
    else {
      reload_owner(name, owner, false, reuse_inputs);
    }
  }
  lost_watches_ = false;
}

void GitStartupCache::refresh()
{
  auto updates = inputs_.take();
  if (updates.lost || lost_watches_) {
    refresh_all();
    return;
  }
  for (const std::string &owner : unsettled_) {
    updates.owners[owner] = true;
  }
  if (const auto global = updates.owners.find("");
      global != updates.owners.end() && (global->second || !global_.current()))
  {
    /* Relative program declarations can change the policy of every consuming worktree. */
    refresh_all();
    return;
  }
  for (const auto &[name, force] : updates.owners) {
    if (const auto found = owners_.find(name);
        found != owners_.end() && (force || !found->second.policy.current()))
    {
      GitOwner &owner = found->second;
      const auto path = resolve_git_path(owner.repository.worktree);
      owner.repository.marker = path && *path == owner.repository.worktree ? git_marker(*path) : EntryKind::Missing;
      if (!owner.external || is_repository(owner.repository.marker)) {
        reload_owner(name, owner, false);
      }
    }
  }
}

void GitStartupCache::retire_oldest_local()
{
  auto oldest = owners_.end();
  for (auto it = owners_.begin(); it != owners_.end(); ++it) {
    auto &owner = it->second;
    if (!owner.retired && !owner.external && !owner.policy.limited &&
        (oldest == owners_.end() || owner.published < oldest->second.published))
    {
      /* An external hard link can have been added since the policy was first read. */
      owner.external = owner.policy.exports_outside(it->first);
      if (!owner.external) {
        oldest = it;
      }
    }
  }
  if (oldest != owners_.end()) {
    targets_.remove(oldest->first, oldest->second.policy);
    oldest->second.policy.drop_local_targets(oldest->first);
    targets_.add(oldest->first, oldest->second.policy);
    oldest->second.retired = true;
    resident_--;
  }
}

void GitStartupCache::observe(const GitRepository &repository, const bool activate_retired)
{
  const std::string name = key(repository.worktree);
  auto owner = owners_.find(name);
  if (owner != owners_.end() && (!owner->second.retired || !activate_retired) &&
      owner->second.repository.marker == repository.marker)
  {
    return;
  }
  if (resident_ >= owner_limit) {
    /* A bound on cached local policies must not discard the independent targets of a new owner. */
    retire_oldest_local();
  }
  if (owner == owners_.end()) {
    owner = owners_.try_emplace(name, GitOwner{repository, {}, ++publications_}).first;
    resident_++;
  }
  owner->second.repository = repository;
  reload_owner(name, owner->second, true);
}

void GitStartupCache::seed(const std::vector<std::string> &paths, const bool activate_retired)
{
  GitAncestors discovered;
  for (const std::string &name : paths) {
    ResolveTrace trace;
    trace.git = &discovered;
    if (const auto real = resolve_git_path(name, &trace); real && !trace.resolved_ancestors) {
      ancestors(*real, nullptr, &discovered);
    }
  }
  std::lock_guard lock(mutex_);
  refresh();
  for (const GitRepository &repository : discovered.repositories) {
    observe(repository, activate_retired);
  }
}

void GitStartupCache::seed_inventory(const std::vector<std::string> &paths)
{
  std::lock_guard lock(inventory_mutex_);
  if (!inventory_.current(paths)) {
    inventory_ = git_inventory(paths);
    auto owners = inventory_.repositories;
    owners.insert(owners.end(), paths.begin(), paths.end());
    seed(owners, false);
  }
}

bool GitStartupCache::holds(const std::string &resolved,
                            const ResolveTrace &trace,
                            const GitAncestors &git,
                            const std::vector<Identity> &chain,
                            const std::optional<Identity> &file,
                            const bool whole,
                            const bool moving_from)
{
  std::lock_guard lock(mutex_);
  refresh();
  for (const GitRepository &repository : git.repositories) {
    observe(repository);
  }
  if (targets_.holds(resolved, trace, chain, file, whole, moving_from) ||
      unsettled_.contains(""))
  {
    return true;
  }
  for (const std::string &owner : unsettled_) {
    const auto contains = [&](const std::string_view path, const bool subtree) {
      if (path.empty()) {
        return false;
      }
      const std::string name = key(path);
      return root_keys::inside(name, owner, git_config::separator) ||
             (subtree && root_keys::inside(owner, name, git_config::separator));
    };
    if (contains(resolved, whole) || contains(trace.spelling, whole)) {
      return true;
    }
    const auto &worktree = owners_.at(owner).repository.worktree;
    const auto id = folder_identity(worktree);
    if ((id && std::find(chain.begin(), chain.end(), *id) != chain.end()) ||
        std::any_of(trace.links.begin(), trace.links.end(), [&](const UnfollowedEntry &link) {
          return contains(link.path, false) ||
                 (id && std::find(link.parents.begin(), link.parents.end(), *id) != link.parents.end());
        }))
    {
      return true;
    }
  }
  return false;
}

void GitStartupCache::note_watch_loss()
{
  std::lock_guard lock(mutex_);
  lost_watches_ = true;
}

void GitAncestors::observe(const std::string_view directory, const PathStamp &stamp)
{
  /* Reuse the write judge's directory metadata. A changed stamp forces a marker probe. */
  struct MarkerSlot {
    std::optional<PathStamp> stamp;
    EntryKind kind;
  };
  static thread_local std::array<MarkerSlot, 1024> markers{};
  const uint64_t device = stamp.identity.first;
  const uint64_t inode = stamp.identity.second ^ stamp.identity.high;
  const uint64_t packed = (inode ^ device) * 0x9e3779b97f4a7c15ULL;
  MarkerSlot &slot = markers[(packed ^ (packed >> 32)) % markers.size()];
  if (slot.stamp != stamp) {
    slot = {stamp, git_marker(directory)};
  }
  if (is_repository(slot.kind) &&
      std::none_of(repositories.begin(), repositories.end(), [&](const GitRepository &repo) {
        return repo.worktree == directory;
      }))
  {
    repositories.push_back({std::string(directory), slot.kind});
  }
}

Folders::Folders() : git_startup_(std::make_unique<GitStartupCache>()) {}
Folders::~Folders() = default;

void Folders::register_git_roots(const std::vector<std::string> &paths, const bool inventory)
{
  if (inventory) {
    git_startup_->seed_inventory(paths);
  }
  else {
    git_startup_->seed(paths);
  }
}

void Folders::configure_git_startup(const std::vector<std::string> &configs,
                                   const std::string &home,
                                   const std::vector<std::string> &work_folders,
                                   const std::vector<std::string> &active_roots,
                                   const bool replace_active)
{
  git_startup_->configure(configs, home, work_folders, active_roots, replace_active);
}

void Folders::refresh_active_roots(const std::vector<std::string> &paths)
{
  git_startup_->refresh_active_roots(paths);
}

void Folders::invalidate_git_watches()
{
  git_startup_->note_watch_loss();
}

std::vector<std::string> Folders::active_root_keys() const
{
  return git_startup_->active_root_keys();
}

bool Folders::git_holds(const std::string &resolved,
                       const ResolveTrace &trace,
                       const GitAncestors &git,
                       const std::vector<Identity> &chain,
                       const std::optional<Identity> &file,
                       const bool whole,
                       const bool moving_from) const
{
  return git_startup_->holds(resolved, trace, git, chain, file, whole, moving_from);
}

}  // namespace blender::angelo_guard
