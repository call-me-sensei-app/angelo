/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup pythonintern
 *
 * Temporary folder names for the confinement gtests. std::rand() is unseeded, so two test processes on one machine
 * (or a run an abort left behind) got the same names and a fixture found its folder already there.
 */

#pragma once

#include <atomic>
#include <chrono>
#include <cstdint>
#include <string>

#ifdef _WIN32
#  include <process.h>
#else
#  include <unistd.h>
#endif

namespace blender::angelo_guard {

/** A name part unique to this process and this call. */
inline std::string unique_test_name()
{
  static std::atomic<uint64_t> counter{0};
#ifdef _WIN32
  const uint64_t process = uint64_t(_getpid());
#else
  const uint64_t process = uint64_t(getpid());
#endif
  const uint64_t now = uint64_t(std::chrono::steady_clock::now().time_since_epoch().count());
  return std::to_string(process) + "-" + std::to_string(++counter) + "-" + std::to_string(now);
}

}  // namespace blender::angelo_guard
