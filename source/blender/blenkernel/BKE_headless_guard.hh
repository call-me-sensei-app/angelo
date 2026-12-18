/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

/** \file
 * \ingroup bke
 *
 * Headless (`-b` / `--background`) memory cap, anti-hang memory watchdog, and cross-process OS
 * file-lock queue so concurrent heavy background jobs serialize or abort cleanly instead of
 * exhausting host RAM and hanging the machine.
 */

#include <cstddef>
#include <cstdint>
#include <functional>
#include <string>

namespace blender::bke {

/** Configure explicit headless physical-memory limit in MiB (`0` disables automatic memory guards). */
void headless_guard_set_memory_limit_mb(int64_t limit_mb);

/** Configure cross-process background queue concurrency (`>= 1` enables queue slots). */
void headless_guard_set_queue_slots(int slots);

/** Configure maximum seconds to wait for a queue slot (`0` waits indefinitely). */
void headless_guard_set_queue_timeout_seconds(double timeout_seconds);

/** Override directory storing cross-process queue lock files. */
void headless_guard_set_queue_dir(const char *dir);

/** True if any headless memory/queue CLI option was supplied (to warn when `-b` was omitted). */
bool headless_guard_has_cli_config();

/** Configured memory limit in bytes, or 0 if no explicit cap is set. */
size_t headless_guard_memory_limit_bytes();

/** True when the user explicitly disabled headless memory guards (`--memory-limit 0`). */
bool headless_guard_is_disabled();

/** True when the headless memory watchdog triggered a cooperative or hard memory abort. */
bool headless_guard_memory_aborted();

/**
 * Activate headless queue slot acquisition and the background memory watchdog.
 * Call once after `ARG_PASS_SETTINGS` when `G.background` is true.
 * Returns false if waiting in the background queue failed, timed out, or was interrupted.
 */
bool headless_guard_startup();

/** Clamp `U.memcachelimit` / `U.undomemory` and runtime cache limits in background mode. */
void headless_guard_apply_preferences();

/** Stop the watchdog thread and release any held background queue slot. Safe to call repeatedly. */
void headless_guard_shutdown();

/**
 * RAII cross-process guard for heavy operations (e.g. multi-million-triangle retopology and voxel
 * remesh) running in `-b` background mode. Refuses jobs whose estimated peak alone exceeds
 * available host RAM (or `--memory-limit`), and automatically serializes heavy jobs across
 * processes when estimated peak exceeds 35% of host/container RAM and no single-slot global
 * `--background-queue` is already held.
 */
class HeadlessHeavyJobGuard {
 public:
  HeadlessHeavyJobGuard() = default;
  ~HeadlessHeavyJobGuard();

  HeadlessHeavyJobGuard(const HeadlessHeavyJobGuard &) = delete;
  HeadlessHeavyJobGuard &operator=(const HeadlessHeavyJobGuard &) = delete;

  HeadlessHeavyJobGuard(HeadlessHeavyJobGuard &&other) noexcept;
  HeadlessHeavyJobGuard &operator=(HeadlessHeavyJobGuard &&other) noexcept;

  /**
   * Check memory ceiling and, if needed in `-b` mode, acquire the cross-process heavy-job slot.
   * On failure returns false and writes a human-readable message to `error_out`.
   */
  bool acquire(size_t estimated_peak_bytes,
               const char *job_label,
               std::string &error_out,
               const std::function<bool()> &cancel_check = {});

  void release();

 private:
  void *lock_handle_ = nullptr;
};

}  // namespace blender::bke
