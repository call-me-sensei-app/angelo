# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The one walk over Blender's windows and their areas for every Angelo module.

A window has no screen for a moment while an operator creates or closes it, and a draw callback that reads
``window.screen.areas`` then raises and loses its frame. Every Angelo walk goes through here, so each one skips such
a window by construction; ``tests/python/angelo_agent/test_native_live_windows.py`` fails on a direct
``.windows`` or ``.areas`` read anywhere else.

Callers pass the window manager (``bpy.context.window_manager`` or ``context.window_manager``) so this module never
imports ``bpy`` and serves the agent add-on, the console modules and ``angelo_render_device`` alike (the last must
never import the agent package). The agent reaches it as ``angelo_agent.live_windows``.

Three questions differ, and each has its own call. "Which windows can I read areas of?" is ``windows``/``find``. "Is
any window busy, or where do I restore a cursor?" never reads a screen, so it asks ``every_window`` (or
``find(..., live=False)``) and a window between screens still counts: a guard must never read it as idle. "Is a window
gone, or only between screens?" is ``find(..., live=False)`` after ``find`` returned None: deferred work waits for
the second and gives up only on the first. A deferred step (a ``bpy.app.timers`` callback for one window) is built
with ``deferred``, which asks that question for it, and every wait is bounded (``Wait``): a window that never gets a
screen counts as gone after ``WAIT_S``, so nothing waits for good.
"""

import time

WAIT_S = 2.0      # The longest anything waits for a window between screens (seconds).
RETRY_S = 0.05    # How soon a waiting step looks again.
GAP_S = 30.0      # A wait not fed for this long is left over from an earlier run and starts anew (feeders feed every
                  # tick, so a slow frame never stretches a wait past WAIT_S).


class Wait:
    """Bounded waiting: ``wait(waiting)`` is True while ``waiting`` has held for less than ``limit`` seconds in a row,
    False once it no longer holds or the limit has passed (then the caller acts as if the wait were over). A caller
    that feeds it only now and then is safe: a gap of ``GAP_S`` between feeds starts a new wait, so a wait left over
    from an earlier moment never cuts a new one short."""

    def __init__(self, limit=WAIT_S, clock=time.monotonic):
        self.limit, self.clock, self.since, self.last = limit, clock, None, None

    def __call__(self, waiting):
        now = self.clock()
        if self.last is not None and now - self.last >= GAP_S:
            self.since = None   # Not fed for a while: an old wait never cuts a new one short.
        self.last = now
        if not waiting:
            self.since = None
            return False
        if self.since is None:
            self.since = now
        return now - self.since < self.limit


def deferred(manager, uid, step, *, settle=False, limit=WAIT_S, clock=time.monotonic):
    """A ``bpy.app.timers`` callback running ``step(window)`` for the window ``uid`` names (a ``Session``: a number
    never given to another window, unlike its address, which a new window can take): the live window, or None once
    it is gone. While that window is between screens (with ``settle``: while any window is, for a step that must
    see every window, such as one that may open a chat or a window) it retries every ``RETRY_S`` seconds, for at
    most ``limit`` seconds in a row. ``manager`` returns the window manager (``lambda: bpy.context.window_manager``).
    Returns what ``step`` returns, so a multi-step job keeps its own intervals."""
    wait = Wait(limit, clock)
    uid = key(uid)   # An untyped number is refused when the step is made, not when it first runs.

    def run():
        wm = manager()
        window = find(wm, uid)
        if wait((window is None and between_screens(wm, uid)) or (settle and not settled(wm))):
            return RETRY_S
        return step(window)
    return run


def every_window(manager):
    """Every window of ``manager``, a screen-less one included: only for reads that never touch ``window.screen``
    (modal operators, the cursor, pointer sets). Empty when ``manager`` is None."""
    return list(manager.windows) if manager is not None else []


def settled(manager):
    """No window of ``manager`` is between screens (being created or closed) right now."""
    return all(window.screen is not None for window in every_window(manager))


def windows(manager, *, temporary=True):
    """The windows of ``manager`` that have a screen, in Blender's order; ``temporary=False`` also leaves out
    temporary screens (Preferences, the render view, a file browser). Empty when ``manager`` is None."""
    if manager is None:
        return []
    return [window for window in manager.windows
            if window.screen is not None and (temporary or not window.screen.is_temporary)]


def first(manager, *, temporary=True):
    """The first live window of ``manager``, or None."""
    return next(iter(windows(manager, temporary=temporary)), None)


class Address(int):
    """A window's address (``as_pointer()``), tagged as one. 2.3.0 R12 modules still hold some windows by address
    (doc/angelo/ui_kit.rst, "Windows and areas"; their sites are the address-identity gate's baseline, converted in
    2.4.0): they pass ``Address(pointer)`` so a lookup compares it with addresses only. An address keeps the old
    risk: a window opened after one closed can take its address. Equal only to another ``Address``, so a set or dict
    that holds both kinds never merges an address with an equal session number."""
    __slots__ = ()

    def __eq__(self, other):
        return isinstance(other, Address) and int(self) == int(other)

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash(("Address", int(self)))


class Session(int):
    """A window's ``session_uid`` (a number never given to another window), tagged as one: the key every module
    except the R12 address holders uses. Equal only to another ``Session``."""
    __slots__ = ()

    def __eq__(self, other):
        return isinstance(other, Session) and int(self) == int(other)

    def __ne__(self, other):
        return not self == other

    def __hash__(self):
        return hash(("Session", int(self)))


def session(value):
    """``value``, a window's ``session_uid`` read where it was stored, as a ``Session``; None for None or 0 (no
    window). The one place an untyped number becomes a key: an ``Address`` or anything but a number is refused."""
    if value is None or isinstance(value, Session):
        return value or None
    if isinstance(value, Address) or type(value) is not int:
        raise TypeError("a window session number is an int, not %s" % type(value).__name__)
    return Session(value) if value else None


def uid(window):
    """``window``'s ``Session`` key, or None for None."""
    return Session(window.session_uid) if window is not None else None


def key(value):
    """``value`` as a window key: an ``Address`` or ``Session`` as it is, None for None or 0. A bare number is
    refused: it does not say whether it is an address or a session number (``session``/``Address`` say)."""
    if isinstance(value, (Address, Session)):
        return value if int(value) else None
    if value is None or value == 0 and type(value) is int:
        return None
    raise TypeError("a window key is live_windows.Session(...) or live_windows.Address(...), not an untyped %s"
                    % type(value).__name__)


def named(window, key_value):
    """Whether ``key_value`` (``key``) names ``window``: an ``Address`` its address, a ``Session`` its
    ``session_uid``."""
    typed = key(key_value)
    if typed is None:
        return False
    if isinstance(typed, Address):
        return window.as_pointer() == int(typed)
    return window.session_uid == int(typed)


def find(manager, uid_key, *, live=True):
    """The live window ``uid_key`` names (``named``: a ``Session`` or an ``Address``), or None (closed, or without
    a screen right now). ``live=False`` also finds a window without a screen: None then means it is gone."""
    typed = key(uid_key)
    if typed is None:
        return None
    candidates = windows(manager) if live else every_window(manager)
    return next((window for window in candidates if named(window, typed)), None)


def prune(windows, uids, still):
    """Forget the tracked windows in ``uids`` (a set of ``Session`` or ``Address`` keys) that are gone, or that have a
    screen and no longer pass ``still(window)``. A window between screens is kept: what it shows is not known yet.
    ``windows`` is every window (``every_window(manager)``; a caller outside the add-on may pass
    ``window_manager.windows``). Returns the first window still tracked (it may be between screens), or None."""
    windows = list(windows)
    numbers = {window.session_uid: window for window in windows}
    addresses = {window.as_pointer(): window for window in windows}
    present = {tracked: (addresses if isinstance(key(tracked), Address) else numbers).get(int(tracked))
               for tracked in uids}   # As ``named`` compares; an untyped key raises.
    present = {key: window for key, window in present.items() if window is not None}
    for uid in list(uids):
        window = present.get(uid)
        if window is None or (window.screen is not None and not still(window)):
            uids.discard(uid)
    return next((present[uid] for uid in uids), None)


def covered(manager):
    """True while Angelo's native start-up cover is shown (``WindowManager.angelo_startup_cover``, alpha above 0). It
    hides every area but the top and status bars, and the window manager does not render the viewports under it
    (``wm_angelo_cover.cc``): a 3D view, image or node editor does not draw until it lifts, so a step that waits for
    such a draw waits for the lift too, without counting that time against its own bound."""
    cover = getattr(manager, "angelo_startup_cover", None)
    return cover is not None and cover[3] > 0.0


def screenless(window):
    """``window`` exists but has no screen right now (being created or closed); False for None."""
    return window is not None and window.screen is None


def between_screens(manager, uid):  # ``uid``: a typed key (``key``).
    """The window ``uid`` exists but has no screen right now: a deferred step for it retries shortly instead of
    treating the window as closed."""
    return find(manager, uid) is None and find(manager, uid, live=False) is not None


def areas(window):
    """The areas of ``window``'s screen; empty when ``window`` is None or has no screen."""
    return screen_areas(window.screen if window is not None else None)


def largest_area(window, kind="VIEW_3D"):
    """``window``'s largest area of ``kind`` (Director's view is its largest 3D view), or None."""
    found = [area for area in areas(window) if area.type == kind]
    return max(found, key=lambda area: area.width * area.height, default=None)


def screen_areas(screen):
    """The areas of ``screen`` (a window's, or one of a workspace's ``screens``); empty when ``screen`` is None."""
    return list(screen.areas) if screen is not None else []


def window_areas(manager, *, temporary=True):
    """``(window, area)`` for every area of every live window of ``manager``."""
    return [(window, area) for window in windows(manager, temporary=temporary) for area in window.screen.areas]
