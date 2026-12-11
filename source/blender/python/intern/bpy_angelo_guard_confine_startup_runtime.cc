/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Install layout evidence for command aliases and declared runtime directories. */

#include <algorithm>
#include <cstddef>
#include <initializer_list>
#include <optional>
#include <string>

#include "BLI_string.hh"

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_git_policy.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_root_keys.hh"
#include "bpy_angelo_guard_confine_startup.hh"

namespace blender::angelo_guard {
namespace {

using git_config::join;
using git_config::parent;
using git_config::separator;
using root_keys::inside;

const char *leaf(const std::string &folder)
{
  const size_t separator_at = folder.rfind(separator);
  return folder.c_str() + (separator_at == std::string::npos ? 0 : separator_at + 1);
}

bool scripts_folder(const std::string &folder)
{
#ifdef _WIN32
  return BLI_strcasecmp(leaf(folder), "Scripts") == 0;
#else
  (void)folder;
  return false;
#endif
}

bool bin_folder(const std::string &folder)
{
  return BLI_strcasecmp(leaf(folder), "bin") == 0;
}

bool local_entry(const std::string &name, const EntryKind kind)
{
  const auto resolved = resolve_git_path(name);
  return resolved && key(name) == key(*resolved) && path_info(name, false).kind == kind;
}

bool installed_layout(const std::string &prefix, const bool managed)
{
  if (local_entry(join(prefix, "pyvenv.cfg"), EntryKind::File) ||
      local_entry(join(prefix, "conda-meta"), EntryKind::Directory) ||
      local_entry(join(prefix, "INSTALL_RECEIPT.json"), EntryKind::File) ||
      local_entry(join(join(prefix, "lib"), "node_modules"), EntryKind::Directory) ||
      (managed && local_entry(join(prefix, "node_modules"), EntryKind::Directory)))
  {
    return true;
  }
  if (local_entry(join(prefix, "lib"), EntryKind::Directory)) {
    for (const char *name : {"python3", "python"}) {
      if (const auto command = resolve_git_path(join(join(prefix, "bin"), name));
          command && inside(key(*command), key(prefix), separator))
      {
        const PathInfo info = path_info(*command, false);
        if (info.kind == EntryKind::File && info.executable) {
          return true;
        }
      }
    }
  }
  return false;
}

}  // namespace

void StartupRegistration::hold_backing_prefix(Roots &roots, const std::string &file)
{
  if (package_bases_.empty()) {
    return; /* Without install provenance, the executable is the only candidate. */
  }
  const std::string bin(parent(file));
  if (bin.empty() || (!bin_folder(bin) && !scripts_folder(bin))) {
    return;
  }
  const std::string prefix(parent(bin));
  const std::string prefix_key = key(prefix);
  if (program_bases_.contains(prefix_key) || !checked_prefixes_.emplace(&roots, prefix_key).second ||
      std::none_of(package_bases_.begin(), package_bases_.end(), [&](const auto &base) {
        return prefix_key != base && inside(prefix_key, base, separator);
      }) ||
      !may_hold_folder(prefix, {}, true) || !installed_layout(prefix, true))
  {
    return;
  }
  if (const auto directory = folder_identity(prefix)) {
    /* A hold is enough. Scanning this tree too could promote more packages. */
    roots.hold_path(prefix, {}, directory, std::nullopt);
  }
}

void StartupRegistration::hold_installed_command_prefix(Roots &roots, const std::string &bin, const bool conda_root)
{
#ifdef _WIN32
  const bool root_layout = conda_root && local_entry(join(bin, "python.exe"), EntryKind::File) &&
                           local_entry(join(bin, "conda-meta"), EntryKind::Directory);
#else
  (void)conda_root;
  const bool root_layout = false;
#endif
  if (!in_active_project(bin) || (!root_layout && !bin_folder(bin) && !scripts_folder(bin))) {
    return;
  }
  const std::string prefix = root_layout ? bin : std::string(parent(bin));
  if (!dedicated_work_child(prefix) || is_checkout(prefix)) {
    return;
  }
  const bool has_libraries = root_layout || scripts_folder(bin) ?
                                 local_entry(join(prefix, "Lib"), EntryKind::Directory) :
                                 local_entry(join(prefix, "lib"), EntryKind::Directory) ||
                                     local_entry(join(prefix, "lib64"), EntryKind::Directory);
  if (has_libraries && installed_layout(prefix, false)) {
    if (const auto directory = folder_identity(prefix)) {
      roots.hold_path(prefix, {}, directory, std::nullopt);
      derived_roots_++;
      collect_aliases(roots, prefix, {}, *directory);
    }
  }
}

}  // namespace blender::angelo_guard
