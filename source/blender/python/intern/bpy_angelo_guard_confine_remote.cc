/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file
 * Remote names and the confinement's own lookups (bpy_angelo_guard_confine_remote.hh). No Python: callable from any
 * thread.
 */

#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_confine_automount.hh"

#include <algorithm>
#include <atomic>
#include <memory>
#include <future>
#include <mutex>
#include <thread>
#include <utility>
#include <vector>

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>

#  include <lm.h> /* NetUseEnum (netapi32). */
#endif

namespace blender::angelo_guard {

namespace {

std::mutex &shares_lock()
{
  static std::mutex lock;
  return lock;
}

std::vector<std::wstring> &connected_shares()
{
  static std::vector<std::wstring> shares;
  return shares;
}

/* Whether a script region began in this process: roots named after it note no share (`note_connected_root`). */
std::atomic<bool> region_began{false};

}  // namespace

#ifdef _WIN32
namespace {
/** One of Windows' connections now (NetUseEnum, level 1): its share, whether a drive letter is mapped to it, its status. */
struct Use {
  std::wstring share;
  bool mapped = false;
  bool ok = false;
};

std::vector<Use> read_uses()
{
  std::vector<Use> uses;
  LPBYTE buffer = nullptr;
  DWORD read = 0, total = 0, resume = 0;
  if (NetUseEnum(nullptr, 1, &buffer, MAX_PREFERRED_LENGTH, &read, &total, &resume) == NERR_Success && buffer) {
    const USE_INFO_1 *listed = reinterpret_cast<const USE_INFO_1 *>(buffer);
    for (DWORD i = 0; i < read; i++) {
      if (listed[i].ui1_remote == nullptr) {
        continue;
      }
      Use use;
      use.share = windows_share_of(listed[i].ui1_remote);
      use.mapped = listed[i].ui1_local != nullptr && listed[i].ui1_local[0] != L'\0';
      use.ok = listed[i].ui1_status == USE_OK;
      if (!use.share.empty()) {
        uses.push_back(std::move(use));
      }
    }
  }
  if (buffer) {
    NetApiBufferFree(buffer);
  }
  return uses;
}

std::mutex uses_lock;
std::shared_ptr<const std::vector<Use>> uses_listed;
ULONGLONG uses_read_at = 0;
std::vector<std::wstring> deviceless_at_start; /* Deviceless and OK when the first region began. */

/** Windows' connections, read at most once a second; asked outside the lock (the workstation service may be slow). */
std::shared_ptr<const std::vector<Use>> uses_now()
{
  const ULONGLONG now = GetTickCount64();
  {
    std::lock_guard guard(uses_lock);
    if (uses_listed && now - uses_read_at <= 1000) {
      return uses_listed;
    }
  }
  auto fresh = std::make_shared<const std::vector<Use>>(read_uses());
  std::lock_guard guard(uses_lock);
  uses_listed = fresh;
  uses_read_at = now;
  return fresh;
}
}  // namespace

/** Whether `share` (`server\share`, lower case) is one of the person's connections now (break-it-confine-reparse-
 * b7d499c head-7 MUST-4): a drive letter mapped to it (their own setting, whatever its status), or a deviceless
 * connection that is OK now and was already listed when the first script region began. A connection made later
 * may be one a script caused indirectly (Angelo opening a path it left in data, Explorer reading a planted
 * desktop.ini), so it never counts; nothing here is noted for good, every answer is read again. */
static bool windows_connected_now(const std::wstring &share)
{
  const std::shared_ptr<const std::vector<Use>> uses = uses_now();
  const bool after_start = region_began.load(std::memory_order_acquire);
  for (const Use &use : *uses) {
    if (use.share != share) {
      continue;
    }
    if (use.mapped) {
      return true;
    }
    if (use.ok) {
      if (!after_start) {
        return true;
      }
      std::lock_guard guard(uses_lock);
      if (std::find(deviceless_at_start.begin(), deviceless_at_start.end(), share) != deviceless_at_start.end()) {
        return true;
      }
    }
  }
  return false;
}

/** The deviceless connections OK before the first document loads (or as the first region begins, where nothing took
 * them earlier): the only ones that count later. */
static std::atomic<bool> uses_at_start_taken{false};
static void windows_uses_at_start()
{
  if (uses_at_start_taken.exchange(true)) {
    return;
  }
  std::vector<std::wstring> deviceless;
  for (const Use &use : *uses_now()) {
    if (!use.mapped && use.ok) {
      deviceless.push_back(use.share);
    }
  }
  std::lock_guard guard(uses_lock);
  deviceless_at_start = std::move(deviceless);
}
#endif

namespace {
struct NetworkRefusal {
  std::string path;
  std::wstring share;
};
thread_local NetworkRefusal network_refusal;

void network_refusal_note(const std::wstring &share)
{
  if (network_refusal.share.empty() && !share.empty()) {
    network_refusal.share = L"\\\\" + share;
  }
}
}  // namespace

void network_refusal_begin(const std::string &path)
{
  network_refusal.path = path;
  network_refusal.share.clear();
}

std::string network_refusal_share(const char *path)
{
  std::string share;
#ifdef _WIN32
  if (path != nullptr && network_refusal.path == path && !network_refusal.share.empty()) {
    const std::wstring &wide = network_refusal.share;
    const int size = WideCharToMultiByte(CP_UTF8, 0, wide.data(), int(wide.size()), nullptr, 0, nullptr, nullptr);
    if (size > 0) {
      share.resize(size_t(size));
      WideCharToMultiByte(CP_UTF8, 0, wide.data(), int(wide.size()), share.data(), size, nullptr, nullptr);
    }
  }
#else
  (void)path;
#endif
  network_refusal = NetworkRefusal();
  return share;
}

bool lookup_may_open(const std::wstring &path)
{
  if (!windows_names_remote(path)) {
    return true;
  }
  const std::wstring share = windows_share_of(path);
  if (share.empty()) {
    return false;
  }
  {
    std::lock_guard guard(shares_lock());
    const std::vector<std::wstring> &shares = connected_shares();
    if (std::find(shares.begin(), shares.end(), share) != shares.end()) {
      return true;
    }
  }
#ifdef _WIN32
  /* A share Windows has connected now (the person opened it: a mapped drive, a folder of theirs linked to it, Explorer)
   * is one no script chose to reach: looking a name up there makes no new connection
   * (break-it-confine-reparse-b7d499c S3 residual; Ruling 11). */
  if (windows_connected_now(share)) {
    return true; /* Asked again each time: never noted for good (MUST-4). */
  }
#endif
  network_refusal_note(share);
  return false;
}

void note_connected(const std::wstring &name)
{
  const std::wstring share = windows_share_of(name);
  if (share.empty()) {
    return;
  }
  std::lock_guard guard(shares_lock());
  std::vector<std::wstring> &shares = connected_shares();
  if (std::find(shares.begin(), shares.end(), share) == shares.end()) {
    shares.push_back(share);
  }
}

std::optional<std::string> unconnected_remote_spelling(const std::string &folder)
{
#ifdef _WIN32
  std::wstring wide;
  if (!utf8_to_wide(folder, wide) || wide.empty()) {
    return std::nullopt;
  }
  std::wstring full(32768, L'\0');
  const DWORD length = GetFullPathNameW(wide.c_str(), DWORD(full.size()), full.data(), nullptr); /* Text only. */
  if (length == 0 || length >= full.size()) {
    return std::nullopt;
  }
  full.resize(length);
  const std::wstring share = windows_share_of(full);
  if (share.empty() || lookup_may_open(full)) {
    return std::nullopt; /* Not a share, or a connected one (resolve answers for it). */
  }
  for (wchar_t &c : full) {
    c = c == L'/' ? L'\\' : c;
  }
  size_t at = 2; /* After `\\` of `\\server\share`. */
  for (const wchar_t *prefix : {L"\\\\?\\UNC\\", L"\\\\.\\UNC\\", L"\\??\\UNC\\"}) {
    if (full.size() >= 8 && _wcsnicmp(full.c_str(), prefix, 8) == 0) {
      at = 8;
    }
  }
  std::wstring spelled = L"\\\\" + full.substr(at);
  while (spelled.size() > 2 && spelled.back() == L'\\') {
    spelled.pop_back();
  }
  const int size = WideCharToMultiByte(
      CP_UTF8, WC_ERR_INVALID_CHARS, spelled.data(), int(spelled.size()), nullptr, 0, nullptr, nullptr);
  if (size <= 0) {
    return std::nullopt;
  }
  std::string result(size_t(size), '\0');
  WideCharToMultiByte(
      CP_UTF8, WC_ERR_INVALID_CHARS, spelled.data(), int(spelled.size()), result.data(), size, nullptr, nullptr);
  return result;
#else
  (void)folder;
  return std::nullopt;
#endif
}

void note_connected_root(const std::string &name)
{
  if (region_began.load(std::memory_order_relaxed)) {
    return; /* After a script ran, a root's inputs may hold what it appended to Angelo's own lists. */
  }
#ifdef _WIN32
  std::wstring wide;
  if (utf8_to_wide(name, wide)) {
    note_connected(wide);
  }
#else
  automount::note_root(name); /* Its automounted key stays connected after the first region (S6 re-read MUST). */
#endif
}

bool names_a_remote_file(const std::string &path)
{
#ifdef _WIN32
  /* Decoded once, strictly, as every lookup decodes it: a name another decoder would read differently (one that
   * drops invalid bytes would turn `\x80\\host\s\x` into `\\host\s\x`) is treated as remote, refused by its text. */
  std::wstring wide;
  if (!utf8_to_wide(path, wide)) {
    return true;
  }
  if (!windows_names_remote(wide)) {
    return false;
  }
  network_refusal_note(windows_share_of(wide)); /* By its text: refused whether connected or not. */
  return true;
#else
  /* Under a folder of the automounter's maps of any host (`/net` where `-hosts` is mounted, a program map): even a
   * stat there mounts, so connects to, the host a name asks for (break-it-confine-reparse-b7d499c S6). A key mounted
   * before the first region, or holding one of the person's roots, is connected: usable (S6 MUST-1, its re-read). */
#  ifdef __APPLE__
  constexpr bool fold = true; /* macOS volumes ignore case by default: `/NET/h` is `/net/h`. */
#  else
  constexpr bool fold = false;
#  endif
  return automount::names_an_unmounted_key(path, *automount::current_table(), fold);
#endif
}

bool note_person_document(const std::string &path, const bool unconfined)
{
#ifdef _WIN32
  std::wstring wide;
  if (!unconfined || !utf8_to_wide(path, wide) || !windows_names_remote(wide) || windows_share_of(wide).empty()) {
    return false;
  }
  note_connected(wide);
  return true;
#else
  (void)path;
  (void)unconfined;
  return false;
#endif
}

bool remote_region_has_begun()
{
  return region_began.load(std::memory_order_relaxed);
}

/* The start snapshot runs on its own thread (Ruling 17: nothing costs the person anything while no script runs;
 * NetUseEnum asks the workstation service, which can be slow), and the first script region waits for it. Detached
 * (a thread no one joins would end the process at its exit); a future says when it is done. */
static std::mutex start_lock;
static std::shared_future<void> start_done;

static void start_snapshot()
{
#ifdef _WIN32
  windows_uses_at_start();
#else
  /* The automounter's baseline (its first refresh takes it) before the startup file loads, as Windows' list is: a
   * mount the startup file's own paths trigger never counts as the person's (head-10/11 re-read SHOULD). */
  automount::refresh();
#endif
}

void remote_connections_at_start()
{
  std::lock_guard guard(start_lock);
  if (start_done.valid() || region_began.load(std::memory_order_acquire)) {
    return;
  }
  auto promise = std::make_shared<std::promise<void>>();
  start_done = promise->get_future().share();
  std::thread([promise]() {
    start_snapshot();
    promise->set_value();
  }).detach();
}

/** The start snapshot is complete before the first region sees the flag, and before any document is read. */
static void start_snapshot_wait()
{
  std::shared_future<void> done;
  {
    std::lock_guard guard(start_lock);
    done = start_done;
  }
  if (done.valid()) {
    done.wait();
  }
}

void remote_connections_ready()
{
  start_snapshot_wait();
}

void remote_region_began()
{
  if (!region_began.load(std::memory_order_acquire)) {
    start_snapshot_wait(); /* What WM_init started, complete before any script sees the flag. */
#ifdef _WIN32
    windows_uses_at_start(); /* Before the flag (MUST-4); a no-op when the start snapshot took it. */
#endif
  }
  links_region_began();
  automount::refresh(); /* Reads again only when the maps' files or the mount table changed (S6 MUST-2). */
  region_began.store(true, std::memory_order_release);
}

}  // namespace blender::angelo_guard
