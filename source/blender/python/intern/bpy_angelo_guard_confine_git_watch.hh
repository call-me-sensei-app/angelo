/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#include <cstdint>
#include <memory>
#include <optional>
#include <string>
#include <vector>

namespace blender::angelo_guard {

struct GitWatchChange {
  uint64_t watch;
  std::string child; /* Empty for file events and directory events without a child name. */
  bool invalidated = false; /* The watched handle may no longer observe this name. */
};

struct GitWatchChanges {
  std::vector<GitWatchChange> changes;
  bool lost = false;
};

/** One nonblocking event source per Git cache. Called under the policy lock. */
class GitWatch {
 public:
  GitWatch();
  ~GitWatch();
  std::optional<uint64_t> add(const std::string &path, bool directory);
  void remove(uint64_t id);
  GitWatchChanges take();
  void reset();

 private:
  struct State;
  std::unique_ptr<State> state_;
#ifdef __APPLE__
  bool exhausted_ = false; /* After resource exhaustion, prefer metadata checks over repeated opens. */
  bool report_exhaustion_ = false;
#endif
};

}  // namespace blender::angelo_guard
