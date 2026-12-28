/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Where a path really is, for the confinement (see the header). No Python, no GIL.
 */

#include <algorithm>
#include <cctype>
#include <chrono>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <initializer_list>
#include <optional>
#include <string>
#include <string_view>
#include <thread>
#include <utility>
#include <vector>

#include "BLI_fileops.hh"

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_winpath.hh"

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <io.h>
#  include <windows.h>
#else
#  include <cerrno>
#  include <fcntl.h>
#  include <limits.h>
#  include <sys/file.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

namespace blender::angelo_guard {

#ifdef _WIN32

static std::wstring wide(const std::string &text)
{
  std::wstring result;
  utf8_to_wide(text, result); /* Empty when it doesn't decode strictly: nothing resolves or opens it. */
  return result;
}

std::string windows_utf8_from_wide(const std::wstring &text)
{
  if (text.empty()) {
    return {};
  }
  const int length = WideCharToMultiByte(
      CP_UTF8, 0, text.data(), int(text.size()), nullptr, 0, nullptr, nullptr);
  std::string result(size_t(std::max(length, 0)), '\0');
  if (length > 0) {
    WideCharToMultiByte(
        CP_UTF8, 0, text.data(), int(text.size()), result.data(), length, nullptr, nullptr);
  }
  return result;
}

static std::wstring strip_prefix(std::wstring path)
{
  if (path.rfind(L"\\\\?\\UNC\\", 0) == 0) {
    return L"\\\\" + path.substr(8);
  }
  if (path.rfind(L"\\\\?\\", 0) == 0) {
    return path.substr(4);
  }
  return path;
}

static std::optional<std::wstring> final_path(HANDLE handle)
{
  std::wstring buffer(32768, L'\0');
  const DWORD length = GetFinalPathNameByHandleW(handle, buffer.data(), DWORD(buffer.size()), 0);
  if (length == 0 || length >= buffer.size()) {
    return std::nullopt;
  }
  buffer.resize(length);
  std::wstring named = strip_prefix(buffer);
  return named;
}

static HANDLE open_any(const std::wstring &path)
{
  /* Folders too (backup semantics), following links and junctions; no access to the contents is needed. Never a
   * remote name on a share nobody connected (bpy_angelo_guard_confine_remote.hh). */
  return HANDLE(open_for_lookup(path, true));
}

std::optional<std::string> descriptor_path(int descriptor)
{
  if (!BLI_file_descriptor_is_open(descriptor)) {
    return std::nullopt; /* The C runtime ends the process on a closed or out-of-range descriptor. */
  }
  const intptr_t os_handle = _get_osfhandle(descriptor);
  if (os_handle == -1) {
    return std::nullopt;
  }
  if (GetFileType(HANDLE(os_handle)) != FILE_TYPE_DISK) {
    return std::nullopt;
  }
  const std::optional<std::wstring> found = final_path(HANDLE(os_handle));
  if (!found) {
    return std::nullopt;
  }
  return windows_utf8_from_wide(*found);
}

std::optional<std::string> handle_path(const intptr_t handle)
{
  if (handle == 0 || handle == -1 || GetFileType(HANDLE(handle)) != FILE_TYPE_DISK) {
    return std::nullopt; /* No handle, or not a file's (a pipe, a console, a process, an event, an unknown one). */
  }
  const std::optional<std::wstring> found = final_path(HANDLE(handle));
  if (!found) {
    return std::string(); /* A file whose name can't be told: the caller fails closed. */
  }
  return windows_utf8_from_wide(*found);
}

std::optional<std::string> resolve(const std::string &path,
                                   int /*dir_fd*/,
                                   ResolveTrace *trace,
                                   const bool avoid_remote)
{
  resolve_reached_network = false;
  /* Windows has no folder descriptors: `dir_fd` is never set there. */
  if (path.size() >= 4 && (path[0] == '\\' || path[0] == '/') && path[1] == '?' && path[2] == '?' &&
      (path[3] == '\\' || path[3] == '/'))
  {
    /* Win32 opens `\??\C:\x` as a drive path, while GetFullPathNameW reads it as root-relative. */
    return std::nullopt;
  }
  const std::wstring input = wide(path);
  std::wstring full(32768, L'\0');
  const DWORD length = GetFullPathNameW(input.c_str(), DWORD(full.size()), full.data(), nullptr);
  if (length == 0 || length >= full.size()) {
    return std::nullopt;
  }
  full.resize(length);
  if (trace) {
    trace->spelling = windows_utf8_from_wide(strip_prefix(full));
    while (trace->spelling.size() > 3 && trace->spelling.back() == '\\') {
      trace->spelling.pop_back();
    }
  }
  if (dos_device(full)) {
    /* `nul`, `os.devnull`, `con`: a device, no file and no folder, whose final name the system can't give: itself.
     * Judged as that name (no root holds it), never failed closed as unresolvable (build3 head 23). */
    return windows_utf8_from_wide(full);
  }
  if (!lookup_may_open(full)) {
    /* A remote name on a share nobody connected (a script's `\\host\share\x`, or a relative name under a share
     * the process runs in): opening any prefix of it would be the connection (review-confine-fixes-3cb71ae002d
     * MUST-1). Unresolved: every caller fails closed. */
    resolve_reached_network = true;
    return std::nullopt;
  }
  if (avoid_remote) {
    const auto verdict = trace_links(full, trace); /* A strict write collects its trace in this same walk. */
    if (verdict != links::Verdict::Safe) {
      resolve_reached_network = verdict == links::Verdict::Network;
      judged_unreadable = verdict == links::Verdict::Unreadable;
      return std::nullopt;
    }
  }
  /* Resolve the longest existing prefix through the system, including links and 8.3 names, then append the tail. */
  std::wstring head = full, tail;
  while (true) {
    HANDLE handle = open_any(head);
    if (handle != INVALID_HANDLE_VALUE) {
      const std::optional<std::wstring> found = final_path(handle);
      CloseHandle(handle);
      if (!found) {
        return std::nullopt;
      }
      head = *found;
      break;
    }
    const size_t cut = head.find_last_of(L"\\/");
    if (cut == std::wstring::npos || cut <= 2) {
      break; /* A drive root or nothing that exists: as written. */
    }
    tail = head.substr(cut) + tail;
    head = head.substr(0, cut);
  }
  while (!head.empty() && (head.back() == L'\\' || head.back() == L'/') && head.size() > 3) {
    head.pop_back();
  }
  std::string resolved = windows_utf8_from_wide(head + tail);
  if (trace && !avoid_remote && key(trace->spelling) != key(resolved)) {
    trace_links(full, trace); /* With strict checks off, ordinary names need no reparse walk. */
  }
  return resolved;
}

#else /* POSIX */

std::optional<std::string> handle_path(const intptr_t /*handle*/)
{
  return std::nullopt; /* Windows' raw handles only. */
}

std::optional<std::string> descriptor_path(int descriptor)
{
#  ifdef __APPLE__
  char buffer[PATH_MAX + 1] = {0};
  if (fcntl(descriptor, F_GETPATH, buffer) == -1 || buffer[0] != '/') {
    return std::nullopt;
  }
  return std::string(buffer);
#  else
  char link[64];
  snprintf(link, sizeof(link), "/proc/self/fd/%d", descriptor);
  char buffer[PATH_MAX + 1];
  const ssize_t length = readlink(link, buffer, PATH_MAX);
  if (length <= 0 || buffer[0] != '/') {
    return std::nullopt;
  }
  return std::string(buffer, size_t(length));
#  endif
}

static std::vector<std::string> split(const std::string &path)
{
  std::vector<std::string> parts;
  size_t start = 0;
  while (start <= path.size()) {
    const size_t end = path.find('/', start);
    const std::string part = path.substr(start, end == std::string::npos ? std::string::npos : end - start);
    if (!part.empty() && part != ".") {
      parts.push_back(part);
    }
    if (end == std::string::npos) {
      break;
    }
    start = end + 1;
  }
  return parts;
}

static std::string join(const std::vector<std::string> &parts)
{
  std::string result;
  for (const std::string &part : parts) {
    result += "/" + part;
  }
  return result.empty() ? "/" : result;
}

static void capture_ancestors(const std::string &resolved,
                              const std::vector<std::string> &parts,
                              const std::vector<PathInfo> &parents,
                              ResolveTrace &trace)
{
  ResolvedAncestors &found = trace.resolved_ancestors.emplace();
  found.chain.reserve(parents.size() + 1);
  size_t length = resolved.size();
  for (size_t i = parents.size(); i-- > 0;) {
    const PathInfo &info = parents[i];
    if (trace.write_info) {
      trace.write_info->observe(info, length, i + 1 == parents.size());
    }
    if (info.kind != EntryKind::Missing && info.kind != EntryKind::Unreadable) {
      found.chain.push_back(info.stamp.identity);
      if (i == parents.size() - 1) {
        found.entry = info.stamp.identity;
      }
      if (i + 2 == parents.size() && info.kind == EntryKind::Directory) {
        trace.parent = info.stamp.identity;
      }
      if (trace.git && info.kind == EntryKind::Directory) {
        trace.git->observe(std::string_view(resolved).substr(0, length), info.stamp);
      }
    }
    length -= parts[i].size() + 1;
  }
  const PathInfo root = path_info("/", true); /* There is no component for the root in `parts`. */
  if (trace.write_info) {
    trace.write_info->observe(root, 1, parts.empty());
  }
  if (root.kind == EntryKind::Directory) {
    found.chain.push_back(root.stamp.identity);
    if (parts.empty()) {
      found.entry = root.stamp.identity;
    }
    else if (parts.size() == 1) {
      trace.parent = root.stamp.identity;
    }
    if (trace.git) {
      trace.git->observe("/", root.stamp);
    }
  }
}

std::optional<std::string> resolve(const std::string &path,
                                   int dir_fd,
                                   ResolveTrace *trace,
                                   const bool avoid_remote)
{
  resolve_reached_network = false;
  std::string absolute = path;
  if (absolute.empty() || absolute[0] != '/') {
    std::string base;
    if (dir_fd >= 0) {
      const std::optional<std::string> folder = descriptor_path(dir_fd);
      if (!folder) {
        return std::nullopt;
      }
      base = *folder;
    }
    else {
      char cwd[PATH_MAX + 1];
      if (getcwd(cwd, sizeof(cwd)) == nullptr) {
        return std::nullopt;
      }
      base = cwd;
    }
    absolute = base + "/" + absolute;
  }
  std::vector<std::string> pending = split(absolute);
  const auto requires_directory = [](const std::string_view spelling) {
    const auto name = spelling.substr(spelling.rfind('/') + 1);
    return name.empty() || name == "." || name == "..";
  };
  if (trace && trace->require_openable_parent) {
    trace->open_requires_directory = requires_directory(absolute);
  }
  if (trace && std::find(pending.begin(), pending.end(), "..") == pending.end()) {
    trace->spelling = join(pending);
  }
  std::reverse(pending.begin(), pending.end());
  std::vector<std::string> current;
  std::vector<PathInfo> parents;
  int links = 0;
  while (!pending.empty()) {
    const std::string name = pending.back();
    pending.pop_back();
    if (name == "..") {
      if (!current.empty()) {
        current.pop_back();
        if (trace && trace->parent_identities) {
          parents.pop_back();
        }
      }
      continue;
    }
    std::vector<std::string> candidate_parts = current;
    candidate_parts.push_back(name);
    const std::string candidate = join(candidate_parts);
    if ((strict_lookups() || avoid_remote) && names_a_remote_file(candidate)) {
      /* Under the automounter of every host (a link's target can lead there): even an lstat mounts, so connects to,
       * the host. Unresolved: every caller fails closed, and the judge says why (the network). With Strict script
       * protection or when discovering startup aliases. The judge checks the whole name's text either way. */
      resolve_reached_network = true;
      return std::nullopt;
    }
    struct stat info;
    if (lstat(candidate.c_str(), &info) != 0) {
      const int error = errno;
      if (trace && trace->require_openable_parent && trace->open_path_error == 0 && !pending.empty()) {
        trace->open_path_error = error;
      }
      current.push_back(name); /* Does not exist: the rest as written. */
      if (trace && trace->parent_identities) {
        parents.push_back({error == ENOENT || error == ENOTDIR ? EntryKind::Missing : EntryKind::Unreadable});
      }
      continue;
    }
    if (S_ISLNK(info.st_mode)) {
      if (++links > 64) {
        return std::nullopt;
      }
      if (trace) {
        UnfollowedEntry entry{candidate, {}, pending.empty(), std::nullopt};
        if (!parents.empty() && parents.back().kind == EntryKind::Directory) {
          entry.parent = parents.back().stamp.identity;
        }
        size_t length = 0;
        for (size_t i = 0; i < parents.size(); i++) {
          const PathInfo &parent = parents[i];
          length += current[i].size() + 1;
          if (parent.kind != EntryKind::Missing) {
            entry.parents.push_back(parent.stamp.identity);
          }
          if (trace->git && parent.kind == EntryKind::Directory) {
            trace->git->observe(std::string_view(candidate).substr(0, length), parent.stamp);
          }
        }
        trace->links.push_back(std::move(entry));
      }
      char target[PATH_MAX + 1];
      const ssize_t length = readlink(candidate.c_str(), target, PATH_MAX);
      if (length <= 0) {
        return std::nullopt;
      }
      const std::string text(target, size_t(length));
      if (trace && trace->require_openable_parent && pending.empty()) {
        trace->open_requires_directory |= requires_directory(text);
      }
      if (text[0] == '/') {
        current.clear();
        parents.clear();
      }
      std::vector<std::string> more = split(text);
      std::reverse(more.begin(), more.end());
      pending.insert(pending.end(), more.begin(), more.end());
      continue;
    }
    if (trace && trace->require_openable_parent && trace->open_path_error == 0 && !pending.empty() &&
        !S_ISDIR(info.st_mode))
    {
      trace->open_path_error = ENOTDIR;
    }
    current.push_back(name);
    if (trace && trace->parent_identities) {
      parents.push_back(path_info_from_stat(info));
    }
  }
  std::string resolved = join(current);
  /* A descriptor's own path, as the system opens it (macOS /dev/fd/N; Linux /proc links resolved above). */
  for (const char *prefix : {"/dev/fd/", "/proc/self/fd/"}) {
    const size_t size = strlen(prefix);
    if (resolved.compare(0, size, prefix) == 0 && resolved.size() > size &&
        std::all_of(resolved.begin() + size, resolved.end(), [](char c) { return isdigit(c); }))
    {
      return descriptor_path(atoi(resolved.c_str() + size));
    }
  }
  if (trace && trace->parent_identities) {
    capture_ancestors(resolved, current, parents, *trace);
  }
  return resolved;
}

#endif

std::string key(const std::string_view resolved)
{
#if defined(_WIN32) || defined(__APPLE__)
  /* These file systems ignore case; another Unicode spelling of an existing folder is caught by its identity. */
  std::string result(resolved);
  std::transform(result.begin(), result.end(), result.begin(), [](unsigned char c) {
    return char(std::tolower(c));
  });
#  ifdef _WIN32
  std::replace(result.begin(), result.end(), '/', '\\');
#  endif
  return result;
#else
  return std::string(resolved);
#endif
}

FILE *open_ungated(const std::string &path, const char *mode)
{
#ifdef _WIN32
  return _wfopen(wide(path).c_str(), wide(mode).c_str());
#else
  return std::fopen(path.c_str(), mode);
#endif
}

bool replace_ungated(const std::string &from, const std::string &to)
{
#ifdef _WIN32
  return MoveFileExW(wide(from).c_str(), wide(to).c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH);
#else
  return std::rename(from.c_str(), to.c_str()) == 0;
#endif
}

RecordFileLock::~RecordFileLock()
{
  release();
}

void RecordFileLock::release()
{
#ifdef _WIN32
  if (handle_ != nullptr) {
    if (locked_) {
      OVERLAPPED ov{};
      HANDLE event = CreateEventW(nullptr, TRUE, FALSE, nullptr);
      ov.hEvent = event;
      if (!UnlockFileEx(static_cast<HANDLE>(handle_), 0, 1, 0, &ov) &&
          GetLastError() == ERROR_IO_PENDING && event != nullptr)
      {
        DWORD unused = 0;
        GetOverlappedResult(static_cast<HANDLE>(handle_), &ov, &unused, TRUE);
      }
      if (event != nullptr) {
        CloseHandle(event);
      }
      locked_ = false;
    }
    CloseHandle(static_cast<HANDLE>(handle_));
    handle_ = nullptr;
  }
#else
  if (fd_ >= 0) {
    ::close(fd_);
    fd_ = -1;
  }
#endif
}

bool RecordFileLock::acquire(const std::string &lock_path, const int timeout_ms)
{
  release();
  if (lock_path.empty()) {
    return false;
  }
#ifdef _WIN32
  const std::wstring wpath = wide(lock_path);
  if (wpath.empty()) {
    return false;
  }
  HANDLE handle = CreateFileW(wpath.c_str(),
                              GENERIC_READ | GENERIC_WRITE,
                              FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                              nullptr,
                              OPEN_ALWAYS,
                              FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OVERLAPPED,
                              nullptr);
  if (handle == INVALID_HANDLE_VALUE) {
    return false;
  }
  const DWORD wait_ms = static_cast<DWORD>(std::max(0, timeout_ms));
  if (wait_ms == 0) {
    OVERLAPPED ov{};
    if (LockFileEx(handle, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &ov)) {
      handle_ = handle;
      locked_ = true;
      return true;
    }
    CloseHandle(handle);
    return false;
  }
  /* Kernel FIFO overlapped wait avoids 15.6 ms Windows timer-tick polling starvation under contention. */
  HANDLE event = CreateEventW(nullptr, TRUE, FALSE, nullptr);
  if (event == nullptr) {
    CloseHandle(handle);
    return false;
  }
  OVERLAPPED ov{};
  ov.hEvent = event;
  if (LockFileEx(handle, LOCKFILE_EXCLUSIVE_LOCK, 0, 1, 0, &ov)) {
    CloseHandle(event);
    handle_ = handle;
    locked_ = true;
    return true;
  }
  if (GetLastError() != ERROR_IO_PENDING) {
    CloseHandle(event);
    CloseHandle(handle);
    return false;
  }
  const DWORD waited = WaitForSingleObject(event, wait_ms);
  DWORD transferred = 0;
  if (waited == WAIT_OBJECT_0 && GetOverlappedResult(handle, &ov, &transferred, FALSE)) {
    CloseHandle(event);
    handle_ = handle;
    locked_ = true;
    return true;
  }
  /* Always cancel and drain `ov` before returning so the kernel never writes to stack memory after unwind. */
  CancelIoEx(handle, &ov);
  if (GetOverlappedResult(handle, &ov, &transferred, TRUE)) {
    OVERLAPPED uov{};
    uov.hEvent = event;
    ResetEvent(event);
    if (!UnlockFileEx(handle, 0, 1, 0, &uov) && GetLastError() == ERROR_IO_PENDING) {
      GetOverlappedResult(handle, &uov, &transferred, TRUE);
    }
  }
  CloseHandle(event);
  CloseHandle(handle);
  return false;
#else
  const auto deadline = std::chrono::steady_clock::now() + std::chrono::milliseconds(std::max(0, timeout_ms));
  const int fd = ::open(lock_path.c_str(), O_RDWR | O_CREAT | O_CLOEXEC, 0600);
  if (fd < 0) {
    return false;
  }
  for (;;) {
    if (::flock(fd, LOCK_EX | LOCK_NB) == 0) {
      fd_ = fd;
      return true;
    }
    const int err = errno;
    if ((err != EWOULDBLOCK && err != EAGAIN && err != EINTR) ||
        std::chrono::steady_clock::now() >= deadline)
    {
      ::close(fd);
      return false;
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(1));
  }
#endif
}

}  // namespace blender::angelo_guard
