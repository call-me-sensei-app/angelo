/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * What Angelo's own unconfined code may destroy or signal, decided from facts C holds, never from Python state a
 * script could have changed in place (doc/angelo/script_confinement.rst, "Angelo's own I/O").
 *
 * - Files and folders: `own_path` records the identity of a file or folder Angelo just made (a private folder, a
 *   socket, an endpoint record), holding a descriptor on it where the system allows, so its identity can't be given
 *   to another file while it is held. Outside a script anything is recorded; while one runs (Angelo's code called
 *   by it), only a path inside Angelo's private folders, where a script can write nothing, made since the script's
 *   region began (its birth time), so the path can't be one the script chose for something already there. Angelo's cleanups (at exit, a temporary folder's removal)
 *   remove a path only when `owned_path` says it is one of those, still at that path.
 * - Signals: outside a script, `os.kill` and `os.killpg` reach only this process and its descendants (the system's
 *   own parent links, read without running Python), and never every process (`-1`) or the caller's group (`0`).
 *   A confined thread signals nothing.
 */

#include <Python.h>

#include <algorithm>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <vector>

#include <ctime>
#include <random>

#ifdef _WIN32
#  include <fcntl.h>
#  include <io.h>
#  include <windows.h>
#  include <sddl.h>
#  include <tlhelp32.h>
#else
#  include <fcntl.h>
#  include <sys/stat.h>
#  include <unistd.h>
#  ifdef __APPLE__
#    include <sys/sysctl.h>
#  endif
#endif

#include "BLI_file_time.hh"
#include "BLI_path_utils.hh"
#include "BLI_string.hh"

#if !defined(_WIN32) && defined(WITH_GTESTS)
#  include "BKE_global.hh"
#endif

#include "bpy_angelo_guard_confine_intern.hh"
#include "bpy_angelo_guard_confine_made.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_winpath.hh"

namespace blender::angelo_guard {

namespace {

struct Owned {
#ifdef _WIN32
  std::string path;    /* Normalized and lower-case (what `forget` names). */
  uint64_t volume = 0;
  uint64_t index[2] = {0, 0}; /* The volume's serial and the 128-bit file ID (unique on ReFS too): its identity. */
#else
  dev_t dev = 0;
  ino_t ino = 0;
  int fd = -1; /* Held where the system allows (Linux: any kind, `O_PATH`; elsewhere a folder or a file). */
  bool close_uncertain = false;
#endif
};

std::mutex owned_lock;
std::vector<Owned> owned;
thread_local struct timespec region_began = {0, 0}; /* This thread's outermost region's start (wall clock). */
struct timespec first_region = {0, 0}; /* The process's first region's start (wall clock); set once. */
std::once_flag first_region_set;

/** Whether the file or folder at `path` was made at or after this thread's outermost region began; false when the
 * system can't say. */
/** Whether `path` (not followed) was born at or after `since`; `unknown` when the file system keeps no birth time. */
bool born_since(const std::string &path, const struct timespec &since, bool unknown)
{
#if defined(__linux__)
  struct statx info;
  if (statx(AT_FDCWD, path.c_str(), AT_SYMLINK_NOFOLLOW, STATX_BTIME, &info) != 0) {
    return false;
  }
  if (!(info.stx_mask & STATX_BTIME)) {
    return unknown;
  }
  return info.stx_btime.tv_sec > since.tv_sec ||
         (info.stx_btime.tv_sec == since.tv_sec && info.stx_btime.tv_nsec >= since.tv_nsec);
#elif defined(__APPLE__)
  struct stat info;
  if (lstat(path.c_str(), &info) != 0) {
    return false;
  }
  return info.st_birthtimespec.tv_sec > since.tv_sec ||
         (info.st_birthtimespec.tv_sec == since.tv_sec &&
          info.st_birthtimespec.tv_nsec >= since.tv_nsec);
#elif defined(_WIN32)
  std::wstring wide;
  if (!utf8_to_wide(path, wide)) {
    return false;
  }
  /* The entry itself, not followed (as `GetFileAttributesExW` reads it), through the confinement's only lookup. */
  HANDLE handle = HANDLE(open_for_lookup(wide, false));
  if (handle == INVALID_HANDLE_VALUE) {
    return false;
  }
  FILE_BASIC_INFO basic;
  const bool known = GetFileInformationByHandleEx(handle, FileBasicInfo, &basic, sizeof(basic)) != 0;
  CloseHandle(handle);
  if (!known) {
    return false;
  }
  return blender::file_time::nanoseconds_from_filetime(uint64_t(basic.CreationTime.QuadPart)) >=
         blender::file_time::nanoseconds_saturated(since.tv_sec, since.tv_nsec);
#else
  (void)path;
  (void)since;
  return unknown;
#endif
}

bool born_in_region(const std::string &path)
{
  return born_since(path, region_began, false);
}

bool text_argument(PyObject *arg, std::string &out)
{
  PyObject *bytes = nullptr;
  if (!PyUnicode_FSConverter(arg, &bytes)) {
    PyErr_Clear();
    return false;
  }
  out = PyBytes_AS_STRING(bytes);
  Py_DECREF(bytes);
  return !out.empty();
}

#ifdef _WIN32
/** A file's or folder's identity (volume serial, 128-bit file ID: unique on ReFS and Dev Drives too, the 64-bit index
 * where the file system has no other), its own: a link or junction (a name-surrogate reparse point) is never
 * followed, it is refused; other reparse points (a cloud placeholder, a deduplicated file) are files like any. False
 * when it can't be opened. Opened for no access, sharing read, write and delete. */
bool win_identity(const std::string &path, uint64_t &volume, uint64_t index[2])
{
  std::wstring wide;
  if (!utf8_to_wide(path, wide)) {
    return false;
  }
  HANDLE handle = HANDLE(open_for_lookup(wide, false));
  if (handle == INVALID_HANDLE_VALUE) {
    return false;
  }
  bool known = false, link = true;
  FILE_ATTRIBUTE_TAG_INFO tag = {};
  if (!links::fail_tag_lookup_for_test() &&
      GetFileInformationByHandleEx(handle, FileAttributeTagInfo, &tag, sizeof(tag)))
  {
    link = links::reparse_is_link(tag.FileAttributes, true, tag.ReparseTag);
  }
  else {
    FILE_BASIC_INFO basic = {};
    BY_HANDLE_FILE_INFORMATION attr_info = {};
    if (GetFileInformationByHandleEx(handle, FileBasicInfo, &basic, sizeof(basic))) {
      link = links::reparse_is_link(basic.FileAttributes, false, 0);
    }
    else if (GetFileInformationByHandle(handle, &attr_info)) {
      link = links::reparse_is_link(attr_info.dwFileAttributes, false, 0);
    }
  }
  FILE_ID_INFO id;
  if (!link && GetFileInformationByHandleEx(handle, FileIdInfo, &id, sizeof(id))) {
    volume = id.VolumeSerialNumber;
    memcpy(index, id.FileId.Identifier, sizeof(id.FileId.Identifier));
    known = true;
  }
  BY_HANDLE_FILE_INFORMATION info;
  if (!link && !known && GetFileInformationByHandle(handle, &info)) {
    volume = info.dwVolumeSerialNumber;
    index[0] = (uint64_t(info.nFileIndexHigh) << 32) | info.nFileIndexLow;
    index[1] = 0;
    known = true;
  }
  CloseHandle(handle);
  return known && !link;
}

std::string key_of(const std::string &path)
{
  char normalized[FILE_MAX];
  STRNCPY(normalized, path.c_str());
  BLI_path_normalize(normalized);
  std::string key = normalized;
  for (char &c : key) {
    c = (c == '/') ? '\\' : char(tolower((unsigned char)c));
  }
  while (key.size() > 3 && key.back() == '\\') {
    key.pop_back();
  }
  return key;
}
#else
bool held_matches(const Owned &record)
{
  if (record.close_uncertain) {
    return false;
  }
  if (record.fd < 0) {
    return true; /* Nothing held (a socket outside Linux): the identity alone. */
  }
  struct stat info;
  if (fstat(record.fd, &info) != 0 || info.st_dev != record.dev || info.st_ino != record.ino) {
    return false;
  }
#  ifdef __linux__
  if (info.st_nlink == 0) {
    return false; /* Removed: the held descriptor keeps its number from another file, but it is gone. */
  }
#  endif
  return true;
}
#endif

#ifndef _WIN32
bool name_missing(const std::string &path)
{
  struct stat info;
  return lstat(path.c_str(), &info) == -1 && errno == ENOENT;
}

/** A zero link count establishes unlinking. With a nonzero count, require the descriptor path to
 * be absent and repeat the lookup. That is a filesystem observation, not a guarantee of F_GETPATH
 * after removal. A failed lookup proves nothing about removal. */
bool directory_removed(const Owned &record)
{
  struct stat info;
  if (record.close_uncertain || record.fd < 0 || fstat(record.fd, &info) != 0 ||
      !S_ISDIR(info.st_mode) || info.st_dev != record.dev || info.st_ino != record.ino)
  {
    return false;
  }
  if (info.st_nlink == 0) {
    return true;
  }
  const auto name = descriptor_path(record.fd);
  return name && name_missing(*name) && descriptor_path(record.fd) == name;
}

template<typename CloseDirectory>
bool retire_directory_record(std::vector<Owned> &records,
                             const std::string &path,
                             const long long device,
                             const uint64_t inode,
                             CloseDirectory close_directory)
{
  if (!name_missing(path)) {
    return false; /* A replacement at the earlier name gives us no authority over either folder. */
  }
  for (auto it = records.begin(); it != records.end(); ++it) {
    if (it->dev != device || it->ino != inode) {
      continue;
    }
    if (!directory_removed(*it) || !name_missing(path)) {
      return false;
    }
    const int fd = it->fd;
    it->fd = -1;
    if (close_directory(fd) != 0) {
      /* A failing close may have released the number. Keep the identity without the old number. */
      it->close_uncertain = true;
      return false;
    }
    records.erase(it);
    return true;
  }
  return true; /* A lease resumed after restart can have a Python hold only. */
}

bool retire_owned_directory(const std::string &path, const long long device, const uint64_t inode)
{
  std::lock_guard<std::mutex> guard(owned_lock);
  return retire_directory_record(owned, path, device, inode, close);
}

/** End this process's record of the exact directory identity without its removal (a kept profile whose lease ends:
 * another process may purge it next). Found by identity, never by name; a close whose result is lost keeps the
 * identity latched (close_uncertain) and answers false. No record: true. */
bool release_owned_directory_locked(const long long device, const uint64_t inode)
{
  std::lock_guard<std::mutex> guard(owned_lock);
  for (auto it = owned.begin(); it != owned.end(); ++it) {
    if (it->dev != device || it->ino != inode) {
      continue;
    }
    if (it->close_uncertain) {
      return false;
    }
    const int fd = it->fd;
    it->fd = -1;
    if (fd >= 0 && close(fd) != 0) {
      it->close_uncertain = true;
      return false;
    }
    owned.erase(it);
    return true;
  }
  return true;
}

template<typename CloseFile>
std::vector<FileIdentity> retire_file_records(std::vector<Owned> &records,
                                              std::vector<FileIdentity> targets,
                                              CloseFile close_file)
{
  targets.erase(std::remove_if(targets.begin(),
                               targets.end(),
                               [](const FileIdentity &id) { return id.ino == 0; }),
                targets.end());
  if (targets.empty()) {
    return {};
  }
  std::sort(targets.begin(), targets.end());
  targets.erase(std::unique(targets.begin(), targets.end()), targets.end());

  std::vector<FileIdentity> retired;
  size_t write = 0;
  for (size_t read = 0; read < records.size(); ++read) {
    Owned &record = records[read];
    const FileIdentity id{static_cast<long long>(record.dev), static_cast<uint64_t>(record.ino)};
    if (std::binary_search(targets.begin(), targets.end(), id) && !record.close_uncertain &&
        record.fd >= 0)
    {
      struct stat info;
      if (fstat(record.fd, &info) == 0 && !S_ISDIR(info.st_mode) && info.st_dev == record.dev &&
          info.st_ino == record.ino && info.st_nlink == 0)
      {
        const int fd = record.fd;
        record.fd = -1;
        if (close_file(fd) == 0) {
          retired.push_back(id);
          continue; /* Compact out retired record in one pass. */
        }
        /* A failing close may have released the number. Keep the identity without the old number. */
        record.close_uncertain = true;
      }
    }
    if (write != read) {
      records[write] = record;
    }
    ++write;
  }
  records.erase(records.begin() + static_cast<std::ptrdiff_t>(write), records.end());
  return retired;
}

template<typename CloseFile>
bool retire_file_record(std::vector<Owned> &records,
                        const long long device,
                        const uint64_t inode,
                        CloseFile close_file)
{
  return !retire_file_records(records, {FileIdentity{device, inode}}, close_file).empty();
}
#endif

#ifndef _WIN32
/** Take ownership of the descriptor for an already checked identity. */
bool record_opened(const struct stat &info, const int fd)
{
  std::lock_guard<std::mutex> guard(owned_lock);
  for (Owned &record : owned) {
    if (record.dev != info.st_dev || record.ino != info.st_ino) {
      continue;
    }
    if (record.close_uncertain) {
      if (fd >= 0) {
        close(fd);
      }
      return false;
    }
    if (record.fd < 0 && S_ISDIR(info.st_mode)) {
      /* An identity-only record may have outlived a non-directory inode. Pin the directory now. */
      record.fd = fd;
      return true;
    }
    if (held_matches(record)) {
      if (fd >= 0) {
        close(fd);
      }
      return true;
    }
  }
  owned.push_back(Owned{info.st_dev, info.st_ino, fd});
  return true;
}
#endif

bool record_path(const std::string &path)
{
#ifdef _WIN32
  uint64_t volume, index[2];
  if (!win_identity(path, volume, index)) {
    return false; /* Gone, unreadable, or a link: nothing recorded (its cleanup leaves it). */
  }
  const std::string key = key_of(path);
  std::lock_guard<std::mutex> guard(owned_lock);
  for (const Owned &record : owned) {
    if (record.volume == volume && record.index[0] == index[0] && record.index[1] == index[1]) {
      return true;
    }
  }
  owned.push_back(Owned{key, volume, {index[0], index[1]}});
  return true;
#else
  struct stat info;
  if (lstat(path.c_str(), &info) != 0 || S_ISLNK(info.st_mode)) {
    return false;
  }
  int fd = -1;
#  ifdef __linux__
  fd = open(path.c_str(), O_PATH | O_NOFOLLOW | O_CLOEXEC);
#  else
  if (S_ISDIR(info.st_mode)) {
    fd = open(path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
  }
  else if (S_ISREG(info.st_mode)) {
    fd = open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
  }
#  endif
  if (fd < 0 && S_ISDIR(info.st_mode)) {
    return false; /* A directory record must pin the identity retirement will check. */
  }
  struct stat opened;
  if (fd >= 0 && (fstat(fd, &opened) != 0 || opened.st_dev != info.st_dev || opened.st_ino != info.st_ino)) {
    close(fd);
    return false; /* Replaced between the two looks. */
  }
  return record_opened(info, fd);
#endif
}

#ifndef _WIN32
bool directory_owned(const struct stat &info)
{
  std::lock_guard<std::mutex> guard(owned_lock);
  for (const Owned &record : owned) {
    if (record.dev == info.st_dev && record.ino == info.st_ino) {
      return record.fd >= 0 && held_matches(record);
    }
  }
  return false;
}
#endif

bool path_owned(const std::string &path)
{
#ifdef _WIN32
  uint64_t volume, index[2];
  if (!win_identity(path, volume, index)) {
    return false; /* A link or junction put in its place is never Angelo's. */
  }
  std::lock_guard<std::mutex> guard(owned_lock);
  for (const Owned &record : owned) {
    if (record.volume == volume && record.index[0] == index[0] && record.index[1] == index[1]) {
      return true;
    }
  }
  return false;
#else
  struct stat info;
  if (lstat(path.c_str(), &info) != 0 || S_ISLNK(info.st_mode)) {
    return false;
  }
  std::lock_guard<std::mutex> guard(owned_lock);
  for (const Owned &record : owned) {
    if (record.close_uncertain) {
      continue;
    }
    if (record.dev == info.st_dev && record.ino == info.st_ino) {
      if (S_ISDIR(info.st_mode) && record.fd < 0) {
        return false;
      }
      return held_matches(record);
    }
  }
  return false;
#endif
}

void forget_path(const std::string &path)
{
#ifdef _WIN32
  uint64_t volume = 0, index[2] = {0, 0};
  const bool identified = win_identity(path, volume, index);
  const std::string key = key_of(path);
  std::lock_guard<std::mutex> guard(owned_lock);
  for (auto it = owned.begin(); it != owned.end(); ++it) {
    if ((identified && it->volume == volume && it->index[0] == index[0] && it->index[1] == index[1]) ||
        it->path == key)
    {
      owned.erase(it);
      return;
    }
  }
#else
  std::lock_guard<std::mutex> guard(owned_lock);
  struct stat info;
  if (lstat(path.c_str(), &info) != 0) {
    return;
  }
  for (auto it = owned.begin(); it != owned.end(); ++it) {
    if (it->close_uncertain) {
      continue;
    }
    if (it->dev == info.st_dev && it->ino == info.st_ino) {
      if (it->fd >= 0) {
        close(it->fd);
      }
      owned.erase(it);
      return;
    }
  }
#endif
}

/** The parent of `pid`, from the system's own process table; -1 when unknown. */
long long parent_of(long long pid)
{
#if defined(__linux__)
  char name[64];
  snprintf(name, sizeof(name), "/proc/%lld/stat", pid);
  FILE *file = fopen(name, "re");
  if (file == nullptr) {
    return -1;
  }
  char buffer[1024];
  const size_t size = fread(buffer, 1, sizeof(buffer) - 1, file);
  fclose(file);
  buffer[size] = '\0';
  const char *close_paren = strrchr(buffer, ')'); /* The command name may hold anything, ')' included. */
  long long parent = -1;
  char state = 0;
  if (close_paren == nullptr || sscanf(close_paren + 1, " %c %lld", &state, &parent) != 2) {
    return -1;
  }
  return parent;
#elif defined(__APPLE__)
  struct kinfo_proc info;
  size_t size = sizeof(info);
  int request[4] = {CTL_KERN, KERN_PROC, KERN_PROC_PID, int(pid)};
  if (sysctl(request, 4, &info, &size, nullptr, 0) != 0 || size == 0) {
    return -1;
  }
  return info.kp_eproc.e_ppid;
#elif defined(_WIN32)
  HANDLE snapshot = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
  if (snapshot == INVALID_HANDLE_VALUE) {
    return -1;
  }
  PROCESSENTRY32 entry;
  entry.dwSize = sizeof(entry);
  long long parent = -1;
  for (BOOL more = Process32First(snapshot, &entry); more; more = Process32Next(snapshot, &entry)) {
    if ((long long)entry.th32ProcessID == pid) {
      parent = entry.th32ParentProcessID;
      break;
    }
  }
  CloseHandle(snapshot);
  return parent;
#else
  (void)pid;
  return -1;
#endif
}

long long this_process()
{
#ifdef _WIN32
  return (long long)GetCurrentProcessId();
#else
  return (long long)getpid();
#endif
}

/** Whether `pid` is this process or one of its descendants. */
bool ours(long long pid)
{
  const long long self = this_process();
  for (int hops = 0; hops < 64 && pid > 1; hops++) {
    if (pid == self) {
      return true;
    }
    const long long parent = parent_of(pid);
    if (parent == pid) {
      return false;
    }
    pid = parent;
  }
  return false;
}

/** Outside a script, anything; while one runs, only what is inside Angelo's private folders (refused to it). */
bool may_record(const std::string &path)
{
  if (!confined_now() && !frames_confined()) {
    return true;
  }
  return folders().judge(path.c_str(), true) == Refusal::Private && born_in_region(path);
}

}  // namespace

#ifdef _WIN32
bool windows_owned_identity(const std::string &path, uint64_t &volume, uint64_t index[2])
{
  return win_identity(path, volume, index);
}
#endif

bool owned_or_inside_owned(const std::string &key)
{
  std::string current = key;
  while (!current.empty()) {
    if (path_owned(current)) {
      return true;
    }
#ifdef _WIN32
    const size_t cut = current.find_last_of("\\/");
#else
    const size_t cut = current.rfind('/');
#endif
    if (cut == std::string::npos || cut == 0 || (cut == 2 && current[1] == ':')) {
      break;
    }
    current.resize(cut);
  }
  return false;
}

bool owned_exactly(const std::string &path)
{
  return path_owned(path);
}

bool record_owned(const std::string &path)
{
  return record_path(path);
}

#ifndef _WIN32
bool retire_owned_file(const long long device, const uint64_t inode)
{
  if (inode == 0) {
    return false;
  }
  std::lock_guard<std::mutex> guard(owned_lock);
  return retire_file_record(owned, device, inode, close);
}

std::vector<FileIdentity> retire_owned_files(std::vector<FileIdentity> targets)
{
  if (targets.empty()) {
    return {};
  }
  std::lock_guard<std::mutex> guard(owned_lock);
  return retire_file_records(owned, std::move(targets), close);
}

bool release_owned_directory(const long long device, const uint64_t inode)
{
  return release_owned_directory_locked(device, inode);
}

static int open_pin_for_test(const std::string &path, struct stat &info)
{
  if (lstat(path.c_str(), &info) != 0 || !S_ISREG(info.st_mode)) {
    return -1;
  }
#  ifdef __linux__
  return open(path.c_str(), O_PATH | O_NOFOLLOW | O_CLOEXEC);
#  else
  return open(path.c_str(), O_RDONLY | O_NOFOLLOW | O_CLOEXEC | O_NONBLOCK);
#  endif
}

bool test_retire_file_close_error_latch(const std::string &path)
{
  struct stat info;
  const int fd = open_pin_for_test(path, info);
  if (fd < 0) {
    return false;
  }
  if (unlink(path.c_str()) != 0) {
    close(fd);
    return false;
  }
  std::vector<Owned> records = {{info.st_dev, info.st_ino, fd}};
  int close_calls = 0;
  auto fail_close = [&](const int held_fd) {
    close_calls++;
    close(held_fd); /* Release the real fd while simulating an uncertain close return. */
    return -1;
  };
  const bool first_refused = !retire_file_record(records, info.st_dev, info.st_ino, fail_close);
  const bool latched = records.size() == 1 && records.front().dev == info.st_dev &&
                       records.front().ino == info.st_ino && records.front().fd == -1 &&
                       records.front().close_uncertain;
  const bool second_refused = !retire_file_record(records, info.st_dev, info.st_ino, fail_close);
  return first_refused && latched && second_refused && close_calls == 1;
}

bool test_retire_file_refuses_unpinned()
{
  std::vector<Owned> records = {{1, 42, -1}};
  int close_calls = 0;
  auto never_close = [&](const int /*held_fd*/) {
    close_calls++;
    return 0;
  };
  const bool refused = !retire_file_record(records, 1, 42, never_close);
  return refused && close_calls == 0 && records.size() == 1 && records.front().dev == 1 &&
         records.front().ino == 42 && records.front().fd == -1 && !records.front().close_uncertain;
}

bool test_retire_files_batch_mixed(const std::string &retire_path,
                                   const std::string &latch_path,
                                   const std::string &live_path)
{
  struct stat retire_info, latch_info, live_info;
  const int retire_fd = open_pin_for_test(retire_path, retire_info);
  const int latch_fd = open_pin_for_test(latch_path, latch_info);
  const int live_fd = open_pin_for_test(live_path, live_info);
  if (retire_fd < 0 || latch_fd < 0 || live_fd < 0) {
    if (retire_fd >= 0) {
      close(retire_fd);
    }
    if (latch_fd >= 0) {
      close(latch_fd);
    }
    if (live_fd >= 0) {
      close(live_fd);
    }
    return false;
  }
  if (unlink(retire_path.c_str()) != 0 || unlink(latch_path.c_str()) != 0) {
    close(retire_fd);
    close(latch_fd);
    close(live_fd);
    return false;
  }
  std::vector<Owned> records = {
      {live_info.st_dev, live_info.st_ino, live_fd},
      {retire_info.st_dev, retire_info.st_ino, retire_fd},
      {1, 999999, -1},
      {latch_info.st_dev, latch_info.st_ino, latch_fd},
  };
  int close_calls = 0;
  auto selective_close = [&](const int held_fd) {
    close_calls++;
    const int rc = close(held_fd);
    return held_fd == latch_fd ? -1 : rc;
  };
  const std::vector<FileIdentity> query = {
      {static_cast<long long>(latch_info.st_dev), static_cast<uint64_t>(latch_info.st_ino)},
      {static_cast<long long>(retire_info.st_dev), static_cast<uint64_t>(retire_info.st_ino)},
      {static_cast<long long>(retire_info.st_dev), static_cast<uint64_t>(retire_info.st_ino)},
      {static_cast<long long>(live_info.st_dev), static_cast<uint64_t>(live_info.st_ino)},
      {1, 999999},
      {1, 0},
  };
  const std::vector<FileIdentity> first = retire_file_records(records, query, selective_close);
  const std::vector<FileIdentity> second = retire_file_records(records, query, selective_close);
  const bool ok = first.size() == 1 && first[0].dev == static_cast<long long>(retire_info.st_dev) &&
                  first[0].ino == static_cast<uint64_t>(retire_info.st_ino) && second.empty() &&
                  close_calls == 2 && records.size() == 3 &&
                  records[0].dev == live_info.st_dev && records[0].ino == live_info.st_ino &&
                  records[0].fd == live_fd && !records[0].close_uncertain &&
                  records[1].dev == 1 && records[1].ino == 999999 && records[1].fd == -1 &&
                  !records[1].close_uncertain &&
                  records[2].dev == latch_info.st_dev && records[2].ino == latch_info.st_ino &&
                  records[2].fd == -1 && records[2].close_uncertain;
  close(live_fd);
  return ok;
}
#endif

void owned_region_began()
{
  writable_region_began();
  remote_region_began(); /* Roots named from now on may hold what a script appended: their shares are not noted. */
  lookup_cache_forget(); /* The folders resolved before may hold a link since (wrap_lookup.cc). */
  /* File systems stamp with a coarse clock (Linux: the last tick), which can read earlier than this precise one:
   * 20 ms earlier still counts as made in the region (a script can make nothing in Angelo's private folders). */
  timespec_get(&region_began, TIME_UTC);
  region_began.tv_nsec -= 20000000L;
  if (region_began.tv_nsec < 0) {
    region_began.tv_nsec += 1000000000L;
    region_began.tv_sec -= 1;
  }
  std::call_once(first_region_set, []() { first_region = region_began; });
}

bool born_since_first_region(const std::string &path)
{
  if (first_region.tv_sec == 0 && first_region.tv_nsec == 0) {
    return false; /* No script region began in this process yet. */
  }
  return born_since(path, first_region, true); /* No birth time kept: it may be a script's (fail closed). */
}

int signal_refused(const char *event, PyObject *args, bool confined)
{
  if (confined) {
    return refuse(PROGRAMS, event); /* Other processes, and Angelo's own: a script signals nothing. */
  }
  if (PyTuple_GET_SIZE(args) < 2) {
    return 0;
  }
  const long long target = PyLong_AsLongLong(PyTuple_GET_ITEM(args, 0));
  const long long number = PyLong_AsLongLong(PyTuple_GET_ITEM(args, 1));
  if (PyErr_Occurred()) {
    PyErr_Clear();
    return 0; /* The call itself fails on such arguments. */
  }
  const bool group = strcmp(event, "os.killpg") == 0;
  if (number == 0 && target > 0) {
    return 0; /* Whether a process exists: nothing is delivered. */
  }
  const long long leader = group ? target : (target < 0 ? -target : target);
  if (leader > 1 && ours(leader)) {
    return 0;
  }
  PyErr_Format(PyExc_PermissionError,
               "Angelo signals only processes it started (%s of %lld refused: not this process or one of its "
               "descendants)",
               event, target);
  return -1;
}

static PyObject *guard_own_path(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (!text_argument(arg, path) || !may_record(path)) {
    Py_RETURN_FALSE; /* Nothing recorded: its cleanup leaves it in place. */
  }
  return PyBool_FromLong(record_path(path));
}

/** `make_owned_dir(parent, prefix)`: a new folder `<parent>/<prefix><random>`, made by C inside Angelo's private
 * folders and recorded at once: fresh by construction, so no birth time is needed (a file system that keeps none
 * still has Angelo's folders removed by its cleanups). Its path, or None when it can't be made there. */
static PyObject *guard_make_owned_dir(PyObject * /*self*/, PyObject *args)
{
  PyObject *parent_arg, *prefix_arg;
  if (!PyArg_ParseTuple(args, "OO:make_owned_dir", &parent_arg, &prefix_arg)) {
    return nullptr;
  }
  std::string parent, prefix;
  if (script_calling()) {
    Py_RETURN_NONE; /* A script's own call: nothing is made in Angelo's folders for it (Angelo's code it calls may). */
  }
  if (!text_argument(parent_arg, parent) || !text_argument(prefix_arg, prefix) ||
      prefix.find_first_of("/\\") != std::string::npos || prefix == "." || prefix == "..")
  {
    Py_RETURN_NONE;
  }
  const std::string probe = parent + "/" + prefix + "x";
  if (folders().judge(probe, true) != Refusal::Private) {
    Py_RETURN_NONE; /* Only inside Angelo's private folders, where a script makes nothing. */
  }
  std::string made;
  Py_BEGIN_ALLOW_THREADS;
#ifdef _WIN32
  /* Owner-only, as Python's own `tempfile.mkdtemp` makes it on Windows (CPython gh-118486): the parent's
   * permissions are not inherited. */
  PSECURITY_DESCRIPTOR descriptor = nullptr;
  ConvertStringSecurityDescriptorToSecurityDescriptorW(
      L"D:P(A;OICI;FA;;;SY)(A;OICI;FA;;;BA)(A;OICI;FA;;;OW)", SDDL_REVISION_1, &descriptor, nullptr);
  SECURITY_ATTRIBUTES attributes = {sizeof(attributes), descriptor, FALSE};
  for (int attempt = 0; attempt < 32 && made.empty() && descriptor != nullptr; attempt++) {
    thread_local std::random_device source; /* Unique, not secret: no script writes in a private folder. */
    char suffix[17];
    snprintf(suffix, sizeof(suffix), "%08x%08x", unsigned(source()), unsigned(source()));
    const std::string candidate = parent + "\\" + prefix + suffix;
    std::wstring wide;
    if (utf8_to_wide(candidate, wide) && !wide.empty() && CreateDirectoryW(wide.c_str(), &attributes))
    {
      made = candidate;
    }
    else if (GetLastError() != ERROR_ALREADY_EXISTS) {
      break; /* Another failure than a name taken: trying other names won't help. */
    }
  }
  if (descriptor != nullptr) {
    LocalFree(descriptor);
  }
#else
  std::string pattern = parent + "/" + prefix + "XXXXXXXX";
  std::vector<char> buffer(pattern.begin(), pattern.end());
  buffer.push_back('\0');
  if (mkdtemp(buffer.data()) != nullptr) {
    made = buffer.data();
  }
#endif
  Py_END_ALLOW_THREADS;
  if (made.empty() || !record_path(made)) {
    Py_RETURN_NONE;
  }
  return PyUnicode_DecodeFSDefault(made.c_str());
}

static PyObject *guard_owned_path(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (!text_argument(arg, path)) {
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(path_owned(path));
}

static PyObject *guard_disown_path(PyObject * /*self*/, PyObject *arg)
{
  std::string path;
  if (text_argument(arg, path) && may_record(path)) {
    forget_path(path);
  }
  Py_RETURN_NONE;
}

#ifndef _WIN32
static PyObject *guard_fab_directory(PyObject *args, const bool register_directory)
{
  PyObject *path_arg, *device_arg, *inode_arg;
  if (!PyArg_ParseTuple(args, "OOO", &path_arg, &device_arg, &inode_arg)) {
    return nullptr;
  }
  std::string path;
  if (!PyLong_CheckExact(device_arg) || !PyLong_CheckExact(inode_arg) ||
      !text_argument(path_arg, path) || path[0] != '/' ||
      (register_directory && !may_record(path)))
  {
    Py_RETURN_FALSE;
  }
  const long long device = PyLong_AsLongLong(device_arg);
  const uint64_t inode = PyLong_AsUnsignedLongLong(inode_arg);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  const int fd = open(path.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
  if (fd < 0) {
    Py_RETURN_FALSE;
  }
  struct stat info;
  const bool exact = fstat(fd, &info) == 0 && S_ISDIR(info.st_mode) && inode != 0 &&
                     info.st_dev == device && info.st_ino == inode;
  if (exact && register_directory) {
    return PyBool_FromLong(record_opened(info, fd));
  }
  const bool found = exact && directory_owned(info);
  close(fd);
  return PyBool_FromLong(found);
}

static PyObject *guard_own_fab_directory(PyObject *, PyObject *args)
{
  return guard_fab_directory(args, true);
}

static PyObject *guard_fab_directory_owned(PyObject *, PyObject *args)
{
  return guard_fab_directory(args, false);
}

/** An unpredictable name part for a new private folder (the kernel's random source on every system). */
static unsigned random_word()
{
#  ifdef __APPLE__
  return unsigned(arc4random());
#  else
  static thread_local std::random_device device;
  return unsigned(device());
#  endif
}

/** Once a leaf has been made, hand its open descriptor to the lease even if its native record
 * is refused. None is reserved for a refusal before a directory was created. */
static PyObject *make_fab_directory(PyObject *args, const bool refuse_registration)
{
  PyObject *parent_arg, *prefix_arg;
  int parent_fd;
  if (!PyArg_ParseTuple(args, "OOi:make_fab_directory", &parent_arg, &prefix_arg, &parent_fd)) {
    return nullptr;
  }
  std::string parent, prefix;
  if (confined_now() || frames_confined() || script_calling() ||
      !text_argument(parent_arg, parent) || parent[0] != '/' ||
      !text_argument(prefix_arg, prefix) || prefix.find_first_of("/\\") != std::string::npos ||
      folders().judge(parent + "/" + prefix + "x", true) != Refusal::Private)
  {
    Py_RETURN_NONE;
  }
  struct stat held_parent, named_parent;
  if (fstat(parent_fd, &held_parent) != 0 || !S_ISDIR(held_parent.st_mode) ||
      held_parent.st_uid != getuid() || (held_parent.st_mode & 0077) != 0 ||
      lstat(parent.c_str(), &named_parent) != 0 || !S_ISDIR(named_parent.st_mode) ||
      held_parent.st_dev != named_parent.st_dev || held_parent.st_ino != named_parent.st_ino)
  {
    Py_RETURN_NONE;
  }
  for (int attempt = 0; attempt < 32; attempt++) {
    char suffix[17];
    try {
      snprintf(suffix, sizeof(suffix), "%08x%08x", random_word(), random_word());
    }
    catch (...) {
      /* No random source: a closed error before anything is made (not the fallback allocator's None). */
      PyErr_SetString(PyExc_OSError, "Fab allocation has no random source");
      return nullptr;
    }
    const std::string name = prefix + suffix;
    if (mkdirat(parent_fd, name.c_str(), 0700) != 0) {
      if (errno == EEXIST) {
        continue;
      }
      Py_RETURN_NONE;
    }
    /* From here the empty folder exists and no one holds it yet: a failure before the handoff removes it again
     * through the held, owner-only parent (nobody else can put anything at that name), so no unowned leaf stays. */
    /* The removal is verified; when it fails the error names the leaf (OSError.filename), so the Python allocation
     * keeps it and removes it later under the same held parent: no unowned leaf is ever left. */
    const auto unmade = [&]() -> PyObject * {
      const int saved = errno;
      struct stat left;
      const bool gone = (unlinkat(parent_fd, name.c_str(), AT_REMOVEDIR) == 0 || errno == ENOENT) &&
                        fstatat(parent_fd, name.c_str(), &left, AT_SYMLINK_NOFOLLOW) != 0 && errno == ENOENT;
      if (gone) {
        errno = saved;
        return PyErr_SetFromErrno(PyExc_OSError);
      }
      PyObject *leaf = PyUnicode_DecodeFSDefault(name.c_str());
      if (leaf != nullptr) {
        PyObject *error = Py_BuildValue("(isN)", saved, "Fab allocation kept its leaf", leaf);
        if (error != nullptr) {
          PyErr_SetObject(PyExc_OSError, error);
          Py_DECREF(error);
        }
      }
      return nullptr;
    };
    struct stat named, opened;
    if (fstatat(parent_fd, name.c_str(), &named, AT_SYMLINK_NOFOLLOW) != 0) {
      return unmade();
    }
    const int fd = openat(parent_fd, name.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
    if (fd < 0) {
      return unmade();
    }
    /* Prepare the handoff before proving the opened identity. After proof, Python must receive
     * the original descriptor even when native registration is refused. */
    PyObject *leaf = PyUnicode_DecodeFSDefault(name.c_str());
    PyObject *result = leaf == nullptr ? nullptr : Py_BuildValue("(Ni)", leaf, fd);
    if (result == nullptr) {
      close(fd);
      PyErr_Clear();
      return unmade();
    }
    if (fstat(fd, &opened) != 0) {
      Py_DECREF(result); /* Closes nothing: the descriptor is still ours. */
      close(fd);
      return unmade(); /* The leaf at the name is the one made above: identity unread, it is removed again. */
    }
    if (!S_ISDIR(opened.st_mode) || !opened.st_ino || opened.st_dev != named.st_dev || opened.st_ino != named.st_ino)
    {
      close(fd);
      Py_DECREF(result);
      PyErr_SetString(PyExc_OSError, "Fab allocation identity is unproved");
      return nullptr;
    }
    if (!refuse_registration) {
      const int native_fd = fcntl(fd, F_DUPFD_CLOEXEC, 0);
      if (native_fd >= 0) {
        record_opened(opened, native_fd);
      }
    }
    return result;
  }
  Py_RETURN_NONE;
}

static PyObject *guard_make_fab_directory(PyObject *, PyObject *args)
{
  return make_fab_directory(args, false);
}

static PyObject *guard_release_owned_directory(PyObject * /*self*/, PyObject *args)
{
  PyObject *device_arg, *inode_arg;
  if (!PyArg_ParseTuple(args, "OO:release_owned_directory", &device_arg, &inode_arg)) {
    return nullptr;
  }
  if (!PyLong_CheckExact(device_arg) || !PyLong_CheckExact(inode_arg) || confined_now() || frames_confined() ||
      script_calling())
  {
    Py_RETURN_FALSE;
  }
  const long long device = PyLong_AsLongLong(device_arg);
  const uint64_t inode = PyLong_AsUnsignedLongLong(inode_arg);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  return PyBool_FromLong(release_owned_directory(device, inode));
}

static PyObject *guard_retire_owned_directory(PyObject * /*self*/, PyObject *args)
{
  PyObject *path_arg, *device_arg, *inode_arg;
  if (!PyArg_ParseTuple(args, "OOO:retire_owned_directory", &path_arg, &device_arg, &inode_arg)) {
    return nullptr;
  }
  std::string path;
  if (!PyLong_CheckExact(device_arg) || !PyLong_CheckExact(inode_arg) ||
      !text_argument(path_arg, path) || path[0] != '/' || !may_record(path))
  {
    Py_RETURN_FALSE;
  }
  const long long device = PyLong_AsLongLong(device_arg);
  const uint64_t inode = PyLong_AsUnsignedLongLong(inode_arg);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  return PyBool_FromLong(retire_owned_directory(path, device, inode));
}

static PyObject *guard_retire_owned_file(PyObject * /*self*/, PyObject *args)
{
  PyObject *device_arg, *inode_arg;
  if (!PyArg_ParseTuple(args, "OO:retire_owned_file", &device_arg, &inode_arg)) {
    return nullptr;
  }
  if (!PyLong_CheckExact(device_arg) || !PyLong_CheckExact(inode_arg) || confined_now() ||
      frames_confined() || script_calling())
  {
    Py_RETURN_FALSE;
  }
  const long long device = PyLong_AsLongLong(device_arg);
  const uint64_t inode = PyLong_AsUnsignedLongLong(inode_arg);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  return PyBool_FromLong(retire_owned_file(device, inode));
}

static PyObject *guard_retire_owned_files(PyObject * /*self*/, PyObject *args)
{
  PyObject *identities_arg;
  if (!PyArg_ParseTuple(args, "O:retire_owned_files", &identities_arg)) {
    return nullptr;
  }
  if (confined_now() || frames_confined() || script_calling()) {
    return PyList_New(0);
  }
  PyObject *iter = PyObject_GetIter(identities_arg);
  if (iter == nullptr) {
    return nullptr;
  }
  std::vector<FileIdentity> targets;
  if (PySequence_Check(identities_arg)) {
    const Py_ssize_t hint = PySequence_Size(identities_arg);
    if (hint > 0) {
      targets.reserve(static_cast<size_t>(hint));
    }
    else if (hint < 0) {
      PyErr_Clear();
    }
  }
  while (PyObject *item = PyIter_Next(iter)) {
    if (!PyTuple_CheckExact(item) || PyTuple_GET_SIZE(item) != 2) {
      Py_DECREF(item);
      Py_DECREF(iter);
      PyErr_SetString(PyExc_TypeError, "retire_owned_files expects an iterable of (dev, ino) int pairs");
      return nullptr;
    }
    PyObject *device_arg = PyTuple_GET_ITEM(item, 0);
    PyObject *inode_arg = PyTuple_GET_ITEM(item, 1);
    if (!PyLong_CheckExact(device_arg) || !PyLong_CheckExact(inode_arg)) {
      Py_DECREF(item);
      Py_DECREF(iter);
      PyErr_SetString(PyExc_TypeError, "retire_owned_files expects an iterable of (dev, ino) int pairs");
      return nullptr;
    }
    const long long device = PyLong_AsLongLong(device_arg);
    const uint64_t inode = PyLong_AsUnsignedLongLong(inode_arg);
    Py_DECREF(item);
    if (PyErr_Occurred()) {
      Py_DECREF(iter);
      return nullptr;
    }
    if (inode != 0) {
      targets.push_back(FileIdentity{device, inode});
    }
  }
  Py_DECREF(iter);
  if (PyErr_Occurred()) {
    return nullptr;
  }
  const std::vector<FileIdentity> retired = retire_owned_files(std::move(targets));
  PyObject *result = PyList_New(static_cast<Py_ssize_t>(retired.size()));
  if (result == nullptr) {
    return nullptr;
  }
  for (size_t i = 0; i < retired.size(); ++i) {
    PyObject *pair = Py_BuildValue("(LK)", retired[i].dev, static_cast<unsigned long long>(retired[i].ino));
    if (pair == nullptr) {
      Py_DECREF(result);
      return nullptr;
    }
    PyList_SET_ITEM(result, static_cast<Py_ssize_t>(i), pair);
  }
  return result;
}

#  ifdef WITH_GTESTS
static PyObject *guard_test_fab_allocation_registration_refused(PyObject *, PyObject *args)
{
  if (!G.background || std::getenv("ANGELO_QA_DIR") == nullptr || confined_now() ||
      frames_confined() || script_calling())
  {
    Py_RETURN_NONE;
  }
  return make_fab_directory(args, true);
}

/** Run the real retirement logic on a local record and an empty directory made by this fixture. */
static PyObject *guard_test_retirement_close_error(PyObject *, PyObject *)
{
  if (!G.background || std::getenv("ANGELO_QA_DIR") == nullptr || confined_now() ||
      frames_confined() || script_calling())
  {
    Py_RETURN_FALSE;
  }
#    ifdef __APPLE__
  char path[] = "/private/tmp/angelo-fab-retirement-XXXXXXXX";
  const char *const holder = "/private/tmp";
#    else
  char path[] = "/tmp/angelo-fab-retirement-XXXXXXXX";
  const char *const holder = "/tmp";
#    endif
  if (mkdtemp(path) == nullptr) {
    Py_RETURN_FALSE;
  }
  const int sentinel = open(holder, O_RDONLY | O_DIRECTORY | O_CLOEXEC);
  const int fd = open(path, O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
  struct stat info;
  const bool identified = fd >= 0 && fstat(fd, &info) == 0;
  const bool removed = rmdir(path) == 0;
  bool passed = false;
  if (sentinel >= 0 && identified && removed) {
    std::vector<Owned> records = {{info.st_dev, info.st_ino, fd}};
    int reused = -1;
    bool attempted_close = false;
    auto lose_close_result = [&](const int held_fd) {
      attempted_close = true;
      if (close(held_fd) == 0) {
        reused = fcntl(sentinel, F_DUPFD_CLOEXEC, held_fd);
      }
      return -1;
    };
    const bool refused = !retire_directory_record(
        records, path, info.st_dev, info.st_ino, lose_close_result);
    const auto latched = [&]() {
      return records.size() == 1 && records.front().dev == info.st_dev &&
             records.front().ino == info.st_ino && records.front().fd == -1 &&
             records.front().close_uncertain;
    };
    const bool first_latched = latched();
    bool retry_closed = false;
    auto observe_close = [&](const int /*held_fd*/) {
      retry_closed = true;
      return -1;
    };
    const bool retry_refused = !retire_directory_record(
        records, path, info.st_dev, info.st_ino, observe_close);
    passed = refused && first_latched && retry_refused && !retry_closed && latched() && reused == fd &&
             fcntl(reused, F_GETFD) != -1;
    if (reused >= 0) {
      close(reused);
    }
    if (!attempted_close) {
      close(fd);
    }
  }
  else if (fd >= 0) {
    close(fd);
  }
  if (sentinel >= 0) {
    close(sentinel);
  }
  return PyBool_FromLong(passed);
}
#  endif
#endif

static PyObject *guard_process_ours(PyObject * /*self*/, PyObject *arg)
{
  const long long pid = PyLong_AsLongLong(arg);
  if (PyErr_Occurred()) {
    PyErr_Clear();
    Py_RETURN_FALSE;
  }
  return PyBool_FromLong(pid > 1 && ours(pid));
}

/** Decode a path argument (str, bytes, or PathLike) for native guard file helpers.
 *
 * Windows filename contract: paths are converted through strict UTF-8 (matching the confinement's
 * single `utf8_to_wide` decoder), so NTFS filenames containing unpaired UTF-16 surrogate code units
 * are rejected (`ScriptConfined` while confined, `UnicodeEncodeError` while unconfined) rather than
 * decoded through a second permissive path. */
static bool decode_guard_path(PyObject *arg, PyObject **r_fs_path, std::string &r_path)
{
  PyObject *fs_path = PyOS_FSPath(arg);
  if (fs_path == nullptr) {
    return false;
  }
  if (PyUnicode_Check(fs_path)) {
    Py_ssize_t size = 0;
    const char *utf8 = PyUnicode_AsUTF8AndSize(fs_path, &size);
    PyObject *encoded = nullptr;
    if (utf8 == nullptr) {
#ifdef _WIN32
      Py_DECREF(fs_path);
      if (confined_now()) {
        PyErr_Clear();
        refuse(PRIVATE, "unresolvable path");
      }
      return false;
#else
      PyErr_Clear();
      encoded = PyUnicode_EncodeFSDefault(fs_path);
      if (encoded == nullptr) {
        Py_DECREF(fs_path);
        if (confined_now()) {
          PyErr_Clear();
          refuse(PRIVATE, "unresolvable path");
        }
        return false;
      }
      utf8 = PyBytes_AS_STRING(encoded);
      size = PyBytes_GET_SIZE(encoded);
#endif
    }
    if (std::memchr(utf8, '\0', size_t(size)) != nullptr) {
      Py_XDECREF(encoded);
      Py_DECREF(fs_path);
      PyErr_SetString(PyExc_ValueError, "embedded null byte");
      return false;
    }
    r_path.assign(utf8, size_t(size));
    Py_XDECREF(encoded);
    *r_fs_path = fs_path;
    return true;
  }
  const char *raw = PyBytes_AS_STRING(fs_path);
  const Py_ssize_t size = PyBytes_GET_SIZE(fs_path);
  if (std::memchr(raw, '\0', size_t(size)) != nullptr) {
    Py_DECREF(fs_path);
    PyErr_SetString(PyExc_ValueError, "embedded null byte");
    return false;
  }
#ifdef _WIN32
  PyObject *decoded = PyUnicode_DecodeFSDefaultAndSize(raw, size);
  if (decoded == nullptr) {
    Py_DECREF(fs_path);
    if (confined_now()) {
      PyErr_Clear();
      refuse(PRIVATE, "unresolvable path");
    }
    return false;
  }
  Py_ssize_t utf8_size = 0;
  const char *utf8 = PyUnicode_AsUTF8AndSize(decoded, &utf8_size);
  if (utf8 == nullptr) {
    Py_DECREF(decoded);
    Py_DECREF(fs_path);
    if (confined_now()) {
      PyErr_Clear();
      refuse(PRIVATE, "unresolvable path");
    }
    return false;
  }
  r_path.assign(utf8, size_t(utf8_size));
  Py_DECREF(decoded);
#else
  r_path.assign(raw, size_t(size));
#endif
  *r_fs_path = fs_path;
  return true;
}

static bool refuse_if_denied(const Refusal refusal, const std::string &path)
{
  if (refusal == Refusal::None) {
    return false;
  }
  if (refusal == Refusal::Private) {
    refuse(PRIVATE, path.c_str());
    return true;
  }
  if (refusal == Refusal::Startup) {
    refuse(STARTUP, path.c_str());
    return true;
  }
  if (refusal == Refusal::ToolOutput) {
    refuse(TOOL_OUTPUT, path.c_str());
    return true;
  }
  if (refusal == Refusal::Network) {
    refuse(NETWORK, path.c_str());
    return true;
  }
  if (refusal == Refusal::Policy) {
    refuse(POLICY, path.c_str());
    return true;
  }
  refuse(PRIVATE, path.c_str());
  return true;
}

#ifdef _WIN32
/* Matches Windows SDK `FILE_RENAME_INFO` for `FileRenameInfoEx` (class 22) without depending on
 * `_WIN32_WINNT_WIN10_RS1` or `DUMMYUNIONNAME` macro settings across SDK versions. */
struct Win32RenameInfoEx {
  DWORD Flags;
  HANDLE RootDirectory;
  DWORD FileNameLength;
  WCHAR FileName[1];
};
static_assert(offsetof(Win32RenameInfoEx, RootDirectory) == offsetof(FILE_RENAME_INFO, RootDirectory),
              "Win32RenameInfoEx::RootDirectory offset must match FILE_RENAME_INFO");
static_assert(offsetof(Win32RenameInfoEx, FileNameLength) == offsetof(FILE_RENAME_INFO, FileNameLength),
              "Win32RenameInfoEx::FileNameLength offset must match FILE_RENAME_INFO");
static_assert(offsetof(Win32RenameInfoEx, FileName) == offsetof(FILE_RENAME_INFO, FileName),
              "Win32RenameInfoEx::FileName offset must match FILE_RENAME_INFO");

static bool win32_full_path(const std::wstring &input, std::wstring &out, DWORD &r_err)
{
  if (input.empty()) {
    r_err = ERROR_PATH_NOT_FOUND;
    return false;
  }
  DWORD capacity = GetFullPathNameW(input.c_str(), 0, nullptr, nullptr);
  if (capacity == 0) {
    r_err = GetLastError();
    return false;
  }
  for (int tries = 0; tries < 4; ++tries) {
    std::wstring buf(capacity, L'\0');
    const DWORD written = GetFullPathNameW(input.c_str(), capacity, buf.data(), nullptr);
    if (written == 0) {
      r_err = GetLastError();
      return false;
    }
    if (written < capacity) {
      buf.resize(written);
      out = std::move(buf);
      return true;
    }
    capacity = written;
  }
  r_err = ERROR_INSUFFICIENT_BUFFER;
  return false;
}
#endif

static PyObject *guard_open_shared_read(PyObject * /*self*/, PyObject *args, PyObject *kwargs)
{
  static const char *keywords[] = {"path", "reparse_point", nullptr};
  PyObject *path_arg = nullptr;
  int reparse_point = 0;
  if (!PyArg_ParseTupleAndKeywords(args,
                                   kwargs,
                                   "O|p:open_shared_read",
                                   const_cast<char **>(keywords),
                                   &path_arg,
                                   &reparse_point))
  {
    return nullptr;
  }
  PyObject *fs_path = nullptr;
  std::string path;
  if (!decode_guard_path(path_arg, &fs_path, path)) {
    return nullptr;
  }
  if (confined_now()) {
    if (refuse_if_denied(folders().judge(path, false), path)) {
      Py_DECREF(fs_path);
      return nullptr;
    }
  }
#ifdef _WIN32
  std::wstring wide;
  if (path.empty()) {
    errno = ENOENT;
    PyErr_SetFromErrnoWithFilenameObject(PyExc_OSError, fs_path);
    Py_DECREF(fs_path);
    return nullptr;
  }
  if (!utf8_to_wide(path, wide) || wide.empty()) {
    errno = EINVAL;
    PyErr_SetFromErrnoWithFilenameObject(PyExc_OSError, fs_path);
    Py_DECREF(fs_path);
    return nullptr;
  }
  HANDLE handle = INVALID_HANDLE_VALUE;
  DWORD win_err = ERROR_SUCCESS;
  int fd = -1;
  int crt_err = 0;
  const DWORD flags = FILE_ATTRIBUTE_NORMAL | (reparse_point ? FILE_FLAG_OPEN_REPARSE_POINT : 0);
  Py_BEGIN_ALLOW_THREADS;
  handle = CreateFileW(wide.c_str(),
                       GENERIC_READ,
                       FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                       nullptr,
                       OPEN_EXISTING,
                       flags,
                       nullptr);
  if (handle == INVALID_HANDLE_VALUE) {
    win_err = GetLastError();
  }
  else {
    fd = _open_osfhandle(intptr_t(handle), _O_RDONLY | _O_BINARY);
    if (fd < 0) {
      crt_err = errno;
      CloseHandle(handle);
    }
  }
  Py_END_ALLOW_THREADS;
  if (handle == INVALID_HANDLE_VALUE) {
    PyErr_SetExcFromWindowsErrWithFilenameObject(PyExc_OSError, int(win_err), fs_path);
    Py_DECREF(fs_path);
    return nullptr;
  }
  if (fd < 0) {
    errno = crt_err != 0 ? crt_err : EMFILE;
    PyErr_SetFromErrnoWithFilenameObject(PyExc_OSError, fs_path);
    Py_DECREF(fs_path);
    return nullptr;
  }
#else
  int fd = -1;
  int open_err = 0;
  const int oflags = O_RDONLY | O_CLOEXEC | O_NONBLOCK | (reparse_point ? O_NOFOLLOW : 0);
  Py_BEGIN_ALLOW_THREADS;
  fd = open(path.c_str(), oflags);
  if (fd < 0) {
    open_err = errno;
  }
  Py_END_ALLOW_THREADS;
  if (fd < 0) {
    errno = open_err;
    PyErr_SetFromErrnoWithFilenameObject(PyExc_OSError, fs_path);
    Py_DECREF(fs_path);
    return nullptr;
  }
#endif
  Py_DECREF(fs_path);
  if (ownership_tracked() && confined_now()) {
    note_made_descriptor(fd);
  }
  return PyLong_FromLong(fd);
}

static PyObject *guard_replace_shared(PyObject * /*self*/, PyObject *args)
{
  PyObject *src_arg = nullptr;
  PyObject *dst_arg = nullptr;
  if (!PyArg_ParseTuple(args, "OO:replace_shared", &src_arg, &dst_arg)) {
    return nullptr;
  }
  PyObject *src_fs = nullptr;
  PyObject *dst_fs = nullptr;
  std::string src;
  std::string dst;
  if (!decode_guard_path(src_arg, &src_fs, src)) {
    return nullptr;
  }
  if (!decode_guard_path(dst_arg, &dst_fs, dst)) {
    Py_DECREF(src_fs);
    return nullptr;
  }
  if (confined_now()) {
    /* Match guarded `os.replace` (`os.rename` in hook.cc): network/link/move_refusal on source first so
     * a refused move records nothing at destination, then write judgements on source (`Metadata`) and
     * destination (`Moved`) with lookup-cache invalidation, then final `last_component_links` check. */
    if (!src.empty()) {
      const std::string entry = move_source_spelling(src);
      const Refusal net = network_lookup(move_lookup_spelling(entry, -1), -1, false);
      if (net == Refusal::Network) {
        Py_DECREF(src_fs);
        Py_DECREF(dst_fs);
        refuse(NETWORK, nullptr);
        return nullptr;
      }
      if (net != Refusal::None) {
        judged_unreadable = true;
        Py_DECREF(src_fs);
        Py_DECREF(dst_fs);
        refuse(PRIVATE, src.c_str());
        return nullptr;
      }
      if (last_component_links(entry, -1)) {
        Py_DECREF(src_fs);
        Py_DECREF(dst_fs);
        refuse(GUARD,
               "a link to, or move of, a symbolic link or junction: Angelo's own writes would follow it");
        return nullptr;
      }
      if (const char *reason = folders().move_refusal(entry, -1)) {
        Py_DECREF(src_fs);
        Py_DECREF(dst_fs);
        refuse(reason, src.c_str());
        return nullptr;
      }
    }
    if (refuse_if_denied(folders().judge(src, true, -1, false, Change::Metadata), src)) {
      Py_DECREF(src_fs);
      Py_DECREF(dst_fs);
      return nullptr;
    }
    lookup_cache_forget();
    if (refuse_if_denied(folders().judge(dst, true, -1, false, Change::Moved), dst)) {
      Py_DECREF(src_fs);
      Py_DECREF(dst_fs);
      return nullptr;
    }
    lookup_cache_forget();
    if (!src.empty() && last_component_links(src, -1)) {
      Py_DECREF(src_fs);
      Py_DECREF(dst_fs);
      refuse(GUARD,
             "a link to, or move of, a symbolic link or junction: Angelo's own writes would follow it");
      return nullptr;
    }
  }
#ifdef _WIN32
  if (src.empty() || dst.empty()) {
    errno = ENOENT;
    PyErr_SetFromErrnoWithFilenameObjects(PyExc_OSError, src_fs, dst_fs);
    Py_DECREF(src_fs);
    Py_DECREF(dst_fs);
    return nullptr;
  }
  std::wstring src_wide;
  std::wstring dst_wide;
  if (!utf8_to_wide(src, src_wide) || src_wide.empty() || !utf8_to_wide(dst, dst_wide) ||
      dst_wide.empty())
  {
    errno = EINVAL;
    PyErr_SetFromErrnoWithFilenameObjects(PyExc_OSError, src_fs, dst_fs);
    Py_DECREF(src_fs);
    Py_DECREF(dst_fs);
    return nullptr;
  }
  std::wstring dst_full;
  DWORD full_err = ERROR_SUCCESS;
  if (!win32_full_path(dst_wide, dst_full, full_err)) {
    PyErr_SetExcFromWindowsErrWithFilenameObjects(PyExc_OSError, int(full_err), src_fs, dst_fs);
    Py_DECREF(src_fs);
    Py_DECREF(dst_fs);
    return nullptr;
  }
  const size_t name_bytes = dst_full.size() * sizeof(WCHAR);
  if (name_bytes > size_t(~DWORD(0)) - sizeof(Win32RenameInfoEx) - sizeof(WCHAR) - sizeof(void *)) {
    errno = ENAMETOOLONG;
    PyErr_SetFromErrnoWithFilenameObjects(PyExc_OSError, src_fs, dst_fs);
    Py_DECREF(src_fs);
    Py_DECREF(dst_fs);
    return nullptr;
  }
  const size_t info_size = offsetof(Win32RenameInfoEx, FileName) + name_bytes + sizeof(WCHAR);
  const size_t words = (info_size + sizeof(void *) - 1) / sizeof(void *);
  /* Zero-initialized and pointer-aligned so the trailing UTF-16 NUL terminator is already set. */
  std::vector<void *> storage(words, nullptr);
  auto *info = reinterpret_cast<Win32RenameInfoEx *>(storage.data());
  constexpr DWORD rename_replace_if_exists = 0x1;
  constexpr DWORD rename_posix_semantics = 0x2;
  constexpr FILE_INFO_BY_HANDLE_CLASS file_rename_info_ex =
      static_cast<FILE_INFO_BY_HANDLE_CLASS>(22);
  info->Flags = rename_replace_if_exists | rename_posix_semantics;
  info->RootDirectory = nullptr;
  info->FileNameLength = DWORD(name_bytes);
  std::memcpy(info->FileName, dst_full.data(), name_bytes);
  const DWORD buffer_bytes = DWORD(storage.size() * sizeof(void *));

  bool used_posix = false;
  DWORD win_err = ERROR_SUCCESS;
  Py_BEGIN_ALLOW_THREADS;
  HANDLE handle = CreateFileW(src_wide.c_str(),
                              DELETE,
                              FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                              nullptr,
                              OPEN_EXISTING,
                              FILE_FLAG_OPEN_REPARSE_POINT,
                              nullptr);
  if (handle == INVALID_HANDLE_VALUE) {
    win_err = GetLastError();
  }
  else if (SetFileInformationByHandle(handle, file_rename_info_ex, info, buffer_bytes)) {
    CloseHandle(handle);
    used_posix = true;
  }
  else {
    win_err = GetLastError();
    CloseHandle(handle);
    if (win_err == ERROR_INVALID_FUNCTION || win_err == ERROR_NOT_SUPPORTED ||
        win_err == ERROR_INVALID_PARAMETER)
    {
      if (MoveFileExW(src_wide.c_str(), dst_wide.c_str(), MOVEFILE_REPLACE_EXISTING)) {
        win_err = ERROR_SUCCESS;
      }
      else {
        win_err = GetLastError();
      }
    }
  }
  Py_END_ALLOW_THREADS;
  if (win_err != ERROR_SUCCESS) {
    PyErr_SetExcFromWindowsErrWithFilenameObjects(PyExc_OSError, int(win_err), src_fs, dst_fs);
    Py_DECREF(src_fs);
    Py_DECREF(dst_fs);
    return nullptr;
  }
  Py_DECREF(src_fs);
  Py_DECREF(dst_fs);
  return PyUnicode_FromString(used_posix ? "posix" : "classic");
#else
  int rename_err = 0;
  Py_BEGIN_ALLOW_THREADS;
  if (std::rename(src.c_str(), dst.c_str()) != 0) {
    rename_err = errno;
  }
  Py_END_ALLOW_THREADS;
  if (rename_err != 0) {
    errno = rename_err;
    PyErr_SetFromErrnoWithFilenameObjects(PyExc_OSError, src_fs, dst_fs);
    Py_DECREF(src_fs);
    Py_DECREF(dst_fs);
    return nullptr;
  }
  Py_DECREF(src_fs);
  Py_DECREF(dst_fs);
  return PyUnicode_FromString("posix");
#endif
}

PyMethodDef owned_methods[] = {
    {"own_path", guard_own_path, METH_O,
     "own_path(path) -> bool: record a file or folder Angelo just made (nothing while a script runs)."},
    {"make_owned_dir", guard_make_owned_dir, METH_VARARGS,
     "make_owned_dir(parent, prefix) -> str | None: a new folder Angelo's private folders hold, made and recorded by "
     "C at once."},
    {"owned_path", guard_owned_path, METH_O,
     "owned_path(path) -> bool: whether the path names a file or folder Angelo recorded, still that one."},
    {"disown_path", guard_disown_path, METH_O, "disown_path(path): forget a record (nothing while a script runs)."},
    {"open_shared_read", (PyCFunction)(void (*)(void))guard_open_shared_read, METH_VARARGS | METH_KEYWORDS,
     "open_shared_read(path, reparse_point=False) -> int: open an existing file read-only sharing delete on Windows, "
     "applying the confinement's file-read admission rules without ctypes. Windows paths decode through strict UTF-8 "
     "(unpaired UTF-16 surrogates in NTFS filenames are rejected)."},
    {"replace_shared", guard_replace_shared, METH_VARARGS,
     "replace_shared(source, target) -> str: atomically replace target with source (POSIX-semantics delete-sharing "
     "rename on Windows with classic MoveFileExW fallback, rename on POSIX), applying the confinement's move source "
     "and destination rules without ctypes. Returns 'posix' or 'classic'. Windows paths decode through strict UTF-8 "
     "(unpaired UTF-16 surrogates in NTFS filenames are rejected)."},
#ifndef _WIN32
    {"own_fab_directory", guard_own_fab_directory, METH_VARARGS,
     "own_fab_directory(path, device, inode) -> bool: pin the exact open Fab directory."},
    {"fab_directory_owned", guard_fab_directory_owned, METH_VARARGS,
     "fab_directory_owned(path, device, inode) -> bool: check the exact open Fab directory's record."},
    {"make_fab_directory", guard_make_fab_directory, METH_VARARGS,
     "make_fab_directory(parent, prefix, parent_fd) -> (name, fd) | None: make and hand off a private directory."},
    {"retire_owned_directory", guard_retire_owned_directory, METH_VARARGS,
     "retire_owned_directory(path, device, inode) -> bool: release the exact record after proved removal."},
    {"retire_owned_file", guard_retire_owned_file, METH_VARARGS,
     "retire_owned_file(device, inode) -> bool: close and forget an unlinked non-directory file record by identity."},
    {"retire_owned_files", guard_retire_owned_files, METH_VARARGS,
     "retire_owned_files(identities) -> list[tuple[int, int]]: single-pass batch retirement of unlinked files."},
    {"release_owned_directory", guard_release_owned_directory, METH_VARARGS,
     "release_owned_directory(device, inode) -> bool: end this process's record of a kept directory, by identity."},
#  ifdef WITH_GTESTS
    {"_test_fab_allocation_registration_refused", guard_test_fab_allocation_registration_refused,
     METH_VARARGS, "Make a disposable Fab directory through the production allocator and refuse its record."},
    {"_test_retirement_close_error", guard_test_retirement_close_error, METH_NOARGS,
     "Check the native directory retirement latch with a disposable test record."},
#  endif
#endif
    {"process_ours", guard_process_ours, METH_O,
     "process_ours(pid) -> bool: whether the process is this one or one of its descendants."},
    {nullptr, nullptr, 0, nullptr},
};

}  // namespace blender::angelo_guard
