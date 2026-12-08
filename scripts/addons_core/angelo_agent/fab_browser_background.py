# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keep the managed Fab browser behind Angelo: it searches and reads listings while the person keeps working.

Only the manual sign-in window (and a listing the person must act on, such as a purchase) is meant to be in front.
A managed browser's window comes from Chrome's own launch, which macOS brings forward; Angelo then makes itself the
active application again, so Chrome stays an ordinary window behind it. It is never hidden or headless: a hidden
Chrome stops drawing Fab's Download dialog (live 2026-11-09: LISTING_CONVERTED_GROUP) and Fab does not accept a
headless browser's sign-in. Background throttling is off (``MANAGED_FLAGS``). A failure only leaves the window
where Chrome put it: never a reason to refuse Fab work.

Linux does the same through the window manager (``fab_browser_x11``): Angelo's own X window, or the browser's, by
the X server's owner PID, is asked to the front. Angelo running as a native Wayland window has no X window to
activate, and no Wayland program may raise itself, so the browser then stays where the compositor put it.
"""
import ctypes as C
import os
import sys

# Hidden or covered pages keep their timers and rendering, so the Download dialog and listing reads finish.
MANAGED_FLAGS = ('--disable-background-timer-throttling', '--disable-backgrounding-occluded-windows',
                 '--disable-renderer-backgrounding')


def _appkit():
    C.CDLL('/System/Library/Frameworks/AppKit.framework/AppKit')
    objc = C.CDLL('/usr/lib/libobjc.A.dylib')
    objc.objc_getClass.argtypes, objc.objc_getClass.restype = [C.c_char_p], C.c_void_p
    objc.sel_registerName.argtypes, objc.sel_registerName.restype = [C.c_char_p], C.c_void_p
    address = C.cast(objc.objc_msgSend, C.c_void_p).value

    def send(result, args, obj, selector, *values):
        return C.CFUNCTYPE(result, C.c_void_p, C.c_void_p, *args)(address)(obj, objc.sel_registerName(selector), *values)
    return objc, send


def _linux_activate(browser, editor):
    """Activate Angelo's editor window (``editor``) or the browser's own window, on the display the browser was
    started for. The browser's windows are found through its display relay (X-Resource names Angelo as their client;
    the relay knows which are the browser's), and the editor's are Angelo's own windows that are none of those (audit
    #293: both lookups used the server's raw PID and found nothing once the relay was in place). False when there is
    none or the display refuses."""
    try:
        from . import fab_browser_x11
        environ = getattr(browser, '_x11_environ', None)
        if not fab_browser_x11.available(environ):
            return False
        relay = getattr(browser, '_relay', None)
        with fab_browser_x11.connect(environ, seconds=1) as display:
            if relay is not None and not relay.proves(display):
                return False   # Another server generation: no window read (review 4dcb6bc8026 MUST 7).
            if editor:
                windows = display.angelo_windows(relay)
                if display.active() in windows:
                    return True   # The editor is already in front.
            else:
                windows = display.owned(browser._pid, relay)
            if not windows:
                return False
            display.atom(b'_NET_ACTIVE_WINDOW')   # Resolved first, so the owner check is the last read (MUST 8).
            if not display.still(windows[0], relay, None if editor else browser._pid):
                return False
            display.activate(windows[0])
            return True
    except Exception:   # A focus courtesy: it never decides whether Fab work proceeds.
        return False


def background(pid, browser=None):
    """Make Angelo active again in front of the managed browser ``pid`` (``browser``: its BrowserProcess, whose display
    relay and environment Linux needs); ``True`` when that browser was found. Never raises."""
    if type(pid) is not int or pid <= 0 or pid == os.getpid():
        return False
    if sys.platform.startswith('linux'):
        return browser is not None and _linux_activate(browser, editor=True)
    if sys.platform != 'darwin':
        return False
    try:
        objc, send = _appkit()
        apps, pools = objc.objc_getClass(b'NSRunningApplication'), objc.objc_getClass(b'NSAutoreleasePool')
        if not apps or not pools:
            return False
        pool = send(C.c_void_p, [], send(C.c_void_p, [], pools, b'alloc'), b'init')
        try:
            app = send(C.c_void_p, [C.c_int], apps, b'runningApplicationWithProcessIdentifier:', pid)
            own = send(C.c_void_p, [C.c_int], apps, b'runningApplicationWithProcessIdentifier:', os.getpid())
            if own:   # 2: NSApplicationActivateIgnoringOtherApps. Chrome stays a window behind Angelo and keeps drawing.
                send(C.c_bool, [C.c_ulong], own, b'activateWithOptions:', 2)
            return bool(app)
        finally:
            if pool:
                send(None, [], pool, b'drain')
    except Exception:  # A focus courtesy: it never decides whether Fab work proceeds.
        return False


def foreground(pid, browser=None):
    """Show the managed browser ``pid`` in front, for a listing the person acts on (Add to My Library). Never raises."""
    if type(pid) is not int or pid <= 0 or pid == os.getpid():
        return False
    if sys.platform.startswith('linux'):
        return browser is not None and _linux_activate(browser, editor=False)
    if sys.platform != 'darwin':
        return False
    try:
        objc, send = _appkit()
        apps, pools = objc.objc_getClass(b'NSRunningApplication'), objc.objc_getClass(b'NSAutoreleasePool')
        if not apps or not pools:
            return False
        pool = send(C.c_void_p, [], send(C.c_void_p, [], pools, b'alloc'), b'init')
        try:
            app = send(C.c_void_p, [C.c_int], apps, b'runningApplicationWithProcessIdentifier:', pid)
            if not app:
                return False
            send(C.c_bool, [], app, b'unhide')
            send(C.c_bool, [C.c_ulong], app, b'activateWithOptions:', 0)
            return True
        finally:
            if pool:
                send(None, [], pool, b'drain')
    except Exception:
        return False


def restore_layout(owner):
    """Fab's desktop layout on ``owner``'s page again after the person acted on it, acknowledged: Angelo's next read of
    that page needs it (review 39331e99301 MUST 1). Raises when Chrome refuses it."""
    session = getattr(owner, '_session', None)
    if session is not None and getattr(owner, '_window_layout', False):
        from .fab_browser_navigation import desktop_viewport
        desktop_viewport(getattr(owner, '_browser', None), session, seconds=2)
        owner._window_layout = False


def place(owner, show, identity=None):
    """After Fab work on ``owner`` (a managed connection): keep its browser behind Angelo, or, when the person must
    act on listing ``identity`` (Add to My Library), reopen that listing cleanly (no Download dialog left open by
    the read) and bring the browser forward. With ``show``: False when the page could not be prepared for the
    person (its layout or listing refused), so nobody waits on a page they cannot use."""
    browser = getattr(owner, '_browser', None)
    pid = getattr(browser, '_pid', None)
    session = getattr(owner, '_session', None)
    from .fab_browser_navigation import desktop_viewport, window_viewport
    if not show:
        if session is not None and getattr(owner, '_window_layout', False):
            try:   # Angelo's own reads resume in Fab's desktop layout (review d47d4333746 MUST).
                desktop_viewport(browser, session, seconds=2)
                owner._window_layout = False
            except Exception:
                pass   # Behind Angelo regardless; the next account proof sets its own page's layout.
        return background(pid, browser)
    if session is not None:
        try:   # The person acts on it: laid out for their window, nothing clipped (review d47d4333746 MUST).
            owner._window_layout = True
            window_viewport(browser, session, seconds=2)
            if identity is not None:
                from .fab_browser_navigation import navigate
                reply = navigate(browser, 'https://www.fab.com/listings/' + identity, session=session)
                if not isinstance(reply, dict) or reply.get('errorText'):
                    return False   # Chrome's own navigation error: no usable page to wait on (review 53cf900829f).
        except Exception:
            return False   # Not shown in the person's layout: the caller does not wait for them.
    foreground(pid, browser)   # Best effort, as before: Windows leaves it to the person to switch.
    return True
