# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Release files take their published names only after their checks pass.

A file a release publishes is written and checked under a temporary name beside it (``.NAME.partial-PID``) and renamed
in the same folder (atomic on POSIX and NTFS) once the checks pass; any error removes the temporary copy, and a run
first removes copies a killed run left behind. 2026-11-28 audit of #261: the source archive sat at its final name
while its private-folder check failed.
"""

import contextlib
import os
from pathlib import Path


def alive(pid):
    """Whether a process with this id runs now (a temporary copy it is still writing is never swept). On Windows
    ``os.kill(pid, 0)`` is no probe (signal 0 is CTRL_C_EVENT, sent to a process group), so it asks OpenProcess."""
    if os.name == "nt":
        return _alive_windows(pid)
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except (PermissionError, OSError):
        return True   # it exists (another user's), or this cannot tell: keep its file
    return True


def _alive_windows(pid):
    import ctypes
    kernel = ctypes.windll.kernel32
    handle = kernel.OpenProcess(0x1000, False, pid)   # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return kernel.GetLastError() == 5   # access denied: it exists (another user's); anything else: gone
    try:
        code = ctypes.c_ulong()
        return not kernel.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value == 259   # STILL_ACTIVE
    finally:
        kernel.CloseHandle(handle)


def sweep_dead(paths):
    """Remove each temporary copy (``…-<pid>``) whose writing process is gone; a live run's copy stays."""
    for path in paths:
        tail = str(path).rsplit("-", 1)[-1]
        if tail.isdigit() and int(tail) != os.getpid() and not alive(int(tail)):
            Path(path).unlink(missing_ok=True)


@contextlib.contextmanager
def promoted(final):
    """A temporary path beside ``final`` that becomes ``final`` only when the block ends without an error: every
    published file is written and verified under it, so a failed or unrunnable check leaves nothing an upload picks up
    (2026-11-28 audit of #261: the archive sat at its final name while its private-folder check failed)."""
    final = Path(final)
    sweep_dead(final.parent.glob(".%s.partial-*" % final.name))   # a killed run's temporary copy
    partial = final.with_name(".%s.partial-%d" % (final.name, os.getpid()))
    try:
        yield partial
        partial.replace(final)
    except BaseException:
        partial.unlink(missing_ok=True)
        raise
