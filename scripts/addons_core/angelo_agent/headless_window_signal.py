# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The four requests a hidden-window session's app takes from outside its pipe (doc/angelo/mcp_headless_window.rst,
"Hand-over"), one interface on every platform. No bpy.

* ``REVEAL``: the person's own launch: come up as their window (macOS: SIGUSR2).
* ``CANCEL``: the person chose Quit in their launch's dialog: the reveal it asked for is withdrawn (SIGUSR1).
* ``END``: stop, save beside the source and quit (SIGTERM); the person's End it, or the launcher's backstop.
* ``KILL``: the last resort after ``END`` (SIGKILL).

POSIX sends signals. Windows has none of them (``os.kill`` there is ``TerminateProcess`` for any number), so the
hidden app creates three auto-reset named events, ``Local\\AngeloHidden-<session>-<request>``, with a protected DACL
that names this user only (``cli_pipe_windows.user_only_sddl``), and a thread waits on them. The name carries the
session's id, a secret only its launcher and the state folder's lock record (this user's alone) hold; an event that
already exists when the app creates it is someone else's, never listened to. ``KILL``
opens the process, checks its start identity on that very handle and only then terminates it: the pid can't name
another process meanwhile. Every sender re-reads the lock record first (``headless_window_lock.live_session``); this
module only carries the request.
"""

import os
import signal
import sys
import threading

REVEAL, CANCEL, END, KILL = "reveal", "cancel", "end", "kill"
MESSAGES = {REVEAL: {"show": True, "by": "person"}, CANCEL: {"cancel_show": True},
            END: {"close": True, "by": "terminated"}}
EVENTS = (REVEAL, CANCEL, END)
_SYNCHRONIZE, _EVENT_MODIFY_STATE, _TERMINATE = 0x00100000, 0x0002, 0x0001
_ALREADY_EXISTS, _WAIT_FAILED, _INFINITE = 183, 0xFFFFFFFF, 0xFFFFFFFF
_listening = {}   # This process's listener: {"handles", "stop", "thread"} on Windows, {"posix": True} elsewhere.


def numbers():
    """The POSIX signal of each request (the platform's own: SIGKILL where it exists)."""
    return {REVEAL: signal.SIGUSR2, CANCEL: signal.SIGUSR1, END: signal.SIGTERM,
            KILL: getattr(signal, "SIGKILL", signal.SIGTERM)}


def event_name(session, request):
    """The named event of ``request`` for hidden session ``session`` (32 hex digits, the launcher's)."""
    if (type(session) is not str or len(session) != 32 or any(c not in "0123456789abcdef" for c in session)
            or request not in EVENTS):
        raise ValueError("a hidden session's id and one of %s" % (EVENTS,))
    return "Local\\AngeloHidden-%s-%s" % (session, request)


def _kernel():
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.restype = kernel32.OpenEventW.restype = kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.CreateEventW.argtypes = (wintypes.LPVOID, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.OpenProcess.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.DWORD)
    kernel32.SetEvent.argtypes = kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    kernel32.TerminateProcess.argtypes = (wintypes.HANDLE, wintypes.UINT)
    kernel32.WaitForSingleObject.restype = kernel32.WaitForMultipleObjects.restype = wintypes.DWORD
    kernel32.WaitForSingleObject.argtypes = (wintypes.HANDLE, wintypes.DWORD)
    kernel32.WaitForMultipleObjects.argtypes = (wintypes.DWORD, ctypes.POINTER(wintypes.HANDLE), wintypes.BOOL,
                                                wintypes.DWORD)
    return ctypes, wintypes, kernel32


def _angelo(image):
    """Whether ``image`` is Angelo's executable in an Angelo install (``carry_over_processes.angelo_install``)."""
    from .carry_over_processes import angelo_install
    from .headless_window import windows_executable_name
    try:
        name = windows_executable_name()
    except Exception:   # noqa: BLE001 - no identity: nothing is ended.
        return False
    return bool(image) and os.path.basename(image).lower() == name.lower() and angelo_install(image)


def _windows_send(pid, request, session, start):
    ctypes, _wintypes, kernel32 = _kernel()
    if request == KILL:
        from . import process_identity
        handle = kernel32.OpenProcess(_TERMINATE | process_identity._QUERY_LIMITED, False, pid)
        if not handle:
            return False
        try:   # The identity read on the handle that is terminated: never another process that took the pid.
            seconds = process_identity.windows_start_seconds(handle)
            if not start or seconds is None or process_identity.start_text(seconds) != start:
                return False
            if not _angelo(process_identity.windows_image(handle)):   # Its start and its image (break-it NIT-2).
                return False
            return bool(kernel32.TerminateProcess(handle, 1))
        finally:
            kernel32.CloseHandle(handle)
    handle = kernel32.OpenEventW(_EVENT_MODIFY_STATE, False, event_name(session, request))
    if not handle:
        return False
    try:
        if request == REVEAL:   # The person's launch is in front: it lets the revealed window take the foreground.
            ctypes.WinDLL("user32").AllowSetForegroundWindow(ctypes.c_uint32(pid))
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


def send(pid, request, session, start=None, platform=None, kill=os.kill, windows=None):
    """Whether ``request`` reached hidden session ``session`` held by ``pid`` (``start``: its start identity, which
    Windows checks again for ``KILL``). Any failure is "not sent" (an ended, foreign or impossible pid)."""
    platform = platform or sys.platform
    try:
        if platform == "win32":
            return bool((windows or _windows_send)(pid, request, session, start))
        kill(pid, numbers()[request])
    except Exception:   # noqa: BLE001  ProcessLookupError, PermissionError, an out-of-range pid's OverflowError.
        return False
    return True


def _user_only_attributes(ctypes, wintypes):
    """``SECURITY_ATTRIBUTES`` with this user's protected DACL, and the descriptor to ``LocalFree`` afterwards."""
    from . import cli_pipe_windows

    class Attributes(ctypes.Structure):
        _fields_ = [("nLength", wintypes.DWORD), ("lpSecurityDescriptor", ctypes.c_void_p),
                    ("bInheritHandle", wintypes.BOOL)]
    advapi32 = ctypes.WinDLL("advapi32", use_last_error=True)
    convert = advapi32.ConvertStringSecurityDescriptorToSecurityDescriptorW
    convert.argtypes = (wintypes.LPCWSTR, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p), ctypes.c_void_p)
    descriptor = ctypes.c_void_p()
    # Labelled as the pipe is (break-it NIT-1): an elevated session's events refuse the same user's non-elevated
    # processes, which then can't reveal, end or cancel it across UAC (they are told it can't be reached).
    sddl = cli_pipe_windows.user_only_sddl(cli_pipe_windows.this_user(), cli_pipe_windows.process_integrity())
    if not convert(sddl, 1, ctypes.byref(descriptor), None):
        raise OSError(ctypes.get_last_error(), "Cannot build the events' access list")
    return Attributes(ctypes.sizeof(Attributes), descriptor, False), descriptor


def _windows_listen(session, put):
    ctypes, wintypes, kernel32 = _kernel()
    attributes, descriptor = _user_only_attributes(ctypes, wintypes)
    handles = []
    try:
        for request in EVENTS:
            handle = kernel32.CreateEventW(ctypes.byref(attributes), False, False, event_name(session, request))
            if not handle:
                raise OSError(ctypes.get_last_error(), "CreateEventW failed")
            handles.append(handle)
            if ctypes.get_last_error() == _ALREADY_EXISTS:   # Someone else made it first: never trusted.
                raise OSError(_ALREADY_EXISTS, "the session's event already exists")
        stop = kernel32.CreateEventW(None, True, False, None)
        if not stop:
            raise OSError(ctypes.get_last_error(), "CreateEventW failed")
    except OSError:
        for handle in handles:
            kernel32.CloseHandle(handle)
        raise
    finally:
        kernel32.LocalFree.argtypes = (ctypes.c_void_p,)
        kernel32.LocalFree(descriptor)
    waited = (wintypes.HANDLE * 4)(*handles, stop)

    def wait():
        while True:
            index = kernel32.WaitForMultipleObjects(4, waited, False, _INFINITE)
            if index == _WAIT_FAILED or not 0 <= index < 3:
                return   # The stop event (index 3), or the handles are gone.
            # Every request signalled by now goes in one message, in REVEAL, CANCEL, END order: a person's reveal and
            # the answer to it on their launch's card are never split between two of the main thread's drains, where
            # the reveal would be committed before the answer that withdraws or supersedes it (Codex 5c943aa4dd4
            # MUST 4; the events are auto-reset, so a zero wait takes each one once).
            taken = sorted({index} | {other for other in range(3) if other != index
                                      and kernel32.WaitForSingleObject(handles[other], 0) == 0})
            put({"requests": [dict(MESSAGES[EVENTS[other]]) for other in taken]})
    thread = threading.Thread(target=wait, daemon=True, name="AngeloHiddenEvents")
    _listening.update(handles=handles, stop=stop, thread=thread)
    thread.start()


def listen(session, put, platform=None):
    """Queue each request as the session's message (``MESSAGES``), called from a signal handler or the events'
    thread: ``put`` must be safe there (``queue.Queue.put``). Raises when the requests can't be taken."""
    if (platform or sys.platform) == "win32":
        _windows_listen(session, put)
        return
    for request in EVENTS:
        signal.signal(numbers()[request], lambda *_args, message=MESSAGES[request]: put(dict(message)))
    _listening["posix"] = True


def stop(keep_end=False, platform=None):
    """The session became the person's window: a second reveal or a cancel is ignored, and END is the app's own
    again (POSIX: Blender's SIGTERM) unless ``keep_end`` (its record still names the session)."""
    if (platform or sys.platform) != "win32":
        _listening.pop("posix", None)
        ignored = (REVEAL, CANCEL) if keep_end else EVENTS
        for request in ignored:
            try:
                signal.signal(numbers()[request], signal.SIG_IGN if request != END else signal.SIG_DFL)
            except (ValueError, OSError):
                pass
        return
    if keep_end or not _listening.get("handles"):
        return   # Windows: the thread keeps taking END while the record names the session.
    _ctypes, _wintypes, kernel32 = _kernel()
    kernel32.SetEvent(_listening["stop"])
    _listening["thread"].join(timeout=1.0)
    for handle in _listening.pop("handles") + [_listening.pop("stop")]:
        kernel32.CloseHandle(handle)
    _listening.pop("thread", None)
