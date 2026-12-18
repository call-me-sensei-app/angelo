/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * The record of paths the person named for Angelo's own code to write (bpy_angelo_guard_confine_vouches.cc).
 * No Python here: the gtests use it directly.
 */

#pragma once

#include <cstddef>
#include <cstdint>
#include <string>

namespace blender::angelo_guard::vouches {

/** RUN: a program Angelo found or the person chose, to start only (`add_program`): never a write vouch.
 * PROJECT: a human-chosen project save folder (startup or active File Browser pick): kept for the process, cleared only by `forget_project`. */
enum class Scope { Session, Call, Pick, Typed, Root, Run, Project };

/** What a path is now, without following a link at its last part: a regular file's identity and link count. */
struct Facts {
  bool exists = false;
  bool directory = false;
  bool link = false; /* A symbolic link, or on Windows a name-surrogate reparse point (or unreadable reparse tag). */
  uint64_t links = 0;
  uint64_t device = 0;
  uint64_t number[2] = {0, 0};
  uint64_t size = 0;      /* Its content's length, */
  int64_t modified = 0;   /* when that content was last written (ns), */
  int64_t changed = 0;    /* and when the file last changed at all (ns; Windows: its change time). */
};

Facts facts_of(const std::string &path);
/** Record `key` (a resolved key from writable_paths.cc) with the file's current identity. */
bool add(const std::string &key,
         const Facts &facts,
         bool folder,
         bool recursive,
         Scope scope,
         const std::string &tag,
         const std::string &setting = {},
         const std::string &document = {},
         bool changed = false,
         const std::string &previous_key = {},
         const std::string &previous_setting = {},
         const std::string &previous_document = {});
/** Whether an entry covers `key`: that file by its name, or one inside a folder named for it. Never a TYPED entry:
 * those count only for the writer that reads their property (`matches_typed`). A PICK entry only with `picks`
 * (an unconfined caller: writable_access.cc). */
bool matches(const std::string &key, const Facts &now, bool picks = true);
/** Whether the person typed `key` (that file, or its folder) into the property `tag` names. */
bool matches_typed(const std::string &key, const std::string &tag);
/** Whether any typed confirmation exists (lock-free O(1), no filesystem work). */
bool has_any_typed();
/** Whether recording this setting would cover the file or its immediate folder. */
bool typed_path_covers(const std::string &key, const std::string &setting, bool folder);
/** Exact setting and path context, for writers that supply their own derivation. */
bool matches_typed_value(const std::string &key,
                         const std::string &tag,
                         const std::string &setting,
                         const std::string &document,
                         bool require_change = false);
/** Whether a file named for the session lies directly in `folder` (a resolved key), or anywhere below it. */
bool file_named_in(const std::string &folder, bool at_any_depth);
/** Whether `now` is the very file (by identity) a file entry named. */
bool identity_named(const Facts &now);
/** Whether a file entry names the program at `key` and `now` is that very file, unchanged since it was named
 * (identity, size, modified and changed times): a program rewritten in place or replaced never runs on it. */
bool program_named(const std::string &key, const Facts &now);
/** Record the program at `key` to start only (Scope::Run): never matched by `matches` or `identity_named`, so it
 * never widens what a writer may write. With `keep_captured` (a script region has run), an entry already there keeps
 * the facts it captured: a program changed since is refused (false), never blessed by being found again. A record is
 * never forgotten or trimmed in this process; past PROGRAMS_KEPT a new program is refused (false). */
bool add_program(const std::string &key, const Facts &facts, bool keep_captured);
/** Whether a program recorded at `key` (Scope::Run) is no longer the file it captured: what its refusal says. */
bool program_changed(const std::string &key, const Facts &now);
/** Whether an active File Browser pick (`Scope::Pick`) confirmed this exact folder key. */
bool pick_matches(const std::string &key);
/** Forget a human-chosen project folder (`Scope::Project`) matching `key`. */
void forget_project(const std::string &key);
/** Forget a named path (narrowing): never a program's record (Scope::Run) or a fixed folder (Scope::Root), which only
 * a new process starts afresh. Neither is trimmed either. */
void forget(const std::string &key, bool folder, bool calls_only);
void forget_scope(Scope scope);
void forget_tag(const std::string &tag);
size_t count();

}  // namespace blender::angelo_guard::vouches
