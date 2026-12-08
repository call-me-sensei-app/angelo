# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""What the Fab browser may start with: which program is admitted (macOS and Linux), and on Linux which display,
arguments and environment it gets. Policy only, no process or file is created here; BrowserProcess applies it before
anything starts (fab_browser_process re-exports these names)."""
import os
from pathlib import Path
import signal
import stat
import sys

from . import owned_paths

# The sign-in window opens Fab's home, whose own Sign in button runs Epic's sign-in. Opening fab.com/login directly
# (2.2.0 audit FB-2) reached Epic through redirects only, so the window held a single page and, the sign-in done, it
# closed by itself: Chrome quit with its last window and Angelo read "closed before Check Sign-in" (QA 12-01, email
# and Google alike, on every platform). 2.1.0 opened the home page.
SIGN_IN_PAGE = 'https://www.fab.com/'


def posix_browser():
    """Whether this system runs the POSIX browser owner (BrowserProcess): macOS and Linux."""
    return (sys.platform == 'darwin' or sys.platform.startswith('linux')) and hasattr(os, 'posix_spawn')


def _private_folder(path):
    """Whether ``path`` is this user's own owner-only folder reached through a proved path: every level above it the
    person's or the system's alone (private_io's Fab rules: no one else may write or redirect it)."""
    if not path or not os.path.isabs(path):
        return False
    from . import private_io
    try:
        with private_io.fab_directory(path, alias=True):   # The socket's folder: an admitted alias is fine.
            return True
    except (OSError, ValueError):
        return False


def _own_socket(folder, name):
    """Whether ``folder/name`` is, not followed, a socket of this user's in that verified folder."""
    if not name or '/' in name or name in ('.', '..') or not _private_folder(folder):
        return False
    try:
        info = os.lstat(os.path.join(folder, name))
    except OSError:
        return False
    return stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()


def linux_display(environ=None):
    """``(x11, wayland)``: whether the browser may be given the X display (local, both socket names served by the same
    X server, its authority file safe: fab_browser_x11.verified) and the Wayland one. Wayland needs the actual socket,
    this user's own, in a folder whose whole path is the person's or the system's alone (``_private_folder``):
    ``XDG_RUNTIME_DIR`` for a socket name, the socket's own folder for an absolute ``WAYLAND_DISPLAY``. A named
    ``XDG_RUNTIME_DIR`` is forwarded only when it passes the same check by itself, so a redirected or stale runtime
    folder never reaches Chromium (review SHOULD: before 2.2.0 a relative name passed without a socket, and an
    absolute socket carried an unchecked runtime folder along)."""
    environ = os.environ if environ is None else environ
    from . import fab_browser_x11
    name, runtime = environ.get('WAYLAND_DISPLAY'), environ.get('XDG_RUNTIME_DIR')
    if not name:
        wayland = False
    elif os.path.isabs(name):
        wayland = _own_socket(os.path.dirname(name), os.path.basename(name))
    else:
        wayland = _own_socket(runtime, name)
    if wayland and runtime and not _private_folder(runtime):
        wayland = False
    return fab_browser_x11.verified(environ), wayland


def display_refusal(display, manual, environ=None):
    """The code that refuses starting the browser on ``display`` (``linux_display``), or None. Manual sign-in needs
    the verified X display (its window proof); managed browsing needs either. DISPLAY_UNSAFE when a display is named
    but fails the check (an X display, or for managed browsing a Wayland one), X11_DISPLAY_REQUIRED when none is
    (break-it review round 2, item 4)."""
    x11, wayland = display
    if x11 or (wayland and not manual):
        return None
    from . import fab_browser_x11
    environ = os.environ if environ is None else environ
    named = fab_browser_x11.available(environ) or (not manual and bool(environ.get('WAYLAND_DISPLAY')))
    return 'DISPLAY_UNSAFE' if named else 'X11_DISPLAY_REQUIRED'


def handoff_display(env, environ, profile, display):
    """X11 only: ``(env, relay)``. The browser's display is a relay Angelo owns (fab_browser_x11_relay), which sends
    the session's cookie only over a connection whose peer the kernel names as the X server proved now; the browser
    gets that relay's display and an authority file that doesn't exist, so it holds no credential (review
    d15df002ae7 MUST 3). ``BrowserUnavailable('DISPLAY_UNSAFE')`` when the display no longer verifies."""
    if not display[0]:
        return env, None
    from . import fab_browser_x11 as x11, fab_browser_x11_relay as relay
    from .fab_browser_process import BrowserUnavailable
    try:
        owner = relay.Relay(environ)
    except (x11.X11Unavailable, OSError, ValueError):
        raise BrowserUnavailable('DISPLAY_UNSAFE') from None
    return dict(env, DISPLAY=owner.display, XAUTHORITY=str(Path(profile) / relay.NO_AUTHORITY)), owner


def display_changed(browser):
    """``DISPLAY_CHANGED`` once the browser's relay met a display server other than the proved one or lost the proved
    one's generation (it sent nothing elsewhere), with the leader, Angelo's own unreaped child, then killed so such a
    browser never stays open; else None. Checked right after the start, on every DevTools call, through the window
    proof and the sign-in wait, and before Check Sign-in retains or hands off the sign-in."""
    relay = getattr(browser, '_relay', None)
    code = relay.check() if relay is not None else None   # A synchronous look at its server's generation too.
    if code is None:
        return None
    import time
    from .fab_browser_ownership import OwnershipUnavailable, process
    try:   # The refusal stands whatever this finds; the drain that follows proves or keeps the browser.
        row = process(browser._pid, time.monotonic() + 2) if getattr(browser, '_pid', None) is not None else None
        if row is not None and not row['zombie']:
            browser._owner.signal_leader(row, signal.SIGKILL, time.monotonic() + 2)
    except (OwnershipUnavailable, OSError):
        pass
    return code


def display_cause(browser, code):
    """``code`` for a browser that went quiet, unless its display relay latched a change first: that is why."""
    return (display_changed(browser) if getattr(browser, '_relay', None) is not None else None) or code


def relay_admits(owner):
    """Which processes the browser's display relay forwards for, once the launch pin is proved (review 9586101ad4b
    MUST 6): the pinned leader itself, or a process below it (kernel parentage) running a program of its installation.
    Anything unreadable is refused."""
    import time
    from .fab_browser_ownership import identity, process

    def admits(pid):
        """The connecting process's own facts (PID, start, program) when admitted, else False: the proof the relay
        compares again while the stream runs, so a reused PID never inherits it (review 1e91e333a32 MUST 2)."""
        deadline = time.monotonic() + 1
        proof = None
        for _ in range(32):
            row = process(pid, deadline)
            if row is None or row['zombie']:
                return False
            proof = proof or identity(row)
            if pid == owner.leader:
                return proof if identity(row) == owner.spawned else False
            if not row['program'].startswith(owner.bundle) or row['parent'] <= 1:
                return False
            pid = row['parent']
        return False
    return admits


def close_relay(browser, retain=False):
    """The browser is drained, so its relay ends. A retention across a display change is refused (the sign-in may not
    have been on the proved display), and a relay whose workers don't stop stays the browser's owner to retry."""
    relay, browser._relay = browser._relay, None
    try:
        changed = relay.check() if relay is not None and retain else None
        if relay is not None and not relay.close():
            browser._relay, changed = relay, 'DISPLAY_RELAY_CLEANUP_UNPROVED'
        elif relay is not None and retain and changed is None:
            changed = relay.refused   # Latched before the close took effect (review 5a95497f1f9 MUST 6).
    except BaseException:
        browser._relay = relay   # Never an owner lost to an exception (review 16549a8fe9b MUST 10): kept to retry.
        raise
    if changed is not None:
        from .fab_browser_process import BrowserUnavailable
        refused = BrowserUnavailable(changed, reason=changed)
        refused.owner = browser
        raise refused


def linux_arguments(profile, x11):
    """Linux-only Chrome arguments. X11 (XWayland in a Wayland session) whenever a verified display exists, so the
    sign-in window's owner can be proved (fab_browser_x11); Wayland otherwise. Cookies and saved data stay in the
    private profile (``basic``: Chrome's fixed key, so protected at rest only by the profile's 0700 folder), never in
    the person's desktop keyring; the disk cache stays inside the profile wherever the profile is."""
    ozone = 'x11' if x11 else 'wayland'
    return ['--ozone-platform=' + ozone, '--password-store=basic', '--disk-cache-dir=' + str(Path(profile) / 'Cache')]


def linux_environment(env, program, profile, display=(True, True)):
    """Linux: the browser's program lookup is its own installation folder only (root-owned, so nothing can be
    planted there): Chrome then finds no xdg-open, xdg-email or other helper, so it starts no external handler and no
    program from a folder the person or a script can write
    (break-it review round 1, findings 1 and 4). Its own helpers start by absolute path.

    Its crash database is inside the private profile (``BREAKPAD_DUMP_LOCATION``): Chrome on Linux otherwise keeps it
    in the person's own Chrome folder (``~/.config/google-chrome/Crash Reports``) whatever ``--user-data-dir`` says,
    so a crash of the Fab browser would leave its dumps there (probed 2026-11-26, Chrome 158 and Chromium 156). The
    crashpad handler then names the profile in its arguments; nothing proves it, so it is only waited for
    (fab_browser_ownership).

    No session bus (``DBUS_SESSION_BUS_ADDRESS=disabled:``): with ``XDG_RUNTIME_DIR`` passed for Wayland, libdbus and
    GDBus would otherwise find the person's bus at ``$XDG_RUNTIME_DIR/bus`` (break-it review round 1, finding 3), and
    where there is none, D-Bus autolaunch could leave a daemon behind. Probed: Chrome makes no bus connection and runs
    and quits as before."""
    x11, wayland = display
    kept = {name: value for name, value in env.items()
            if (x11 or name not in ('DISPLAY', 'XAUTHORITY'))
            and (wayland or name not in ('WAYLAND_DISPLAY', 'XDG_RUNTIME_DIR'))}
    return dict(kept, PATH=os.path.dirname(str(program)), BREAKPAD_DUMP_LOCATION=str(Path(profile) / 'Crash Reports'),
                DBUS_SESSION_BUS_ADDRESS='disabled:')


def program_admitted(program):
    """Whether Fab may start ``program`` now. C's may_run admits Angelo's installed, PATH and vouched programs, but
    only those as they were when a script first ran, so it refused Chrome after any agent script (2.1.0 on macOS:
    START_FAILED) and, once vouched, after every in-place update (Keystone updates Chrome weekly). Re-vouching cannot
    help (C keeps the facts it captured before the first script). So Fab also admits the program verified now for
    what no script can produce: Google's code signature on macOS (fab_browser_signature), a root-owned program in a
    root-only installation on Linux (fab_browser_linux). Break-it review round 2, item 1."""
    if owned_paths.may_run(program):
        return True
    if sys.platform.startswith('linux'):
        from . import fab_browser_linux
        return fab_browser_linux.browser_bundle(program) is not None
    if sys.platform == 'darwin':   # The full check, reused while the bundle is unchanged (fab_browser_verdict).
        from . import fab_browser_verdict
        return fab_browser_verdict.google_signed(program)
    return False


def refusal_for_unadmitted():
    """The closed code for a program ``program_admitted`` refused: Google Chrome failing its signature on macOS; on
    Linux the installation changed under it (a supported browser is needed)."""
    return 'CHROME_UNVERIFIED' if sys.platform == 'darwin' else 'CHROME_REQUIRED'


def program_refusal(program):
    """None when Fab may start ``program`` now, else the closed code why not. Chromium on macOS is admitted only as it
    was when Angelo started (fab_browser_signature.chromium_refusal: C's ``may_run`` plus its recorded identity, never
    the signature fallback); any other program by ``program_admitted``."""
    if sys.platform == 'darwin':
        from . import fab_browser_signature
        if fab_browser_signature.is_chromium(program):
            return fab_browser_signature.chromium_refusal(program)
    return None if program_admitted(program) else refusal_for_unadmitted()


def _checks_running():
    return sys.platform == 'darwin'


def refuse_running(pid, program):
    """Right after the spawn, with the leader pinned: None when the running leader passes the requirement of the
    browser it was started from (macOS: fab_browser_signature.running_signed). Otherwise the leader is SIGKILLed at
    once, Angelo's own unreaped child so the PID names no other process, and the refusal code is returned;
    BrowserProcess.close then drains its helpers and reaps it in both modes. A refused browser never stays open on
    fab.com (break-it closing pass, part 1, item 1)."""
    if not _checks_running():
        return None
    from . import fab_browser_signature, fab_browser_verdict
    kept = fab_browser_verdict.used_kept() and not fab_browser_signature.is_chromium(program)
    if fab_browser_signature.running_signed(pid, program, hardened=kept):
        return None
    if kept:   # No library validation on what runs: the next start checks the whole bundle again.
        fab_browser_verdict.forget()
    try:
        os.kill(pid, signal.SIGKILL)
    except ProcessLookupError:
        pass
    return fab_browser_signature.running_refusal(program)


def _pipe():
    """Keep source descriptors clear of CDP's fixed child descriptors 3 and 4."""
    import fcntl
    read, write = os.pipe()
    copies = []
    try:
        for fd in (read, write):
            copies.append(fcntl.fcntl(fd, fcntl.F_DUPFD_CLOEXEC, 10))
        return tuple(copies)
    except BaseException:
        for fd in copies:
            os.close(fd)
        raise
    finally:
        os.close(read)
        os.close(write)
