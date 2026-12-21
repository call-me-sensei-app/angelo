/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file The resolved-path write judge, callable from Blender's file and writer threads. */

#include <mutex>
#include <optional>
#include <shared_mutex>
#include <string>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"
#include "bpy_angelo_guard_file_rollback.hh"

#ifndef _WIN32
#  include <fcntl.h>

#  include "bpy_angelo_guard_confine_write_parent.hh"
#endif

namespace blender::angelo_guard {

bool confined_now();
int writing_chat();

static std::vector<Identity> folders_above(const std::string &folder)
{
  std::vector<Identity> chain = ancestors(folder);
  const std::optional<Identity> own = folder_identity(folder);
  if (own && !chain.empty() && chain.front() == *own) {
    chain.erase(chain.begin());
  }
  return chain;
}

thread_local bool judged_unrecorded = false;
thread_local bool resolve_reached_network = false; /* paths.hh */
thread_local bool judged_unreadable = false;       /* paths.hh */

Refusal Folders::judge(const std::string &path,
                       bool write,
                       int dir_fd,
                       bool link_target,
                       Change change,
                       PathUse use,
                       WriteIntent intent,
                       const std::string *property) const
{
  return judge_impl(path, write, dir_fd, link_target, change, use, intent, nullptr, property);
}

#ifndef _WIN32
Refusal Folders::prepare_write_open(const std::string &path, OpenFileParent &parent) const
{
  const WriteIntent intent = (parent.flags_ & O_CREAT) ? file_mode_intent(parent.mode_) :
                                                       WriteIntent::UnchangedMode;
  const Refusal result = judge_impl(path, true, -1, false, Change::Content, PathUse::Script, intent, &parent);
  parent.admitted_ = result == Refusal::None;
  return result;
}
#endif

Refusal Folders::judge_impl(const std::string &path,
                            const bool write,
                            const int dir_fd,
                            const bool link_target,
                            const Change change,
                            const PathUse use,
                            const WriteIntent intent,
                            OpenFileParent *opened_parent,
                            const std::string *property) const
{
  judged_unrecorded = false;
  judged_unreadable = false;
  network_refusal_begin(path);
  if (names_a_remote_file(path)) {
    return Refusal::Network; /* By its text, before anything resolves (and so connects to) it. */
  }
  if (write && (change == Change::Moved || change == Change::Linked || change == Change::Metadata)) {
    links_changed(); /* What may move, appear or go: no thread trusts a folder it found plain before (M5). */
  }
  ResolveTrace trace;
  GitAncestors git;
  WritePathInfo write_info;
  const bool writer = use == PathUse::WriterFile || use == PathUse::WriterFolder;
  if (restrict_writes_ && write && change != Change::Named) {
    const bool running = current_write_pin() || confined_now();
    if (running || writer || use == PathUse::Preview || use == PathUse::ScriptWorker) {
      trace.write_info = &write_info;
      write_info.record_refusal = running || use != PathUse::Preview;
    }
  }
  const bool check_startup = write || link_target;
  /* S1: Git's own names are held inside every work folder by name (write_allowed's inner rules); the per-repository
   * Git policy that read each repository's configuration is retired, so no Git ancestry is collected. */
  trace.git = nullptr;
  trace.require_openable_parent = opened_parent != nullptr;
  /* On Windows strict mode walks reparses before it opens the full path. That walk also supplies the write trace. */
  const std::optional<std::string> resolved = resolve(path, dir_fd, check_startup ? &trace : nullptr, strict_lookups());
  if (!resolved) {
    /* Fail closed: what cannot be resolved is not opened while confined (through a link into /net: the network). */
    return resolve_reached_network ? Refusal::Network : Refusal::Private;
  }
#ifndef _WIN32
  if (opened_parent && !opened_parent->bind(*resolved, trace)) {
    return Refusal::Private;
  }
#endif
  const bool check_policy = policy_roots.size() > 0;
  std::optional<Identity> file;
  std::vector<Identity> chain;
  if (trace.resolved_ancestors) {
    chain = std::move(trace.resolved_ancestors->chain);
    file = trace.resolved_ancestors->entry;
  }
  else {
    chain = ancestors(*resolved, (check_startup || check_policy) ? &file : nullptr, trace.git,
                      check_startup ? &trace.parent : nullptr, trace.write_info);
  }
  const bool puts_here = write && (change == Change::Moved || change == Change::Linked);
  std::shared_lock publication(startup_publication_mutex_, std::defer_lock);
  if (check_startup || writer) {
    publication.lock();
  }
  Refusal write_verdict = Refusal::None;
  if (writer) {
    /* Preserve the tagged writer's startup verdict when both startup and private holds apply. */
    write_verdict = write_refusal(*resolved, chain, file, trace, git, check_startup, puts_here, change, use, intent);
    if (is_startup_refusal(write_verdict)) {
      return write_verdict;
    }
  }
  /* The folder of the chat this region runs for is open here, and only here: every other chat's folder is still
   * inside the private folder that holds them all. No folder is open to every region.
   * For native writers running on TBB/WM job worker threads, `writing_chat()` carries the originating job's chat
   * (already checked against `steering` in `steered_refused` and verified by `code_run_chat()` at job start). */
  const int active_chat = writer ? writing_chat() : run_chat();
  const std::string active_chat_key = writer ? chat_key_of(active_chat) : run_chat_key();
  std::optional<std::string> open = chat_parents.child_holding(*resolved, active_chat_key);
  if (open && (!writer || confined_now()) && !frames_belong(active_chat)) {
    open.reset(); /* Code of another chat (or of none) on the stack: this chat's folder is not open to it (MUST-1). */
  }
  if (open && puts_here && key(*resolved) == *open) {
    /* Nothing a script moves or links takes the folder's own name (a link there would lead Angelo's own later writes
     * elsewhere: the break-it of 20b6e6f205f, NIT-8). */
    return Refusal::Private;
  }
  if (open) {
    /* Inside its chat's own folder (it lies in a private one): private only below it. */
    if (families.holds(*resolved) || open_private_names.below(*resolved, *open) ||
        private_roots.inside_of(*resolved, *open, chain, folders_above(*open)))
    {
      return Refusal::Private;
    }
  }
  else if (const std::optional<std::string> trusted = trusted_roots.deepest(*resolved);
           trusted && startup_roots.holds(*resolved, chain, file, true))
  {
    /* Installed/user resource folders that lie inside an app-data private root (on macOS,
     * ~/Library/Application Support/Angelo/5.3/{scripts,extensions,datafiles,config} inside
     * storage.data_directory()): readable as installed code and refused as Startup on every write,
     * while any private folder at or below them (5.3/config/angelo-agent, profiles, families) stays Private. */
    if (families.holds(*resolved) || open_private_names.below(*resolved, *trusted) ||
        private_roots.inside_of(*resolved, *trusted, chain, folders_above(*trusted)))
    {
      return Refusal::Private;
    }
  }
  else if (private_roots.holds(*resolved, chain) || families.holds(*resolved)) {
    return Refusal::Private;
  }
  /* A deny-read rule: any access, inside an open folder too, and no link aimed into or above a denied folder. */
  if (policy_roots.holds(*resolved, chain, file) || policy_globs.holds(*resolved) ||
      (link_target && policy_roots.above(*resolved)))
  {
    return Refusal::Policy;
  }
  if (link_target &&
      (private_roots.above(*resolved) || startup_roots.above(*resolved) || os_startup_roots.above(*resolved) ||
       tool_roots.above(*resolved)))
  {
    return Refusal::Private;
  }
  if (write && (use == PathUse::WriterFolder || intent == WriteIntent::RemoveTree) &&
      (private_roots.above(*resolved) || policy_roots.above(*resolved) || families.parent_within(*resolved)))
  {
    return Refusal::Private;
  }
  if (!writer && check_startup) {
    write_verdict = write_refusal(*resolved, chain, file, trace, git, check_startup, puts_here, change, use, intent);
  }
  if (write_verdict != Refusal::None) {
    return write_verdict;
  }
  if (trace.write_info && !write_allowed(*resolved, intent, change, use, trace, chain, file.has_value(), property)) {
    return Refusal::Outside;
  }
  /* Snapshot before write for active file-effect rollback transactions (skip PathUse::Preview
   * read-only probes so scripts calling judge_path cannot exhaust the backup budget, and run
   * BEFORE changes_note so a refused backup never pollutes angelo_agent_changed.txt). */
  if (write && use != PathUse::Preview && (confined_now() || writer) &&
      !file_rollback_before_write(*resolved, change))
  {
    judged_unrecorded = true;
    return Refusal::Private;
  }
  if (write && !changes_note(trimmed_key(*resolved), change, [this](const std::string &folder) {
        return compactable(folder);
      }))
  { /* Code read from here later is the agent's (agent_made). */
    judged_unrecorded = true; /* `refuse` says why (bpy_angelo_guard_confine.cc). */
    return Refusal::Private;
  }
  return Refusal::None;
}

Refusal Folders::steered(const std::string &path, const int chat) const
{
  if (names_a_remote_file(path)) {
    return Refusal::Network;
  }
  std::optional<std::string> resolved;
  return place(path, true, -1, false, chat_key_of(chat), resolved, nullptr, false, false);
}

bool Folders::in_chat_folders(const std::string &path) const
{
  const std::optional<std::string> resolved = resolve(path, -1);
  return !resolved || chat_parents.holds(*resolved, ancestors(*resolved));
}

Refusal Folders::place(const std::string &path,
                       const bool write,
                       const int dir_fd,
                       const bool link_target,
                       const std::string &chat_key,
                       std::optional<std::string> &resolved,
                       bool *unreadable,
                       const bool by_code,
                       const bool replaces) const
{
  ResolveTrace trace;
  const bool check_startup = write || link_target;
  resolved = resolve(path, dir_fd, check_startup ? &trace : nullptr, strict_lookups());
  if (!resolved) {
    if (unreadable != nullptr && judged_unreadable) {
      *unreadable = true;
    }
    return resolve_reached_network ? Refusal::Network : Refusal::Private;
  }
  const bool check_policy = policy_roots.size() > 0;
  std::optional<Identity> file;
  std::vector<Identity> chain;
  if (trace.resolved_ancestors) {
    chain = std::move(trace.resolved_ancestors->chain);
    file = trace.resolved_ancestors->entry;
  }
  else {
    chain = ancestors(*resolved, (check_startup || check_policy) ? &file : nullptr, nullptr,
                      check_startup ? &trace.parent : nullptr);
  }
  std::optional<std::string> open = chat_parents.child_holding(*resolved, chat_key);
  if (open && by_code && !frames_belong(run_chat())) {
    open.reset();
  }
  if (open && replaces && key(*resolved) == *open) {
    return Refusal::Private;
  }
  if (open) {
    if (families.holds(*resolved) || open_private_names.below(*resolved, *open) ||
        private_roots.inside_of(*resolved, *open, chain, folders_above(*open)))
    {
      return Refusal::Private;
    }
  }
  else if (private_roots.holds(*resolved, chain) || families.holds(*resolved)) {
    return Refusal::Private;
  }
  if (policy_roots.holds(*resolved, chain, file) || policy_globs.holds(*resolved) ||
      (link_target && policy_roots.above(*resolved)))
  {
    return Refusal::Policy;
  }
  if (link_target &&
      (private_roots.above(*resolved) || startup_roots.above(*resolved) || os_startup_roots.above(*resolved) ||
       tool_roots.above(*resolved)))
  {
    return Refusal::Private;
  }
  if (check_startup) {
    std::shared_lock publication(startup_publication_mutex_);
    GitAncestors git;
    const Refusal verdict = write_refusal(
        *resolved, chain, file, trace, git, check_startup, replaces, Change::Content, PathUse::Script,
        WriteIntent::Unknown);
    if (verdict != Refusal::None) {
      return verdict;
    }
  }
  return Refusal::None;
}

}  // namespace blender::angelo_guard
