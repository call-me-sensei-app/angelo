# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Put a file's modification time back exactly (its access time set alongside), through a descriptor or a path.

The capture tests change a file's bytes and then restore its times, to prove the change witness still sees the change.
That proof holds only when the restored modification time equals the old one to the file system's own precision: a
restore that lands a few hundred nanoseconds off leaves a stamp the witness can tell apart, so the test passes without
testing the content check (or fails for a reason the product never had).

POSIX restores through ``os.utime(fd, ...)``, and through ``futimens`` when that falls short: Blender's bundled CPython
on macOS sets times at microsecond precision (measured for a path on the 2.2.0 candidate; a descriptor takes the same
build's ``futimes`` route unless it was built with ``futimens``). Windows' ``os.utime`` takes no descriptor, so there
the times go through the descriptor's handle with ``SetFileTime`` (100 ns, NTFS's own step). Every route is checked
afterwards: the modification time is exact or the call raises, instead of letting a test run on a different stamp. The
access time is set by the same call but not checked (no caller compares it, and a volume may keep it coarser).

``set_path_times`` does the same for a path (a rename's replacement, a folder). A test that puts back a stamp it read
goes through one of the two, never a bare ``os.utime`` (test_native_file_times_exact scans for that).
"""

import os

_EPOCH_AS_FILETIME = 116444736000000000  # 1970-01-01 in 100-nanosecond steps since 1601-01-01.


def set_times(fd, ns):
    """Give the open file ``fd`` these ``(atime_ns, mtime_ns)``; raises ``OSError`` if its modification time cannot
    be made exactly ``mtime_ns``."""
    atime_ns, mtime_ns = (int(value) for value in ns)
    if os.name == "nt":
        _set_file_time(fd, atime_ns, mtime_ns)
    else:
        os.utime(fd, ns=(atime_ns, mtime_ns))
        if os.fstat(fd).st_mtime_ns != mtime_ns:
            _futimens(fd, atime_ns, mtime_ns)
    _check(mtime_ns, os.fstat(fd).st_mtime_ns)


def set_path_times(path, ns):
    """``set_times`` for a path (followed if it is a link, as ``os.utime`` does): Windows' ``os.utime`` takes a path
    at 100 ns; POSIX falls back to ``futimens`` on a read-only descriptor of it, which also opens a folder."""
    atime_ns, mtime_ns = (int(value) for value in ns)
    os.utime(path, ns=(atime_ns, mtime_ns))
    if os.name != "nt" and os.stat(path).st_mtime_ns != mtime_ns:
        fd = os.open(path, os.O_RDONLY)
        try:
            _futimens(fd, atime_ns, mtime_ns)
        finally:
            os.close(fd)
    _check(mtime_ns, os.stat(path).st_mtime_ns)


def _check(wanted, got):
    if got != wanted:
        raise OSError("the modification time was set to %d ns, the file has %d ns" % (wanted, got))


def _futimens(fd, atime_ns, mtime_ns):
    """POSIX ``futimens``: nanoseconds, whatever the Python build's ``os.utime`` uses."""
    import ctypes

    class Timespec(ctypes.Structure):
        _fields_ = [("tv_sec", ctypes.c_long), ("tv_nsec", ctypes.c_long)]
    libc = ctypes.CDLL(None, use_errno=True)
    times = (Timespec * 2)(Timespec(*divmod(atime_ns, 10 ** 9)), Timespec(*divmod(mtime_ns, 10 ** 9)))
    if libc.futimens(fd, times) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def _set_file_time(fd, atime_ns, mtime_ns):
    """Windows ``SetFileTime`` through the descriptor's handle."""
    import ctypes
    import msvcrt
    from ctypes import wintypes

    def filetime(value):
        ticks = value // 100 + _EPOCH_AS_FILETIME
        return wintypes.FILETIME(ticks & 0xFFFFFFFF, ticks >> 32)

    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.SetFileTime.argtypes = (wintypes.HANDLE, ctypes.POINTER(wintypes.FILETIME),
                                     ctypes.POINTER(wintypes.FILETIME), ctypes.POINTER(wintypes.FILETIME))
    kernel32.SetFileTime.restype = wintypes.BOOL
    access, modified = filetime(atime_ns), filetime(mtime_ns)
    if not kernel32.SetFileTime(msvcrt.get_osfhandle(fd), None, ctypes.byref(access), ctypes.byref(modified)):
        raise ctypes.WinError(ctypes.get_last_error())
