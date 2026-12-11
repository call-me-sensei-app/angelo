/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

/** \file Path spelling and local or already connected metadata lookups. */

#include <atomic>
#include <cerrno>
#include <cwctype>

#include "bpy_angelo_guard_confine_remote.hh"
#include "bpy_angelo_guard_strict.hh"

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#endif

namespace blender::angelo_guard {

namespace {

bool separator(const wchar_t c)
{
  return c == L'\\' || c == L'/';
}

bool ascii_alpha(const wchar_t c)
{
  return (c >= L'a' && c <= L'z') || (c >= L'A' && c <= L'Z');
}

/** Whether `path` starts with `prefix`, any separator matching any separator and ASCII letters in any case. */
bool starts_with_folded(const std::wstring &path, const wchar_t *prefix)
{
  size_t i = 0;
  for (; prefix[i] != L'\0'; i++) {
    if (i >= path.size()) {
      return false;
    }
    const wchar_t a = path[i], b = prefix[i];
    if (separator(b) ? !separator(a) : (towlower(a) != towlower(b))) {
      return false;
    }
  }
  return true;
}

/** The next component of `path` from `at` (up to a separator or the end); `at` moves past it and its separator. */
std::wstring component(const std::wstring &path, size_t &at)
{
  const size_t begin = at;
  while (at < path.size() && !separator(path[at])) {
    at++;
  }
  std::wstring part = path.substr(begin, at - begin);
  if (at < path.size()) {
    at++;
  }
  return part;
}

std::wstring ascii_lower(std::wstring text)
{
  for (wchar_t &c : text) {
    if (c >= L'A' && c <= L'Z') {
      c = wchar_t(c - L'A' + L'a');
    }
  }
  return text;
}

std::atomic<uint64_t> opened{0};

}  // namespace

bool windows_names_remote(const std::wstring &path)
{
  if (path.size() < 2 || !separator(path[0]) || !separator(path[1])) {
    /* `\??\` (the NT object namespace) starts with one separator: only a drive after it is local. */
    if (path.size() >= 4 && separator(path[0]) && path[1] == L'?' && path[2] == L'?' && separator(path[3])) {
      return !(path.size() >= 6 && ascii_alpha(path[4]) && path[5] == L':');
    }
    return false;
  }
  /* `\\?\C:\...` and `\\.\C:\...` are local drives; every other double-separator name is a host or a device. */
  if (path.size() >= 6 && (path[2] == L'?' || path[2] == L'.') && separator(path[3]) && ascii_alpha(path[4]) &&
      path[5] == L':')
  {
    return false;
  }
  return true;
}

std::wstring windows_share_of(const std::wstring &path)
{
  if (!windows_names_remote(path)) {
    return {};
  }
  size_t at = 0;
  if (starts_with_folded(path, L"\\\\?\\UNC\\") || starts_with_folded(path, L"\\\\.\\UNC\\") ||
      starts_with_folded(path, L"\\??\\UNC\\"))
  {
    at = 8; /* Each prefix is eight characters. */
  }
  else if (path.size() > 2 && (path[2] == L'?' || path[2] == L'.') && (path.size() == 3 || separator(path[3]))) {
    return {}; /* A device (`\\.\pipe\x`, `\\?\GLOBALROOT\...`, a volume GUID): never a share. */
  }
  else {
    at = 2;
  }
  const std::wstring server = component(path, at);
  const std::wstring share = component(path, at);
  for (const std::wstring &part : {server, share}) {
    if (part.empty() || part == L"." || part == L".." || part == L"?") {
      return {};
    }
  }
  return ascii_lower(server) + L"\\" + ascii_lower(share);
}

bool utf8_strictly_valid(const std::string &text)
{
  /* Unicode's well-formed UTF-8 (The Unicode Standard, table 3-7): no stray continuation byte, no truncated sequence,
   * no overlong form, no encoded surrogate (U+D800..U+DFFF), nothing above U+10FFFF. */
  const auto *bytes = reinterpret_cast<const unsigned char *>(text.data());
  const size_t size = text.size();
  for (size_t i = 0; i < size;) {
    const unsigned char c = bytes[i];
    size_t extra = 0;
    unsigned char low = 0x80, high = 0xBF; /* The second byte's range. */
    if (c < 0x80) {
      i++;
      continue;
    }
    if (c >= 0xC2 && c <= 0xDF) {
      extra = 1;
    }
    else if (c >= 0xE0 && c <= 0xEF) {
      extra = 2;
      low = c == 0xE0 ? 0xA0 : 0x80;
      high = c == 0xED ? 0x9F : 0xBF; /* ED A0..BF would be a surrogate. */
    }
    else if (c >= 0xF0 && c <= 0xF4) {
      extra = 3;
      low = c == 0xF0 ? 0x90 : 0x80;
      high = c == 0xF4 ? 0x8F : 0xBF;
    }
    else {
      return false; /* A continuation byte or C0, C1, F5..FF as a lead. */
    }
    if (i + extra >= size) {
      return false; /* Truncated. */
    }
    if (bytes[i + 1] < low || bytes[i + 1] > high) {
      return false;
    }
    for (size_t k = 2; k <= extra; k++) {
      if (bytes[i + k] < 0x80 || bytes[i + k] > 0xBF) {
        return false;
      }
    }
    i += extra + 1;
  }
  return true;
}

static std::atomic<bool> walk_always{false};

bool strict_lookups()
{
  return walk_always.load(std::memory_order_relaxed) || angelo_strict_script_protection();
}

void lookups_walk_always(const bool always)
{
  walk_always.store(always, std::memory_order_relaxed);
}

#ifdef _WIN32
bool utf8_to_wide(const std::string &utf8, std::wstring &out)
{
  out.clear();
  const std::string text(utf8.c_str()); /* What a C call is given: up to the first NUL. */
  if (text.empty()) {
    return true;
  }
  if (!utf8_strictly_valid(text)) {
    return false; /* Another decoder would read it as another name (Blender's drops what it can't decode). */
  }
  const int size = MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(), int(text.size()), nullptr, 0);
  if (size <= 0) {
    return false;
  }
  out.assign(size_t(size), L'\0');
  if (MultiByteToWideChar(CP_UTF8, MB_ERR_INVALID_CHARS, text.data(), int(text.size()), out.data(), size) != size) {
    out.clear();
    return false;
  }
  return true;
}

/** The checked wide name of `path`, or false when a lookup may not touch it: not strictly valid UTF-8, or its text or
 * full name (text only: `GetFullPathNameW`) is a remote name on a share nobody connected. */
/** `follow_last`: whether the call follows a link that is the name's last component (`GetFileAttributesW` doesn't:
 * it describes the link itself). */
bool confined_now(); /* bpy_angelo_guard_confine.cc. */

/** Whether the lookups walk the links on the way: only with "Strict script protection" on, and then only for a
 * confined thread (Ruling 17: the walk costs a confined lookup measurably against Angelo's own speed, so it is never
 * on by default, and it costs nothing while no script runs). Otherwise a lookup keeps 2.0.1's check by the name's
 * text, its full name included. Unconfined, a link on the way is the person's own (no confined code makes one). Also
 * while Angelo resolves its own roots before the first region (`RootLinksNoted`): the walk is what notes the share a
 * person's linked folder names, so it stays usable either way. The tests turn the walk on for every thread. */
static bool walks_links()
{
  return walk_always.load(std::memory_order_relaxed) || root_links_being_noted() ||
         (angelo_strict_script_protection() && confined_now());
}


static bool touchable(const std::string &path, std::wstring &wide, const bool follow_last = true)
{
  if (!utf8_to_wide(path, wide)) {
    return false;
  }
  if (wide.empty()) {
    return true; /* Names nothing: the call fails by itself. */
  }
  if (!lookup_may_open(wide)) {
    return false;
  }
  const DWORD needed = GetFullPathNameW(wide.c_str(), 0, nullptr, nullptr); /* Sized exactly, no 32K buffer. */
  if (needed == 0) {
    return false;
  }
  std::wstring full(size_t(needed), L'\0');
  const DWORD length = GetFullPathNameW(wide.c_str(), needed, full.data(), nullptr);
  if (length == 0 || length >= needed) {
    return false;
  }
  full.resize(length);
  /* The full name's text, as 2.0.1 checked it; then, with Strict script protection, the links on the way: the call
   * below follows every one of them (break-it-confine-reparse-b7d499c S7: the stat-family helpers were text-only). */
  if (!lookup_may_open(full)) {
    return false;
  }
  return !walks_links() || links_walk(full, follow_last) == links::Verdict::Safe;
}
#endif

bool lookup_may_touch(const std::string &path)
{
#ifdef _WIN32
  std::wstring wide;
  return touchable(path, wide);
#else
  (void)path;
  return true;
#endif
}

/* Each helper checks a name and, on Windows, hands the system that very wide string: no second decoder. */

int lookup_stat(const std::string &path, BLI_stat_t *info)
{
#ifdef _WIN32
  std::wstring wide;
  if (!touchable(path, wide) || wide.empty()) {
    return -1;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  return BLI_wstat(wide.c_str(), info);
#else
  if (!lookup_may_touch(path)) {
    return -1;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  return BLI_stat(path.c_str(), info);
#endif
}

bool lookup_is_dir(const std::string &path)
{
#ifdef _WIN32
  std::wstring wide;
  if (!touchable(path, wide, false) || wide.empty()) {
    return false;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  const DWORD attributes = GetFileAttributesW(wide.c_str()); /* As `BLI_is_dir` asks. */
  return attributes != INVALID_FILE_ATTRIBUTES && (attributes & FILE_ATTRIBUTE_DIRECTORY);
#else
  if (!lookup_may_touch(path)) {
    return false;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  return BLI_is_dir(path.c_str());
#endif
}

bool lookup_is_file(const std::string &path)
{
#ifdef _WIN32
  std::wstring wide;
  if (!touchable(path, wide, false) || wide.empty()) {
    return false;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  const DWORD attributes = GetFileAttributesW(wide.c_str()); /* As `BLI_is_file` asks. */
  return attributes != INVALID_FILE_ATTRIBUTES && !(attributes & FILE_ATTRIBUTE_DIRECTORY);
#else
  if (!lookup_may_touch(path)) {
    return false;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  return BLI_is_file(path.c_str());
#endif
}

FILE *lookup_fopen_read(const std::string &path)
{
#ifdef _WIN32
  std::wstring wide;
  if (!touchable(path, wide) || wide.empty()) {
    errno = ENOENT;
    return nullptr;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  return _wfopen(wide.c_str(), L"rb");
#else
  if (!lookup_may_touch(path)) {
    errno = ENOENT;
    return nullptr;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  return BLI_fopen(path.c_str(), "rb");
#endif
}

#ifdef _WIN32
void *open_for_lookup(const std::wstring &path, const bool follow_last)
{
  if (path.empty() || !lookup_may_open(path)) { /* Empty: a name that did not decode (`utf8_to_wide`). */
    SetLastError(ERROR_BAD_NETPATH);
    return INVALID_HANDLE_VALUE;
  }
  if (walks_links() && links_walk(path, follow_last) != links::Verdict::Safe) {
    /* A link on the way leads to a share nobody connected, or can't be told: opening the path would follow it. */
    SetLastError(ERROR_BAD_NETPATH);
    return INVALID_HANDLE_VALUE;
  }
  opened.fetch_add(1, std::memory_order_relaxed);
  return CreateFileW(path.c_str(),
                     0,
                     FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                     nullptr,
                     OPEN_EXISTING,
                     FILE_FLAG_BACKUP_SEMANTICS | FILE_FLAG_OPEN_NO_RECALL |
                         (follow_last ? 0 : FILE_FLAG_OPEN_REPARSE_POINT),
                     nullptr);
}
#endif

uint64_t lookups_opened()
{
  return opened.load(std::memory_order_relaxed);
}

}  // namespace blender::angelo_guard
