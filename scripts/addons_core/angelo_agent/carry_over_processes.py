# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Is another Angelo open? Two questions, two lists (break-it delta2 S3):

* **Folder safety** (``version_carry_over``: may a first launch move the earlier version's state folder?): every
  Angelo of this user, in any Windows session (an ``Angelo.exe -b`` started over SSH, a scheduled task), counts.
  ``others_running`` reads every process (Toolhelp on Windows; this user's from the kernel elsewhere,
  ``process_identity``) and counts one whose image is an Angelo install's and whose user is this one or can't be
  read (it fails closed).
* **The desktop** (``headless_window``: may a hidden-window session start for the person at this desktop?): this
  user's processes in this Windows session (``this_session_pids``, ``WTSEnumerateProcessesExW`` asked for this
  session only, which a standard account may read), never another account's or another session's.

On Windows a process counts only when its image is an Angelo install's, never by its file name alone. A list that
cannot be read is said as such by the caller (the hidden start's ``process_list_unreadable``; carry-over then does not
move), never as an Angelo that isn't there.

Standard library only (``bpy`` only for this executable's path).
"""

import os
import re
import sys


def process_table(platform=None):
    """``[(pid, parent pid, executable name)]``: every process on Windows (Toolhelp), this user's elsewhere. Raises
    ``OSError`` when the list cannot be read, or reads as empty (a list without this process is never a real one)."""
    platform = sys.platform if platform is None else platform
    if platform == "win32":
        rows = windows_table()
    else:   # This user's processes: another account's Angelo can't touch this account's folders.
        from . import process_identity
        rows = process_identity.user_processes(platform)
    if not rows:
        raise OSError("The process list read as empty")
    return rows


def windows_table():
    import ctypes
    from ctypes import wintypes

    class Entry(ctypes.Structure):
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
    snapshot = kernel32.CreateToolhelp32Snapshot(0x00000002, 0)   # TH32CS_SNAPPROCESS
    if not snapshot or snapshot == wintypes.HANDLE(-1).value:
        raise OSError("No process snapshot")
    rows = []
    try:
        entry = Entry()
        entry.dwSize = ctypes.sizeof(Entry)
        more = kernel32.Process32FirstW(snapshot, ctypes.byref(entry))
        while more:
            rows.append((entry.th32ProcessID, entry.th32ParentProcessID, entry.szExeFile))
            more = kernel32.Process32NextW(snapshot, ctypes.byref(entry))
    finally:
        kernel32.CloseHandle(snapshot)
    return rows


def _api():
    import ctypes
    from ctypes import wintypes
    advapi, kernel32 = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
    advapi.EqualSid.argtypes = (ctypes.c_void_p, ctypes.c_void_p)
    advapi.OpenProcessToken.argtypes = (wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE))
    advapi.GetTokenInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                           ctypes.POINTER(wintypes.DWORD))
    kernel32.GetCurrentProcess.restype = kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    return ctypes, wintypes, advapi, kernel32


def _token_user(api, process):
    """The user SID of ``process``'s token, in a buffer the caller keeps while it compares; None when unreadable."""
    ctypes, wintypes, advapi, kernel32 = api
    token = wintypes.HANDLE()
    if not advapi.OpenProcessToken(process, 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
        return None
    try:
        needed = wintypes.DWORD()
        advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(needed))   # TokenUser
        buffer = ctypes.create_string_buffer(max(needed.value, 1))
        if not advapi.GetTokenInformation(token, 1, buffer, needed, ctypes.byref(needed)):
            return None
        return buffer
    finally:
        kernel32.CloseHandle(token)


def _sid(api, buffer):
    return api[0].cast(buffer, api[0].POINTER(api[0].c_void_p))[0]   # TOKEN_USER.User.Sid


def this_session_pids():
    """The pids of this user's processes in this Windows session, read without opening any of them (Windows).
    Raises ``OSError`` when the list can't be read."""
    api = _api()
    ctypes, wintypes, advapi, kernel32 = api

    class Info(ctypes.Structure):   # WTS_PROCESS_INFO_EXW (level 1)
        _fields_ = [("SessionId", wintypes.DWORD), ("ProcessId", wintypes.DWORD), ("pProcessName", wintypes.LPWSTR),
                    ("pUserSid", ctypes.c_void_p), ("NumberOfThreads", wintypes.DWORD),
                    ("HandleCount", wintypes.DWORD), ("PagefileUsage", wintypes.DWORD),
                    ("PeakPagefileUsage", wintypes.DWORD), ("WorkingSetSize", wintypes.DWORD),
                    ("PeakWorkingSetSize", wintypes.DWORD), ("UserTime", ctypes.c_longlong),
                    ("KernelTime", ctypes.c_longlong)]
    wts = ctypes.WinDLL("wtsapi32", use_last_error=True)
    wts.WTSEnumerateProcessesExW.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD), wintypes.DWORD,
                                             ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(wintypes.DWORD))
    wts.WTSFreeMemoryExW.argtypes = (ctypes.c_int, ctypes.c_void_p, wintypes.ULONG)
    session = wintypes.DWORD()
    if not kernel32.ProcessIdToSessionId(os.getpid(), ctypes.byref(session)):
        raise OSError("This process's session can't be read")
    own = _token_user(api, kernel32.GetCurrentProcess())
    if own is None:
        raise OSError("This process's user can't be read")
    level, info, count = wintypes.DWORD(1), ctypes.c_void_p(), wintypes.DWORD()
    if not wts.WTSEnumerateProcessesExW(None, ctypes.byref(level), session.value, ctypes.byref(info),
                                        ctypes.byref(count)):   # This session only: a standard account may read it.
        raise OSError(ctypes.get_last_error(), "This session's process list can't be read")
    try:
        entries = ctypes.cast(info, ctypes.POINTER(Info))
        return {entries[i].ProcessId for i in range(count.value) if entries[i].SessionId == session.value
                and entries[i].pUserSid and advapi.EqualSid(entries[i].pUserSid, _sid(api, own))}
    finally:
        wts.WTSFreeMemoryExW(1, info, count.value)   # WTSTypeProcessInfoLevel1


def same_user(pid):
    """Windows: whether ``pid`` runs as this user (any session); None when it can't be read."""
    api = _api()
    _ctypes, _wintypes, advapi, kernel32 = api
    handle = kernel32.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return None
    try:
        theirs, own = _token_user(api, handle), _token_user(api, kernel32.GetCurrentProcess())
        if theirs is None or own is None:
            return None
        return bool(advapi.EqualSid(_sid(api, theirs), _sid(api, own)))
    finally:
        kernel32.CloseHandle(handle)


def users_angelo(pid):
    """Folder safety (Windows): an Angelo install's image whose user is this one or can't be read (fails closed)."""
    return angelo_image(pid) and same_user(pid) is not False


def angelo_image(pid):
    """Windows: whether ``pid``'s image is an Angelo install's (``<install>/Angelo.exe`` beside a version folder with
    ``scripts/modules/angelo_identity.json``). An image that can't be read counts (fails closed)."""
    from . import process_identity
    image = process_identity._windows_executable(pid)   # "" when it can't be read.
    return True if not image else angelo_install(image, unreadable=True)


def angelo_install(image, unreadable=False):
    """Whether the executable ``image`` sits in an Angelo install (a version folder beside it with
    ``scripts/modules/angelo_identity.json``); ``unreadable`` is the answer when its folder can't be listed."""
    install = os.path.dirname(image)
    try:
        return any(os.path.isfile(os.path.join(install, entry, "scripts", "modules", "angelo_identity.json"))
                   for entry in os.listdir(install) if re.fullmatch(r"\d+\.\d+", entry))
    except OSError:
        return unreadable


def others_of(rows, executable, own_pid, is_angelo=None):
    """Whether ``rows`` hold a process of ``executable`` that is neither this process nor one it started (Cycles
    lists GPUs with a child of this same binary; workers are children too). ``is_angelo(pid)``: whether a process of
    that name really is Angelo (Windows: its image's install)."""
    own = re.split(r"[\\/]", executable)[-1].lower()
    stem = own[:-4] if own.endswith(".exe") else own
    parents = {pid: parent for pid, parent, _name in rows}

    def ours(pid):
        seen = set()
        while pid not in seen and pid in parents:
            if pid == own_pid:
                return True
            seen.add(pid)
            pid = parents[pid]
        return pid == own_pid
    # macOS ``ps`` may shorten a name; Windows names the file with ".exe".
    return any(name.lower() in {own, stem, stem + ".exe"} and not ours(pid) and (is_angelo is None or is_angelo(pid))
               for pid, _parent, name in rows)


def others_running():
    """Whether another Angelo runs now; a list that cannot be read counts as one."""
    try:
        import bpy
        return others_of(process_table(), bpy.app.binary_path, os.getpid(),
                         users_angelo if sys.platform == "win32" else None)   # Any session (folder safety).
    except (ImportError, AttributeError, OSError):
        return True
