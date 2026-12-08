# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hidden-window session's app coming up for the person, and what came of it (doc/angelo/mcp_headless_window.rst).

``bring_up`` brings the window up (``headless_window_appkit`` / ``headless_window_win32`` ``show_app``), trying again
on a short tick while the switch back to a regular app doesn't take, and records what the person can see:
``{"session", "visible", "front"}``. The app's status (``external_host``) reports it as ``shown``, so the launcher's
``angelo_show`` says whether the window is up and in front, never only that it asked (break-it SHOULD-1: Windows may
refuse the foreground to an app a long-lived launcher started, and flash its taskbar button instead). No bpy at
import.
"""

SHOW_TRIES, SHOW_RETRY = 20, 0.25   # The switch back to a regular app, until it takes.
FRONT_CHECKS = (0.3, 0.7, 1.0)      # Whether it is in front, read again after these gaps (seconds).

_fact = {}


def fact():
    """What the last bring-up showed: ``{"session", "visible", "front"}``, or None before one."""
    return dict(_fact) if _fact else None


def _display():
    from .headless_window import display
    return display()


def _front(display):
    try:
        return bool(display.front())
    except Exception:   # noqa: BLE001 - unknown is never claimed as in front.
        return False


def _follow(display, delays):
    if not delays:   # Its last read: kept behind, its Dock icon asks for the person (macOS; Windows flashes the
        if not _fact.get("front"):   # taskbar button itself when it refuses the foreground). Break-it delta2 NIT-5.
            try:
                display.request_attention()
            except Exception:   # noqa: BLE001 - the answer already says it is behind.
                pass
        return
    try:
        import bpy
    except ImportError:
        return

    def check():
        _fact["front"] = _front(display)
        _follow(display, delays[1:])
    bpy.app.timers.register(check, first_interval=delays[0])


def bring_up(session, show=None, tries=SHOW_TRIES, display=None, give_up=None):
    """Bring the window up for the hidden session ``session``; ``show`` stands in for the platform's ``show_app``.
    ``give_up``: called when the last try failed (a start nobody could ever see ends instead; Codex b54b5e18e7b
    SHOULD 1)."""
    display = display or _display()
    try:
        done = (show or display.show_app)() is not False
    except Exception as error:   # noqa: BLE001 - the session is the person's either way: tried again below.
        print("Angelo: could not bring the window up:", error)
        done = False
    _fact.update(session=session, visible=done, front=done and _front(display))
    if done:   # Activation lands on a later turn of the event loop (macOS) or after the reveal's messages: read again.
        _follow(display, FRONT_CHECKS)
    if done:
        return True
    if tries <= 1:
        if give_up is not None:
            give_up()
        return False
    try:
        import bpy
        from . import timer_once
        # One timer per try, and it never repeats (``timer_once``): a timer function's False reads as "again at once"
        # in Blender, so ``bring_up(...) and None`` doubled the tries on every miss (Codex 5c943aa4dd4 SHOULD 1).
        bpy.app.timers.register(timer_once.once(bring_up, session, show, tries - 1, display, give_up),
                                first_interval=SHOW_RETRY)
    except (ImportError, AttributeError):
        if give_up is not None:   # No later tick to try again on: this was the last try.
            give_up()
    return False


def abandon(error):
    """A hidden session whose registration failed (``__init__``) ends in one state: the person's window (break-it
    delta2 S2). The session is forgotten first, so no status, record or launcher ever treats a window without a tick
    as hidden (or kills it with the person's edits); then its events and handlers go; the state folder is held as a
    window's (its record names no session), or, when another Angelo holds it, this process quits at once (nothing of
    the person's is in it yet). Only then does its window come up. Never raises."""
    import os
    from . import headless_window, headless_window_app as app, headless_window_lock, headless_window_signal
    # Facts of their own (never empty: empty would fall back to this process's environment): no session in them.
    app._state["facts"], app._state["shown"], app._state["shown_by"] = {"abandoned": "1"}, True, "registration_failed"
    for undo in (headless_window_signal.stop, app._unhook):
        try:
            undo()
        except Exception:   # noqa: BLE001 - the window still comes up.
            pass
    try:
        if headless_window_lock._held.get("fd") is not None:
            headless_window_lock.mark(None)   # Held as a window now: no session.
            held = True
        else:
            from . import ui
            held = headless_window_lock.take(ui.state_directory(), None, wait=0)
    except Exception as lock_error:   # noqa: BLE001
        print("Angelo: could not hold the state folder as a window:", lock_error)
        held = False
    if not held:   # One Angelo per state folder: another holds it, and nothing of the person's is in this one.
        print("Angelo: the hidden-window session failed and another Angelo holds the folder; this one quits:", error)
        os._exit(0)
    headless_window.fail_visible(error)


def fail_visible(error, platform=None):
    """The hidden-window session could not start in this process: its windows come up, so nothing runs that nobody
    can see (Windows; on macOS the app was never hidden yet). Never raises."""
    print("Angelo: the hidden-window session could not start; Angelo shows its window instead:", error)
    import sys
    if (platform or sys.platform) == "win32":   # Tried until the switch takes, as every reveal is (SHOULD 1); a
        try:                                    # window that never comes up ends this start: nothing is in it yet.
            from .headless_window import display
            window_display = display(platform)
            bring_up(None, window_display.show_app, display=window_display, give_up=_unseen)
        except Exception as reveal_error:   # noqa: BLE001
            print("Angelo: could not show its window:", reveal_error)


def _unseen():
    print("Angelo: the window of a start that failed could not be shown; this start ends (nothing is in it yet).")
    import os
    os._exit(0)
