/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Startup entry aliases at registration, and the write policy for the paths resolution reached. */

#include <algorithm>
#include <atomic>
#include <cstddef>
#include <cstdint>
#include <initializer_list>
#include <mutex>
#include <optional>
#include <shared_mutex>
#include <string>
#include <utility>
#include <vector>

#include "BLI_path_utils.hh"

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_git_policy.hh"
#include "bpy_angelo_guard_confine_root_keys.hh"
#include "bpy_angelo_guard_confine_startup.hh"

namespace blender::angelo_guard {

namespace {

#ifdef _WIN32
constexpr char separator = '\\'; /* `key` has already normalized slash direction. */
#else
constexpr char separator = '/';
#endif

ResolveTrace registration_trace()
{
  ResolveTrace trace;
  trace.parent_identities = false;
  return trace;
}

std::string child_path(const std::string &path, const char *name)
{
  return path + (path.back() == separator ? "" : std::string(1, separator)) + name;
}

bool below(const std::string &path, const std::string &root)
{
  return root_keys::inside(path, root, separator);
}

}  // namespace

StartupRegistration::StartupRegistration(const char *home, Discovery *discovery)
    : discovery_(discovery ? *discovery : local_discovery_)
{
  if (home == nullptr) {
#ifdef _WIN32
    home = BLI_getenv("USERPROFILE");
#else
    home = BLI_getenv("HOME");
#endif
  }
  if (!home || !*home) {
    return;
  }
  add_anchor(home_, home);
  /* The app also supplies redirected work folders from the same discovery used by Python. */
  for (const char *name : {"Documents", "Desktop", "Downloads", "Projects", "Workspaces"}) {
    add_work_folder(child_path(std::string(home), name));
  }
}

void StartupRegistration::add_anchor(std::vector<std::string> &anchors,
                                     const std::string &path,
                                     const bool record_links)
{
  if (path.empty()) {
    return;
  }
  ResolveTrace trace = registration_trace();
  const auto real = resolve(path, -1, &trace, true);
  for (const std::string &name : {real.value_or(std::string()), trace.spelling}) {
    if (!name.empty()) {
      const std::string folder = key(move_source_spelling(name));
      if (std::find(anchors.begin(), anchors.end(), folder) == anchors.end()) {
        anchors.push_back(folder);
      }
    }
  }
  if (record_links) {
    for (const UnfollowedEntry &link : trace.links) {
      if (!link.path.empty()) {
        const std::string link_key = key(move_source_spelling(link.path));
        if (std::find(work_ancestor_links_.begin(), work_ancestor_links_.end(), link_key) ==
            work_ancestor_links_.end())
        {
          work_ancestor_links_.push_back(link_key);
        }
      }
    }
  }
}

void StartupRegistration::add_work_folder(const std::string &path)
{
  add_anchor(work_, path, true);
  std::erase_if(work_, [&](const auto &folder) { return !within_directory_boundary(folder); });
}

void StartupRegistration::add_active_project_key(const std::string &folder)
{
  if (within_directory_boundary(folder) && std::find(work_.begin(), work_.end(), folder) == work_.end()) {
    if (std::find(active_projects_.begin(), active_projects_.end(), folder) == active_projects_.end()) {
      active_projects_.push_back(folder);
    }
    ResolveTrace trace = registration_trace();
    if (resolve(folder, -1, &trace, true)) {
      for (const UnfollowedEntry &link : trace.links) {
        if (!link.path.empty()) {
          const std::string link_key = key(move_source_spelling(link.path));
          if (std::find(work_ancestor_links_.begin(), work_ancestor_links_.end(), link_key) ==
              work_ancestor_links_.end())
          {
            work_ancestor_links_.push_back(link_key);
          }
        }
      }
    }
  }
}

void StartupRegistration::add_declared_command(const std::string &path)
{
  declared_commands_.insert(path);
}

void StartupRegistration::add_loader_entry(const std::string &path)
{
  const auto parent = git_config::parent(path);
  if (!parent.empty() && parent.size() < path.size()) {
    const size_t first = parent.size();
    loader_entries_[std::string(parent)].insert(path.substr(first + git_config::is_separator(path[first])));
  }
}

void StartupRegistration::add_loader_namespace(const std::string &path)
{
  loader_namespaces_.emplace(git_config::parent(path), path);
}

void StartupRegistration::add_command_extension(const std::string &extension)
{
  if (extension.starts_with('.') && extension.find_first_of("/\\:") == std::string::npos) {
    command_extensions_.insert(key(extension));
  }
}

void StartupRegistration::add_program_base(const std::string &path)
{
  program_bases_.insert(key(move_source_spelling(path)));
}

void StartupRegistration::add_package_base(const std::string &path)
{
  if (const auto resolved = resolve_git_path(path)) {
    package_bases_.insert(key(move_source_spelling(*resolved)));
  }
}

void StartupRegistration::hold_loader_file(Roots &roots, const std::string &path, const bool reserve_missing)
{
  ResolveTrace trace = registration_trace();
  const auto resolved = resolve(path, -1, &trace, true);
  if (resolved) {
    const PathInfo info = path_info(*resolved, true);
    if (info.kind == EntryKind::File) {
      roots.hold_path(*resolved, trace.spelling, std::nullopt, info.stamp.identity);
    }
    else if (reserve_missing && info.kind == EntryKind::Missing) {
      roots.hold_entry(*resolved);
    }
  }
  for (const auto &link : trace.links) {
    roots.hold_entry(link.path);
  }
}

void StartupRegistration::hold_blender_entries(Roots &roots,
                                                const std::string &folder,
                                                const std::string &spelling)
{
  if (roots.startup_ != Roots::Startup::Blender) {
    return;
  }
  blender_folders_.push_back({&roots, key(folder), key(spelling)});
  /* Blender can load the package entry or the two named settings files on a later startup too. */
  for (const char *name : {"__init__.py", "__init__.pyc", "blender_manifest.toml", "startup.blend", "userpref.blend"}) {
    hold_loader_file(roots, child_path(folder, name));
  }
}

bool StartupRegistration::has_narrowed_blender_folders() const
{
  return !blender_folders_.empty();
}

void StartupRegistration::hold_loaded_blender_file(const std::string &path)
{
  const std::string name = key(path);
  for (const BlenderFolder &folder : blender_folders_) {
    if (!below(name, folder.path) && (folder.spelling.empty() || !below(name, folder.spelling))) {
      continue;
    }
    hold_loader_file(*folder.roots, path);
  }
}

void StartupRegistration::add(Roots &roots, const std::string &path, const bool refusing)
{
  note_connected_root(path);
  const RootLinksNoted noting;
  ResolveTrace trace = registration_trace();
  const auto resolved = resolve(path, -1, &trace, true);
  for (const auto &link : trace.links) {
    roots.hold_entry(link.path);
  }
  if (!resolved) {
    if (const auto remote = refusing ? unconnected_remote_spelling(path) : std::nullopt;
        remote && outside_work_folders(*remote, false) && outside_work_folders(trace.spelling, false))
    {
      roots.hold_path(*remote, trace.spelling, std::nullopt, std::nullopt);
    }
    return;
  }
  const PathInfo info = path_info(*resolved, true);
  if (info.kind != EntryKind::File && info.kind != EntryKind::Directory && info.kind != EntryKind::Missing) {
    return; /* Keep the link entries for selectors such as a masked service. */
  }
  const auto directory = info.kind == EntryKind::Directory ? std::optional(info.stamp.identity) : std::nullopt;
  const auto file = info.kind == EntryKind::File ? std::optional(info.stamp.identity) : std::nullopt;
  FolderSource source = file ? FolderSource{} : folder_source(roots, path, *resolved, trace.spelling);
  const bool link_at_entry = std::any_of(trace.links.begin(), trace.links.end(), [](const UnfollowedEntry &entry) {
    return entry.leaf;
  });
  source.loader_namespace = source.loader_namespace && !link_at_entry;
  source.linked_selector = directory && source.conventional &&
                           link_at_entry;
  const bool linked = !source.loader_namespace && has_path_link(trace);
  if (directory && source.command) {
    hold_installed_command_prefix(roots, *resolved, conda_prefixes_.contains(path));
  }
  const bool hold_whole = file || may_hold_folder(*resolved, trace.spelling, linked, source);
  if (!hold_whole && directory && source.conventional) {
    if (const auto entries = loader_entries_.find(path); entries != loader_entries_.end()) {
      roots.hold_loader_entries(*resolved, trace.spelling, *directory, entries->second);
      for (const auto &name : entries->second) {
        hold_loader_file(roots, git_config::join(*resolved, name), true);
      }
    }
    const auto [first, last] = loader_namespaces_.equal_range(path);
    for (auto child = first; child != last; ++child) {
      derived_roots_++;
      add_namespace_path(child->second);
      add(roots, child->second, refusing);
    }
  }
  if (!hold_whole && source.command)
  {
    if (within_directory_boundary(*resolved) && within_directory_boundary(trace.spelling)) {
      roots.hold_commands(*resolved, trace.spelling, directory, command_extensions_);
      if (directory) {
        collect_aliases(roots, *resolved, trace.spelling, *directory, WalkKind::CommandEntries);
      }
    }
    return;
  }
  if (hold_whole) {
    roots.hold_path(*resolved, trace.spelling, directory, file);
    if (directory) {
      collect_aliases(roots, *resolved, trace.spelling, *directory);
    }
  }
  else if (roots.startup_ == Roots::Startup::Blender && blender_script_roots_.contains(path)) {
    if (directory) {
      hold_blender_entries(roots, *resolved, trace.spelling);
    }
    /* Blender discovers these children even when the checkout has no modules yet. */
    const auto &loader = trace.spelling.empty() ? *resolved : trace.spelling;
    for (const char *subdir : {"startup", "addons", "modules"}) {
      const std::string child = child_path(loader, subdir);
      derived_roots_++;
      add_namespace_path(child);
      add(roots, child, refusing);
    }
  }
  else if (directory) {
    hold_blender_entries(roots, *resolved, trace.spelling);
  }
  else if (may_hold_folder(*resolved, trace.spelling, false)) {
    /* A named startup entry below a linked work folder can be reserved even before it exists. */
    roots.hold_entry(*resolved);
    if (!trace.spelling.empty()) {
      roots.hold_entry(trace.spelling);
    }
  }
}

void StartupRegistration::add_trusted(Roots &roots, const std::string &path)
{
  note_connected_root(path);
  const RootLinksNoted noting;
  ResolveTrace trace = registration_trace();
  if (const auto resolved = resolve(path, -1, &trace, true);
      resolved && may_hold_folder(*resolved, trace.spelling, has_path_link(trace)))
  {
    const auto directory = folder_identity(*resolved);
    roots.hold_path(*resolved, {}, directory, directory ? std::nullopt : entry_identity(*resolved));
  }
}

std::unique_lock<std::shared_mutex> Folders::lock_startup_publication()
{
  return std::unique_lock(startup_publication_mutex_);
}

void Folders::publish_os_startup(Roots &scanned, const bool replace_discovery, const bool retain_previous)
{
  if (!replace_discovery) {
    explicit_os_startup_.merge_startup(scanned);
    os_startup_roots.merge_startup(scanned);
    return;
  }
  if (retain_previous) {
    /* Each partial readmission may learn new holds before a complete scan can retire them. */
    scanned.merge_startup(os_startup_roots);
  }
  scanned.merge_startup(explicit_os_startup_);
  os_startup_roots.swap_startup(scanned);
}

Refusal Folders::write_refusal(const std::string &resolved,
                               const std::vector<Identity> &chain,
                               const std::optional<Identity> &file,
                               const ResolveTrace &trace,
                               const GitAncestors &git,
                               const bool check_startup,
                               const bool puts_here,
                               const Change change,
                               const PathUse use,
                               const WriteIntent intent) const
{
  const auto at = [&](const std::string &spelling,
                      const std::vector<Identity> &ids,
                      const std::optional<Identity> &entry,
                      const std::optional<Identity> &parent,
                      const bool destination,
                      const bool at_entry,
                      const PathInfo *opened_entry = nullptr) {
    /* Only the whole destination can introduce a tree. A link above it (for example /tmp on macOS) is a place
     * the write traverses, not a folder the write replaces. */
    const bool whole_startup = destination &&
                               (puts_here || use == PathUse::WriterFolder || intent == WriteIntent::RemoveTree);
    if (os_startup_roots.holds_startup(
            spelling, ids, entry, parent, at_entry, whole_startup, change, intent, opened_entry))
    {
      return Refusal::OsStartup;
    }
    if (startup_roots.holds(spelling, ids, entry, at_entry) || (whole_startup && startup_roots.above(spelling))) {
      return Refusal::Startup;
    }
    if (check_startup && startup_name(key(spelling))) {
      return Refusal::OsStartup;
    }
    if (tool_roots.holds(spelling, ids) || (whole_startup && tool_roots.above(spelling))) {
      return Refusal::ToolOutput;
    }
    return Refusal::None;
  };

  Refusal result;
  uint64_t generation;
  do {
    generation = os_startup_roots.startup_generation_.load(std::memory_order_acquire);
    result = at(resolved, chain, file, trace.parent, true, true, trace.opened_entry);
    const auto include = [&](const Refusal next) {
      if (result == Refusal::None || next == Refusal::OsStartup ||
          (next == Refusal::Startup && result != Refusal::OsStartup))
      {
        result = next;
      }
    };
    for (const UnfollowedEntry &link : trace.links) {
      include(at(link.path, link.parents, std::nullopt, link.parent, false, link.leaf));
    }
    if (!trace.spelling.empty() && trace.spelling != resolved && key(trace.spelling) != key(resolved)) {
      include(at(trace.spelling, {}, std::nullopt, std::nullopt, true, true));
    }
    /* A directory hold can become a command-only hold or vice versa. A verdict must not
     * combine misses from different publications across the spellings or hold types. */
  } while (result != Refusal::OsStartup &&
           generation != os_startup_roots.startup_generation_.load(std::memory_order_acquire));
  if (result != Refusal::OsStartup && trace.git &&
      git_holds(resolved,
                trace,
                git,
                chain,
                file,
                puts_here || use == PathUse::WriterFolder || intent == WriteIntent::RemoveTree))
  {
    return Refusal::OsStartup;
  }
  return result;
}

bool Folders::trusted(const std::string &path) const
{
  if (path.starts_with("<frozen ")) {
    return true;
  }
  if (path.empty() || path[0] == '<') {
    return false;
  }
  const std::optional<std::string> resolved = resolve(path);
  return resolved && trusted_roots.holds(*resolved, {});
}

}  // namespace blender::angelo_guard
