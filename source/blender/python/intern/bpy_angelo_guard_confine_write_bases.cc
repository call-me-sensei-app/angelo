/* SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
 *
 * SPDX-License-Identifier: GPL-2.0-or-later */

#include <algorithm>
#include <cstddef>
#include <initializer_list>
#include <optional>
#include <span>
#include <string>
#include <string_view>
#include <utility>
#include <vector>

#include "BLI_fileops.hh"
#include "BLI_path_utils.hh"

#include "bpy_angelo_guard_confine_git.hh"
#include "bpy_angelo_guard_confine_git_config.hh"
#include "bpy_angelo_guard_confine_paths.hh"
#include "bpy_angelo_guard_confine_startup.hh"
#include "bpy_angelo_guard_confine_write_roots.hh"

#ifdef _WIN32
#  ifndef NOMINMAX
#    define NOMINMAX
#  endif
#  include <windows.h>
#  include <shlobj.h>
#endif

namespace blender::angelo_guard {
namespace {

bool at_or_below(const std::string_view path, const std::string_view base)
{
  return !base.empty() && path.starts_with(base) &&
         (path.size() == base.size() || git_config::is_separator(base.back()) ||
          git_config::is_separator(path[base.size()]));
}

bool below_strict(const std::string_view path, const std::string_view base)
{
  return path.size() > base.size() && at_or_below(path, base);
}

#ifndef __APPLE__
std::string environment(const char *name)
{
  const char *value = BLI_getenv(name);
  return value && absolute_write_root(value) ? value : "";
}
#endif

void add_base(std::vector<WriteBase> &bases,
              const std::string &path,
              const bool config = false,
              const bool exempt_below = false,
              const bool exempt_at_or_below = false)
{
  if (!absolute_write_root(path) || path.find('\0') != std::string::npos) {
    return;
  }
  bases.push_back({trimmed_key(path), config, std::nullopt, {}, exempt_below, exempt_at_or_below});
  if (const auto resolved = resolve(path, -1, nullptr, true)) {
    const auto identity = folder_identity(*resolved);
    auto chain = ancestors(*resolved);
    if (std::string real = trimmed_key(*resolved); real != bases.back().path) {
      bases.push_back({std::move(real), config, identity, std::move(chain), exempt_below, exempt_at_or_below});
    }
    else {
      bases.back().identity = identity;
      bases.back().ancestors = std::move(chain);
    }
  }
}

#if !defined(_WIN32) && !defined(__APPLE__)
/** Read the three XDG user folders as literal data without running a shell. */
void add_xdg_user_dirs(std::vector<WriteBase> &bases, const std::string &config, const std::string &home)
{
  const auto file = resolve(git_config::join(config, "user-dirs.dirs"), -1, nullptr, true);
  if (!file) {
    return;
  }
  const PathInfo info = path_info(*file, false);
  const auto contents = info.kind == EntryKind::File ? git_config::read_text(*file, info.stamp) :
                                                      std::nullopt;
  if (!contents) {
    return;
  }
  std::string_view remaining(*contents);
  while (!remaining.empty()) {
    const auto newline = remaining.find('\n');
    auto line = remaining.substr(0, newline);
    remaining = newline == std::string_view::npos ? std::string_view() : remaining.substr(newline + 1);
    const auto equal = line.find('=');
    const auto setting = line.substr(0, equal);
    if (equal == std::string_view::npos ||
        (setting != "XDG_DOCUMENTS_DIR" && setting != "XDG_DESKTOP_DIR" && setting != "XDG_DOWNLOAD_DIR"))
    {
      continue;
    }
    line.remove_prefix(equal + 1);
    if (!line.starts_with('"')) {
      continue;
    }
    line.remove_prefix(1);
    std::string path;
    if (line.starts_with("$HOME/")) {
      path = home;
      line.remove_prefix(5);
    }
    for (size_t i = 0; i < line.size(); ++i) {
      if (line[i] == '"') {
        add_base(bases, path);
        break;
      }
      if (line[i] == '\\' && i + 1 < line.size()) {
        ++i;
      }
      path += line[i];
    }
  }
}
#endif

void add_sync_container_base(std::vector<WriteBase> &bases,
                             const std::string &library,
                             const std::string &library_real,
                             const char *name,
                             bool *r_accepted = nullptr)
{
  const std::string candidate = git_config::join(library, name);
  const std::string expected = trimmed_key(git_config::join(library_real, name));
  const std::string spelled_key = trimmed_key(candidate);
  const auto resolved = resolve(candidate, -1, nullptr, true);
  if (resolved) {
    if (trimmed_key(*resolved) != expected) {
      /* Reject redirected sync containers (e.g. CloudStorage -> Application Support):
       * never grant exempt_below to another ~/Library subtree. */
      if (r_accepted) {
        *r_accepted = false;
      }
      return;
    }
    const auto identity = folder_identity(*resolved);
    auto chain = ancestors(*resolved);
    if (expected != spelled_key) {
      bases.push_back({spelled_key, false, std::nullopt, {}, true});
      bases.push_back({expected, false, identity, std::move(chain), true});
    }
    else {
      bases.push_back({spelled_key, false, identity, std::move(chain), true});
    }
  }
  else {
    bases.push_back({spelled_key, false, std::nullopt, {}, true});
    if (expected != spelled_key) {
      bases.push_back({expected, false, std::nullopt, {}, true});
    }
  }
  if (r_accepted) {
    *r_accepted = true;
  }
}

std::vector<WriteBase> build_macos_bases(const std::string &home)
{
  std::vector<WriteBase> bases;
  if (!home.empty() && absolute_write_root(home)) {
    add_base(bases, home);
    for (const char *name : {"Documents", "Desktop", "Downloads"}) {
      add_base(bases, git_config::join(home, name));
    }
    const auto home_resolved = resolve(home, -1, nullptr, true);
    const std::string home_real = home_resolved ? *home_resolved : home;
    const std::string library = git_config::join(home, "Library");
    const auto library_resolved = resolve(library, -1, nullptr, true);
    const std::string library_real = library_resolved ? *library_resolved :
                                                        git_config::join(home_real, "Library");
    add_base(bases, library, true);
    add_base(bases, git_config::join(home, "Applications"), true);
    /* Narrow exceptions for canonical synced project folders under macOS ~/Library: only proper
     * descendants below canonical, unredirected ~/Library/Mobile Documents and ~/Library/CloudStorage
     * are exempt from ~/Library's config exclusion, while iCloud Drive's root/user folders stay
     * non-recursive and configuration/startup folders (LaunchAgents, Application Support, Preferences,
     * Scripts) stay excluded. */
    bool mobile_ok = false;
    add_sync_container_base(bases, library, library_real, "Mobile Documents", &mobile_ok);
    if (mobile_ok) {
      const std::string mobile_docs = git_config::join(library, "Mobile Documents");
      const std::string icloud_drive = git_config::join(mobile_docs, "com~apple~CloudDocs");
      add_base(bases, icloud_drive);
      for (const char *name : {"Documents", "Desktop", "Downloads"}) {
        add_base(bases, git_config::join(icloud_drive, name));
      }
    }
    add_sync_container_base(bases, library, library_real, "CloudStorage");
  }
  for (const char *path : {"/Library", "/Applications", "/System", "/etc"}) {
    add_base(bases, path, true);
  }
  return bases;
}

std::vector<WriteBase> platform_bases()
{
  const char *home_name = BLI_dir_home();
  const std::string home = home_name && absolute_write_root(home_name) ? home_name : "";
#ifdef __APPLE__
  return build_macos_bases(home);
#else
  std::vector<WriteBase> bases;
  if (!home.empty()) {
    add_base(bases, home);
    for (const char *name : {"Documents", "Desktop", "Downloads"}) {
      add_base(bases, git_config::join(home, name));
    }
  }
#  ifdef _WIN32
  for (const KNOWNFOLDERID *id : {&FOLDERID_Profile, &FOLDERID_Documents, &FOLDERID_Desktop, &FOLDERID_Downloads}) {
    PWSTR folder = nullptr;
    if (SUCCEEDED(SHGetKnownFolderPath(*id, KF_FLAG_DONT_VERIFY, nullptr, &folder)) && folder) {
      add_base(bases, windows_utf8_from_wide(folder));
    }
    CoTaskMemFree(folder);
  }
  for (const char *var : {"OneDrive", "OneDriveConsumer", "OneDriveCommercial"}) {
    const std::string onedrive = environment(var);
    if (!onedrive.empty()) {
      for (const char *name : {"Documents", "Desktop", "Downloads"}) {
        add_base(bases, git_config::join(onedrive, name));
      }
    }
  }
  for (const char *name : {"APPDATA",
                           "LOCALAPPDATA",
                           "PROGRAMDATA",
                           "SystemRoot",
                           "ProgramFiles",
                           "ProgramFiles(x86)",
                           "ProgramW6432"})
  {
    add_base(bases, environment(name), true);
  }
  if (!home.empty()) {
    add_base(bases, git_config::join(home, "AppData"), true);
  }
  /* Windows temp dir defaults to %LOCALAPPDATA%\Temp, which sits strictly below the LOCALAPPDATA
   * config base. Exempt strictly-nested temp folders to match write_roots_policy.py. */
  std::vector<std::string> temp_candidates;
  wchar_t win_temp[MAX_PATH + 2] = {};
  const DWORD win_temp_len = GetTempPathW(MAX_PATH + 1, win_temp);
  if (win_temp_len > 0 && win_temp_len <= MAX_PATH) {
    temp_candidates.push_back(windows_utf8_from_wide(std::wstring(win_temp, win_temp_len)));
  }
  for (const char *var : {"TEMP", "TMP"}) {
    const std::string val = environment(var);
    if (!val.empty()) {
      temp_candidates.push_back(val);
    }
  }
  for (const std::string &tmp : temp_candidates) {
    const std::string tk = trimmed_key(tmp);
    const bool strictly_in_config = std::ranges::any_of(bases, [&](const WriteBase &b) {
      return b.config && below_strict(tk, b.path);
    });
    if (strictly_in_config) {
      add_base(bases, tmp, false, false, true);
    }
  }
#  else
  const auto xdg = [&](const char *variable, const char *fallback) {
    const std::string value = environment(variable);
    return value.empty() && !home.empty() ? git_config::join(home, fallback) : value;
  };
  const std::string config = xdg("XDG_CONFIG_HOME", ".config");
  add_base(bases, config, true);
  add_base(bases, xdg("XDG_DATA_HOME", ".local/share"), true);
  add_base(bases, xdg("XDG_STATE_HOME", ".local/state"), true);
  add_base(bases, xdg("XDG_CACHE_HOME", ".cache"), true);
  add_base(bases, environment("XDG_RUNTIME_DIR"), true);
  for (const char *variable : {"XDG_CONFIG_DIRS", "XDG_DATA_DIRS"}) {
    const char *value = BLI_getenv(variable);
    std::string_view paths = value ? value : "";
    while (!paths.empty()) {
      const auto cut = paths.find(':');
      add_base(bases, std::string(paths.substr(0, cut)), true);
      paths = cut == std::string_view::npos ? std::string_view() : paths.substr(cut + 1);
    }
  }
  add_base(bases, "/etc", true);
  if (!config.empty()) {
    add_xdg_user_dirs(bases, config, home);
  }
#  endif
  return bases;
#endif
}

}  // namespace

std::vector<WriteBase> macos_write_bases(const std::string &home)
{
  return build_macos_bases(home);
}

bool absolute_write_root(const std::string_view path)
{
#ifdef _WIN32
  const bool drive = !path.empty() &&
                     ((path[0] >= 'A' && path[0] <= 'Z') || (path[0] >= 'a' && path[0] <= 'z'));
  return path.size() >= 3 && ((drive && path[1] == ':' && git_config::is_separator(path[2])) ||
                              (git_config::is_separator(path[0]) && git_config::is_separator(path[1])));
#else
  return path.starts_with('/');
#endif
}

const std::vector<WriteBase> &write_bases()
{
  static const std::vector<WriteBase> bases = [] {
    capture_startup_pathext();
    return platform_bases();
  }();
  return bases;
}

WriteBaseVerdict classify_write_base(const std::string_view path,
                                     const std::vector<WriteBase> &bases,
                                     const std::optional<Identity> identity,
                                     const std::span<const Identity> chain)
{
  const auto key = trimmed_key(std::string(path));
  WriteBaseVerdict result{git_config::parent(key) != key, false};
  size_t deepest_config = 0;
  size_t deepest_exempt = 0;
  for (const WriteBase &base : bases) {
    result.recursive &= !at_or_below(base.path, key) &&
                        (!identity || std::ranges::find(base.ancestors, *identity) == base.ancestors.end());
    if (base.config) {
      const bool inside = at_or_below(key, base.path) ||
                          (base.identity && std::ranges::find(chain, *base.identity) != chain.end());
      if (inside) {
        deepest_config = std::max(deepest_config, base.path.size());
      }
    }
    else if (base.exempt_below) {
      const bool strictly_inside =
          below_strict(key, base.path) ||
          (base.identity && (!identity || *identity != *base.identity) &&
           std::ranges::find(chain, *base.identity) != chain.end());
      if (strictly_inside) {
        deepest_exempt = std::max(deepest_exempt, base.path.size());
      }
    }
    else if (base.exempt_at_or_below) {
      const bool inside = at_or_below(key, base.path) ||
                          (base.identity && std::ranges::find(chain, *base.identity) != chain.end());
      if (inside) {
        deepest_exempt = std::max(deepest_exempt, base.path.size());
      }
    }
  }
  result.config = deepest_config > deepest_exempt;
  return result;
}

}  // namespace blender::angelo_guard
