# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How the launcher starts a hidden-window app and what it checks first (``headless_window`` re-exports these): the
process options that hand it the pipe and nothing else, the Windows job and foreground rules, the pipe's token, and
whether another Angelo or a desktop is there. No bpy."""

import os
import subprocess
import sys
from pathlib import Path

# Windows process creation for the hidden app (``launch_options``).
STARTF_FORCEOFFFEEDBACK = 0x80        # No "app starting" cursor: nothing on screen says an app started.
CREATE_NEW_PROCESS_GROUP = 0x00000200   # As start_new_session: the client's console Ctrl+C never reaches it.
CREATE_NO_WINDOW = 0x08000000           # Angelo.exe is a console program: no console window either.
CREATE_BREAKAWAY_FROM_JOB = 0x01000000  # Out of the client's job, so a window ``show`` gave the person outlives it.


def launch_options(read, platform=None, handle_of=None, inheritable=None, startupinfo=None):
    """``(Popen options, pipe token)``: how the hidden app inherits the pipe's read end and nothing else, and the
    token it finds it by (``ANGELO_HIDDEN_PIPE``). POSIX: the descriptor (``pass_fds``), its own session. Windows:
    the handle, inheritable only through ``PROC_THREAD_ATTRIBUTE_HANDLE_LIST`` (``lpAttributeList``), no console,
    no busy cursor, out of the client's job where it allows that (``open`` retries without)."""
    if (platform or sys.platform) != "win32":
        return {"pass_fds": (read,), "start_new_session": True}, read
    if handle_of is None:
        import msvcrt
        handle_of = msvcrt.get_osfhandle
    handle = handle_of(read)
    (inheritable or os.set_handle_inheritable)(handle, True)   # handle_list admits inheritable handles only.
    info = (startupinfo or subprocess.STARTUPINFO)()
    info.dwFlags |= getattr(subprocess, "STARTF_USESHOWWINDOW", 1) | STARTF_FORCEOFFFEEDBACK
    info.wShowWindow = 0   # SW_HIDE; GHOST creates the window hidden anyway (GHOST_SystemWin32::isHiddenStart).
    info.lpAttributeList = {"handle_list": [handle]}
    flags = CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | CREATE_BREAKAWAY_FROM_JOB
    return {"startupinfo": info, "creationflags": flags, "close_fds": True}, handle


def _allow_foreground(child, platform=None):
    """Windows: let the hidden app take the foreground when it shows itself, as the person's own launch lets it
    (``headless_window_signal``). This launcher runs under the app the person is using, which Windows lets pass
    the foreground on; without it Windows may refuse and only flash the taskbar button (2026-11-27). Elsewhere
    nothing: macOS activates the app itself."""
    if (platform or sys.platform) != "win32" or child is None:
        return False
    try:
        import ctypes
        return bool(ctypes.WinDLL("user32").AllowSetForegroundWindow(ctypes.c_uint32(child.pid)))
    except (AttributeError, OSError):
        return False


def pipe_descriptor(token, platform=None, open_handle=None):
    """The launcher's pipe as a descriptor of this process, from ``ANGELO_HIDDEN_PIPE``: the inherited descriptor
    (POSIX) or handle (Windows, ``headless_window.launch_options``); None when the token names none."""
    if not isinstance(token, str) or not token.isdigit():
        return None
    if (platform or sys.platform) != "win32":
        return int(token)
    if open_handle is None:
        import msvcrt
        open_handle = msvcrt.open_osfhandle
    try:
        return open_handle(int(token), os.O_RDONLY)
    except (OSError, OverflowError, ValueError):
        return None


def _popen_windows(popen, command, options):
    """``(child, in_job)``: ``popen`` out of the client's job, else (a job that forbids breaking away refuses it)
    inside it, where the app may end when the client quits (said to the app; break-it NIT-5)."""
    try:
        return popen(command, **options), False
    except OSError as error:
        if getattr(error, "winerror", None) != 5 or not options.get("creationflags", 0) & CREATE_BREAKAWAY_FROM_JOB:
            raise
    return popen(command, **dict(options, creationflags=options["creationflags"] & ~CREATE_BREAKAWAY_FROM_JOB)), True


def _desktop(platform):
    """Whether this launcher runs where a person sees windows (Windows: its window station; elsewhere assumed)."""
    if platform != "win32":
        return True
    try:
        from . import headless_window_win32
        return headless_window_win32.interactive_desktop()
    except (AttributeError, OSError):
        return True


def _others_running(binary, platform=None):
    """Whether an Angelo this launcher did not start runs at this desktop now: this user's, in this Windows session
    (``carry_over_processes.this_session_pids``). A list that can't be read raises ``HeadlessUnavailable``
    (``process_list_unreadable``): never said as an Angelo that isn't there (break-it delta2 S4)."""
    from . import carry_over_processes
    from .headless_window import HeadlessUnavailable, PROCESS_LIST_UNREADABLE
    platform = platform or sys.platform
    try:
        rows = carry_over_processes.process_table(platform)
        if platform == "win32":
            mine = carry_over_processes.this_session_pids()
            rows = [row for row in rows if row[0] in mine]
        return carry_over_processes.others_of(rows, str(binary), os.getpid(),
                                              carry_over_processes.angelo_image if platform == "win32" else None)
    except (OSError, subprocess.SubprocessError) as error:
        raise HeadlessUnavailable(PROCESS_LIST_UNREADABLE % error, code="process_list_unreadable") from None


def start_warden(child, session, state, binary, platform=None, popen=subprocess.Popen):
    """Start the session's warden (``headless_window_warden``) beside ``child``, out of the client's job as the app
    is. A warden that can't start is said and the session goes on: the app's own watch still ends an orphan."""
    from . import headless_window_warden, process_identity
    platform = platform or sys.platform
    facts = {"launcher_pid": os.getpid(), "launcher_start": process_identity.started(os.getpid()), "pid": child.pid,
             "start": process_identity.started(child.pid), "state": str(state), "session": session,
             "binary": str(binary)}
    command = headless_window_warden.command(sys.executable, Path(__file__).resolve().parents[1], facts)
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
               "close_fds": True}
    try:
        if platform == "win32":
            flags = CREATE_NEW_PROCESS_GROUP | CREATE_NO_WINDOW | CREATE_BREAKAWAY_FROM_JOB
            return _popen_windows(popen, command, dict(options, creationflags=flags))[0]
        return popen(command, start_new_session=True, **options)
    except OSError as error:
        print("Angelo: the hidden session's warden could not start (%s); its own watch still ends it." % error)
        return None
