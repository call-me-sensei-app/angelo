/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * Atomic file-effect rollback journal for confined agent scripts (v3.2.0).
 *
 * Hooked directly at the unified confinement write gate (`bpy_angelo_guard_confine_judge.cc`) so
 * BOTH Python file writes (open/os/shutil) AND native Blender writers (save_as_mainfile, render,
 * image.save, export) are captured before mutation:
 * - Overwritten regular files are backed up before first touch (macOS APFS `clonefile()` O(1) CoW
 *   with portable streaming fallback), subject to a fail-closed `max_bytes` cap.
 * - Newly created files are tracked and removed on rollback.
 * - Symlinks are snapshotted and restored on rollback.
 * - `freeze_file_txn()` hashes post-script bytes (SHA-256) so `rollback_file_txn()` detects
 *   external edits (`changed_outside`) and refuses to clobber files modified outside the script.
 *
 * Zero overhead when no transaction is active (single relaxed atomic load).
 */

#include <Python.h>

#include <string>

#include "bpy_angelo_guard_confine_changes.hh"

namespace blender::angelo_guard {

/** Called right before an allowed confined write at `resolved_path`.
 * Returns true if allowed (or no transaction active); false if backup failed or exceeded
 * `max_bytes` (fail-closed refusal). */
bool file_rollback_before_write(const std::string &resolved_path, Change change);

extern PyMethodDef file_rollback_methods[];

}  // namespace blender::angelo_guard
