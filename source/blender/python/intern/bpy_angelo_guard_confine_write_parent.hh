/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#pragma once

#ifndef _WIN32

#  include <string>

#  include "bpy_angelo_guard_confine_git.hh"
#  include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {

/** Owns the verified POSIX directory from the write verdict through the descriptor open. */
class OpenFileParent {
 public:
  OpenFileParent(int flags, int mode) : flags_(flags), mode_(mode) {}
  ~OpenFileParent();
  OpenFileParent(const OpenFileParent &) = delete;
  OpenFileParent &operator=(const OpenFileParent &) = delete;

  int open_file() const;

 private:
  friend struct Folders;
  bool bind(const std::string &path, ResolveTrace &trace);

  const int flags_;
  const int mode_;
  int fd_ = -1;
  int open_error_ = 0;
  std::string leaf_;
  PathInfo entry_{EntryKind::Missing};
  bool followed_leaf_ = false;
  bool directory_required_ = false;
  bool admitted_ = false;
};

}  // namespace blender::angelo_guard

#endif
