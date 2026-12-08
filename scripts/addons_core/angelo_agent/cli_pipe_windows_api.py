# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Win32 constants, structures and prototypes for the local CLI's named pipe (``cli_pipe_windows``), through
``ctypes`` alone. Importable on every platform; only Windows loads the libraries (``_api``, once)."""

import ctypes

PIPE_PREFIX = "\\\\.\\pipe\\angelo-cli-"
GENERIC_READ, GENERIC_WRITE = 0x80000000, 0x40000000
PIPE_ACCESS_DUPLEX, FILE_FLAG_OVERLAPPED, FILE_FLAG_FIRST_PIPE_INSTANCE = 0x3, 0x40000000, 0x00080000
PIPE_TYPE_BYTE = PIPE_READMODE_BYTE = PIPE_WAIT = 0x0
PIPE_REJECT_REMOTE_CLIENTS = 0x8
OPEN_EXISTING = 3
SECURITY_SQOS_PRESENT, SECURITY_IDENTIFICATION = 0x00100000, 0x00010000
PROCESS_QUERY_LIMITED_INFORMATION, TOKEN_QUERY, TOKEN_USER = 0x1000, 0x0008, 1
WAIT_OBJECT_0, WAIT_TIMEOUT, INFINITE = 0x0, 0x102, 0xFFFFFFFF
ERROR_FILE_NOT_FOUND, ERROR_ACCESS_DENIED, ERROR_BROKEN_PIPE, ERROR_PIPE_BUSY = 2, 5, 109, 231
ERROR_NO_DATA, ERROR_PIPE_NOT_CONNECTED, ERROR_PIPE_CONNECTED = 232, 233, 535
ERROR_OPERATION_ABORTED, ERROR_IO_PENDING = 995, 997
SDDL_REVISION_1 = 1
PREAMBLE = b"\x01"   # The client's first byte, so the server can impersonate it before sending anything.
SE_KERNEL_OBJECT, OWNER_SECURITY_INFORMATION, LABEL_SECURITY_INFORMATION = 6, 0x00000001, 0x00000010
MEDIUM_INTEGRITY, HIGH_INTEGRITY = 0x2000, 0x3000
TOKEN_INTEGRITY_LEVEL = 25
BUFFER = 65536
INVALID_HANDLE = ctypes.c_void_p(-1).value
_CLOSED_READ = {ERROR_BROKEN_PIPE, ERROR_PIPE_NOT_CONNECTED, ERROR_NO_DATA}


class OVERLAPPED(ctypes.Structure):
    _fields_ = [("Internal", ctypes.c_void_p), ("InternalHigh", ctypes.c_void_p), ("Offset", ctypes.c_uint32),
                ("OffsetHigh", ctypes.c_uint32), ("hEvent", ctypes.c_void_p)]


class SECURITY_ATTRIBUTES(ctypes.Structure):
    _fields_ = [("nLength", ctypes.c_uint32), ("lpSecurityDescriptor", ctypes.c_void_p), ("bInheritHandle", ctypes.c_int)]


_cached = None


def _api():
    """kernel32 and advapi32 with their prototypes (loaded once)."""
    global _cached
    if _cached is not None:
        return _cached
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    H, D, B, P = wintypes.HANDLE, wintypes.DWORD, wintypes.BOOL, ctypes.c_void_p
    prototypes = {
        (kernel32, "CreateNamedPipeW"): (H, (wintypes.LPCWSTR, D, D, D, D, D, D, P)),
        (kernel32, "CreateFileW"): (H, (wintypes.LPCWSTR, D, D, P, D, D, H)),
        (kernel32, "ConnectNamedPipe"): (B, (H, P)),
        (kernel32, "ReadFile"): (B, (H, P, D, P, P)),
        (kernel32, "WriteFile"): (B, (H, P, D, P, P)),
        (kernel32, "GetOverlappedResult"): (B, (H, P, ctypes.POINTER(D), B)),
        (kernel32, "CancelIoEx"): (B, (H, P)),
        (kernel32, "CreateEventW"): (H, (P, B, B, wintypes.LPCWSTR)),
        (kernel32, "WaitForSingleObject"): (D, (H, D)),
        (kernel32, "CloseHandle"): (B, (H,)),
        (kernel32, "WaitNamedPipeW"): (B, (wintypes.LPCWSTR, D)),
        (kernel32, "GetNamedPipeClientProcessId"): (B, (H, ctypes.POINTER(wintypes.ULONG))),
        (kernel32, "GetNamedPipeServerProcessId"): (B, (H, ctypes.POINTER(wintypes.ULONG))),
        (kernel32, "OpenProcess"): (H, (D, B, D)),
        (kernel32, "GetCurrentThread"): (H, ()),
        (kernel32, "GetCurrentProcess"): (H, ()),
        (kernel32, "LocalFree"): (P, (P,)),
        (advapi32, "ImpersonateNamedPipeClient"): (B, (H,)),
        (advapi32, "RevertToSelf"): (B, ()),
        (advapi32, "OpenThreadToken"): (B, (H, D, B, ctypes.POINTER(H))),
        (advapi32, "OpenProcessToken"): (B, (H, D, ctypes.POINTER(H))),
        (advapi32, "GetTokenInformation"): (B, (H, ctypes.c_int, P, D, ctypes.POINTER(D))),
        (advapi32, "ConvertSidToStringSidW"): (B, (P, ctypes.POINTER(wintypes.LPWSTR))),
        (advapi32, "GetSecurityInfo"): (D, (H, ctypes.c_int, D, ctypes.POINTER(P), P, P, P, ctypes.POINTER(P))),
        (advapi32, "ConvertStringSecurityDescriptorToSecurityDescriptorW"): (B, (wintypes.LPCWSTR, D,
                                                                                 ctypes.POINTER(P), P)),
    }
    for (library, name), (restype, argtypes) in prototypes.items():
        function = getattr(library, name)
        function.restype, function.argtypes = restype, argtypes
    _cached = (kernel32, advapi32, wintypes)
    return _cached


def _error(what, code=None):
    code = ctypes.get_last_error() if code is None else code
    return OSError(code, "%s failed (Windows error %d)" % (what, code))


def _valid(handle):
    return handle not in (None, 0, INVALID_HANDLE)


_integrity = []


def process_integrity():
    """This process token's mandatory integrity level (its label SID's last sub-authority: 0x2000 medium, 0x3000
    high), read once: a process's own token keeps its level for its life. Raises ``OSError``."""
    if not _integrity:
        _integrity.append(_read_integrity())
    return _integrity[0]


def _read_integrity():
    kernel32, advapi32, wintypes = _api()
    token = wintypes.HANDLE()
    if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), TOKEN_QUERY, ctypes.byref(token)):
        raise _error("OpenProcessToken")
    try:
        size = wintypes.DWORD()
        advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, None, 0, ctypes.byref(size))
        buffer = ctypes.create_string_buffer(max(size.value, 1))
        if not advapi32.GetTokenInformation(token, TOKEN_INTEGRITY_LEVEL, buffer, size, ctypes.byref(size)):
            raise _error("GetTokenInformation")
        sid = ctypes.c_void_p.from_buffer(buffer).value   # TOKEN_MANDATORY_LABEL.Label.Sid
        count = ctypes.c_ubyte.from_address(sid + 1).value   # SID: revision, sub-authority count, authority (6)...
        return ctypes.c_uint32.from_address(sid + 8 + 4 * (count - 1)).value
    finally:
        kernel32.CloseHandle(token)


def pipe_integrity(handle):
    """The mandatory integrity level of the pipe behind ``handle``: its label ACE's level, or medium when it carries
    none (Windows' default). Raises ``OSError``."""
    kernel32, advapi32, _wintypes = _api()
    sacl, descriptor = ctypes.c_void_p(), ctypes.c_void_p()
    status = advapi32.GetSecurityInfo(handle, SE_KERNEL_OBJECT, LABEL_SECURITY_INFORMATION, None, None, None,
                                      ctypes.byref(sacl), ctypes.byref(descriptor))
    if status:
        raise _error("GetSecurityInfo", status)
    try:
        if not sacl.value:
            return MEDIUM_INTEGRITY
        count, offset = ctypes.c_uint16.from_address(sacl.value + 4).value, 8   # ACL header, then its ACEs.
        for _ in range(count):
            kind = ctypes.c_uint8.from_address(sacl.value + offset).value
            size = ctypes.c_uint16.from_address(sacl.value + offset + 2).value
            if kind == 0x11:   # SYSTEM_MANDATORY_LABEL_ACE: header, mask, then the label SID.
                sid = sacl.value + offset + 8
                subs = ctypes.c_ubyte.from_address(sid + 1).value
                return ctypes.c_uint32.from_address(sid + 8 + 4 * (subs - 1)).value
            offset += size
        return MEDIUM_INTEGRITY
    finally:
        kernel32.LocalFree(descriptor)
