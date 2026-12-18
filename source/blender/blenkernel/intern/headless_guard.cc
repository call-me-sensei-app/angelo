/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * \ingroup bke
 *
 * Headless (`-b` / `--background`) memory cap, anti-hang watchdog, and cross-process queue.
 */

#include "BKE_headless_guard.hh"

#include <algorithm>
#include <atomic>
#include <chrono>
#include <cmath>
#include <cstdint>
#include <cstdio>
#include <cstdlib>
#include <cstring>
#include <mutex>
#include <string>
#include <thread>

#include "MEM_guardedalloc.h"

#include "DNA_userdef_types.h"

#include "BLI_memory_cache.hh"
#include "BLI_system.hh"

#include "BKE_blender.hh"
#include "BKE_global.hh"

#if defined(WIN32)
#  include "BLI_winstuff.hh"
#  include <vector>
#else
#  include <cerrno>
#  include <fcntl.h>
#  include <sys/file.h>
#  include <sys/stat.h>
#  include <unistd.h>
#endif

namespace blender::bke {

namespace {

constexpr size_t BYTES_PER_MIB = 1024ULL * 1024ULL;
constexpr size_t BYTES_PER_GIB = 1024ULL * 1024ULL * 1024ULL;
constexpr int64_t MAX_LIMIT_MIB = 1024LL * 1024LL; /* 1 TiB upper bound against overflow */
constexpr int WATCHDOG_EXIT_CODE = 137;
constexpr int WATCHDOG_POLL_MS = 250;
constexpr int WATCHDOG_SLEEP_STEP_MS = 50;
constexpr int QUEUE_POLL_MS = 100;

enum class LockStatus {
  Acquired,
  Contended,
  Error,
};

struct SlotLock {
#if defined(WIN32)
  HANDLE handle = INVALID_HANDLE_VALUE;
  bool valid() const
  {
    return handle != INVALID_HANDLE_VALUE;
  }
#else
  int fd = -1;
  bool valid() const
  {
    return fd >= 0;
  }
#endif
  int slot_index = -1;

  void close_lock()
  {
#if defined(WIN32)
    if (handle != INVALID_HANDLE_VALUE) {
      OVERLAPPED ov = {};
      UnlockFileEx(handle, 0, 1, 0, &ov);
      CloseHandle(handle);
      handle = INVALID_HANDLE_VALUE;
    }
#else
    if (fd >= 0) {
      flock(fd, LOCK_UN);
      close(fd);
      fd = -1;
    }
#endif
    slot_index = -1;
  }

  ~SlotLock()
  {
    close_lock();
  }
};

struct HeadlessGuardState {
  std::mutex mutex;
  bool started = false;
  bool cli_limit_set = false;
  bool cli_queue_set = false;
  bool cli_timeout_set = false;
  bool cli_dir_set = false;

  bool disabled = false;
  size_t limit_bytes = 0;
  int queue_slots = 0;
  double queue_timeout_seconds = 0.0;
  std::string queue_dir;
  bool queue_dir_is_user_supplied = false;

  SlotLock global_slot;
  std::atomic<bool> stop_watchdog{false};
  std::atomic<bool> memory_aborted{false};
  std::thread watchdog_thread;
};

/** Immortal heap-allocated singleton: bypasses static destructor so abnormal exit paths (such as
 * a second SIGINT calling exit(2)) never trigger std::terminate() on a joinable thread. */
HeadlessGuardState &state()
{
  static HeadlessGuardState *instance = new HeadlessGuardState();
  return *instance;
}

double bytes_to_mib(const size_t bytes)
{
  return double(bytes) / double(BYTES_PER_MIB);
}

double bytes_to_gib(const size_t bytes)
{
  return double(bytes) / double(BYTES_PER_GIB);
}

bool parse_env_int64(const char *name, int64_t &out, bool &had_value)
{
  had_value = false;
  const char *raw = std::getenv(name);
  if (raw == nullptr || raw[0] == '\0') {
    return false;
  }
  had_value = true;
  errno = 0;
  char *end = nullptr;
  const long long val = std::strtoll(raw, &end, 10);
  if (errno == ERANGE || end == raw || (end != nullptr && *end != '\0')) {
    return false;
  }
  out = int64_t(val);
  return true;
}

bool parse_env_double(const char *name, double &out, bool &had_value)
{
  had_value = false;
  const char *raw = std::getenv(name);
  if (raw == nullptr || raw[0] == '\0') {
    return false;
  }
  had_value = true;
  errno = 0;
  char *end = nullptr;
  const double val = std::strtod(raw, &end);
  if (errno == ERANGE || end == raw || (end != nullptr && *end != '\0') || !std::isfinite(val)) {
    return false;
  }
  out = val;
  return true;
}

#if defined(WIN32)
std::wstring utf8_to_wide(const std::string &s)
{
  if (s.empty()) {
    return std::wstring();
  }
  const int needed = MultiByteToWideChar(CP_UTF8, 0, s.c_str(), int(s.size()), nullptr, 0);
  if (needed <= 0) {
    return std::wstring();
  }
  std::wstring out(size_t(needed), L'\0');
  MultiByteToWideChar(CP_UTF8, 0, s.c_str(), int(s.size()), out.data(), needed);
  return out;
}

std::string wide_to_utf8(const std::wstring &w)
{
  if (w.empty()) {
    return std::string();
  }
  const int needed = WideCharToMultiByte(
      CP_UTF8, 0, w.c_str(), int(w.size()), nullptr, 0, nullptr, nullptr);
  if (needed <= 0) {
    return std::string();
  }
  std::string out(size_t(needed), '\0');
  WideCharToMultiByte(CP_UTF8, 0, w.c_str(), int(w.size()), out.data(), needed, nullptr, nullptr);
  return out;
}
#endif

std::string resolve_queue_dir(const std::string &override_dir, bool &r_user_supplied)
{
  if (!override_dir.empty()) {
    r_user_supplied = true;
    return override_dir;
  }
  const char *env_dir = std::getenv("ANGELO_BACKGROUND_QUEUE_DIR");
  if (env_dir != nullptr && env_dir[0] != '\0') {
    r_user_supplied = true;
    return std::string(env_dir);
  }
  r_user_supplied = false;
#if defined(WIN32)
  wchar_t tmp[MAX_PATH + 2] = {};
  const DWORD len = GetTempPathW(MAX_PATH + 1, tmp);
  if (len > 0 && len <= MAX_PATH) {
    return wide_to_utf8(std::wstring(tmp, len) + L"angelo-bg-queue");
  }
  const char *local_app = std::getenv("LOCALAPPDATA");
  if (local_app != nullptr && local_app[0] != '\0') {
    return std::string(local_app) + "\\Angelo\\bg-queue";
  }
  return std::string();
#else
  /* Prefer user-private XDG_RUNTIME_DIR on Linux (mode 0700, owned by user) over shared /tmp. */
  const char *xdg = std::getenv("XDG_RUNTIME_DIR");
  if (xdg != nullptr && xdg[0] == '/') {
    std::string base(xdg);
    while (base.size() > 1 && base.back() == '/') {
      base.pop_back();
    }
    return base + "/angelo-bg-queue";
  }
  const char *tmp = std::getenv("TMPDIR");
  if (tmp == nullptr || tmp[0] == '\0') {
    tmp = "/tmp";
  }
  std::string base(tmp);
  while (base.size() > 1 && base.back() == '/') {
    base.pop_back();
  }
  return base + "/angelo-bg-queue-" + std::to_string(unsigned(geteuid()));
#endif
}

#if !defined(WIN32)
/** Open and validate queue directory safely without following symlinks or chmod-ing user dirs. */
int open_safe_queue_dir_posix(const std::string &dir,
                              const bool user_supplied,
                              std::string &error_out)
{
  if (dir.empty()) {
    error_out = "Headless queue directory path is empty.";
    return -1;
  }
  if (mkdir(dir.c_str(), 0700) != 0 && errno != EEXIST) {
    error_out = "Unable to create headless queue directory '" + dir + "': " + std::strerror(errno);
    return -1;
  }
  int dir_fd = open(dir.c_str(), O_RDONLY | O_DIRECTORY | O_NOFOLLOW | O_CLOEXEC);
  if (dir_fd < 0) {
    error_out = "Refusing unsafe or inaccessible headless queue directory '" + dir +
                "': " + std::strerror(errno);
    return -1;
  }
  struct stat st = {};
  if (fstat(dir_fd, &st) != 0 || !S_ISDIR(st.st_mode)) {
    const int saved = errno;
    close(dir_fd);
    error_out = "Headless queue path '" + dir + "' is not a real directory: " + std::strerror(saved);
    return -1;
  }
  if (!user_supplied) {
    /* For default directories (especially under /tmp), strictly enforce user ownership and 0700. */
    if (st.st_uid != geteuid()) {
      close(dir_fd);
      error_out = "Refusing headless queue directory '" + dir +
                  "': owned by another user; set --background-queue-dir to a private directory.";
      return -1;
    }
    if ((st.st_mode & 0077) != 0 && fchmod(dir_fd, 0700) != 0) {
      const int saved = errno;
      close(dir_fd);
      error_out = "Refusing world/group-accessible headless queue directory '" + dir +
                  "': " + std::strerror(saved);
      return -1;
    }
  }
  return dir_fd;
}

LockStatus try_lock_file_posix(const int dir_fd,
                               const std::string &filename,
                               SlotLock &out,
                               std::string &error_out)
{
  int fd = openat(dir_fd, filename.c_str(), O_CREAT | O_RDWR | O_CLOEXEC | O_NOFOLLOW, 0600);
  if (fd < 0) {
    error_out = "Cannot open queue lock '" + filename + "': " + std::strerror(errno);
    return LockStatus::Error;
  }
  struct stat st = {};
  if (fstat(fd, &st) != 0 || !S_ISREG(st.st_mode) || st.st_uid != geteuid()) {
    close(fd);
    error_out = "Refusing unsafe queue lock '" + filename + "' (must be a regular user-owned file).";
    return LockStatus::Error;
  }
  while (true) {
    if (flock(fd, LOCK_EX | LOCK_NB) == 0) {
      out.fd = fd;
      return LockStatus::Acquired;
    }
    if (errno == EINTR) {
      continue;
    }
    if (errno == EWOULDBLOCK || errno == EAGAIN) {
      close(fd);
      return LockStatus::Contended;
    }
    const int saved = errno;
    close(fd);
    error_out = "Cannot lock '" + filename + "': " + std::strerror(saved);
    return LockStatus::Error;
  }
}
#else
bool ensure_queue_dir_win(const std::string &dir, std::wstring &wdir_out, std::string &error_out)
{
  if (dir.empty()) {
    error_out = "Headless queue directory path is empty.";
    return false;
  }
  wdir_out = utf8_to_wide(dir);
  if (wdir_out.empty()) {
    error_out = "Invalid UTF-8 headless queue directory path.";
    return false;
  }
  if (!CreateDirectoryW(wdir_out.c_str(), nullptr)) {
    const DWORD err = GetLastError();
    if (err != ERROR_ALREADY_EXISTS) {
      error_out = "Unable to create headless queue directory '" + dir + "' (Win32 error " +
                  std::to_string(err) + ").";
      return false;
    }
  }
  const DWORD attrs = GetFileAttributesW(wdir_out.c_str());
  if (attrs == INVALID_FILE_ATTRIBUTES || (attrs & FILE_ATTRIBUTE_DIRECTORY) == 0 ||
      (attrs & FILE_ATTRIBUTE_REPARSE_POINT) != 0)
  {
    error_out = "Refusing unsafe or non-directory headless queue path '" + dir + "'.";
    return false;
  }
  return true;
}

LockStatus try_lock_file_win(const std::wstring &wpath,
                             const std::string &label_name,
                             SlotLock &out,
                             std::string &error_out)
{
  HANDLE h = CreateFileW(wpath.c_str(),
                         GENERIC_READ | GENERIC_WRITE,
                         FILE_SHARE_READ | FILE_SHARE_WRITE,
                         nullptr,
                         OPEN_ALWAYS,
                         FILE_ATTRIBUTE_NORMAL | FILE_FLAG_OPEN_REPARSE_POINT,
                         nullptr);
  if (h == INVALID_HANDLE_VALUE) {
    error_out = "Cannot open queue lock '" + label_name + "' (Win32 error " +
                std::to_string(GetLastError()) + ").";
    return LockStatus::Error;
  }
  BY_HANDLE_FILE_INFORMATION info = {};
  if (!GetFileInformationByHandle(h, &info) ||
      (info.dwFileAttributes & (FILE_ATTRIBUTE_DIRECTORY | FILE_ATTRIBUTE_REPARSE_POINT)) != 0)
  {
    CloseHandle(h);
    error_out = "Refusing unsafe queue lock '" + label_name + "'.";
    return LockStatus::Error;
  }
  OVERLAPPED ov = {};
  if (!LockFileEx(h, LOCKFILE_EXCLUSIVE_LOCK | LOCKFILE_FAIL_IMMEDIATELY, 0, 1, 0, &ov)) {
    const DWORD err = GetLastError();
    CloseHandle(h);
    if (err == ERROR_LOCK_VIOLATION) {
      return LockStatus::Contended;
    }
    error_out = "Cannot lock '" + label_name + "' (Win32 error " + std::to_string(err) + ").";
    return LockStatus::Error;
  }
  out.handle = h;
  return LockStatus::Acquired;
}
#endif

bool acquire_queue_slot(const std::string &dir,
                        const bool user_supplied,
                        const char *prefix,
                        const int slots,
                        const double timeout_seconds,
                        const char *label,
                        const std::function<bool()> &cancel_check,
                        SlotLock &lock_out,
                        std::string &error_out)
{
  if (slots <= 0) {
    return true;
  }
#if !defined(WIN32)
  const int dir_fd = open_safe_queue_dir_posix(dir, user_supplied, error_out);
  if (dir_fd < 0) {
    return false;
  }
  struct DirCloser {
    int fd;
    ~DirCloser()
    {
      if (fd >= 0) {
        close(fd);
      }
    }
  } dir_closer{dir_fd};
#else
  (void)user_supplied;
  std::wstring wdir;
  if (!ensure_queue_dir_win(dir, wdir, error_out)) {
    return false;
  }
#endif

  auto is_cancelled = [&]() {
    return G.is_break || (cancel_check && cancel_check());
  };

  const auto start_time = std::chrono::steady_clock::now();
  auto last_wait_log = start_time;
  bool logged_wait = false;
  while (true) {
    if (is_cancelled()) {
      error_out = std::string("Interrupted while waiting for headless queue (") + label + ").";
      return false;
    }
    for (int i = 0; i < slots; i++) {
      const std::string fname = std::string(prefix) + "-" + std::to_string(i) + ".lock";
      LockStatus status;
#if !defined(WIN32)
      status = try_lock_file_posix(dir_fd, fname, lock_out, error_out);
#else
      const std::wstring wpath = wdir + L"\\" + utf8_to_wide(fname);
      status = try_lock_file_win(wpath, fname, lock_out, error_out);
#endif
      if (status == LockStatus::Acquired) {
        lock_out.slot_index = i;
        if (logged_wait) {
          const double waited =
              std::chrono::duration<double>(std::chrono::steady_clock::now() - start_time).count();
          std::fprintf(stderr,
                       "Angelo headless queue (%s): acquired slot %d/%d after %.1fs (dir: %s).\n",
                       label,
                       i + 1,
                       slots,
                       waited,
                       dir.c_str());
          std::fflush(stderr);
        }
        return true;
      }
      if (status == LockStatus::Error) {
        return false;
      }
    }
    const auto now = std::chrono::steady_clock::now();
    const double elapsed = std::chrono::duration<double>(now - start_time).count();
    if (timeout_seconds > 0.0 && elapsed >= timeout_seconds) {
      error_out = std::string("Timed out after ") + std::to_string(int(std::ceil(elapsed))) +
                  "s waiting for headless queue (" + label + ", dir: " + dir + ").";
      return false;
    }
    if (!logged_wait) {
      logged_wait = true;
      last_wait_log = now;
      if (timeout_seconds > 0.0) {
        std::fprintf(stderr,
                     "Angelo headless queue (%s): all %d slot(s) busy, waiting up to %.0fs "
                     "(dir: %s)...\n",
                     label,
                     slots,
                     timeout_seconds,
                     dir.c_str());
      }
      else {
        std::fprintf(stderr,
                     "Angelo headless queue (%s): all %d slot(s) busy, waiting (dir: %s)...\n",
                     label,
                     slots,
                     dir.c_str());
      }
      std::fflush(stderr);
    }
    else if (std::chrono::duration<double>(now - last_wait_log).count() >= 30.0) {
      last_wait_log = now;
      std::fprintf(stderr,
                   "Angelo headless queue (%s): still waiting after %.0fs (dir: %s)...\n",
                   label,
                   elapsed,
                   dir.c_str());
      std::fflush(stderr);
    }
    std::this_thread::sleep_for(std::chrono::milliseconds(QUEUE_POLL_MS));
  }
}

[[noreturn]] void hard_exit_memory_limit()
{
  std::fflush(stderr);
#if defined(WIN32)
  TerminateProcess(GetCurrentProcess(), UINT(WATCHDOG_EXIT_CODE));
  std::abort();
#else
  _exit(WATCHDOG_EXIT_CODE);
#endif
}

void watchdog_loop(const size_t limit_bytes)
{
  auto &st = state();
  const size_t physical = BLI_system_memory_physical_bytes();
  const size_t min_avail = std::max<size_t>(512ULL * BYTES_PER_MIB, physical / 20);
  const size_t emergency_avail = physical / 100; /* < 1% physical RAM -> immediate hard exit */
  /* Trigger automatic guard if this process holds >= 20% of physical/container RAM while
   * available RAM is critically exhausted (protects against 2-4 concurrent heavy jobs). */
  const size_t self_share_threshold = (physical * 20) / 100;

  int pressure_strikes = 0;
  bool limit_triggered = false;
  auto triggered_at = std::chrono::steady_clock::now();

  while (!st.stop_watchdog.load(std::memory_order_acquire)) {
    for (int elapsed = 0; elapsed < WATCHDOG_POLL_MS; elapsed += WATCHDOG_SLEEP_STEP_MS) {
      if (st.stop_watchdog.load(std::memory_order_acquire)) {
        return;
      }
      std::this_thread::sleep_for(std::chrono::milliseconds(WATCHDOG_SLEEP_STEP_MS));
    }

    const size_t used = BLI_system_memory_process_bytes();
    if (used == 0) {
      continue;
    }

    if (limit_bytes > 0) {
      if (used >= limit_bytes) {
        const auto now = std::chrono::steady_clock::now();
        if (!limit_triggered) {
          limit_triggered = true;
          triggered_at = now;
          st.memory_aborted.store(true, std::memory_order_release);
          G.is_break = true;
          std::fprintf(stderr,
                       "Angelo headless memory limit exceeded: %.1f MiB >= %.1f MiB; requesting "
                       "cancellation.\n",
                       bytes_to_mib(used),
                       bytes_to_mib(limit_bytes));
          std::fflush(stderr);
        }
        const double grace_ms =
            std::chrono::duration<double, std::milli>(now - triggered_at).count();
        const size_t hard_ceiling =
            limit_bytes + std::max<size_t>(limit_bytes / 20, 32 * BYTES_PER_MIB);
        if (used >= hard_ceiling || grace_ms >= 1500.0) {
          std::fprintf(stderr,
                       "Angelo headless memory limit hard stop (%.1f MiB); exiting with code "
                       "%d.\n",
                       bytes_to_mib(used),
                       WATCHDOG_EXIT_CODE);
          hard_exit_memory_limit();
        }
      }
      else if (limit_triggered && used < (limit_bytes * 85) / 100) {
        /* Footprint recovered well below limit (e.g. after cooperative cancel in a warm worker). */
        limit_triggered = false;
      }
      continue;
    }

    /* Automatic low-memory anti-hang guard in `-b` mode when no explicit `--memory-limit` is set. */
    if (physical > 0 && used >= self_share_threshold) {
      size_t available = 0;
      const bool have_avail = BLI_system_memory_available_bytes_ex(&available);
      if (have_avail && available < min_avail) {
        pressure_strikes++;
        if (pressure_strikes >= 3 || (pressure_strikes >= 2 && available <= emergency_avail)) {
          const auto now = std::chrono::steady_clock::now();
          if (!limit_triggered) {
            limit_triggered = true;
            triggered_at = now;
            st.memory_aborted.store(true, std::memory_order_release);
            G.is_break = true;
            std::fprintf(stderr,
                         "Angelo headless memory guard: critical memory pressure "
                         "(process %.1f MiB, available %.1f MiB of %.1f MiB); aborting before "
                         "swap hang. Use --memory-limit or --background-queue to control usage.\n",
                         bytes_to_mib(used),
                         bytes_to_mib(available),
                         bytes_to_mib(physical));
            std::fflush(stderr);
          }
          const double grace_ms =
              std::chrono::duration<double, std::milli>(now - triggered_at).count();
          if (available <= emergency_avail || grace_ms >= 2000.0) {
            std::fprintf(stderr,
                         "Angelo headless memory guard hard stop (%.1f MiB); exiting with code "
                         "%d.\n",
                         bytes_to_mib(used),
                         WATCHDOG_EXIT_CODE);
            hard_exit_memory_limit();
          }
        }
      }
      else {
        pressure_strikes = 0;
        if (limit_triggered && have_avail && available >= min_avail * 2) {
          limit_triggered = false;
        }
      }
    }
    else {
      pressure_strikes = 0;
    }
  }
}

void headless_guard_atexit_cb(void * /*user_data*/)
{
  headless_guard_shutdown();
}

}  // namespace

void headless_guard_set_memory_limit_mb(const int64_t limit_mb)
{
  auto &st = state();
  std::lock_guard<std::mutex> lock(st.mutex);
  st.cli_limit_set = true;
  if (limit_mb <= 0) {
    st.disabled = true;
    st.limit_bytes = 0;
  }
  else {
    st.disabled = false;
    const int64_t clamped = std::min<int64_t>(limit_mb, MAX_LIMIT_MIB);
    st.limit_bytes = size_t(clamped) * BYTES_PER_MIB;
  }
}

void headless_guard_set_queue_slots(const int slots)
{
  auto &st = state();
  std::lock_guard<std::mutex> lock(st.mutex);
  st.cli_queue_set = true;
  st.queue_slots = std::clamp(slots, 0, 1024);
}

void headless_guard_set_queue_timeout_seconds(const double timeout_seconds)
{
  auto &st = state();
  std::lock_guard<std::mutex> lock(st.mutex);
  st.cli_timeout_set = true;
  st.queue_timeout_seconds = std::max(0.0, timeout_seconds);
}

void headless_guard_set_queue_dir(const char *dir)
{
  auto &st = state();
  std::lock_guard<std::mutex> lock(st.mutex);
  st.cli_dir_set = true;
  st.queue_dir = dir ? std::string(dir) : std::string();
}

bool headless_guard_has_cli_config()
{
  auto &st = state();
  std::lock_guard<std::mutex> lock(st.mutex);
  return st.cli_limit_set || st.cli_queue_set || st.cli_timeout_set || st.cli_dir_set;
}

size_t headless_guard_memory_limit_bytes()
{
  auto &st = state();
  std::lock_guard<std::mutex> lock(st.mutex);
  return st.limit_bytes;
}

bool headless_guard_is_disabled()
{
  auto &st = state();
  std::lock_guard<std::mutex> lock(st.mutex);
  return st.disabled;
}

bool headless_guard_memory_aborted()
{
  return state().memory_aborted.load(std::memory_order_acquire);
}

bool headless_guard_startup()
{
  if (!G.background) {
    return true;
  }
  int queue_slots = 0;
  double queue_timeout = 0.0;
  std::string queue_dir;
  bool user_supplied_dir = false;
  bool disabled = false;
  size_t limit_bytes = 0;

  {
    auto &st = state();
    std::lock_guard<std::mutex> lock(st.mutex);
    if (st.started) {
      return true;
    }
    if (!st.cli_limit_set) {
      int64_t env_limit = 0;
      bool had_val = false;
      if (parse_env_int64("ANGELO_MEMORY_LIMIT_MB", env_limit, had_val)) {
        if (env_limit < 0 || env_limit > MAX_LIMIT_MIB) {
          std::fprintf(stderr,
                       "Error: invalid ANGELO_MEMORY_LIMIT_MB (expected integer MiB in "
                       "[0..%lld]).\n",
                       (long long)MAX_LIMIT_MIB);
          return false;
        }
        if (env_limit == 0) {
          st.disabled = true;
          st.limit_bytes = 0;
        }
        else {
          st.disabled = false;
          st.limit_bytes = size_t(env_limit) * BYTES_PER_MIB;
        }
      }
      else if (had_val) {
        std::fprintf(stderr,
                     "Error: invalid ANGELO_MEMORY_LIMIT_MB (expected integer MiB in "
                     "[0..%lld]).\n",
                     (long long)MAX_LIMIT_MIB);
        return false;
      }
    }
    if (!st.cli_queue_set) {
      int64_t env_slots = 0;
      bool had_val = false;
      if (parse_env_int64("ANGELO_BACKGROUND_QUEUE", env_slots, had_val)) {
        if (env_slots < 0 || env_slots > 1024) {
          std::fprintf(stderr,
                       "Error: invalid ANGELO_BACKGROUND_QUEUE (expected integer in [0..1024]).\n");
          return false;
        }
        st.queue_slots = int(env_slots);
      }
      else if (had_val) {
        std::fprintf(stderr,
                     "Error: invalid ANGELO_BACKGROUND_QUEUE (expected integer in [0..1024]).\n");
        return false;
      }
    }
    if (!st.cli_timeout_set) {
      double env_timeout = 0.0;
      bool had_val = false;
      if (parse_env_double("ANGELO_BACKGROUND_QUEUE_TIMEOUT", env_timeout, had_val)) {
        if (env_timeout < 0.0) {
          std::fprintf(stderr,
                       "Error: invalid ANGELO_BACKGROUND_QUEUE_TIMEOUT (expected non-negative "
                       "seconds).\n");
          return false;
        }
        st.queue_timeout_seconds = env_timeout;
      }
      else if (had_val) {
        std::fprintf(stderr,
                     "Error: invalid ANGELO_BACKGROUND_QUEUE_TIMEOUT (expected non-negative "
                     "seconds).\n");
        return false;
      }
    }
    st.queue_dir = resolve_queue_dir(st.cli_dir_set ? st.queue_dir : std::string(),
                                     st.queue_dir_is_user_supplied);

    queue_slots = st.queue_slots;
    queue_timeout = st.queue_timeout_seconds;
    queue_dir = st.queue_dir;
    user_supplied_dir = st.queue_dir_is_user_supplied;
    disabled = st.disabled;
    limit_bytes = st.limit_bytes;
    st.memory_aborted.store(false, std::memory_order_release);
    st.started = true;
  }

  BKE_blender_atexit_register(headless_guard_atexit_cb, nullptr);

  if (queue_slots > 0) {
    SlotLock acquired;
    std::string err;
    if (!acquire_queue_slot(queue_dir,
                            user_supplied_dir,
                            "slot",
                            queue_slots,
                            queue_timeout,
                            "background",
                            {},
                            acquired,
                            err))
    {
      std::fprintf(stderr, "Error: %s\n", err.c_str());
      std::fflush(stderr);
      headless_guard_shutdown();
      return false;
    }
    auto &st = state();
    std::lock_guard<std::mutex> lock(st.mutex);
#if defined(WIN32)
    st.global_slot.handle = acquired.handle;
    acquired.handle = INVALID_HANDLE_VALUE;
#else
    st.global_slot.fd = acquired.fd;
    acquired.fd = -1;
#endif
    st.global_slot.slot_index = acquired.slot_index;
  }

  if (!disabled) {
    auto &st = state();
    std::lock_guard<std::mutex> lock(st.mutex);
    st.stop_watchdog.store(false, std::memory_order_release);
    st.watchdog_thread = std::thread(watchdog_loop, limit_bytes);
  }

  return true;
}

void headless_guard_apply_preferences()
{
  if (!G.background) {
    return;
  }
  const size_t limit_bytes = headless_guard_memory_limit_bytes();
  if (limit_bytes == 0) {
    return;
  }
  const int limit_mb = int(std::min<size_t>(limit_bytes / BYTES_PER_MIB, MAX_LIMIT_MIB));
  const int cache_cap = std::max(32, limit_mb / 4);
  if (U.memcachelimit <= 0 || U.memcachelimit > cache_cap) {
    U.memcachelimit = cache_cap;
  }
  const int undo_cap = std::max(16, limit_mb / 8);
  if (U.undomemory == 0 || U.undomemory > undo_cap) {
    U.undomemory = undo_cap;
  }
  memory_cache::set_approximate_size_limit(int64_t(U.memcachelimit) * int64_t(BYTES_PER_MIB));
}

void headless_guard_shutdown()
{
  std::thread to_join;
  {
    auto &st = state();
    std::lock_guard<std::mutex> lock(st.mutex);
    st.stop_watchdog.store(true, std::memory_order_release);
    if (st.watchdog_thread.joinable()) {
      to_join = std::move(st.watchdog_thread);
    }
    st.global_slot.close_lock();
    st.started = false;
  }
  if (to_join.joinable()) {
    to_join.join();
  }
}

HeadlessHeavyJobGuard::~HeadlessHeavyJobGuard()
{
  release();
}

HeadlessHeavyJobGuard::HeadlessHeavyJobGuard(HeadlessHeavyJobGuard &&other) noexcept
    : lock_handle_(other.lock_handle_)
{
  other.lock_handle_ = nullptr;
}

HeadlessHeavyJobGuard &HeadlessHeavyJobGuard::operator=(HeadlessHeavyJobGuard &&other) noexcept
{
  if (this != &other) {
    release();
    lock_handle_ = other.lock_handle_;
    other.lock_handle_ = nullptr;
  }
  return *this;
}

void HeadlessHeavyJobGuard::release()
{
  if (lock_handle_ != nullptr) {
    SlotLock *slot = static_cast<SlotLock *>(lock_handle_);
    MEM_delete(slot);
    lock_handle_ = nullptr;
  }
}

bool HeadlessHeavyJobGuard::acquire(const size_t estimated_peak_bytes,
                                    const char *job_label,
                                    std::string &error_out,
                                    const std::function<bool()> &cancel_check)
{
  release();
  if (!G.background) {
    return true;
  }

  bool disabled = false;
  size_t limit_bytes = 0;
  bool has_single_global_slot = false;
  std::string queue_dir;
  bool user_supplied_dir = false;
  double timeout_seconds = 0.0;
  {
    auto &st = state();
    std::lock_guard<std::mutex> lock(st.mutex);
    disabled = st.disabled;
    limit_bytes = st.limit_bytes;
    /* Only skip heavy-job auto-serialization if the process already holds a strict 1-slot queue. */
    has_single_global_slot = st.global_slot.valid() && st.queue_slots == 1;
    if (st.queue_dir.empty()) {
      queue_dir = resolve_queue_dir(std::string(), user_supplied_dir);
    }
    else {
      queue_dir = st.queue_dir;
      user_supplied_dir = st.queue_dir_is_user_supplied;
    }
    timeout_seconds = st.queue_timeout_seconds;
  }
  if (disabled) {
    return true;
  }

  const char *label = (job_label != nullptr && job_label[0] != '\0') ? job_label : "heavy-job";
  const size_t current_bytes = BLI_system_memory_process_bytes();

  if (limit_bytes > 0) {
    const size_t projected = current_bytes + estimated_peak_bytes;
    if (projected > limit_bytes) {
      char msg[320];
      std::snprintf(msg,
                    sizeof(msg),
                    "%s projected memory (%.2f GiB: %.2f GiB current + %.2f GiB peak) exceeds "
                    "--memory-limit (%.2f GiB); decimate first or raise --memory-limit",
                    label,
                    bytes_to_gib(projected),
                    bytes_to_gib(current_bytes),
                    bytes_to_gib(estimated_peak_bytes),
                    bytes_to_gib(limit_bytes));
      error_out = msg;
      return false;
    }
  }

  const size_t physical = BLI_system_memory_physical_bytes();
  if (physical > 0) {
    const size_t reserve = std::max<size_t>(BYTES_PER_GIB, physical / 10);
    if (physical > reserve && estimated_peak_bytes > (physical - reserve)) {
      char msg[320];
      std::snprintf(msg,
                    sizeof(msg),
                    "%s estimated peak memory (%.2f GiB) exceeds machine memory budget "
                    "(%.2f GiB of %.2f GiB RAM); decimate first or run on a host with more RAM",
                    label,
                    bytes_to_gib(estimated_peak_bytes),
                    bytes_to_gib(physical - reserve),
                    bytes_to_gib(physical));
      error_out = msg;
      return false;
    }

    /* Automatically serialize heavy jobs whose estimated peak exceeds 35% of host/container RAM
     * so concurrent multi-million-triangle jobs finish cleanly one at a time instead of hanging. */
    const size_t serialize_threshold = (physical * 35) / 100;
    if (!has_single_global_slot && estimated_peak_bytes > serialize_threshold) {
      SlotLock *slot = MEM_new<SlotLock>(__func__);
      if (!acquire_queue_slot(queue_dir,
                              user_supplied_dir,
                              "heavy",
                              1,
                              timeout_seconds,
                              label,
                              cancel_check,
                              *slot,
                              error_out))
      {
        MEM_delete(slot);
        return false;
      }
      lock_handle_ = slot;
    }
  }

  return true;
}

}  // namespace blender::bke
