/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file The metadata already used by the write judge, including Git directory and config stamps. */

#include <cstddef>
#include <cstdint>
#include <cstring>
#include <optional>
#include <string>
#include <vector>

#include "BLI_file_time.hh"

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#else
#  include <cerrno>
#  include <sys/stat.h>
#endif

namespace blender::angelo_guard {

#ifdef _WIN32

PathInfo path_info_from_handle(void *raw, const bool follow_last, const bool inspect_changes)
{
  const HANDLE handle = HANDLE(raw);
  BY_HANDLE_FILE_INFORMATION info;
  const bool ok = GetFileInformationByHandle(handle, &info);
  const DWORD type = GetFileType(handle);
  FILE_BASIC_INFO basic;
  const bool have_change = ok && inspect_changes &&
                           GetFileInformationByHandleEx(handle, FileBasicInfo, &basic, sizeof(basic));
  if (!ok) {
    return {type == FILE_TYPE_CHAR || type == FILE_TYPE_PIPE ? EntryKind::Other : EntryKind::Unreadable};
  }
  const bool directory = (info.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) != 0;
  bool link = !follow_last && (info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0;
  if (link) {
    FILE_ATTRIBUTE_TAG_INFO tag;
    if (GetFileInformationByHandleEx(handle, FileAttributeTagInfo, &tag, sizeof(tag))) {
      link = !links::reparse_tag_keeps_data(tag.ReparseTag);
    }
  }
  constexpr DWORD recall_on_open = 0x00040000u, recall_on_data_access = 0x00400000u;
  const bool offline = (info.dwFileAttributes & FILE_ATTRIBUTE_OFFLINE) != 0 ||
                       ((info.dwFileAttributes & FILE_ATTRIBUTE_REPARSE_POINT) != 0 &&
                        (info.dwFileAttributes & (recall_on_open | recall_on_data_access)) != 0);
  const EntryKind kind = link                   ? EntryKind::Link :
                         directory              ? EntryKind::Directory :
                         type == FILE_TYPE_DISK ? EntryKind::File :
                                                  EntryKind::Other;
  Identity identity;
  FILE_ID_INFO id_info;
  if (GetFileInformationByHandleEx(handle, FileIdInfo, &id_info, sizeof(id_info))) {
    uint64_t ino_low = 0;
    uint64_t ino_high = 0;
    std::memcpy(&ino_low, id_info.FileId.Identifier, sizeof(uint64_t));
    std::memcpy(&ino_high, id_info.FileId.Identifier + sizeof(uint64_t), sizeof(uint64_t));
    identity = Identity(id_info.VolumeSerialNumber, ino_low, ino_high);
  }
  else {
    identity = Identity(info.dwVolumeSerialNumber,
                        (uint64_t(info.nFileIndexHigh) << 32) | info.nFileIndexLow,
                        0);
  }
  return {kind,
          {identity,
           (uint64_t(info.ftLastWriteTime.dwHighDateTime) << 32) | info.ftLastWriteTime.dwLowDateTime,
           (uint64_t(info.nFileSizeHigh) << 32) | info.nFileSizeLow},
          kind == EntryKind::File && info.nNumberOfLinks > 1,
          false,
          have_change ? uint64_t(basic.ChangeTime.QuadPart) : 0,
          offline,
          (info.dwFileAttributes & (FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM)) != 0};
}

PathInfo path_info(const std::string &path, const bool follow_last, const bool inspect_changes)
{
  std::wstring wide;
  if (!utf8_to_wide(path, wide)) {
    return {EntryKind::Unreadable};
  }
  const HANDLE handle = HANDLE(open_for_lookup(wide, follow_last));
  if (handle == INVALID_HANDLE_VALUE) {
    const DWORD error = GetLastError();
    const bool missing = error == ERROR_FILE_NOT_FOUND || error == ERROR_PATH_NOT_FOUND || error == ERROR_DIRECTORY;
    return {missing ? EntryKind::Missing : EntryKind::Unreadable};
  }
  const PathInfo info = path_info_from_handle(handle, follow_last, inspect_changes);
  CloseHandle(handle);
  return info;
}

std::optional<Identity> regular_file_identity(const std::string &path, const bool require_hard_link)
{
  const PathInfo info = path_info(path, false);
  return info.kind == EntryKind::File && (!require_hard_link || info.multiply_linked) ?
             std::optional(info.stamp.identity) : std::nullopt;
}

#else

PathInfo path_info_from_stat(const struct stat &info)
{
#  ifdef __APPLE__
  const timespec modified = info.st_mtimespec;
  const timespec changed = info.st_ctimespec;
#  else
  const timespec modified = info.st_mtim;
  const timespec changed = info.st_ctim;
#  endif
  const EntryKind kind = S_ISDIR(info.st_mode) ? EntryKind::Directory :
                         S_ISREG(info.st_mode) ? EntryKind::File :
                         S_ISLNK(info.st_mode) ? EntryKind::Link :
                                                 EntryKind::Other;
  return {kind,
          {Identity(info.st_dev, info.st_ino),
           uint64_t(blender::file_time::nanoseconds_saturated(modified.tv_sec, modified.tv_nsec)),
           uint64_t(info.st_size)},
          S_ISREG(info.st_mode) && info.st_nlink > 1,
          S_ISREG(info.st_mode) && (info.st_mode & (S_IXUSR | S_IXGRP | S_IXOTH)) != 0,
          uint64_t(blender::file_time::nanoseconds_saturated(changed.tv_sec, changed.tv_nsec))};
}

PathInfo path_info(const std::string &path, const bool follow_last, const bool /*inspect_changes*/)
{
  struct stat info;
  const int result = follow_last ? stat(path.c_str(), &info) : lstat(path.c_str(), &info);
  if (result == 0) {
    return path_info_from_stat(info);
  }
  return {(errno == ENOENT || errno == ENOTDIR) ? EntryKind::Missing : EntryKind::Unreadable};
}

#endif

std::optional<Identity> folder_identity(const std::string &path)
{
  const PathInfo info = path_info(path, true);
  return info.kind == EntryKind::Directory ? std::optional(info.stamp.identity) : std::nullopt;
}

std::optional<Identity> entry_identity(const std::string &path, const bool follow_last)
{
  const PathInfo info = path_info(path, follow_last);
  return info.kind == EntryKind::Missing || info.kind == EntryKind::Unreadable ||
                 (info.kind == EntryKind::Other && info.stamp.identity == Identity()) ?
             std::nullopt :
             std::optional(info.stamp.identity);
}

void WritePathInfo::observe(const PathInfo &info, const size_t length, const bool leaf)
{
  unreadable |= info.kind == EntryKind::Unreadable;
  if (leaf) {
    hidden = info.hidden;
  }
  else if (info.hidden && length > 3 && length > hidden_length) {
    hidden_length = length; /* A volume root (`C:\\`, `/`) is never a person's hidden folder. */
  }
  if (leaf) {
    directory = info.kind == EntryKind::Directory;
    executable = info.executable;
    multiply_linked = info.multiply_linked;
    special = info.kind == EntryKind::Other;
  }
  else if (!nearest_directory && info.kind == EntryKind::Directory) {
    nearest_directory = info.stamp.identity;
    nearest_length = length;
  }
}

std::vector<Identity> ancestors(const std::string &resolved,
                                std::optional<Identity> *entry,
                                GitAncestors *git,
                                std::optional<Identity> *parent,
                                WritePathInfo *write_info)
{
  std::vector<Identity> found;
  std::string current = resolved;
  for (int guard = 0; guard < 512; guard++) {
    const PathInfo info = path_info(current, true);
    if (write_info) {
      write_info->observe(info, current.size(), guard == 0);
    }
    if (info.kind != EntryKind::Missing && info.kind != EntryKind::Unreadable) {
      found.push_back(info.stamp.identity);
      if (guard == 0 && entry) {
        *entry = info.stamp.identity;
      }
      if (guard == 1 && parent && info.kind == EntryKind::Directory) {
        *parent = info.stamp.identity;
      }
      if (git && info.kind == EntryKind::Directory) {
        git->observe(current, info.stamp);
      }
    }
#ifdef _WIN32
    const size_t cut = current.find_last_of("/\\");
#else
    const size_t cut = current.find_last_of('/');
#endif
    if (cut == std::string::npos) {
      break;
    }
    size_t length = cut == 0 ? 1 : cut;
#ifdef _WIN32
    if (cut == 2 && current[1] == ':') {
      length = 3; /* Keep the drive root. */
    }
#endif
    if (length == current.size()) {
      break;
    }
    current.resize(length);
  }
  return found;
}

}  // namespace blender::angelo_guard
