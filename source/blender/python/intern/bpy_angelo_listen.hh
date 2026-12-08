/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * `AllowAddOnServers` in native code (doc/angelo/enterprise_policy.rst, "Add-ons that accept connections"): every
 * `listen()` in the process, from Python's `_socket` or a library that listens in its own native code (ZeroMQ and so
 * Jupyter kernels, gRPC, uvloop), goes through `may_listen` once `install` ran. Python's guard
 * (`angelo_agent.addon_servers`) decides; this layer only refuses what it was told to while add-on servers are refused,
 * and lets through the one descriptor Angelo's own code is listening on at that moment.
 *
 * Interposed per platform (bpy_angelo_listen_install.cc): Linux exports `listen` from the executable, which wins
 * symbol resolution for every library loaded later; macOS rebinds `_listen` in every image's symbol pointers as dyld
 * adds it; Windows replaces `ws2_32!listen` in every module's import address table as the loader maps it.
 */

#include <cstddef>
#include <cstdint>

struct _object;

namespace blender::angelo_listen {

/** Whether descriptor `fd` may start listening now: always, unless add-on servers are refused and Angelo's own code
 * did not allow `fd` for the listen it is making (`allow`). A refusal is recorded with the image `caller` is in. One
 * relaxed atomic load while nothing is refused. Any thread. */
bool may_listen(intptr_t fd, const void *caller);

/** For tests and the Python module: refuse every listen but the allowed ones (or stop refusing). */
void set_refused(bool refused);
/** `fd` may listen until `done(fd)` (a fixed table: false when full, then that listen is refused). */
bool allow(intptr_t fd);
void done(intptr_t fd);
/** The images of refused listens since the last call, oldest first, into `out` (at most `count` paths of
 * `PATH_SIZE` bytes each); returns how many. */
constexpr size_t PATH_SIZE = 1024;
size_t take_refusals(char (*out)[PATH_SIZE], size_t count);

/** Platform layer (bpy_angelo_listen_install.cc). */
void install();
bool installed();
/** Windows: patch modules the loader mapped since the last look (a backstop for its load notification); elsewhere
 * nothing. One module listing a call; it patches only when the set of modules changed. */
void rescan();
/** The file of the image `address` is in, into `out` ("" when unknown). */
void image_of(const void *address, char *out, size_t size);

}  // namespace blender::angelo_listen

namespace blender {
/** From `main` before anything else loads (creator.cc). */
void BPY_angelo_listen_install();
/** `_bpy._angelo_listen`. */
_object *BPY_angelo_listen_module();
}  // namespace blender
