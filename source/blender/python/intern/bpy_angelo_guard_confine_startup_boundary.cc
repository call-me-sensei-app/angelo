/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Admission of whole startup directories during registration. */

#include <algorithm>
#include <string>
#include <string_view>
#include <vector>

#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_root_keys.hh"
#include "bpy_angelo_guard_confine_startup.hh"

namespace blender::angelo_guard {

using git_config::join;
using git_config::parent;
using git_config::separator;
using root_keys::inside;

StartupRegistration::FolderSource StartupRegistration::folder_source(const Roots &roots,
                                                                    const std::string &path,
                                                                    const std::string &resolved,
                                                                    const std::string &spelling) const
{
  FolderSource source{};
  if (const auto loader = parent(spelling); !loader.empty() && namespace_paths_.contains(path)) {
    const auto child = std::string_view(spelling).substr(loader.size() + (loader.ends_with(separator) ? 0 : 1));
    const auto real_loader = resolve(std::string(loader), -1, nullptr, true);
    source.loader_namespace = real_loader && !child.empty() && key(join(*real_loader, child)) == key(resolved);
  }
  if (roots.startup_ == Roots::Startup::System) {
    source.command = declared_commands_.contains(path);
    source.conventional = conventional_paths_.contains(path);
  }
  return source;
}

bool StartupRegistration::is_checkout(const std::string &path)
{
  const auto [found, fresh] = checkouts_.try_emplace(key(path), false);
  if (fresh) {
    /* A linked worktree has a .git file. Read the marker's own metadata without following it. */
    const std::string marker = join(path, ".git");
    found->second = !names_a_remote_file(marker) && entry_identity(marker, false).has_value();
  }
  return found->second;
}

bool StartupRegistration::in_checkout(const std::string &path)
{
  for (std::string current = path; !current.empty();) {
    if (is_checkout(current)) {
      return true;
    }
    const std::string next(parent(current));
    if (next == current) {
      break;
    }
    current = next;
  }
  return false;
}

bool StartupRegistration::within_directory_boundary(const std::string &path) const
{
  if (path.empty()) {
    return true;
  }
  const std::string folder = key(move_source_spelling(path));
  return !parent(folder).empty() && parent(folder) != folder &&
         std::none_of(home_.begin(), home_.end(), [&](const auto &home) { return inside(home, folder, separator); });
}

bool StartupRegistration::work_ancestor_link(const std::string &link_path) const
{
  const std::string link = key(move_source_spelling(link_path));
  if (link.empty()) {
    return false;
  }
  const auto carries = [&](const std::string &work) { return inside(work, link, separator); };
  return std::any_of(work_.begin(), work_.end(), carries) ||
         std::any_of(active_projects_.begin(), active_projects_.end(), carries) ||
         std::any_of(work_ancestor_links_.begin(), work_ancestor_links_.end(), carries);
}

bool StartupRegistration::has_path_link(const ResolveTrace &trace) const
{
  /* A non-leaf symlink that already carries a registered work folder (e.g. macOS /var -> /private/var
   * or a symlinked /home or Documents root) does not turn a direct child below that work folder into a
   * cross-boundary symlink. */
  return std::any_of(trace.links.begin(), trace.links.end(), [&](const UnfollowedEntry &entry) {
    return entry.leaf || !work_ancestor_link(entry.path);
  });
}

bool StartupRegistration::outside_work_folders(const std::string &path, const bool linked) const
{
  const std::string folder = key(move_source_spelling(path));
  const auto overlaps = [&](const auto &work) {
    return inside(work, folder, separator) || (linked && inside(folder, work, separator));
  };
  return within_directory_boundary(path) &&
         (folder.empty() || (std::none_of(work_.begin(), work_.end(), overlaps) &&
                             std::none_of(active_projects_.begin(), active_projects_.end(), overlaps)));
}

bool StartupRegistration::in_active_project(const std::string &path) const
{
  if (active_projects_.empty()) {
    return false;
  }
  const std::string name = key(move_source_spelling(path));
  return std::any_of(active_projects_.begin(), active_projects_.end(), [&](const auto &project) {
    return inside(name, project, separator);
  });
}

bool StartupRegistration::dedicated_work_child(const std::string &path) const
{
  const std::string folder = key(move_source_spelling(path));
  if (folder.empty() || !within_directory_boundary(path)) {
    return false;
  }
  bool below_work = false;
  for (const std::vector<std::string> *roots : {&work_, &active_projects_}) {
    for (const std::string &work : *roots) {
      if (inside(work, folder, separator)) {
        return false; /* It is a work root or contains one: keep the entry rules. */
      }
      below_work = below_work || inside(folder, work, separator);
    }
  }
  return below_work;
}

bool StartupRegistration::may_hold_folder(const std::string &path,
                                          const std::string &spelling,
                                          const bool linked,
                                          const FolderSource source)
{
  /* A fixed startup folder the person linked into a work folder (Stow, chezmoi or yadm dotfiles in ~/Projects):
   * scripts cannot create such a selector link (a missing selector name is reserved), so the link marks a
   * dedicated configuration folder, held whole wherever its parent sits (Claude r5 review M3). */
  if (source.linked_selector && dedicated_work_child(path)) {
    return true;
  }
  if (!outside_work_folders(path, linked) || !outside_work_folders(spelling, linked)) {
    return false;
  }
  if ((source.command || (!source.conventional && !source.loader_namespace)) &&
      (in_active_project(path) || in_active_project(spelling)))
  {
    return false;
  }
  if (source.command) {
    return !in_checkout(path) && !in_checkout(spelling);
  }
  if (source.loader_namespace) {
    return true;
  }
  const bool conventional = source.conventional;
  if (conventional && outside_work_folders(path, true) && outside_work_folders(spelling, true)) {
    return true;
  }
  /* A direct named profile folder can live below a work root, for example in Documents. The
   * checkout exception applies only outside work roots, including for an unlinked spelling. */
  for (std::string current = path;;) {
    if (is_checkout(current)) {
      return false;
    }
    const std::string next(parent(current));
    if ((!linked && !conventional) || next.empty() || next == current) {
      return true;
    }
    current = next;
  }
}

}  // namespace blender::angelo_guard
