// SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
// SPDX-License-Identifier: GPL-2.0-or-later

// Immediate Windows Installer custom action (`CheckAngeloLocks`) scheduled before `InstallValidate`.
//
// Detects processes holding Angelo installation files (notably `5.3\.angelo_bytecode.pak` from
// earlier builds, bundled `python.exe` / `python313.dll`, and Angelo executables) via Windows
// Restart Manager (`RmGetList`) plus physical file-identity matching (`BY_HANDLE_FILE_INFORMATION`),
// and checks effective NTFS replacement permissions (for per-user non-maintenance installs/upgrades,
// separating destination create permissions from old-root removal permissions) without modifying files.
//
// Never forcibly terminates user processes: after a brief grace poll for already-exiting helpers,
// shows an actionable native MSI Retry/Cancel dialog when interactive UI is available, returns
// `ERROR_INSTALL_USEREXIT` exclusively on explicit `IDCANCEL`, and returns `ERROR_INSTALL_FAILURE`
// with log details when UI is unavailable/suppressed (`/qn` or `/qb!-`).

#include <windows.h>
#include <msi.h>
#include <msiquery.h>
#include <restartmanager.h>
#include <tlhelp32.h>

#include <algorithm>
#include <cstdlib>
#include <cwchar>
#include <cwctype>
#include <map>
#include <set>
#include <string>
#include <vector>

namespace {

struct FileId {
  DWORD vol = 0;
  DWORD hi = 0;
  DWORD lo = 0;

  bool operator<(const FileId &o) const
  {
    if (vol != o.vol) {
      return vol < o.vol;
    }
    if (hi != o.hi) {
      return hi < o.hi;
    }
    return lo < o.lo;
  }
};

struct RootTarget {
  std::wstring path;
  bool is_dest = false;
  bool is_old = false;
};

struct LockReport {
  std::map<DWORD, std::wstring> processes;
  std::vector<std::wstring> locked_files;
  std::vector<std::wstring> permission_errors;

  bool has_permissions() const { return !permission_errors.empty(); }
  bool has_locks() const { return !processes.empty() || !locked_files.empty(); }
};

class RmSession {
 public:
  RmSession() = default;
  ~RmSession()
  {
    if (active_) {
      RmEndSession(handle_);
    }
  }
  RmSession(const RmSession &) = delete;
  RmSession &operator=(const RmSession &) = delete;

  DWORD start()
  {
    WCHAR key[CCH_RM_SESSION_KEY + 1] = {};
    const DWORD st = RmStartSession(&handle_, 0, key);
    active_ = (st == ERROR_SUCCESS);
    return st;
  }
  DWORD handle() const { return handle_; }

 private:
  DWORD handle_ = 0;
  bool active_ = false;
};

std::wstring to_lower(std::wstring s)
{
  std::transform(s.begin(), s.end(), s.begin(), [](wchar_t ch) { return static_cast<wchar_t>(towlower(ch)); });
  return s;
}

std::wstring basename_lower(const std::wstring &path)
{
  const size_t slash = path.find_last_of(L"\\/");
  return to_lower(slash == std::wstring::npos ? path : path.substr(slash + 1));
}

std::wstring trim_root(std::wstring s)
{
  while (!s.empty() && (s.front() == L' ' || s.front() == L'\t' || s.front() == L'"')) {
    s.erase(s.begin());
  }
  while (!s.empty() && (s.back() == L' ' || s.back() == L'\t' || s.back() == L'"')) {
    s.pop_back();
  }
  while (s.size() > 3 && (s.back() == L'\\' || s.back() == L'/')) {
    s.pop_back();
  }
  if (s.size() == 2 && iswalpha(s[0]) && s[1] == L':') {
    s.push_back(L'\\');
  }
  return s;
}

bool is_drive_root(const std::wstring &s)
{
  return s.size() <= 3 && s.size() >= 2 && iswalpha(s[0]) && s[1] == L':';
}

bool is_version_dir_name(const wchar_t *name)
{
  if (!name || !iswdigit(name[0])) {
    return false;
  }
  const wchar_t *p = name;
  while (iswdigit(*p)) {
    ++p;
  }
  if (*p != L'.') {
    return false;
  }
  ++p;
  if (!iswdigit(*p)) {
    return false;
  }
  while (iswdigit(*p)) {
    ++p;
  }
  return *p == L'\0';
}

bool is_braced_guid(const std::wstring &s)
{
  if (s.size() != 38 || s.front() != L'{' || s.back() != L'}') {
    return false;
  }
  for (size_t i = 1; i < 37; ++i) {
    if (i == 9 || i == 14 || i == 19 || i == 24) {
      if (s[i] != L'-') {
        return false;
      }
    }
    else if (!iswxdigit(s[i])) {
      return false;
    }
  }
  return true;
}

bool get_file_id(const std::wstring &path, FileId &out)
{
  HANDLE h = CreateFileW(path.c_str(),
                         FILE_READ_ATTRIBUTES,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         nullptr,
                         OPEN_EXISTING,
                         FILE_FLAG_BACKUP_SEMANTICS,
                         nullptr);
  if (h == INVALID_HANDLE_VALUE) {
    return false;
  }
  BY_HANDLE_FILE_INFORMATION info = {};
  const BOOL ok = GetFileInformationByHandle(h, &info);
  CloseHandle(h);
  if (!ok) {
    return false;
  }
  out.vol = info.dwVolumeSerialNumber;
  out.hi = info.nFileIndexHigh;
  out.lo = info.nFileIndexLow;
  return true;
}

enum class PathPresence { Absent, File, Directory, Error };

PathPresence probe_path_attr(const std::wstring &path, DWORD *err_out = nullptr)
{
  const DWORD attr = GetFileAttributesW(path.c_str());
  if (attr != INVALID_FILE_ATTRIBUTES) {
    return (attr & FILE_ATTRIBUTE_DIRECTORY) != 0 ? PathPresence::Directory : PathPresence::File;
  }
  const DWORD err = GetLastError();
  if (err == ERROR_FILE_NOT_FOUND || err == ERROR_PATH_NOT_FOUND) {
    return PathPresence::Absent;
  }
  if (err_out) {
    *err_out = err;
  }
  return PathPresence::Error;
}

bool is_existing_dir(const std::wstring &path)
{
  return probe_path_attr(path) == PathPresence::Directory;
}

bool is_existing_file(const std::wstring &path)
{
  return probe_path_attr(path) == PathPresence::File;
}

std::wstring query_process_image(DWORD pid)
{
  HANDLE proc = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, FALSE, pid);
  if (!proc) {
    return L"";
  }
  std::wstring buf(1024, L'\0');
  DWORD size = static_cast<DWORD>(buf.size());
  BOOL ok = QueryFullProcessImageNameW(proc, 0, &buf[0], &size);
  if (!ok && GetLastError() == ERROR_INSUFFICIENT_BUFFER) {
    buf.resize(4096, L'\0');
    size = static_cast<DWORD>(buf.size());
    ok = QueryFullProcessImageNameW(proc, 0, &buf[0], &size);
  }
  CloseHandle(proc);
  if (!ok || size == 0) {
    return L"";
  }
  buf.resize(size);
  return buf;
}

bool is_msiexec_pid(DWORD pid)
{
  const std::wstring img = query_process_image(pid);
  return !img.empty() && basename_lower(img) == L"msiexec.exe";
}

std::wstring get_msi_property(MSIHANDLE hInstall, const wchar_t *name)
{
  wchar_t probe[1] = {};
  DWORD len = 0;
  UINT st = MsiGetPropertyW(hInstall, name, probe, &len);
  if (st != ERROR_MORE_DATA || len == 0) {
    return L"";
  }
  std::wstring val(len + 1, L'\0');
  DWORD buf_len = len + 1;
  st = MsiGetPropertyW(hInstall, name, &val[0], &buf_len);
  if (st != ERROR_SUCCESS) {
    return L"";
  }
  val.resize(buf_len);
  return val;
}

std::wstring get_product_install_location(const std::wstring &product_code, bool per_machine)
{
  const MSIINSTALLCONTEXT contexts[2] = {
      per_machine ? MSIINSTALLCONTEXT_MACHINE : MSIINSTALLCONTEXT_USERUNMANAGED,
      per_machine ? MSIINSTALLCONTEXT_MACHINE : MSIINSTALLCONTEXT_USERMANAGED,
  };
  const int count = per_machine ? 1 : 2;
  for (int i = 0; i < count; ++i) {
    DWORD len = 512;
    std::wstring val(len, L'\0');
    UINT st = MsiGetProductInfoExW(
        product_code.c_str(), nullptr, contexts[i], INSTALLPROPERTY_INSTALLLOCATION, &val[0], &len);
    if (st == ERROR_MORE_DATA) {
      val.resize(len + 1, L'\0');
      ++len;
      st = MsiGetProductInfoExW(
          product_code.c_str(), nullptr, contexts[i], INSTALLPROPERTY_INSTALLLOCATION, &val[0], &len);
    }
    if (st == ERROR_SUCCESS && len > 0) {
      val.resize(len);
      return val;
    }
  }
  return L"";
}

void log_msi(MSIHANDLE hInstall, const std::wstring &text)
{
  PMSIHANDLE rec = MsiCreateRecord(1);
  if (!rec) {
    return;
  }
  MsiRecordSetStringW(rec, 0, L"AngeloSetup: [1]");
  MsiRecordSetStringW(rec, 1, text.c_str());
  MsiProcessMessage(hInstall, INSTALLMESSAGE_INFO, rec);
}

int show_msi_prompt(MSIHANDLE hInstall, const std::wstring &text, UINT flags)
{
  PMSIHANDLE rec = MsiCreateRecord(1);
  if (!rec) {
    return -1;
  }
  MsiRecordSetStringW(rec, 0, L"[1]");
  MsiRecordSetStringW(rec, 1, text.c_str());
  return MsiProcessMessage(hInstall, static_cast<INSTALLMESSAGE>(INSTALLMESSAGE_USER | flags), rec);
}

std::wstring join_path(const std::wstring &base, const wchar_t *rel)
{
  if (base.empty()) {
    return rel;
  }
  if (base.back() == L'\\' || base.back() == L'/') {
    return base + rel;
  }
  return base + L"\\" + rel;
}

bool dir_has_access(const std::wstring &dir, DWORD access, DWORD *err_out = nullptr)
{
  HANDLE h = CreateFileW(dir.c_str(),
                         access,
                         FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                         nullptr,
                         OPEN_EXISTING,
                         FILE_FLAG_BACKUP_SEMANTICS,
                         nullptr);
  if (h == INVALID_HANDLE_VALUE) {
    if (err_out) {
      *err_out = GetLastError();
    }
    return false;
  }
  CloseHandle(h);
  return true;
}

std::vector<RootTarget> collect_roots(MSIHANDLE hInstall,
                                      bool per_machine,
                                      bool installed,
                                      std::vector<std::wstring> &root_errors)
{
  std::vector<RootTarget> targets;
  std::map<FileId, size_t> seen_ids;
  std::map<std::wstring, size_t> seen_paths;

  auto add_target = [&](std::wstring cand, bool is_dest, bool is_old) {
    cand = trim_root(cand);
    if (cand.empty()) {
      return;
    }
    DWORD attr_err = 0;
    const PathPresence state = probe_path_attr(cand, &attr_err);
    if (state == PathPresence::Absent) {
      return;
    }
    if (state != PathPresence::Directory) {
      const std::wstring detail = (state == PathPresence::File)
                                      ? L" (not a directory)"
                                      : L" (access error " + std::to_wstring(attr_err) + L")";
      log_msi(hInstall, L"Failed to inspect installation root " + cand + detail);
      // Structural collision (regular file at root) blocks both per-user and per-machine installs;
      // caller-token access errors only gate per-user installs before elevation.
      if (state == PathPresence::File || !per_machine) {
        root_errors.push_back(cand + detail);
      }
      return;
    }
    FileId fid;
    if (get_file_id(cand, fid)) {
      auto it = seen_ids.find(fid);
      if (it != seen_ids.end()) {
        targets[it->second].is_dest |= is_dest;
        targets[it->second].is_old |= is_old;
        return;
      }
      seen_ids[fid] = targets.size();
    }
    else {
      const std::wstring lower = to_lower(cand);
      auto it = seen_paths.find(lower);
      if (it != seen_paths.end()) {
        targets[it->second].is_dest |= is_dest;
        targets[it->second].is_old |= is_old;
        return;
      }
      seen_paths[lower] = targets.size();
    }
    targets.push_back(RootTarget{cand, is_dest, is_old});
  };

  const std::wstring upgrade = get_msi_property(hInstall, L"WIX_UPGRADE_DETECTED");
  size_t pos = 0;
  while (pos < upgrade.size()) {
    size_t semi = upgrade.find(L';', pos);
    std::wstring token = upgrade.substr(pos, semi == std::wstring::npos ? std::wstring::npos : semi - pos);
    if (is_braced_guid(token)) {
      std::wstring loc = get_product_install_location(token, per_machine);
      if (!loc.empty()) {
        add_target(loc, false, true);
      }
    }
    if (semi == std::wstring::npos) {
      break;
    }
    pos = semi + 1;
  }
  if (installed) {
    const std::wstring code = get_msi_property(hInstall, L"ProductCode");
    if (is_braced_guid(code)) {
      std::wstring loc = get_product_install_location(code, per_machine);
      if (!loc.empty()) {
        add_target(loc, false, true);
      }
    }
  }
  const std::wstring install_root = get_msi_property(hInstall, L"INSTALL_ROOT");
  if (!install_root.empty()) {
    add_target(install_root, true, false);
  }
  return targets;
}

void scan_rm_files(MSIHANDLE hInstall, const std::vector<std::wstring> &files, LockReport &report)
{
  if (files.empty()) {
    return;
  }
  RmSession session;
  const DWORD start_st = session.start();
  if (start_st != ERROR_SUCCESS) {
    log_msi(hInstall, L"RmStartSession failed with error " + std::to_wstring(start_st));
    return;
  }
  // Register every discovered file in batches so no resource is silently truncated.
  for (size_t offset = 0; offset < files.size(); offset += 64) {
    const size_t end = std::min<size_t>(files.size(), offset + 64);
    std::vector<LPCWSTR> ptrs;
    ptrs.reserve(end - offset);
    for (size_t i = offset; i < end; ++i) {
      ptrs.push_back(files[i].c_str());
    }
    const DWORD reg_st = RmRegisterResources(
        session.handle(), static_cast<UINT>(ptrs.size()), ptrs.data(), 0, nullptr, 0, nullptr);
    if (reg_st != ERROR_SUCCESS) {
      log_msi(hInstall, L"RmRegisterResources failed with error " + std::to_wstring(reg_st));
    }
  }
  UINT needed = 0;
  UINT count = 0;
  DWORD reasons = RmRebootReasonNone;
  DWORD st = RmGetList(session.handle(), &needed, &count, nullptr, &reasons);
  std::vector<RM_PROCESS_INFO> infos;
  for (int tries = 0; tries < 3 && st == ERROR_MORE_DATA && needed > 0; ++tries) {
    infos.resize(needed + 8);
    count = static_cast<UINT>(infos.size());
    st = RmGetList(session.handle(), &needed, &count, infos.data(), &reasons);
  }
  if (st != ERROR_SUCCESS) {
    log_msi(hInstall, L"RmGetList returned error " + std::to_wstring(st));
    return;
  }
  const DWORD self_pid = GetCurrentProcessId();
  for (UINT i = 0; i < count; ++i) {
    const DWORD pid = infos[i].Process.dwProcessId;
    if (pid == 0 || pid == self_pid || is_msiexec_pid(pid)) {
      continue;
    }
    std::wstring name = infos[i].strAppName;
    if (name.empty()) {
      const std::wstring img = query_process_image(pid);
      name = img.empty() ? L"Process" : basename_lower(img);
    }
    report.processes[pid] = name;
  }
}

void scan_process_identities(const std::set<FileId> &target_ids, LockReport &report)
{
  if (target_ids.empty()) {
    return;
  }
  HANDLE snap = CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0);
  if (snap == INVALID_HANDLE_VALUE) {
    return;
  }
  const DWORD self_pid = GetCurrentProcessId();
  PROCESSENTRY32W pe = {};
  pe.dwSize = sizeof(pe);
  if (Process32FirstW(snap, &pe)) {
    do {
      if (pe.th32ProcessID == 0 || pe.th32ProcessID == self_pid) {
        continue;
      }
      const std::wstring img = query_process_image(pe.th32ProcessID);
      if (img.empty()) {
        continue;
      }
      FileId fid;
      if (get_file_id(img, fid) && target_ids.count(fid) > 0) {
        report.processes[pe.th32ProcessID] = pe.szExeFile;
      }
    } while (Process32NextW(snap, &pe));
  }
  CloseHandle(snap);
}

LockReport inspect_roots(MSIHANDLE hInstall,
                         const std::vector<RootTarget> &roots,
                         bool check_dest_create,
                         bool check_delete_perms)
{
  LockReport report;
  std::vector<std::wstring> rm_files;
  std::set<FileId> exe_ids;

  static const wchar_t *kTopBins[] = {
      L"Angelo.exe",
      L"Angelo-launcher.exe",
      L"angelo-lite.exe",
      L"python3.dll",
      L"python313.dll",
      L"agent-runtime\\codex.exe",
      L"agent-runtime\\codex-code-mode-host.exe",
      L"agent-runtime\\codex-command-runner.exe",
      L"agent-runtime\\codex-windows-sandbox-setup.exe",
      L"Helpers\\angelo_dictate.exe",
  };
  static const wchar_t *kSubBins[] = {
      L"python\\bin\\python.exe",
      L"python\\bin\\python3.dll",
      L"python\\bin\\python313.dll",
  };

  for (const RootTarget &target : roots) {
    const std::wstring &root = target.path;
    const bool drive_root = is_drive_root(root);
    const bool check_write_perms = check_dest_create && target.is_dest;
    if (check_write_perms) {
      DWORD err = 0;
      if (!dir_has_access(root, FILE_ADD_FILE, &err) && err == ERROR_ACCESS_DENIED) {
        report.permission_errors.push_back(root);
      }
    }

    for (const wchar_t *rel : kTopBins) {
      std::wstring p = join_path(root, rel);
      if (is_existing_file(p)) {
        rm_files.push_back(p);
        if (to_lower(p).rfind(L".exe") == p.size() - 4) {
          FileId fid;
          if (get_file_id(p, fid)) {
            exe_ids.insert(fid);
          }
        }
      }
    }

    WIN32_FIND_DATAW fd = {};
    HANDLE find = FindFirstFileW(join_path(root, L"*").c_str(), &fd);
    if (find != INVALID_HANDLE_VALUE) {
      do {
        if ((fd.dwFileAttributes & FILE_ATTRIBUTE_DIRECTORY) == 0) {
          continue;
        }
        if (wcscmp(fd.cFileName, L".") == 0 || wcscmp(fd.cFileName, L"..") == 0) {
          continue;
        }
        // On a drive root (e.g. D:\), avoid probing unrelated OS/user folders; only check version dirs (e.g. 5.3).
        if (drive_root && !is_version_dir_name(fd.cFileName)) {
          continue;
        }
        std::wstring sub = join_path(root, fd.cFileName);
        std::wstring pak = join_path(sub, L".angelo_bytecode.pak");
        DWORD pak_attr_err = 0;
        const PathPresence pak_state = probe_path_attr(pak, &pak_attr_err);
        DWORD py_attr_err = 0;
        const PathPresence py_state = probe_path_attr(join_path(sub, L"python\\bin\\python.exe"), &py_attr_err);
        const bool has_pak = (pak_state == PathPresence::File);
        const bool pak_bad_type = (pak_state == PathPresence::Directory);
        const bool pak_err = (pak_state == PathPresence::Error);
        const bool has_py = (py_state == PathPresence::File);
        const bool py_err = (py_state == PathPresence::Error);
        if (!has_pak && !pak_bad_type && !pak_err && !has_py && !py_err) {
          continue;
        }
        if (check_write_perms) {
          DWORD err = 0;
          if (!dir_has_access(sub, FILE_ADD_FILE, &err) && err == ERROR_ACCESS_DENIED) {
            report.permission_errors.push_back(sub);
          }
        }
        if (pak_bad_type) {
          // Structural collision (directory occupying .angelo_bytecode.pak) fails both per-user and per-machine installs.
          log_msi(hInstall, L"Unexpected directory at archive path " + pak);
          report.permission_errors.push_back(pak + L" (unexpected directory at archive path)");
        }
        else if (pak_err) {
          log_msi(hInstall, L"Failed to inspect " + pak + L" (error " + std::to_wstring(pak_attr_err) + L")");
          rm_files.push_back(pak);
          if (pak_attr_err == ERROR_SHARING_VIOLATION) {
            report.locked_files.push_back(pak);
          }
          else if (check_delete_perms) {
            report.permission_errors.push_back(pak + L" (attribute error " + std::to_wstring(pak_attr_err) + L")");
          }
        }
        else if (has_pak) {
          rm_files.push_back(pak);
          // Separate lock check from permission check: opening with DELETE tests whether an existing
          // reader without FILE_SHARE_DELETE holds the archive (ERROR_SHARING_VIOLATION) and whether
          // the file or its parent directory grants deletion (DELETE or parent FILE_DELETE_CHILD).
          HANDLE fh = CreateFileW(pak.c_str(),
                                  DELETE,
                                  FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
                                  nullptr,
                                  OPEN_EXISTING,
                                  FILE_ATTRIBUTE_NORMAL,
                                  nullptr);
          if (fh == INVALID_HANDLE_VALUE) {
            const DWORD err = GetLastError();
            if (err == ERROR_SHARING_VIOLATION) {
              report.locked_files.push_back(pak);
            }
            else if (err == ERROR_ACCESS_DENIED && check_delete_perms && !dir_has_access(sub, FILE_DELETE_CHILD)) {
              const DWORD attr = GetFileAttributesW(pak.c_str());
              std::wstring msg = pak;
              if (attr != INVALID_FILE_ATTRIBUTES && (attr & FILE_ATTRIBUTE_READONLY) != 0) {
                msg += L" (read-only attribute set)";
              }
              report.permission_errors.push_back(msg);
            }
          }
          else {
            CloseHandle(fh);
          }
        }
        for (const wchar_t *rel : kSubBins) {
          std::wstring p = join_path(sub, rel);
          if (is_existing_file(p)) {
            rm_files.push_back(p);
            if (to_lower(p).rfind(L".exe") == p.size() - 4) {
              FileId fid;
              if (get_file_id(p, fid)) {
                exe_ids.insert(fid);
              }
            }
          }
        }
      } while (FindNextFileW(find, &fd));
      const DWORD next_err = GetLastError();
      FindClose(find);
      if (next_err != ERROR_NO_MORE_FILES) {
        log_msi(hInstall,
                L"Directory enumeration ended early for " + root + L" (error " + std::to_wstring(next_err) + L")");
        if (check_delete_perms) {
          report.permission_errors.push_back(root + L" (directory enumeration error " + std::to_wstring(next_err) + L")");
        }
      }
    }
    else {
      const DWORD find_err = GetLastError();
      if (find_err != ERROR_FILE_NOT_FOUND && find_err != ERROR_NO_MORE_FILES) {
        log_msi(hInstall,
                L"Directory enumeration failed for " + root + L" (error " + std::to_wstring(find_err) + L")");
        if (check_delete_perms) {
          report.permission_errors.push_back(root + L" (directory enumeration error " + std::to_wstring(find_err) + L")");
        }
      }
    }
  }

  scan_rm_files(hInstall, rm_files, report);
  scan_process_identities(exe_ids, report);
  return report;
}

std::wstring format_lock_message(const LockReport &report)
{
  std::wstring msg =
      L"Angelo Setup cannot update files because they are currently in use by:\r\n\r\n";
  size_t shown = 0;
  bool has_python = false;
  for (const auto &kv : report.processes) {
    if (to_lower(kv.second).find(L"python") != std::wstring::npos) {
      has_python = true;
    }
    if (shown < 6) {
      msg += L"  - " + kv.second + L" (PID " + std::to_wstring(kv.first) + L")\r\n";
    }
    ++shown;
  }
  if (shown > 6) {
    msg += L"  - and " + std::to_wstring(shown - 6) + L" more process(es)\r\n";
  }
  if (report.processes.empty()) {
    for (size_t i = 0; i < report.locked_files.size() && i < 4; ++i) {
      msg += L"  - Locked file: " + report.locked_files[i] + L"\r\n";
    }
  }
  msg += L"\r\n";
  if (has_python) {
    msg +=
        L"If an AI coding tool (Claude, Cursor, Codex, Antigravity) is connected to Angelo MCP "
        L"or an Angelo background daemon is running, close or disconnect it first.\r\n\r\n";
  }
  msg += L"Close these applications and click Retry, or click Cancel to exit without changing Angelo.";
  return msg;
}

std::wstring format_permission_message(const LockReport &report)
{
  std::wstring msg =
      L"Angelo Setup does not have permission to modify the existing installation:\r\n\r\n";
  for (size_t i = 0; i < report.permission_errors.size() && i < 4; ++i) {
    msg += L"  - " + report.permission_errors[i] + L"\r\n";
  }
  msg +=
      L"\r\nCheck folder permissions or read-only attributes, run Setup as administrator, "
      L"or choose a folder owned by your account.";
  return msg;
}

LockReport run_preflight_pass(MSIHANDLE hInstall,
                              bool per_machine,
                              bool installed,
                              bool check_dest_create,
                              bool check_delete_perms)
{
  std::vector<std::wstring> root_errors;
  const std::vector<RootTarget> roots = collect_roots(hInstall, per_machine, installed, root_errors);
  const std::wstring install_root = trim_root(get_msi_property(hInstall, L"INSTALL_ROOT"));
  std::wstring absent_parent_denied;
  if (root_errors.empty() && check_dest_create && !install_root.empty()
      && probe_path_attr(install_root) == PathPresence::Absent) {
    std::wstring cur = install_root;
    while (!cur.empty()) {
      const size_t sep = cur.find_last_of(L"\\/");
      if (sep == std::wstring::npos) {
        break;
      }
      cur = (sep <= 2 && cur.size() >= 2 && cur[1] == L':') ? cur.substr(0, sep + 1) : cur.substr(0, sep);
      if (is_existing_dir(cur)) {
        DWORD err = 0;
        if (!dir_has_access(cur, FILE_ADD_SUBDIRECTORY, &err) && err == ERROR_ACCESS_DENIED) {
          absent_parent_denied = cur;
        }
        break;
      }
      if (is_drive_root(cur)) {
        break;
      }
    }
  }
  if (!root_errors.empty() || !absent_parent_denied.empty()) {
    LockReport perm_report;
    perm_report.permission_errors = root_errors;
    if (!absent_parent_denied.empty()) {
      perm_report.permission_errors.push_back(absent_parent_denied);
    }
    return perm_report;
  }
  if (roots.empty()) {
    return LockReport{};
  }
  return inspect_roots(hInstall, roots, check_dest_create, check_delete_perms);
}

}  // namespace

extern "C" UINT __stdcall CheckAngeloLocks(MSIHANDLE hInstall)
{
  const bool per_machine = (get_msi_property(hInstall, L"ALLUSERS") == L"1");
  const bool installed = !get_msi_property(hInstall, L"Installed").empty();
  // For per-machine installs, an immediate action before elevation may not hold admin rights that
  // the installer service obtains during deferred execution, so skip caller-token ACL vetoes there.
  // Never rely on REMOVE=ALL before InstallValidate (feature-driven removals set it during
  // InstallValidate): only require destination create permissions on fresh installs / major upgrades
  // (!installed), and only on INSTALL_ROOT (never on a previous root being relocated away from).
  const bool check_dest_create = !per_machine && !installed;
  const bool check_delete_perms = !per_machine;

  const std::wstring ui_str = get_msi_property(hInstall, L"UILevel");
  const int ui_level = ui_str.empty() ? 5 : std::wcstol(ui_str.c_str(), nullptr, 10);

  bool first_pass = true;
  for (;;) {
    // Re-collect roots and recheck destination eligibility on every pass (including IDRETRY) so
    // an initially absent relocation target that becomes a collision or denied path is never missed.
    LockReport report = run_preflight_pass(hInstall, per_machine, installed, check_dest_create, check_delete_perms);
    if (!report.has_permissions() && !report.has_locks()) {
      return ERROR_SUCCESS;
    }

    // Brief grace poll on the first pass so helpers that are already shutting down exit quietly.
    if (first_pass && !report.has_permissions() && report.has_locks()) {
      first_pass = false;
      for (int attempt = 0; attempt < 10; ++attempt) {
        Sleep(250);
        report = run_preflight_pass(hInstall, per_machine, installed, check_dest_create, check_delete_perms);
        if (!report.has_locks() || report.has_permissions()) {
          break;
        }
      }
      if (!report.has_permissions() && !report.has_locks()) {
        return ERROR_SUCCESS;
      }
    }
    first_pass = false;

    if (report.has_permissions()) {
      const std::wstring msg = format_permission_message(report);
      log_msi(hInstall, msg);
      if (ui_level >= 3) {
        show_msi_prompt(hInstall, msg, MB_OK | MB_ICONERROR);
      }
      return ERROR_INSTALL_FAILURE;
    }

    const std::wstring msg = format_lock_message(report);
    log_msi(hInstall, msg);
    if (ui_level <= 2) {
      return ERROR_INSTALL_FAILURE;
    }
    const int choice = show_msi_prompt(hInstall, msg, MB_RETRYCANCEL | MB_ICONWARNING);
    if (choice == IDRETRY) {
      continue;
    }
    if (choice == IDCANCEL) {
      return ERROR_INSTALL_USEREXIT;
    }
    // 0 / -1 / suppressed modal UI (e.g. legacy /qb!-): fail cleanly rather than reporting user cancel.
    log_msi(hInstall, L"Interactive Retry/Cancel prompt unavailable (rc=" + std::to_wstring(choice) + L")");
    return ERROR_INSTALL_FAILURE;
  }
}
