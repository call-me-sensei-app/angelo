/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * Where a path really is, for the confinement (doc/angelo/script_confinement.rst). No Python and no GIL: the file
 * gate calls it from any thread.
 *
 * A path is resolved the way the system resolves it: relative to the working folder or to the folder a descriptor
 * names, through every symbolic link, junction and `..` as far as it exists, `/dev/fd/N` and `/proc/self/fd/N` as the
 * file that descriptor has open. It is then compared with each root by key (the resolved spelling, folded to
 * lower case on macOS and Windows, whose file systems ignore case) and by folder identity (device and inode, or
 * volume and file index), so a firmlink, a hard-linked folder, a short name or another spelling of a root folder is
 * still that folder.
 */

#include <cstdint>
#include <cstdio>
#include <optional>
#include <string>
#include <utility>
#include <vector>

#include "bpy_angelo_guard_confine_changes.hh"
#include "bpy_angelo_guard_confine_remote.hh" /* `names_a_remote_file`: the judge refuses a remote name by its text. */

namespace blender::angelo_guard {

/** A folder's identity: (device, inode) on POSIX, (volume serial, file index) on Windows. */
using Identity = std::pair<uint64_t, uint64_t>;

/** The real path `path` names, or nothing when it cannot be resolved (refuse it). `dir_fd` >= 0: a relative path is
 * relative to that descriptor's folder. `path` is UTF-8. */
std::optional<std::string> resolve(const std::string &path, int dir_fd = -1);
/** Set when the last `resolve` on this thread failed because a link led under the automounter of every host
 * (`/net`, POSIX): the judge refuses that as the network, not as private. */
extern thread_local bool resolve_reached_network;
/** The path of the file a descriptor has open, or nothing (a pipe, a socket, an unknown descriptor). */
std::optional<std::string> descriptor_path(int descriptor);
/** Windows: the path of the file a raw handle has open (empty when a file's name can't be told), or nothing (not a
 * file's handle). Elsewhere: nothing. */
std::optional<std::string> handle_path(intptr_t handle);
/** The resolved path's key: lower case on macOS and Windows. */
std::string key(const std::string &resolved);
/** A resolved folder's key with its trailing separator trimmed, except at a filesystem root. */
std::string trimmed_key(const std::string &resolved);
/** The identities of every existing folder from `resolved` up to the root, nearest first. */
std::vector<Identity> ancestors(const std::string &resolved);
/** A folder's identity, or nothing when it does not exist or is not a folder. */
std::optional<Identity> folder_identity(const std::string &path);
/** Any existing entry's identity (a file or a folder), or nothing. */
std::optional<Identity> entry_identity(const std::string &path);
/** Angelo's own file access, past Blender's file gate (the confinement's own record): UTF-8 paths everywhere. */
FILE *open_ungated(const std::string &path, const char *mode);
/** Atomically puts `from` at `to`, replacing it. */
bool replace_ungated(const std::string &from, const std::string &to);

/** A set of permanent folders and held staging folders. Thread-safe. */
class Roots {
 public:
  /** Adds `folder`, resolved. `refusing` (a private, startup or tool-output root: one that refuses what it holds):
   * a folder that can't be resolved because it is on a share nobody connected (named after the first region) is
   * still held, by its full text, never dropped (dropping it would refuse less: review-confine-fixes-7a1bcdb652d
   * SHOULD-2), by the same spelling only (its text folded as a resolved key is: another spelling of that share, such
   * as its full domain name or an address, is not matched; looking the folder up to learn them would be the
   * connection the region rule forbids). Trusted and open roots drop such a folder, which refuses more.
   * Returns the resolved spelling when available. */
  std::optional<std::string> add(const std::string &folder, bool refusing = false);
  /** Seal a staging key before creation, then attach the verified directory's identity. Recovery can add
   * another spelling for an identity without releasing its existing spellings or taking a writer grant. */
  bool hold_staging(const std::string &folder_key,
                    std::optional<Identity> identity,
                    bool adopt = false);
  /** Cancel an unbound reservation, or retire all spellings of a directory proved removed by its descriptor. */
  bool remove_staging(const std::string &folder_key, std::optional<Identity> removed);
  /** Whether `resolved` is one of these folders or inside one (`chain`: its `ancestors`). */
  bool holds(const std::string &resolved, const std::vector<Identity> &chain) const;
  /** Whether `resolved` is a folder that holds one of these (a link to it reaches them). */
  bool above(const std::string &resolved) const;
  /** The key of the deepest of these folders that holds `resolved` by its spelling (never by identity: another
   * spelling of the folder is not it), or nothing. */
  std::optional<std::string> deepest(const std::string &resolved) const;
  /** Whether one of these folders is the folder `outer` (a key) or lies inside it, and holds `resolved`: by its
   * spelling, or by an identity in `chain` that is not in `outer_chain` (the identities strictly above `outer`). */
  bool inside_of(const std::string &resolved,
                 const std::string &outer,
                 const std::vector<Identity> &chain,
                 const std::vector<Identity> &outer_chain) const;
  size_t size() const;
  /** The key of the folder `name` directly inside one of these folders when it holds `resolved` by its spelling
   * (as `deepest`), or nothing (also for an empty `name`). */
  std::optional<std::string> child_holding(const std::string &resolved, const std::string &name) const;
  /** Whether the folder `folder_key` (a trimmed key) is directly inside one of these folders. */
  bool parent_of(const std::string &folder_key) const;

 private:
  std::vector<std::string> keys_;
  std::vector<Identity> ids_;
  std::vector<std::pair<std::string, std::optional<Identity>>> staging_;
};

/** Folder names that stay private anywhere below a chat's own folder (the native CLI profile families). Add-only.
 * Thread-safe. */
class Names {
 public:
  void add(const std::string &name);
  /** Whether a folder between the folder `outer` (a key) and `resolved`, or `resolved` itself, has one of these
   * names. */
  bool below(const std::string &resolved, const std::string &outer) const;
  /** Whether `name` (one folder's own name) is one of these, compared as keys are. */
  bool has(const std::string &name) const;

 private:
  std::vector<std::string> names_;
};

/** Folders named `<prefix>*` directly inside a parent folder. Add-only. Thread-safe. */
class Families {
 public:
  void add(const std::string &parent, const std::string &prefix);
  bool holds(const std::string &resolved) const;
  /** Whether a family's parent folder is `resolved` or lies inside it: a move of `resolved` carries the family. */
  bool parent_within(const std::string &resolved) const;
  /** Whether `id` is the identity of a family's parent folder, as it was when the family was added. */
  bool parent_identity(const Identity &id) const;

 private:
  std::vector<std::pair<std::string, std::string>> pairs_;
  std::vector<Identity> ids_;
};

/** Why a confined thread is refused `path`: none, a private root (any access), a startup root (a change), a
 * tool-output root (a change: files Angelo's own tools wrote there for scripts to read, such as downloads), or a
 * remote name (any access, by its text: `names_a_remote_file`). */
enum class Refusal { None, Private, Startup, ToolOutput, Network };

/* -------------------------------------------------------------------- */
/** \name The chat a confined region runs for (doc/angelo/script_confinement.rst, "Each chat's own folder")
 *
 * `run_confined` is asked about `<chat id>/<call id>` (the authority's key); the chat id names the chat whose script
 * runs, and that chat's folder (`<chat folders>/<chat id>`, `Folders::chat_parents`) is open to this thread only for
 * the region. A chat is held as a small handle (0: none), interned once, so a trampoline, a work item or a job can
 * carry it as a number.
 * \{ */

/** The handle of `chat_id` when it is a chat id (a canonical lower-case UUID), interned once; 0 otherwise. */
int chat_handle(const std::string &chat_id);
/** The chat id of a handle ("" for 0, an unknown one or a retired one). */
std::string chat_id_of(int handle);
/** The stable data provenance for a live handle, 0 for an unknown or retired handle. */
int chat_identity_of(int handle);
/** The live writer handle when its chat supplied all the steered path inputs, 0 otherwise. */
int chat_for_steered_write(int steering, int writing);
/** The chat `chat_id` was deleted: every handle it had is retired (no folder; a scope entering one runs for none),
 * and `chat_handle` interns it again under a new handle if it comes back (the break-it of 20b6e6f205f, SHOULD-1). */
void chat_retire(const std::string &chat_id);
/** The chat this thread's confined region runs for (0: none, so no chat's folder is open here). */
int run_chat();
/** The key `run_chat`'s id is compared by (`key`: folded as paths are); empty for none. */
const std::string &run_chat_key();
/** The key a chat's id is compared by, for any handle (as `run_chat_key` for this thread's); empty for none. */
std::string chat_key_of(int handle);
/** Enter a scope that runs for `handle` (0: for no chat); scopes nest and each is left in order. */
void run_chat_enter(int handle);
void run_chat_leave();
/** Whether every agent frame on this thread's stack, and every confined call it holds across a released GIL, was made
 * by chat `handle`'s own code (confine.cc: each agent code object keeps the chat whose code made it). A thread with
 * no readable Python stack answers by its calls held. */
bool frames_belong(int handle);
/** `run_chat` when every agent frame here is that chat's (`frames_belong`), else 0: what a region, a trampoline, a
 * work item or a job made now keeps (code of one chat running in another's region never takes that chat). */
int code_run_chat();
/** The chat a trampoline or a work item that captured `captured` runs for now: its own at the top of a thread; inside
 * another confined region only when that region runs for the same chat, else none (code of one chat never opens
 * another's folder through what it calls). */
int run_chat_for(int captured, bool already_confined);

class RunChat {
 public:
  explicit RunChat(const int handle)
  {
    run_chat_enter(handle);
  }
  ~RunChat()
  {
    run_chat_leave();
  }
  RunChat(const RunChat &) = delete;
  RunChat &operator=(const RunChat &) = delete;
};

/** \} */

/** The confinement's folders: private (never read or written), startup (never changed), tool output (never
 * changed; never trusted), chat folders' parents (`chat_parents`: each chat's own folder inside one lies in a
 * private folder, yet is used freely by a region that runs for that chat, `run_chat`, and by no other; below it a
 * private folder inside it, a family or a folder with a private name, `open_private_names`, stays private),
 * families, trusted (whose files are installed code). The deepest folder decides. One process-wide instance
 * (`folders()`). */
struct Folders {
  Roots private_roots;
  Roots startup_roots;
  Roots tool_roots;
  Roots chat_parents;
  Names open_private_names;
  Roots trusted_roots;
  Families families;

  /** `write`: any change, and `change` what it does (what the record keeps: bpy_angelo_guard_confine_changes.hh);
   * `link_target`: the target of a new link (it may not reach into or above a root). */
  Refusal judge(const std::string &path,
                bool write,
                int dir_fd = -1,
                bool link_target = false,
                Change change = Change::Content) const;
  /** What `judge` would refuse a confined thread of chat `chat` (a handle; 0: none) changing `path`, with nothing
   * noted (no change record, no refusal state): for a write a script steered, which never lands where that chat's
   * script itself could not write (doc/angelo/script_confinement.rst, "Writers that read their path from data"). */
  Refusal steered(const std::string &path, int chat) const;
  /** Whether `path` lies in the folder that holds every chat's own folder (or can't be resolved): an Angelo job's
   * write there is its own only under a root its code named (the review of 84b94a1a65c, S4). */
  bool in_chat_folders(const std::string &path) const;
  /** Where `path` lies, for `judge` and `steered`: its refusal from the roots alone, with the folder of the chat
   * keyed `chat_key` open (`by_code`: only while every agent frame here is the run chat's, `frames_belong`;
   * `replaces`: a move or a link onto the path, refused at that folder's own name;
   * `resolved` set once it resolves; `unreadable`, when given, set for a Windows link walk that can't be told). */
  Refusal place(const std::string &path,
                bool write,
                int dir_fd,
                bool link_target,
                const std::string &chat_key,
                std::optional<std::string> &resolved,
                bool *unreadable,
                bool by_code,
                bool replaces) const;
  bool trusted(const std::string &path) const;
  /** Whether code at `path` is the agent's, whoever loads it (bpy_angelo_guard_confine_hook.cc): a file a confined
   * thread wrote, moved or linked, or in a folder it moved, linked or filled (`changes_made`); outside installed
   * folders also a file with the identity or content of one it wrote or moved; or tool output. */
  bool agent_made(const std::string &path) const;
  /** Whether a confined script authored the file at `path` (changes_wrote: by identity and path, never by bytes). */
  bool script_wrote(const std::string &path) const;
  /** Whether C's change record says a script made, wrote, moved or linked `path` (this or an earlier session), by
   * path only: where `path` resolves, and its own name below its resolved parent (a link is recorded at its name).
   * Unlike `agent_made`, never the tool-output folders, which no script writes. */
  bool script_changed(const std::string &path) const;
  /** Why a confined MOVE of `path` (its source; relative to `dir_fd` when not -1, POSIX) is refused, or null: it is,
   * or holds at any depth, a link (`move_tree_verdict`), or it holds a folder these protect, which would then lie at
   * a path no root names: a private, startup or tool-output root, a family's parent, or (at or below an open folder)
   * a folder with a private name (doc/angelo/script_confinement.rst, "A script moves no protected folder"). Used
   * for every confined move: the
   * audit events (`os.rename`, `os.replace`, `shutil.move`) and Blender's own (`BLI_FileGate::move_refused`). */
  const char *move_refusal(const std::string &path, int dir_fd = -1) const;
  /** Whether the folder `folder_key` may be recorded whole: none of these roots lies in it. */
  bool compactable(const std::string &folder_key) const;
  /** The person forgets what scripts changed in `folder` (`changes_forget`); -2: not a folder. */
  int forget(const std::string &folder) const;
};

Folders &folders();
/** A moved path as the move names its entry: trailing separators dropped (a root's own kept), so a look at it never
 * follows its last component (`Folders::move_refusal`). */
std::string move_source_spelling(const std::string &path);
/** How a move's source is asked of the network check: on POSIX a bare name as `./name`, so its folder is what is
 * looked up and the name itself is never followed (`dir_fd` given: as it is); on Windows as given (a drive-relative
 * name is relative to its drive's own working folder). */
std::string move_lookup_spelling(const std::string &entry, int dir_fd);

/** Whether a lookup of `path` (a stat, exists, folder or file test, readlink; `follow_last`: its last component
 * followed; `dir_fd` >= 0: relative to that folder, POSIX) would reach the network: Network for a remote name, a link
 * to a share nobody connected (Windows) or a step into a folder of the automounter's maps of any host (POSIX);
 * Private where the link walk can't tell (Windows); None otherwise. No private folder is judged
 * (bpy_angelo_guard_confine_wrap_lookup.cc). */
Refusal network_lookup(const std::string &path, int dir_fd, bool follow_last);
/** Forget the folders `network_lookup` resolved on POSIX (a region's start, and every change that can put a link
 * where a folder was: a judged move, removal or link, or Blender's own move). */
void lookup_cache_forget();
/** Set by the last `judge` on this thread when it refused a change only because it couldn't be recorded. */
extern thread_local bool judged_unrecorded;
/** Set when the last judge or lookup on this thread was refused because where the path leads can't be told (a link
 * it can't read, or a target it won't follow): `refuse` says so, not "private" (break-it-confine-reparse-b7d499c
 * re-read NIT). */
extern thread_local bool judged_unreadable;

}  // namespace blender::angelo_guard
