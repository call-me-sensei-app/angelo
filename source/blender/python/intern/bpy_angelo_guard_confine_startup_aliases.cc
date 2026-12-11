/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Bounded startup alias walks and their reuse across boundary changes. */

#include <algorithm>
#include <cstddef>
#include <optional>
#include <string>
#include <utility>

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_tree.hh"

namespace blender::angelo_guard {
namespace {

std::string joined(const std::string &folder, const std::string &relative)
{
  return relative.empty() ? folder : git_config::join(folder, relative);
}

}  // namespace

void StartupRegistration::collect_aliases(Roots &roots,
                                          const std::string &folder,
                                          const std::string &spelling,
                                          const Identity directory,
                                          const WalkKind kind)
{
  walk_requests_++;
  const bool direct = kind != WalkKind::Recursive;
  const bool commands = kind == WalkKind::CommandEntries;
  if (!applied_walks_.emplace(&roots, key(folder), kind).second) {
    return;
  }

  const auto walk_key = std::pair(directory, direct);
  auto [found, fresh] = discovery_.walks.try_emplace(walk_key);
  if (validated_walks_.insert(walk_key).second) {
    Walk &walk = found->second;
    const auto current = [&](const Walk &observed) {
      return !observed.directories.empty() &&
             std::all_of(observed.directories.begin(), observed.directories.end(), [&](const auto &entry) {
               return entry.second.kind == EntryKind::Directory &&
                      path_info(joined(folder, entry.first), false, true) == entry.second;
             });
    };
    if (fresh || !current(walk)) {
      constexpr size_t entry_limit = 4096;
      Walk scanned;
      const StartupAlias collect = [&](const std::string &path, const std::optional<Identity> file) {
        const size_t first = folder.size() + (folder.back() == git_config::separator ? 0 : 1);
        scanned.aliases.push_back({path.substr(first), file});
      };
      const StartupDirectory observe = [&](const std::string &relative, const PathInfo &info) {
        scanned.directories.emplace_back(relative, info);
      };
      WalkStats &stats = walk_stats_.emplace_back(WalkStats{folder});
      stats.direct_commands = direct;
      const TreeVerdict verdict = move_tree_verdict(
          folder, -1, entry_limit, &stats.entries, nullptr, &collect, &stats.file_probes, direct, &observe);
      stats.cap_hit = verdict == TreeVerdict::TooLarge;
      stats.entries -= stats.cap_hit; /* The extra entry detects overflow and is never processed. */
      const bool readmission = !fresh || discovery_.walks.contains(std::pair(directory, !direct));
      if ((verdict != TreeVerdict::Plain && !stats.cap_hit) || (readmission && !current(scanned))) {
        scanned.directories.clear();
        keep_previous_ |= readmission || verdict == TreeVerdict::Unreadable;
      }
      walk = std::move(scanned);
    }
  }

  /* A second name of the same folder shares enumeration. Resolve a relative link from the spelling
   * at which the caller will use it, since its parent can have a different name. */
  for (const Alias &alias : found->second.aliases) {
    if (commands && !roots.command_name(alias.relative)) {
      continue;
    }
    const std::string entry = joined(folder, alias.relative);
    if (alias.identity) {
      if (commands) {
        roots.note_command_origin(entry, *alias.identity);
      }
      else {
        roots.note_file_identity(entry, *alias.identity);
      }
      continue;
    }
    roots.hold_entry(entry);
    ResolveTrace trace;
    trace.parent_identities = false;
    const auto backing = resolve(entry, -1, &trace, true);
    for (const auto &link : trace.links) {
      roots.hold_entry(link.path);
    }
    if (!backing) {
      continue;
    }
    const std::string &target = *backing;
    const PathInfo info = path_info(target, true);
    const auto directory = info.kind == EntryKind::Directory ? std::optional(info.stamp.identity) : std::nullopt;
    if (commands && (info.kind == EntryKind::File || info.kind == EntryKind::Missing)) {
      roots.note_command_backing(target, info.kind == EntryKind::File ? std::optional(info.stamp.identity) : std::nullopt);
      if (info.kind == EntryKind::File) {
        hold_backing_prefix(roots, target);
      }
      continue;
    }
    if (commands) {
      continue;
    }
    if (info.kind == EntryKind::File) {
      roots.hold_path(target, {}, std::nullopt, info.stamp.identity);
      if (kind == WalkKind::Recursive) {
        hold_backing_prefix(roots, target);
      }
    }
    else if ((directory || info.kind == EntryKind::Missing) && may_hold_folder(target, {}, true))
    {
      roots.hold_path(target, {}, directory, std::nullopt);
    }
    else if (directory) {
      const std::string declared = spelling.empty() ? entry : joined(spelling, alias.relative);
      hold_blender_entries(roots, target, declared);
    }
  }
}
}  // namespace blender::angelo_guard
