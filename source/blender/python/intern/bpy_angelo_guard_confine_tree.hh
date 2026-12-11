/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * Whether a folder a confined script moves holds a link (break-it-confine-reparse-b7d499c head-7 M6, the reviewer's
 * general fix; doc/angelo/script_confinement.rst, "Network"). No confined code makes a link (hook.cc `link_refused`)
 * or moves one; a move of a folder that holds one at any depth would put that link at a new path, where an open
 * judged before the move, a read Blender makes later (an image's pixels, a UDIM tile, a cache, a sequence) or a
 * native library's own open could go through it. So such a move is refused, and no lock is held between a judge
 * and its open. The walk follows nothing; it fails closed when it can't read a folder or the tree is larger than
 * `MOVE_TREE_LIMIT` entries.
 */

#include <cstddef>
#include <cstdint>
#include <functional>
#include <optional>
#include <string>
#include <utility>

#include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

/** Entries (files and folders) a moved folder may hold and still be checked; above it the move is refused. */
constexpr size_t MOVE_TREE_LIMIT = 100000;

enum class TreeVerdict {
  Plain,      /* Not a folder (a file, nothing there), or a folder with no link inside. */
  Link,       /* The path, or something inside it, is a symbolic link, junction, mount point or another file system. */
  TooLarge,   /* More than the limit of entries: not checked, refused. */
  Unreadable, /* A folder inside can't be read: refused. */
  Network,    /* The path itself leads to the network (`network_lookup`): nothing was walked. */
  Protected,  /* The folder holds a protected one (`protected_entry`: `Folders::move_refusal`'s roots, family
               * parents, a privately named folder below the chat's workspace). */
};

/** An entry the walk found. Directory identities are collected by the walk before it opens them. */
struct WalkEntry {
  const std::string &relative;
  const std::string &name;
  std::optional<Identity> identity;
};
/** Whether an entry the walk found is protected at its source or at its effective destination. */
using ProtectedEntry = std::function<bool(const WalkEntry &entry)>;

/** Registration's snapshot of startup origins. An empty identity denotes a symlink or junction. Direct walks
 * record every regular file's identity. Recursive walks record regular files with more than one hard link. */
using StartupAlias = std::function<void(const std::string &path, std::optional<Identity>)>;

struct PathInfo;
/** Observe each directory's metadata before enumerating it for a reusable alias walk. */
using StartupDirectory = std::function<void(const std::string &relative, const PathInfo &info)>;

/**
 * What a move of `path` (UTF-8; relative to `dir_fd` when that is not -1, POSIX only) would carry. Windows: a
 * reparse point whose tag is a name surrogate (a symbolic link, junction, mount point, WSL link) is a link; one that
 * keeps its own data (a cloud placeholder, a deduplicated file) is not. POSIX: a symbolic link, or a folder on
 * another device (a mount inside the tree). The path is asked of the network check first (`network_lookup`, its last
 * component not followed), so nothing is looked up through a link to a share or the automounter on the way; nothing
 * the walk then finds inside is followed. `entries` (optional) gets the number of entries walked. `protected_entry`
 * (optional): an accepted entry inside it is `Protected`. `startup_alias` (optional) visits aliases during
 * registration and skips linked and unreadable subtrees. Any entries beyond the walk limit are left unvisited.
 * `startup_file_probes` (optional) accumulates the metadata queries for regular files during alias enumeration.
 * `direct_aliases` stops an alias walk at the first level for loaders that name direct entries only.
 */
TreeVerdict move_tree_verdict(const std::string &path, int dir_fd, size_t limit = MOVE_TREE_LIMIT,
                              size_t *entries = nullptr,
                              const ProtectedEntry *protected_entry = nullptr,
                              const StartupAlias *startup_alias = nullptr,
                              size_t *startup_file_probes = nullptr,
                              bool direct_aliases = false,
                              const StartupDirectory *startup_directory = nullptr);

/** The refusal's text for a verdict, or null for `Plain`. */
const char *move_tree_refusal(TreeVerdict verdict);

}  // namespace blender::angelo_guard
