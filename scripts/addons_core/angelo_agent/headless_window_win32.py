# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hiding and showing a hidden-window session's app on Windows (doc/angelo/mcp_headless_window.rst): the same calls
as ``headless_window_appkit``, through user32 (ctypes). No bpy.

The hiding itself is native: GHOST creates every window of a process started with ``ANGELO_HIDDEN_AGENT=1`` without
showing, raising or activating it (``GHOST_SystemWin32::isHiddenStart``), because its first ``ShowWindow`` runs while
the start-up file loads, before any Python. A hidden window has no taskbar button and never takes the focus.

* ``hide_app``: hides any of this app's windows that is visible (a backstop; GHOST keeps them hidden), and with
  ``keep_awake`` opts the process out of power throttling (execution speed and timer resolution, which Windows 11
  applies to a process whose windows are all hidden), the counterpart of macOS's App Nap activity.
* ``show_app``: sends each of its windows ``AngeloRevealHiddenWindow``: GHOST shows it in the state Blender asked
  for and brings it to the front. True once one is visible.
* ``claim``: this Python runs the hidden start (GHOST's watchdog ends one nobody claims within its wait).
* ``front``: whether the foreground window is this process's (``angelo_show`` reports it).
* ``hidden_state``: whether none of its windows is visible (a window ``Regular`` always: Windows has no activation
  policy).
* ``on_reopen``: nothing: on Windows a Start-menu or Explorer launch starts a new process, which reveals the session
  through the lock (``headless_window_lock.hand_over``).
* ``ask``: the person's launch's dialog (a task dialog with Angelo's own button names).
"""

import os

WINDOW_CLASS = "GHOST_WindowClass"   # GHOST_WindowWin32::s_windowClassName
REVEAL_MESSAGE = "AngeloRevealHiddenWindow"   # GHOST_SystemWin32::revealHiddenMessage
SW_HIDE = 0
GW_OWNER = 4
PROCESS_POWER_THROTTLING = 4         # PROCESS_INFORMATION_CLASS ProcessPowerThrottling
THROTTLE_EXECUTION_SPEED, THROTTLE_IGNORE_TIMER_RESOLUTION = 0x1, 0x4
_throttling = []   # Whether this process opted out (``end_activity`` hands it back to the system).


def _user32():
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.EnumWindows.argtypes = (ctypes.c_void_p, wintypes.LPARAM)
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    user32.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user32.IsWindowVisible.argtypes = (wintypes.HWND,)
    user32.ShowWindow.argtypes = (wintypes.HWND, ctypes.c_int)
    user32.RegisterWindowMessageW.restype = wintypes.UINT
    user32.RegisterWindowMessageW.argtypes = (wintypes.LPCWSTR,)
    user32.SendMessageW.restype = ctypes.c_ssize_t
    user32.SendMessageW.argtypes = (wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM)
    user32.GetWindow.restype = wintypes.HWND
    user32.GetWindow.argtypes = (wintypes.HWND, wintypes.UINT)
    return ctypes, wintypes, user32


def own_windows(pid=None):
    """This process's top-level GHOST windows (``[hwnd]``), visible or not."""
    ctypes, wintypes, user32 = _user32()
    pid, found = pid or os.getpid(), []
    name = ctypes.create_unicode_buffer(64)

    @ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    def each(hwnd, _param):
        owner = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))
        if owner.value == pid and user32.GetClassNameW(hwnd, name, 64) and name.value == WINDOW_CLASS:
            found.append(hwnd)
        return True
    user32.EnumWindows(each, 0)
    return found


def interactive_desktop():
    """Whether this process's window station is the one a person sees (``WSF_VISIBLE``). An SSH or other session-0
    shell has none: an app started from it could never show a window to anyone (break-it MUST-1)."""
    import ctypes
    from ctypes import wintypes

    class Flags(ctypes.Structure):
        _fields_ = [("fInherit", wintypes.BOOL), ("fReserved", wintypes.BOOL), ("dwFlags", wintypes.DWORD)]
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetProcessWindowStation.restype = wintypes.HANDLE
    user32.GetUserObjectInformationW.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                 ctypes.POINTER(wintypes.DWORD))
    station, flags, needed = user32.GetProcessWindowStation(), Flags(), wintypes.DWORD()
    if not station or not user32.GetUserObjectInformationW(station, 1, ctypes.byref(flags), ctypes.sizeof(flags),
                                                          ctypes.byref(needed)):   # 1: UOI_FLAGS
        return True   # Unknown: the start itself is the test (an app that never runs its session is ended).
    return bool(flags.dwFlags & 0x0001)   # WSF_VISIBLE


def _throttle(opt_out):
    import ctypes
    from ctypes import wintypes

    class State(ctypes.Structure):
        _fields_ = [("Version", wintypes.ULONG), ("ControlMask", wintypes.ULONG), ("StateMask", wintypes.ULONG)]
    # ControlMask names what this process decides; StateMask 0 = never throttled. ControlMask 0 = the system's call.
    state = State(1, THROTTLE_EXECUTION_SPEED | THROTTLE_IGNORE_TIMER_RESOLUTION if opt_out else 0, 0)
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.GetCurrentProcess.restype = wintypes.HANDLE
    kernel32.SetProcessInformation.argtypes = (wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD)
    return bool(kernel32.SetProcessInformation(kernel32.GetCurrentProcess(), PROCESS_POWER_THROTTLING,
                                               ctypes.byref(state), ctypes.sizeof(state)))


def hide_app(keep_awake=True):
    """Every window of this app hidden (GHOST already made them so); with ``keep_awake``, no power throttling."""
    _ctypes, _wintypes, user32 = _user32()
    for hwnd in own_windows():
        if user32.IsWindowVisible(hwnd):
            user32.ShowWindow(hwnd, SW_HIDE)
    if keep_awake and not _throttling and _throttle(True):
        _throttling.append(True)


def end_activity():
    """Power throttling is the system's call again (the person's window is throttled as any app's)."""
    if _throttling:
        _throttling.clear()
        _throttle(False)


def show_app():
    """Each window revealed by GHOST (its asked-for state, in front). True once one is visible."""
    _ctypes, _wintypes, user32 = _user32()
    message = user32.RegisterWindowMessageW(REVEAL_MESSAGE)
    # Each reveal takes the foreground: a temporary window (Preferences, a render view) is owned by a main window, so
    # the owned ones first and the main windows last leave a main window in front (break-it NIT-9).
    windows = sorted(own_windows(), key=lambda hwnd: not user32.GetWindow(hwnd, GW_OWNER))
    for hwnd in windows:
        user32.SendMessageW(hwnd, message, 0, 0)
    return any(user32.IsWindowVisible(hwnd) for hwnd in windows)


CLAIM_EVENT = "Local\\AngeloHiddenClaim-%s"   # GHOST_SystemWin32's claim watchdog (watch_hidden_start)


def claim(session):
    """This Python runs the hidden start: GHOST's watchdog, which ends a start nobody claims, stands down."""
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.OpenEventW.restype = wintypes.HANDLE
    kernel32.OpenEventW.argtypes = (wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR)
    kernel32.SetEvent.argtypes = kernel32.CloseHandle.argtypes = (wintypes.HANDLE,)
    handle = kernel32.OpenEventW(0x0002, False, CLAIM_EVENT % session)   # EVENT_MODIFY_STATE
    if not handle:
        return False
    try:
        return bool(kernel32.SetEvent(handle))
    finally:
        kernel32.CloseHandle(handle)


def request_attention():
    """Nothing: Windows flashes the taskbar button itself when it refuses a window the foreground."""
    return True


def front():
    """Whether the foreground window is this process's (the person sees it in front, with the keyboard)."""
    import ctypes
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.GetForegroundWindow.restype = wintypes.HWND
    user32.GetWindowThreadProcessId.argtypes = (wintypes.HWND, ctypes.POINTER(wintypes.DWORD))
    hwnd, owner = user32.GetForegroundWindow(), wintypes.DWORD()
    return bool(hwnd) and bool(user32.GetWindowThreadProcessId(hwnd, ctypes.byref(owner))) and owner.value == os.getpid()


def hidden_state():
    _ctypes, _wintypes, user32 = _user32()
    return {"hidden": not any(user32.IsWindowVisible(hwnd) for hwnd in own_windows()), "regular": True}


def on_reopen(_callback):
    """Nothing to install: a second launch is a new process (``headless_window_lock.hand_over``)."""


def ask(text, keep, end=None):
    """A task dialog with ``text`` and the buttons ``keep`` (default) and, when given, ``end``; True for ``end``.
    Angelo's manifest names Common Controls 6, which has ``TaskDialogIndirect``."""
    import ctypes
    from ctypes import wintypes

    class Button(ctypes.Structure):
        _pack_ = 1
        _fields_ = [("nButtonID", ctypes.c_int), ("pszButtonText", wintypes.LPCWSTR)]

    class Config(ctypes.Structure):   # TASKDIALOGCONFIG (commctrl.h packs it to 1).
        _pack_ = 1
        _fields_ = [("cbSize", wintypes.UINT), ("hwndParent", wintypes.HWND), ("hInstance", wintypes.HINSTANCE),
                    ("dwFlags", ctypes.c_int), ("dwCommonButtons", ctypes.c_int),
                    ("pszWindowTitle", wintypes.LPCWSTR), ("pszMainIcon", ctypes.c_void_p),
                    ("pszMainInstruction", wintypes.LPCWSTR), ("pszContent", wintypes.LPCWSTR),
                    ("cButtons", wintypes.UINT), ("pButtons", ctypes.POINTER(Button)),
                    ("nDefaultButton", ctypes.c_int), ("cRadioButtons", wintypes.UINT),
                    ("pRadioButtons", ctypes.c_void_p), ("nDefaultRadioButton", ctypes.c_int),
                    ("pszVerificationText", wintypes.LPCWSTR), ("pszExpandedInformation", wintypes.LPCWSTR),
                    ("pszExpandedControlText", wintypes.LPCWSTR), ("pszCollapsedControlText", wintypes.LPCWSTR),
                    ("pszFooterIcon", ctypes.c_void_p), ("pszFooter", wintypes.LPCWSTR),
                    ("pfCallback", ctypes.c_void_p), ("lpCallbackData", ctypes.c_ssize_t), ("cxWidth", wintypes.UINT)]
    KEEP, END = 100, 101
    buttons = [(KEEP, keep)] + ([(END, end)] if end else [])
    array = (Button * len(buttons))(*(Button(number, label) for number, label in buttons))
    config = Config()
    config.cbSize = ctypes.sizeof(Config)
    config.dwFlags = 0x0008 | 0x1000   # TDF_ALLOW_DIALOG_CANCELLATION | TDF_SIZE_TO_CONTENT
    config.pszWindowTitle, config.pszContent = "Angelo", text
    config.pszMainIcon = 0xFFFF   # TD_WARNING_ICON: MAKEINTRESOURCEW(-1)
    config.cButtons, config.pButtons, config.nDefaultButton = len(buttons), array, KEEP
    pressed = ctypes.c_int(0)
    comctl32 = ctypes.WinDLL("comctl32")
    comctl32.TaskDialogIndirect.restype = ctypes.c_long
    comctl32.TaskDialogIndirect.argtypes = (ctypes.POINTER(Config), ctypes.POINTER(ctypes.c_int), ctypes.c_void_p,
                                            ctypes.c_void_p)
    if comctl32.TaskDialogIndirect(ctypes.byref(config), ctypes.byref(pressed), None, None) != 0:
        return False
    return pressed.value == END
