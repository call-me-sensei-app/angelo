/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include "bpy_angelo_guard_confine_write_parent.hh"

#ifndef _WIN32

#  include <algorithm>
#  include <cerrno>
#  include <cstddef>
#  include <fcntl.h>
#  include <string>
#  include <sys/stat.h>
#  include <unistd.h>

#  include "bpy_angelo_guard_confine_git.hh"
#  include "bpy_angelo_guard_confine_paths.hh"

namespace blender::angelo_guard {
namespace {

constexpr int directory_flags = O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC |
#  ifdef O_PATH
                                O_PATH;
#  elif defined(O_SEARCH)
                                O_SEARCH;
#  else
                                O_RDONLY;
#  endif

bool same_directory(const int fd, const Identity expected)
{
  struct stat info;
  return fstat(fd, &info) == 0 && S_ISDIR(info.st_mode) && Identity(info.st_dev, info.st_ino) == expected;
}

void close_preserving_errno(const int fd)
{
  if (fd >= 0) {
    const int error = errno;
    close(fd);
    errno = error;
  }
}

}  // namespace

OpenFileParent::~OpenFileParent()
{
  close_preserving_errno(fd_);
}

bool OpenFileParent::bind(const std::string &path, ResolveTrace &trace)
{
  if (trace.open_path_error != 0 || path == "/") {
    open_error_ = trace.open_path_error != 0 ? trace.open_path_error : EISDIR;
    return true; /* Let the path verdict run, then report the filesystem error for an allowed path. */
  }
  if (path.empty() || path.front() != '/' || !trace.parent || !trace.resolved_ancestors) {
    return false;
  }
  const ResolvedAncestors &seen = *trace.resolved_ancestors;
  auto expected = seen.chain.rbegin();
  const auto parent_end = seen.chain.rend() - (seen.entry ? 1 : 0);
  const size_t last_separator = path.rfind('/');
  fd_ = open("/", directory_flags);
  if (fd_ < 0 || expected == parent_end || !same_directory(fd_, *expected++)) {
    return false;
  }
  for (size_t start = 1; start <= last_separator;) {
    const size_t end = path.find('/', start);
    const std::string component = path.substr(start, end - start);
    const int child = openat(fd_, component.c_str(), directory_flags);
    if (child < 0 || expected == parent_end || !same_directory(child, *expected++)) {
      close_preserving_errno(child);
      return false;
    }
    close_preserving_errno(fd_);
    fd_ = child;
    start = end + 1;
  }
  if (expected != parent_end) {
    return false;
  }

  leaf_ = path.substr(last_separator + 1);
  struct stat info;
  if (fstatat(fd_, leaf_.c_str(), &info, AT_SYMLINK_NOFOLLOW) == 0) {
    entry_ = path_info_from_stat(info);
    if (entry_.kind == EntryKind::Link || !seen.entry || entry_.stamp.identity != *seen.entry) {
      return false;
    }
  }
  else if (errno != ENOENT || seen.entry) {
    return false;
  }
  followed_leaf_ = std::any_of(trace.links.begin(), trace.links.end(), [](const UnfollowedEntry &link) {
    return link.leaf;
  });
  directory_required_ = trace.open_requires_directory;
  trace.opened_entry = &entry_;
  return true;
}

int OpenFileParent::open_file() const
{
  if (!admitted_) {
    errno = EACCES;
    return -1;
  }
  if (open_error_ != 0) {
    errno = open_error_;
    return -1;
  }
  const bool exclusive = (flags_ & (O_CREAT | O_EXCL)) == (O_CREAT | O_EXCL);
  if (exclusive && (followed_leaf_ || entry_.kind != EntryKind::Missing)) {
    errno = EEXIST;
    return -1;
  }
  if ((flags_ & O_NOFOLLOW) && followed_leaf_) {
    errno = ELOOP;
    return -1;
  }
  if (directory_required_ && entry_.kind != EntryKind::Directory) {
    errno = entry_.kind == EntryKind::Missing ? ENOENT : ENOTDIR;
    return -1;
  }
  if (entry_.kind == EntryKind::Missing) {
    if (!(flags_ & O_CREAT)) {
      errno = ENOENT;
      return -1;
    }
    return openat(fd_, leaf_.c_str(), flags_ | O_EXCL | O_NOFOLLOW, mode_);
  }
  /* Open the verified entry before destructive truncation. A replacement at the same name is refused. */
  const int fd = openat(fd_, leaf_.c_str(), (flags_ & ~(O_CREAT | O_TRUNC)) | O_NOFOLLOW, mode_);
  if (fd < 0) {
    return -1;
  }
  struct stat info;
  if (fstat(fd, &info) != 0) {
    close_preserving_errno(fd);
    return -1;
  }
  const PathInfo opened = path_info_from_stat(info);
  if (opened.stamp.identity != entry_.stamp.identity || opened.executable != entry_.executable ||
      opened.multiply_linked != entry_.multiply_linked || opened.kind != entry_.kind)
  {
    errno = EACCES;
    close_preserving_errno(fd);
    return -1;
  }
  if ((flags_ & O_TRUNC) && S_ISREG(info.st_mode) && ftruncate(fd, 0) != 0) {
    close_preserving_errno(fd);
    return -1;
  }
  return fd;
}

}  // namespace blender::angelo_guard

#endif
