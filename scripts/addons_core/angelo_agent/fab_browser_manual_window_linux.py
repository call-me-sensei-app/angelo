# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Linux's manual sign-in window proof and normal quit, behind ``fab_browser_manual_window``'s functions.

The same contract as macOS: within 15 seconds of start the owned Chrome shows exactly one window, which the X server
records as made by the pinned leader process; Angelo asks the window manager to activate it, and within 2 seconds
that same window is the active one. Only the X server's owner PID, the managed-window list and the active window are
read (``fab_browser_x11``); never a title, URL, page or pixel. Without an X display (Wayland with no XWayland) no
program can prove which window another shows, so manual sign-in refuses (``X11_DISPLAY_REQUIRED``); so does a
window manager that does not publish its windows and the active one (``X11_WINDOW_MANAGER_UNSUPPORTED``).

Normal quit is SIGTERM to the leader: Chrome's own clean shutdown on POSIX (exit status 0 within 0.1 s, every helper
gone, probed on three distributions). The leader is Angelo's own unreaped child, so its PID names no other process.
"""
from contextlib import contextmanager
import os
import signal
import time

from .fab_browser_process import BrowserProcess, BrowserUnavailable
from .fab_browser_ownership import process, identity, OwnershipUnavailable
from . import fab_browser_x11 as x11

INITIAL_STARTUP_SECONDS = 15


def _check_stop(stop):
    if stop is not None and stop.is_set():
        raise BrowserUnavailable('CANCELLED')


def _leader(browser, deadline, stop):
    """The pinned leader is still the process Angelo started (before and after every window read)."""
    if (type(browser) is not BrowserProcess or not getattr(browser, '_manual_login', False) or browser._closed
            or getattr(browser, '_manual_auth_active', False)):
        raise BrowserUnavailable('MANUAL_WINDOW_UNAVAILABLE')
    pid, expected = browser._pid, browser._leader_identity
    if type(pid) is not int or pid <= 1 or type(expected) is not tuple or len(expected) != 3 or expected[0] != pid:
        raise BrowserUnavailable('MANUAL_OWNERSHIP_UNPROVED')
    _check_stop(stop)
    try:
        row = process(pid, deadline)
    except OwnershipUnavailable:
        raise BrowserUnavailable('TIMEOUT') from None
    _check_stop(stop)
    if row is None or row['zombie'] or identity(row) != expected:
        raise BrowserUnavailable('MANUAL_OWNERSHIP_UNPROVED')
    if time.monotonic() >= deadline:
        raise BrowserUnavailable('TIMEOUT')
    return pid


def _display(deadline, browser=None):
    """Angelo's own connection to the display the browser was started for (its environment snapshot)."""
    environ = getattr(browser, '_x11_environ', None)
    if not x11.available(environ):
        raise BrowserUnavailable('X11_DISPLAY_REQUIRED')
    try:
        return x11.connect(environ, seconds=max(0.05, min(2, deadline - time.monotonic())))
    except x11.X11Unavailable:
        raise BrowserUnavailable('WINDOW_METADATA_UNAVAILABLE') from None


def _display_intact(browser):
    from .fab_browser_launch import display_changed
    refusal = display_changed(browser)   # Its relay met another server, or the proved one went: no window is proof.
    if refusal is not None:
        raise BrowserUnavailable(refusal)


def _owned(browser, deadline, stop):
    """The leader's managed windows, the active one, and whether the one window holds the input focus; read between
    two leader checks and two checks of the browser's display relay (its server's generation)."""
    pid = _leader(browser, deadline, stop)
    _display_intact(browser)
    try:
        with _display(deadline, browser) as display:
            relay = getattr(browser, '_relay', None)
            if relay is not None and not relay.proves(display):   # Before any window read (review 4dcb MUST 7).
                raise BrowserUnavailable('WINDOW_METADATA_UNAVAILABLE')
            if not display.managed():
                raise BrowserUnavailable('X11_WINDOW_MANAGER_UNSUPPORTED')
            windows = display.owned(pid, relay)
            active = display.active()
            focused = len(windows) == 1 and display.holds_focus(windows[0], relay, pid)
    except x11.X11Unavailable:
        _display_intact(browser)   # A lost display is why the read failed: said as such.
        raise BrowserUnavailable('WINDOW_METADATA_UNAVAILABLE') from None
    _leader(browser, deadline, stop)
    _display_intact(browser)
    if len(windows) > 8:
        raise BrowserUnavailable('WINDOW_LIMIT')
    return tuple(windows), active, focused


def window_present(pid, window, *, seconds=1, environ=None, relay=None):
    """During the sign-in wait, on the display the browser was started for (``environ``: its snapshot): False only
    when the X server says ``window`` no longer exists; True while it exists and is still the browser's (``pid``
    through its ``relay``). Only that window's existence and owner are read, never its title, contents or other
    windows, and never the window manager's list, which a restarting window manager empties and rebuilds. None when
    it can't be said now (no answer within ``seconds``, or an owner that isn't the browser's): the caller asks again."""
    try:
        with x11.connect(environ, seconds=max(0.05, seconds)) as display:
            if relay is not None and not relay.proves(display):
                return None   # Another server generation than the relay's: no answer (review 9586101ad4b MUST 7).
            if not display.exists(window):
                return False
            client, owner = display.client(window)
            if relay is not None:
                return True if owner == os.getpid() and relay.client(client) == pid else None
            return True if owner == pid else None
    except (x11.X11Unavailable, OSError):
        return None


def _browsers(display, window, browser):
    """Whether ``window`` exists and is the browser's now, on ``display`` (review 9586101ad4b MUST 8): through its
    relay, Angelo's own client whose resource range the relay holds for the browser's process."""
    relay = getattr(browser, '_relay', None)
    if relay is not None and not relay.proves(display):
        return False   # Another server generation than the relay's (MUST 7): never an event there.
    if not display.exists(window):
        return False
    client, owner = display.client(window)
    if relay is not None:
        return owner == os.getpid() and relay.client(client) == browser._pid
    return owner == browser._pid


def browser_windows(pid, *, seconds=1, environ=None, relay=None, gone=None):
    """The browser's managed windows on its display now (``pid`` through its ``relay``), each one proved to exist,
    never ``gone`` (the window just proved closed): a sign-in that moved to another window of the same browser (a tab
    dragged out, Chrome's own new window, a popup left open) is still open. [] only when the window manager's list is
    there and none of its windows is the browser's; None when it can't be said now (no list: a window manager
    rebuilding it; no answer) (reviews f346746ec52 MUST 1-2, 5e07d94fc23 MUST 1)."""
    try:
        with x11.connect(environ, seconds=max(0.05, seconds)) as display:
            if relay is not None and not relay.proves(display):
                return None
            owned = display.owned(pid, relay, required=True)   # One read of the list (review 5e07d94fc23 MUST 1).
            if owned is None:
                return None
            return [window for window in owned if window != gone and display.exists(window)]
    except (x11.X11Unavailable, OSError):
        return None


def foreground_manual_window(browser, *, seconds=2, stop=None):
    """Startup up to 15 s, then a separate foreground proof up to ``seconds`` (at most 2); never refreshed."""
    if type(browser) is not BrowserProcess:
        raise BrowserUnavailable('MANUAL_WINDOW_UNAVAILABLE')
    with browser._lock:
        if type(seconds) not in (int, float) or not 0 < seconds <= 2:
            raise BrowserUnavailable('WINDOW_LIMIT')
        _check_stop(stop)
        startup = time.monotonic() + INITIAL_STARTUP_SECONDS
        while True:
            try:
                before, _active, _focused = _owned(browser, startup, stop)
            except BrowserUnavailable as error:
                if error.code == 'TIMEOUT':   # Startup ran out while reading: the window never came.
                    raise BrowserUnavailable('MANUAL_WINDOW_NOT_READY') from None
                raise
            if before:
                break
            if time.monotonic() + .025 >= startup:
                raise BrowserUnavailable('MANUAL_WINDOW_NOT_READY')
            time.sleep(.025)
        if len(before) != 1:
            raise BrowserUnavailable('MANUAL_FOREGROUND_UNPROVED')
        deadline = time.monotonic() + seconds
        _check_stop(stop)
        try:
            with _display(deadline, browser) as display:
                display.atom(b'_NET_ACTIVE_WINDOW')   # Resolved first: the owner check is the last read (4dcb MUST 8).
                if not _browsers(display, before[0], browser):   # Re-read on this connection, then the event at once:
                    raise BrowserUnavailable('MANUAL_FOREGROUND_UNPROVED')   # a recycled ID is never activated.
                display.activate(before[0])
        except x11.X11Unavailable:
            raise BrowserUnavailable('MANUAL_FOREGROUND_UNPROVED') from None
        while True:
            _check_stop(stop)
            if time.monotonic() >= deadline:
                raise BrowserUnavailable('MANUAL_FOREGROUND_UNPROVED')
            try:
                after, active, focused = _owned(browser, deadline, stop)
            except BrowserUnavailable as error:
                if error.code == 'TIMEOUT':
                    raise BrowserUnavailable('MANUAL_FOREGROUND_UNPROVED') from None
                raise
            if after != before:
                raise BrowserUnavailable('MANUAL_FOREGROUND_UNPROVED')
            if active == before[0] and focused:   # Named active by the window manager and holding the real focus.
                return {'pid': browser._pid, 'native_window_id': before[0], 'foreground_verified': True}
            time.sleep(min(.025, max(0, deadline - time.monotonic())))


@contextmanager
def application_api():
    """``(activate, terminate)`` for an exact PID, as macOS's NSRunningApplication pair."""
    def activate(pid):
        try:
            with x11.connect(seconds=2) as display:
                windows = display.owned(pid)
                if len(windows) != 1:
                    return False
                display.activate(windows[0])
                return True
        except (x11.X11Unavailable, OSError):
            return False

    def terminate(pid):
        # Only ever the BrowserProcess's own unreaped leader, after manual_close's identity and argument proof; the
        # signal goes through the same exact handle as every Linux signal (fab_browser_linux.signal_exact).
        from . import fab_browser_linux
        if type(pid) is not int or pid <= 1 or pid == os.getpid():
            return False
        row = fab_browser_linux.process(pid)
        if row is None or row['zombie'] or row['parent'] != os.getpid():
            return False
        try:
            return fab_browser_linux.signal_exact(pid, row['start'], signal.SIGTERM, own_child=True)
        except PermissionError:
            return False
    yield activate, terminate
