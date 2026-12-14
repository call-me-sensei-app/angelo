/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cstddef>
#include <cstdint>
#include <mutex>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#ifndef _WIN32
#  include <sys/stat.h>
#endif

#include "BLI_threads.hh"

#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_tree.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard {
namespace {

std::mutex refusals_lock;
std::vector<WriteRefusal> refusals;
uint64_t serial = 0;

bool denied_name_below(std::string_view path)
{
  while (!path.empty()) {
#ifdef _WIN32
    const auto cut = path.find_first_of("/\\");
#else
    const auto cut = path.find('/');
#endif
    if (protected_write_name(path.substr(0, cut))) {
      return true;
    }
    if (cut == std::string_view::npos) {
      break;
    }
    path.remove_prefix(cut + 1);
  }
  return false;
}

/** A hidden regular file a removal may take away (Finder's `.DS_Store`, Windows' `Thumbs.db`): removing data plants
 * nothing that runs. Hidden by its dot name or by Windows' attribute; never `.git`, a Git hook name, a code or
 * bundle suffix (`.env`, `.hidden.py`), a link, an executable, or a file with more hard links. Creating or changing
 * a hidden entry stays refused. */
bool removable_hidden(const std::string_view name, const bool attribute_hidden, const bool regular_plain)
{
  const bool dotted = name.size() > 1 && name.front() == '.' && name != "..";
  if (!regular_plain || !(dotted || attribute_hidden)) {
    return false;
  }
  return !protected_code_or_git_name(name);
}

bool blocked_tree(const std::string &path)
{
  const ProtectedEntry check = [&](const WalkEntry &child) {
    const PathInfo entry = path_info(git_config::join(path, child.relative), false);
    if (removable_hidden(child.name,
                         entry.hidden,
                         entry.kind == EntryKind::File && !entry.executable && !entry.multiply_linked))
    {
      return false; /* A folder writer or a tree removal may clear it. */
    }
    return protected_write_name(child.name) || protected_write_entry(entry);
  };
  return move_tree_verdict(path, -1, MOVE_TREE_LIMIT, nullptr, &check) != TreeVerdict::Plain;
}

/** In the usual spelling, the identity at the matching level also proves the root has stayed put. Verify a
 * separately spelled root only for an alias. Never accept a moved root just because its old ID is in the chain. */
bool at_published_directory(const WriteRoot &root,
                            const std::string_view directory,
                            const std::string_view spelled_target)
{
  const std::string dir_key = key(directory);
  const std::string res_key = key(root.resolved);
  const std::string spell_key = key(root.spelling);
  if (spell_key == dir_key && res_key == dir_key) {
    return true;
  }
  const std::string target_key = key(spelled_target);
  if (res_key == dir_key && target_key.starts_with(spell_key) &&
      (target_key.size() == spell_key.size() || git_config::is_separator(spell_key.back()) ||
       git_config::is_separator(target_key[spell_key.size()])))
  {
    return true; /* The original walk also passed through the published spelling. */
  }
  const auto resolved = resolve(root.spelling, -1, nullptr, true);
  return resolved && key(*resolved) == res_key && folder_identity(*resolved) == root.identity;
}

/** The OS null device (`/dev/null`, Windows `NUL`/`\\.\NUL`) is a sink that stores nothing and cannot plant
 * files or code; allow ordinary script content opens while still refusing removes, renames, metadata changes,
 * links, or directory ops against it. */
bool is_null_device_content_write(const std::string &path,
                                  const WriteIntent operation,
                                  const Change change,
                                  const PathUse use,
                                  const ResolveTrace &trace)
{
  if (use != PathUse::Script || change != Change::Content) {
    return false;
  }
  if (operation == WriteIntent::Remove || operation == WriteIntent::RemoveTree ||
      operation == WriteIntent::Directory)
  {
    return false;
  }
  const bool leaf_link = std::ranges::any_of(trace.links, [](const UnfollowedEntry &link) {
    return link.leaf;
  });
  if (leaf_link) {
    return false;
  }
#ifdef _WIN32
  const std::string folded = key(path);
  return trace.links.empty() && (folded == "\\\\.\\nul" || folded == "nul");
#else
  if (path != "/dev/null") {
    return false;
  }
  struct stat info;
  return lstat("/dev/null", &info) == 0 && S_ISCHR(info.st_mode);
#endif
}

}  // namespace

bool protected_write_entry(const PathInfo &info)
{
  return info.hidden || info.executable || info.multiply_linked ||
         info.kind == EntryKind::Unreadable || info.kind == EntryKind::Other;
}

void record_write_refusal(WriteRefusal refusal)
{
  const std::lock_guard lock(refusals_lock);
  std::erase_if(refusals, [&](const WriteRefusal &known) {
    return known.call_key == refusal.call_key && known.folder == refusal.folder;
  });
  refusal.serial = ++serial;
  refusals.push_back(std::move(refusal));
  if (refusals.size() > 16) {
    refusals.erase(refusals.begin());
  }
}

std::vector<WriteRefusal> write_refusals()
{
  const std::lock_guard lock(refusals_lock);
  return refusals;
}

bool write_allowed(const std::string &path,
                   const WriteIntent operation,
                   const Change change,
                   const PathUse use,
                   const ResolveTrace &trace,
                   const std::vector<Identity> &chain,
                   const bool existing_entry,
                   const std::string *property)
{
  if (is_null_device_content_write(path, operation, change, use, trace)) {
    return true;
  }
  const WritePathInfo &info = *trace.write_info;
  const bool bulk = use == PathUse::WriterFolder || operation == WriteIntent::RemoveTree;
  const auto leaf = startup_leaf_key(path);
  const bool leaf_link = std::ranges::any_of(trace.links, [](const UnfollowedEntry &link) { return link.leaf; });
  /* Removing a hidden data file (removable_hidden): its own name and attribute are not judged, its folders are. */
  const bool removing_hidden = operation == WriteIntent::Remove && change != Change::Linked && !leaf_link &&
                               removable_hidden(leaf,
                                                info.hidden,
                                                !info.directory && !info.special && !info.executable &&
                                                    !info.multiply_linked && !info.unreadable);
  const size_t leaf_cut = path.find_last_of("/\\");
  const std::string_view judged = removing_hidden && leaf_cut != std::string::npos ?
                                      std::string_view(path).substr(0, leaf_cut + 1) :
                                      std::string_view(path);
  bool inner = (info.hidden && !removing_hidden) || info.unreadable || info.special || info.multiply_linked ||
               info.executable || (operation == WriteIntent::Executable && !info.directory) ||
               change == Change::Linked || (trace.opened_entry && protected_write_entry(*trace.opened_entry) &&
                                            !removing_hidden) ||
               (protected_write_name(leaf) && !removing_hidden);
#ifdef _WIN32
  inner |= path.find(':', 2) != std::string::npos || trace.spelling.find(':', 2) != std::string::npos;
#endif
  /* Hidden components are judged relative to the matched root: Angelo's own roots (a chat workspace, temp) may
   * live below a hidden or config folder (~/.config on Linux), and only what is below a root is the script's to
   * name. Every other root was refused at publication when hidden itself (admit_root). */
  std::vector<std::string_view> hidden_checked = {judged};
  for (const UnfollowedEntry &link : trace.links) {
    /* A path followed for judging must not authorize changing the link entry itself. */
    hidden_checked.push_back(link.path);
    inner |= link.leaf && (change == Change::Metadata || operation == WriteIntent::Remove ||
                           protected_write_name(startup_leaf_key(link.path)));
  }
  if (!trace.spelling.empty() && trace.spelling != path) {
    const std::string_view spelled_leaf = startup_leaf_key(trace.spelling);
    if (removing_hidden && key(spelled_leaf) == key(leaf)) {
      const size_t spelled_cut = trace.spelling.find_last_of("/\\");
      if (spelled_cut != std::string::npos) {
        hidden_checked.push_back(std::string_view(trace.spelling).substr(0, spelled_cut + 1));
      }
    }
    else {
      hidden_checked.push_back(trace.spelling);
      inner |= protected_write_name(spelled_leaf);
    }
  }
  const auto hidden_relative_to = [&](const WriteRoot *root) {
    return std::ranges::any_of(hidden_checked, [&](const std::string_view checked) {
      if (root) {
        const std::string checked_key = key(checked);
        for (const std::string_view prefix :
             {std::string_view(root->resolved), std::string_view(root->spelling)})
        {
          if (prefix.empty()) {
            continue;
          }
          const std::string prefix_key = key(prefix);
          if (checked_key.starts_with(prefix_key) &&
              (checked_key.size() == prefix_key.size() || prefix_key.back() == '/' ||
               prefix_key.back() == '\\' || checked_key[prefix_key.size()] == '/' ||
               checked_key[prefix_key.size()] == '\\'))
          {
            return hidden_write_path(std::string_view(checked_key).substr(prefix_key.size()));
          }
        }
      }
      return hidden_write_path(checked);
    });
  };

  if (!inner) {
    const WritePin &active_pin = current_write_pin();
    const bool job_frozen = active_pin && active_pin->job_scoped;
    const auto snapshot = write_roots_for_current_run();
    if (snapshot && !snapshot->roots.empty()) {
      size_t priority = snapshot->roots.size();
      std::string_view matched_directory;
      std::string_view directory = std::string_view(path).substr(0, info.nearest_length);
      size_t index = existing_entry ? 1 : 0;
      const bool self_directory_use =
          info.directory &&
          (use == PathUse::WriterFolder ||
           (operation == WriteIntent::Directory && change != Change::Moved) ||
           (change == Change::Content && operation != WriteIntent::Remove &&
            operation != WriteIntent::RemoveTree));
      if (self_directory_use) {
        directory = path;
        index = 0; /* Use a directory as a destination, an existing mkdir, or open(dir, opener=...). */
      }
      for (; index < chain.size() && !directory.empty() && priority != 0; ++index) {
        const auto candidates = snapshot->by_directory.find(chain[index]);
        if (candidates != snapshot->by_directory.end()) {
          for (const size_t candidate : candidates->second) {
            if (candidate >= priority) {
              break;
            }
            const WriteRoot &root = snapshot->roots[candidate];
            const bool direct = trace.parent == root.identity || directory == path;
            const bool folder_vouch_match =
                root.folder_vouch &&
                (use == PathUse::WriterFolder || use == PathUse::WriterFile) &&
                property != nullptr && !root.property.empty() && *property == root.property &&
                (key(path) == key(root.exact_path) || key(git_config::parent(path)) == key(root.exact_path));
            if (root.folder_vouch) {
              if (!folder_vouch_match) {
                continue;
              }
            }
            else if (!root.exact_path.empty() &&
                     (bulk || trace.parent != root.identity || key(path) != key(root.exact_path) ||
                      (property && !root.property.empty() && *property != root.property)))
            {
              continue;
            }
            const bool directory_op = info.directory || operation == WriteIntent::Directory;
            /* Non-recursive roots allow only direct file writes, never creating, removing, or
             * moving directories under them; still allow using the existing root itself as a
             * directory target (`os.makedirs(root, exist_ok=True)` or `open(root, ..., opener=...)`
             * such as Python 3.13's `tempfile.NamedTemporaryFile(dir=root)`). */
            const bool existing_root_self_use = self_directory_use && directory == path;
            if ((root.recursive || folder_vouch_match ||
                 (direct && !bulk && (!directory_op || existing_root_self_use))) &&
                at_published_directory(root, directory, trace.spelling))
            {
              if (!job_frozen &&
                  (root.kind == WriteRootKind::Derived || root.kind == WriteRootKind::Library) &&
                  (!BLI_thread_is_main() || !live_source_confirms_root(root)))
              {
                continue;
              }
              matched_directory = directory;
              priority = candidate;
              break;
            }
          }
        }
        const auto parent = git_config::parent(directory);
        if (parent == directory) {
          break;
        }
        directory = parent;
      }
      if (!matched_directory.empty()) {
        const WriteRoot &root = snapshot->roots[priority];
        const bool own = root.kind == WriteRootKind::Workspace || root.kind == WriteRootKind::Temp;
        /* A Windows-hidden folder below the matched root is the script's to name; one above it (AppData) is not. */
        inner = denied_name_below(judged.substr(std::min(matched_directory.size(), judged.size()))) ||
                info.hidden_length > matched_directory.size() || hidden_relative_to(own ? &root : nullptr) ||
                (bulk && info.directory && blocked_tree(path));
        if (!inner) {
          return true;
        }
      }
    }
  }
  /* The person's own render or bake (no run, PersonWriterScope) reports its refusal through its own job: never as an
   * agent script's card, and never with a grant for whichever chat draws next (S1 r2 review SHOULD-1). */
  const WritePin &pin = current_write_pin();
  const bool persons_own = person_writer_active() && (!pin || pin->person_job);
  if (info.record_refusal && info.nearest_directory && !persons_own) {
    std::string folder = path.substr(0, info.nearest_length);
    const auto parents = std::span<const Identity>(chain).subspan(existing_entry ? 1 : 0);
    const auto base = classify_write_base(folder, write_bases(), info.nearest_directory, parents);
    record_write_refusal({0,
                          pin ? pin->call_key : std::string(),
                          std::move(folder),
                          *info.nearest_directory,
                          !inner && !hidden_relative_to(nullptr) && info.hidden_length == 0 && !base.config,
                          base.recursive && !base.config});
  }
  return false;
}

}  // namespace blender::angelo_guard
