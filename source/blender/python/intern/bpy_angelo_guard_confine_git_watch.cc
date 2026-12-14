/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Kernel notifications for local Git inputs. This code never calls Python. */

#include <array>
#include <cerrno>
#include <cstddef>
#include <cstdint>
#include <map>
#include <memory>
#include <optional>
#include <set>
#include <string>
#include <utility>

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_policy.hh"
#include "bpy_angelo_guard_confine_git_watch.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_remote.hh"

#if defined(__linux__)
#  include <sys/inotify.h>
#  include <unistd.h>
#elif defined(__APPLE__)
#  include <fcntl.h>
#  include <sys/event.h>
#  include <sys/resource.h>
#  include <unistd.h>
#elif defined(_WIN32)
#  include <windows.h>
#endif

namespace blender::angelo_guard {
namespace {

/* If a producer outruns a gate call, refresh from the filesystem instead of draining indefinitely. */
constexpr size_t max_events_per_check = 1024;

}  // namespace

#if defined(__linux__)
struct GitWatch::State {
  int fd = inotify_init1(IN_NONBLOCK | IN_CLOEXEC);
  std::map<int, size_t> references; /* Several spellings can yield one inotify descriptor. */
  ~State()
  {
    if (fd >= 0) {
      close(fd);
    }
  }
};

std::optional<uint64_t> GitWatch::add(const std::string &path, const bool directory)
{
  if (!state_) {
    state_ = std::make_unique<State>();
  }
  if (state_->fd < 0) {
    return std::nullopt;
  }
  constexpr uint32_t changes = IN_ATTRIB | IN_MODIFY | IN_CLOSE_WRITE | IN_DELETE_SELF | IN_MOVE_SELF |
                               IN_CREATE | IN_DELETE | IN_MOVED_FROM | IN_MOVED_TO | IN_DONT_FOLLOW;
  const int watch = inotify_add_watch(state_->fd, path.c_str(), changes | (directory ? IN_ONLYDIR : 0));
  if (watch < 0) {
    return std::nullopt;
  }
  state_->references[watch]++;
  return uint64_t(watch);
}

void GitWatch::remove(const uint64_t id)
{
  if (const auto found = state_->references.find(int(id));
      found != state_->references.end() && --found->second == 0)
  {
    inotify_rm_watch(state_->fd, int(id));
    state_->references.erase(found);
  }
}

GitWatchChanges GitWatch::take()
{
  GitWatchChanges result;
  if (!state_ || state_->fd < 0) {
    return result;
  }
  alignas(inotify_event) std::array<char, 16384> buffer;
  size_t count = 0;
  for (;;) {
    const ssize_t length = read(state_->fd, buffer.data(), buffer.size());
    if (length < 0) {
      if (errno == EINTR) {
        continue;
      }
      result.lost = errno != EAGAIN;
      return result;
    }
    if (length == 0) {
      result.lost = true;
      return result;
    }
    for (ssize_t offset = 0; offset < length;) {
      const auto &event = *reinterpret_cast<const inotify_event *>(buffer.data() + offset);
      offset += sizeof(event) + event.len;
      if ((event.mask & IN_Q_OVERFLOW) || ++count > max_events_per_check) {
        result.lost = true;
        return result;
      }
      if (!state_->references.contains(event.wd)) {
        continue; /* A watch the policy removed already. */
      }
      const bool invalidated = (event.mask & (IN_MOVE_SELF | IN_DELETE_SELF | IN_UNMOUNT | IN_IGNORED)) != 0;
      result.changes.push_back({uint64_t(event.wd), event.len ? event.name : "", invalidated});
    }
  }
}

#elif defined(__APPLE__)
struct GitWatch::State {
  int queue = kqueue();
  std::set<int> descriptors;
  State()
  {
    if (queue >= 0) {
      fcntl(queue, F_SETFD, FD_CLOEXEC);
    }
  }
  ~State()
  {
    for (const int fd : descriptors) {
      close(fd);
    }
    if (queue >= 0) {
      close(queue);
    }
  }
};

std::optional<uint64_t> GitWatch::add(const std::string &path, const bool /*directory*/)
{
  if (exhausted_) {
    return std::nullopt;
  }
  struct rlimit limits {};
  if (getrlimit(RLIMIT_NOFILE, &limits) != 0 || limits.rlim_cur < 4) {
    return std::nullopt;
  }
  /* Leave at least half the soft limit for Blender and its libraries, including the queue in our share. */
  if (state_ && state_->descriptors.size() + 1 >= limits.rlim_cur / 2) {
    return std::nullopt;
  }
  if (!state_) {
    state_ = std::make_unique<State>();
  }
  if (state_->queue < 0) {
    return std::nullopt;
  }
  const int fd = open(path.c_str(), O_EVTONLY | O_CLOEXEC | O_NOFOLLOW | O_NONBLOCK);
  if (fd < 0) {
    if (errno == EMFILE || errno == ENFILE) {
      state_.reset(); /* Return every acquired descriptor before the policy falls back to metadata. */
      exhausted_ = true;
      report_exhaustion_ = true;
    }
    return std::nullopt;
  }
  struct kevent event;
  EV_SET(&event, fd, EVFILT_VNODE, EV_ADD | EV_CLEAR,
         NOTE_DELETE | NOTE_WRITE | NOTE_EXTEND | NOTE_ATTRIB | NOTE_LINK | NOTE_RENAME | NOTE_REVOKE, 0, nullptr);
  if (kevent(state_->queue, &event, 1, nullptr, 0, nullptr) < 0) {
    close(fd);
    return std::nullopt;
  }
  state_->descriptors.insert(fd);
  return uint64_t(fd);
}

void GitWatch::remove(const uint64_t id)
{
  if (state_ && state_->descriptors.erase(int(id))) {
    close(int(id)); /* Also deletes the kqueue filter for the descriptor. */
  }
}

GitWatchChanges GitWatch::take()
{
  GitWatchChanges result;
  if (report_exhaustion_) {
    report_exhaustion_ = false;
    result.lost = true;
    return result;
  }
  if (!state_ || state_->queue < 0) {
    return result;
  }
  std::array<struct kevent, 64> events;
  const timespec immediate{0, 0};
  for (;;) {
    const int count = kevent(state_->queue, nullptr, 0, events.data(), int(events.size()), &immediate);
    if (count < 0 && errno == EINTR) {
      continue;
    }
    if (count <= 0) {
      result.lost = count < 0;
      return result;
    }
    for (int i = 0; i < count; i++) {
      const auto &event = events[i];
      if ((event.flags & EV_ERROR) || result.changes.size() == max_events_per_check) {
        result.lost = true;
        return result;
      }
      const bool invalidated = (event.fflags & (NOTE_DELETE | NOTE_RENAME | NOTE_REVOKE)) != 0;
      result.changes.push_back({uint64_t(event.ident), {}, invalidated});
    }
    if (count < int(events.size())) {
      return result;
    }
  }
}

#elif defined(_WIN32)
struct GitWatch::State {
  struct Request {
    OVERLAPPED event{};
    HANDLE directory;
    alignas(DWORD) std::array<std::byte, 8192> buffer;
  };
  HANDLE port = CreateIoCompletionPort(INVALID_HANDLE_VALUE, nullptr, 0, 1);
  std::map<uint64_t, std::unique_ptr<Request>> pending;
  uint64_t next = 1;
  size_t listening = 0;

  static bool listen(Request &request)
  {
    request.event = {};
    constexpr DWORD filters = FILE_NOTIFY_CHANGE_FILE_NAME | FILE_NOTIFY_CHANGE_DIR_NAME |
                              FILE_NOTIFY_CHANGE_ATTRIBUTES | FILE_NOTIFY_CHANGE_SIZE |
                              FILE_NOTIFY_CHANGE_LAST_WRITE | FILE_NOTIFY_CHANGE_CREATION |
                              FILE_NOTIFY_CHANGE_SECURITY;
    DWORD unused = 0;
    return ReadDirectoryChangesW(request.directory, request.buffer.data(), DWORD(request.buffer.size()), FALSE,
                                 filters, &unused, &request.event, nullptr) != FALSE;
  }

  void remove(const uint64_t id)
  {
    const auto found = pending.find(id);
    if (found == pending.end() || found->second->directory == INVALID_HANDLE_VALUE) {
      return;
    }
    CancelIoEx(found->second->directory, &found->second->event);
    CloseHandle(found->second->directory);
    found->second->directory = INVALID_HANDLE_VALUE;
    listening--;
    /* The cancelled request still owns its buffer until the completion is dequeued. */
  }

  void cancel_all()
  {
    for (const auto &[id, request] : pending) {
      remove(id);
    }
  }

  ~State()
  {
    cancel_all();
    /* Only teardown waits for the kernel. reset() reuses the live port and retires requests in take(). */
    while (!pending.empty()) {
      DWORD bytes;
      ULONG_PTR id;
      OVERLAPPED *event = nullptr;
      GetQueuedCompletionStatus(port, &bytes, &id, &event, INFINITE);
      if (event) {
        pending.erase(id);
      }
    }
    if (port) {
      CloseHandle(port);
    }
  }
};

std::optional<uint64_t> GitWatch::add(const std::string &path, const bool directory)
{
  if (!directory) {
    return std::nullopt; /* Windows reports file changes through the containing directory. */
  }
  if (!state_) {
    state_ = std::make_unique<State>();
  }
  /* Bounded even when I/O cancellation takes longer than several cache resets. The caller
   * validates by metadata when this queue cannot admit a further subscription. */
  constexpr size_t max_pending = 4096;
  if (state_->pending.size() == max_pending) {
    return std::nullopt;
  }
  std::wstring wide;
  const auto canonical = resolve_git_path(path);
  if (!state_->port || !canonical || key(path) != key(*canonical) ||
      !utf8_to_wide(*canonical, wide) || !lookup_may_touch(*canonical))
  {
    return std::nullopt;
  }
  const HANDLE handle = CreateFileW(wide.c_str(), FILE_LIST_DIRECTORY,
                                   FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr, OPEN_EXISTING,
                                   FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OVERLAPPED | FILE_FLAG_OPEN_REPARSE_POINT |
                                       FILE_FLAG_OPEN_NO_RECALL,
                                   nullptr);
  if (handle == INVALID_HANDLE_VALUE) {
    return std::nullopt;
  }
  auto request = std::make_unique<State::Request>();
  request->directory = handle;
  const uint64_t id = state_->next++;
  if (!CreateIoCompletionPort(handle, state_->port, ULONG_PTR(id), 0) || !State::listen(*request)) {
    CloseHandle(handle);
    return std::nullopt;
  }
  state_->pending.emplace(id, std::move(request));
  state_->listening++;
  return id;
}

void GitWatch::remove(const uint64_t id)
{
  state_->remove(id);
}

GitWatchChanges GitWatch::take()
{
  GitWatchChanges result;
  if (!state_ || !state_->port) {
    return result;
  }
  for (size_t count = 0; count < max_events_per_check; count++) {
    DWORD bytes;
    ULONG_PTR id;
    OVERLAPPED *event = nullptr;
    const bool ok = GetQueuedCompletionStatus(state_->port, &bytes, &id, &event, 0) != FALSE;
    if (!event) {
      result.lost = !ok && GetLastError() != WAIT_TIMEOUT;
      return result;
    }
    const auto found = state_->pending.find(id);
    if (found == state_->pending.end()) {
      result.lost = true;
      return result;
    }
    State::Request &request = *found->second;
    if (request.directory == INVALID_HANDLE_VALUE) {
      state_->pending.erase(found);
      continue;
    }
    bool capped = false;
    if (ok && bytes != 0) {
      for (DWORD offset = 0; offset < bytes;) {
        if (result.changes.size() == max_events_per_check) {
          capped = true;
          break;
        }
        const auto &change = *reinterpret_cast<const FILE_NOTIFY_INFORMATION *>(request.buffer.data() + offset);
        result.changes.push_back({uint64_t(id), windows_utf8_from_wide(
                                                  std::wstring(change.FileName, change.FileNameLength / sizeof(wchar_t)))});
        if (!change.NextEntryOffset) {
          break;
        }
        offset += change.NextEntryOffset;
      }
    }
    /* Changes that occur between reads accumulate in the directory handle's kernel buffer. */
    if (!State::listen(request)) {
      CloseHandle(request.directory);
      state_->pending.erase(found);
      state_->listening--;
      result.lost = true;
      return result;
    }
    if (!ok || bytes == 0 || capped) {
      result.lost = true;
      return result;
    }
  }
  result.lost = state_->listening != 0;
  return result;
}

#else
struct GitWatch::State {};
std::optional<uint64_t> GitWatch::add(const std::string &, bool) { return std::nullopt; }
void GitWatch::remove(uint64_t) {}
GitWatchChanges GitWatch::take() { return {}; }
#endif

GitWatch::GitWatch() = default;
GitWatch::~GitWatch() = default;

void GitWatch::reset()
{
#ifdef _WIN32
  if (state_) {
    state_->cancel_all();
    /* Reclaim completed cancellations without waiting. The remaining buffers stay queued. */
    take();
  }
#else
  state_.reset();
#endif
}

}  // namespace blender::angelo_guard
