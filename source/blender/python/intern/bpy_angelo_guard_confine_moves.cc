/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * What a confined move may carry (`Folders::move_refusal`, doc/angelo/script_confinement.rst, "A script moves no
 * protected folder"). No Python: callable from any thread.
 *
 * A protected folder (private, startup, tool output) is named by its path as well as held by its identity. A move
 * of a folder above one carries it to a path no root names, so the same rule that keeps a new link from reaching
 * into or above a root (`Folders::judge`, `link_target`) applies to what a move takes along: a confined move whose
 * source holds a protected folder is refused, matched by path and by identity (another spelling of the same folder,
 * or one Angelo's own code moved since it was named, is the same folder). A move of a protected folder itself, or of
 * anything inside one, is refused by `judge` as a write there.
 */

#include <cstddef>
#include <optional>
#include <shared_mutex>
#include <string>
#include <string_view>
#include <vector>

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_tree.hh"
#include "bpy_angelo_guard_confine_winpath.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

namespace blender::angelo_guard {

/* The refusals' texts (bpy_angelo_guard_confine.cc; the internal header that declares them needs Python's). */
extern const char *const NETWORK;
extern const char *const PRIVATE;

const char *move_tree_refusal(const TreeVerdict verdict)
{
  switch (verdict) {
    case TreeVerdict::Plain:
      return nullptr;
    case TreeVerdict::Link:
      return "An agent script can't move a folder that holds a symbolic link, junction or mounted folder: a path "
             "checked before the move could then lead through it. Move the files inside it instead.";
    case TreeVerdict::TooLarge:
      return "An agent script can't move a folder this large (more than 100000 entries, or folders nested more than "
             "128 deep): it can't be checked for links. Move its contents in parts instead.";
    case TreeVerdict::Unreadable:
      return "An agent script can't move this folder: a folder inside it can't be read to check it for links.";
    case TreeVerdict::Network:
      return "An agent script can't move this folder: its path leads to the network.";
    case TreeVerdict::Protected:
      return "An agent script can't move a folder that holds a folder Angelo protects (its private state, a startup "
             "folder or files its tools saved): moved, it would no longer be protected where Angelo writes. Move the "
             "other files inside it instead.";
  }
  return "An agent script can't move this folder.";
}

#ifdef _WIN32
static bool separator(const char c)
{
  return c == '/' || c == '\\';
}
static const char SEP = '\\';
#else
static bool separator(const char c)
{
  return c == '/';
}
static const char SEP = '/';
#endif

std::string move_source_spelling(const std::string &path)
{
  std::string result = path;
  while (result.size() > 1 && separator(result.back())) {
#ifdef _WIN32
    if (result.size() == 3 && result[1] == ':') {
      break; /* `C:\` stays the drive's root (Windows only: elsewhere `x:` is a name). */
    }
#endif
    result.pop_back();
  }
  return result;
}

std::string move_into_directory(const std::string &source, const std::string &directory)
{
  const std::string entry = move_source_spelling(source);
#ifdef _WIN32
  const auto drive_only = [](const std::string &path) { return path.size() == 2 && path[1] == ':'; };
  const size_t drive = entry.size() > 1 && entry[1] == ':' ? 2 : 0;
  const size_t cut = entry.find_last_of("/\\");
  const bool join_directly = drive_only(directory) || separator(directory.back());
#else
  const size_t drive = 0;
  const size_t cut = entry.find_last_of(SEP);
  const bool join_directly = separator(directory.back());
#endif
  return directory + (join_directly ? "" : std::string(1, SEP)) +
         entry.substr(cut == std::string::npos ? drive : cut + 1);
}

std::string move_lookup_spelling(const std::string &entry, const int dir_fd)
{
#ifdef _WIN32
  (void)dir_fd;
  return entry; /* As given: `C:name` is relative to drive C's own working folder, not the process's. */
#else
  if (dir_fd >= 0) {
    return entry;
  }
  for (const char c : entry) {
    if (separator(c)) {
      return entry;
    }
  }
  return std::string(".") + SEP + entry; /* A bare name: its folder is the working folder, looked at as such. */
#endif
}

/** The source's own path: its folder resolved, its last name as given, never followed (a link there is refused
 * before, and resolving through it would look where it leads). Windows: the source as given, named by a handle that
 * follows nothing (its 8.3 alias, case, drive-relative form and literal trailing dots as the file system reads them);
 * nothing when it can't be named. */
static std::optional<std::string> resolve_unfollowed(const std::string &source,
                                                      const int dir_fd,
                                                      ResolveTrace &trace)
{
#ifdef _WIN32
  const std::string spelled = final_path(source);
  if (spelled.empty() || !resolve(source, dir_fd, &trace, true)) {
    return std::nullopt;
  }
  return spelled;
#else
  size_t cut = std::string::npos;
  for (size_t i = source.size(); i-- > 0;) {
    if (separator(source[i])) {
      cut = i;
      break;
    }
  }
  const std::string tail = cut == std::string::npos ? source : source.substr(cut + 1);
  if (tail.empty() || tail == "." || tail == "..") {
    return resolve(source, dir_fd, &trace); /* No name of its own to keep: the root, `.` or `..`. */
  }
  const std::string head = cut == std::string::npos ? std::string(".") :
                           cut == 0                 ? source.substr(0, 1) :
                                                      source.substr(0, cut);
  const std::optional<std::string> base = resolve(head, dir_fd, &trace);
  if (!base) {
    return std::nullopt;
  }
  if (!trace.spelling.empty()) {
    trace.spelling += separator(trace.spelling.back()) ? tail : SEP + tail;
  }
  return separator(base->back()) ? *base + tail : *base + SEP + tail;
#endif
}

const char *Folders::move_refusal(const std::string &given,
                                  const int dir_fd,
                                  const std::string &destination,
                                  const int destination_fd,
                                  WriteIntent *r_intent,
                                  bool *r_rename_only) const
{
  if (r_rename_only) {
    *r_rename_only = false;
  }
  if (given.empty()) {
    return nullptr;
  }
  /* The entry itself, never what a trailing separator would make the system follow. */
  const std::string path = move_source_spelling(given);
  /* The network first, before anything looks the path up (a lookup through a link to a share or the automounter
   * would connect): the canonical refusal, which names nothing. */
  switch (network_lookup(move_lookup_spelling(path, dir_fd), dir_fd, false)) {
    case Refusal::Network:
      return NETWORK;
    case Refusal::None:
      break;
    default:
      judged_unreadable = true; /* Where a link on the way leads can't be told: said as such. */
      return PRIVATE;
  }
  /* A source that is itself a link: refused before anything follows it (the walk would too, after the lookups). */
  if (last_component_links(path, dir_fd)) {
    return move_tree_refusal(TreeVerdict::Link);
  }
  const char *protected_text = move_tree_refusal(TreeVerdict::Protected);
  ResolveTrace from_trace;
  const std::optional<std::string> resolved = resolve_unfollowed(path, dir_fd, from_trace);
  if (!resolved) {
    judged_unreadable = true; /* Where the source is can't be told: refused, as a path `judge` can't resolve. */
    return PRIVATE;
  }
  ResolveTrace into_trace;
  into_trace.parent_identities = false;
  std::optional<std::string> into;
  if (!destination.empty()) {
    if (names_a_remote_file(destination)) {
      return NETWORK;
    }
    into = resolve(destination, destination_fd, &into_trace, true);
    if (!into) {
      return resolve_reached_network ? NETWORK : PRIVATE;
    }
  }
  const auto startup_entry = [](const std::string &resolved,
                                const ResolveTrace &trace,
                                const std::string &suffix) {
    return startup_name(key(move_source_spelling(resolved) + suffix)) ||
           (!trace.spelling.empty() && startup_name(key(move_source_spelling(trace.spelling) + suffix)));
  };
  if (startup_entry(*resolved, from_trace, {}) || (into && startup_entry(*into, into_trace, {}))) {
    return protected_text;
  }
  std::shared_lock publication(startup_publication_mutex_);
  {
    /* By path: a root at or below the source (a root named before its folder exists has no identity yet). Through
     * `above` and `holds` only: they are what every kind of root a `Roots` keeps answers to. */
    if (private_roots.above(*resolved) || policy_roots.above(*resolved) || policy_globs.above(*resolved) ||
        startup_roots.above(*resolved) || os_startup_roots.above(*resolved) || tool_roots.above(*resolved) ||
        families.parent_within(*resolved))
    {
      return protected_text;
    }
    /* The source itself by identity: another spelling of a family's parent (a root itself is `judge`'s, a write
     * there). */
    if (const std::optional<Identity> own = folder_identity(*resolved)) {
      if (families.parent_identity(*own)) {
        return protected_text;
      }
    }
  }
  /* S1: a work folder's `.git` and Git's hook names are held by name (`protected_write_name`, in the walk below);
   * no per-repository Git policy is consulted. The walk still needs the source's parent. */
  ancestors(*resolved, nullptr, nullptr, &from_trace.parent);
  if (into && r_intent) {
    const PathInfo source = path_info(*resolved, false);
    *r_intent = source.kind == EntryKind::Directory ? WriteIntent::Directory :
                source.kind != EntryKind::File     ? WriteIntent::Unknown :
                source.executable                  ? WriteIntent::Executable :
                                                     WriteIntent::NonExecutable;
  }
  /* Every folder inside, in the one walk that also looks for links: by identity (a root or a family's parent spelled
   * another way, or moved by Angelo's own code since it was named), and a privately named folder where it is
   * private, below the folder of the chat this region runs for (the rule `judge` applies: no other folder is open,
   * so nowhere else is a name private rather than the whole folder). */
  const bool has_policy_globs = policy_globs.size() > 0;
  const ProtectedEntry check = [&, this](const WalkEntry &found) {
    const std::string suffix = SEP + found.relative;
    if (has_policy_globs && policy_globs.holds(*resolved + suffix)) {
      return true;
    }
    /* A whole checkout or package project carries its own startup names. A trash operation
     * has no checked destination and may not carry these names away. */
    const bool was_startup = startup_entry(*resolved, from_trace, suffix);
    if ((was_startup && !into) || (into && !was_startup && startup_entry(*into, into_trace, suffix)))
    {
      return true;
    }
    const bool holds_unwritable = restrict_writes_ &&
                                  (protected_write_name(found.name) ||
                                   protected_write_entry(path_info(*resolved + suffix, false)));
    if (holds_unwritable && !into) {
      return true; /* Trash has no verified destination. */
    }
    if ((was_startup || holds_unwritable) && r_rename_only) {
      *r_rename_only = true;
    }
    if (found.identity) {
      /* `holds` with no path, only this identity as the chain: is it the identity of one of the roots. */
      const std::vector<Identity> chain{*found.identity};
      if (private_roots.holds(std::string(), chain) || policy_roots.holds(std::string(), chain) ||
          startup_roots.holds(std::string(), chain) || os_startup_roots.holds(std::string(), chain) ||
          tool_roots.holds(std::string(), chain) || families.parent_identity(*found.identity))
      {
        return true;
      }
    }
    if (!found.identity || !open_private_names.has(found.name)) {
      return false;
    }
    const std::string entry = *resolved + SEP + found.relative;
    const std::optional<std::string> open = chat_parents.child_holding(entry, run_chat_key());
    return open && open_private_names.below(entry, *open);
  };
  const TreeVerdict verdict = move_tree_verdict(path, dir_fd, MOVE_TREE_LIMIT, nullptr, &check);
  return verdict == TreeVerdict::Network ? NETWORK : move_tree_refusal(verdict);
}

}  // namespace blender::angelo_guard
