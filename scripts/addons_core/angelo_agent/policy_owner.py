# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Who owns a policy file, and reading one without trusting it (policy_sources; Codex review of 053c0c7c35a, MUST 6, 9
and SHOULD 2).

``owner`` says "user" (the person Angelo runs as), "other" (anyone else: root, Administrators, another account) or None
(Angelo can't tell). On POSIX it is the file's own ``lstat`` owner; on Windows its owner SID against the process
token's user (``GetNamedSecurityInfoW``, ``TokenUser``). A link or reparse point is never followed for this: whoever
made the link decides nothing about the file it names. ``read`` opens a regular file only (a FIFO or device would
stall the check), non-blocking, and reads at most ``LIMIT`` bytes. Standard library only; no bpy.
"""

import os
import stat

LIMIT = 4 << 20   # A policy document is small; anything larger is not read (and refuses as unreadable).


class NotRegular(OSError):
    """A path that is there but isn't a regular file."""


class TooLarge(OSError):
    """A file larger than ``LIMIT``."""


def read(path):
    """The bytes of the regular file ``path`` (``FileNotFoundError`` when absent; ``NotRegular``/``TooLarge``/OSError
    otherwise)."""
    flags = os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0) | getattr(os, "O_NOCTTY", 0)
    descriptor = os.open(path, flags)
    try:
        info = os.fstat(descriptor)
        if not stat.S_ISREG(info.st_mode):
            raise NotRegular(path)
        if info.st_size > LIMIT:
            raise TooLarge(path)
        chunks, total = [], 0
        while True:
            chunk = os.read(descriptor, 1 << 16)
            if not chunk:
                break
            total += len(chunk)
            if total > LIMIT:
                raise TooLarge(path)
            chunks.append(chunk)
        return b"".join(chunks)
    finally:
        os.close(descriptor)


def linked(path):
    """Whether ``path`` itself is a link or (Windows) a reparse point; None when it can't be examined."""
    try:
        info = os.lstat(path)
    except OSError:
        return None
    if stat.S_ISLNK(info.st_mode):
        return True
    attributes = getattr(info, "st_file_attributes", 0)
    return bool(attributes & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0x400))


def owner(path, platform=None):
    """"user", "other" or None for ``path`` itself (never what a link names), by the OS Angelo runs on."""
    if os.name == "nt":
        return _windows_owner(path)
    try:
        info = os.lstat(path)
    except OSError:
        return None
    return "user" if info.st_uid == os.getuid() else "other"


def _windows_owner(path):
    try:
        import ctypes
        from ctypes import wintypes
        advapi, kernel = ctypes.WinDLL("advapi32", use_last_error=True), ctypes.WinDLL("kernel32", use_last_error=True)
        advapi.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                                                 ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                                 ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                                 ctypes.POINTER(ctypes.c_void_p)]
        advapi.GetNamedSecurityInfoW.restype = wintypes.DWORD
        advapi.EqualSid.argtypes, advapi.EqualSid.restype = [ctypes.c_void_p, ctypes.c_void_p], wintypes.BOOL
        advapi.OpenProcessToken.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE)]
        advapi.GetTokenInformation.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                               ctypes.POINTER(wintypes.DWORD)]
        kernel.GetCurrentProcess.restype = wintypes.HANDLE
        kernel.LocalFree.argtypes = [ctypes.c_void_p]
        sid, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
        # SE_FILE_OBJECT = 1, OWNER_SECURITY_INFORMATION = 1 (a reparse point's own descriptor: it is opened as named).
        if advapi.GetNamedSecurityInfoW(str(path), 1, 1, ctypes.byref(sid), None, None, None,
                                        ctypes.byref(descriptor)) != 0:
            return None
        token = wintypes.HANDLE()
        try:
            if not advapi.OpenProcessToken(kernel.GetCurrentProcess(), 0x0008, ctypes.byref(token)):   # TOKEN_QUERY
                return None
            size = wintypes.DWORD()
            advapi.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))   # TokenUser
            buffer = ctypes.create_string_buffer(size.value or 256)
            if not advapi.GetTokenInformation(token, 1, buffer, len(buffer), ctypes.byref(size)):
                return None
            user = ctypes.cast(buffer, ctypes.POINTER(ctypes.c_void_p))[0]   # TOKEN_USER.User.Sid
            return "user" if advapi.EqualSid(sid, user) else "other"
        finally:
            if token:
                kernel.CloseHandle(token)
            kernel.LocalFree(descriptor)
    except (OSError, AttributeError, ValueError, TypeError):
        return None


def personal(path, folder, home, platform=None):
    """Whether ``path`` (a file directly in ``folder``) is positively the person's: neither it nor ``folder`` is a link
    or reparse point, both are owned by the person, and ``folder`` resolves (strictly) inside ``home``."""
    try:
        if linked(path) is not False or linked(folder) is not False:
            return False
        if owner(path, platform) != "user" or owner(folder, platform) != "user":
            return False
        real, real_home = os.path.realpath(folder, strict=True), os.path.realpath(home, strict=True)
        return os.path.commonpath([os.path.normcase(real), os.path.normcase(real_home)]) == os.path.normcase(real_home)
    except (OSError, ValueError):
        return False
