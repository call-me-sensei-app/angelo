# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's launch while a hidden session holds the state folder and the person must choose
(mcp_headless_window.rst, "The person's launch").

``headless_window_lock.hand_over(defer=True)`` answers a ``Choice`` where it used to ask with the platform's dialog.
Angelo's add-on then registers nothing else (no chats, no CLI listener, no layout: the folder is not this launch's),
``angelo_default_layout`` stops its start-up (``waiting``), and this module shows Angelo's card (``headless_busy_card``)
over the window's 3D view, made to fill the window, with Blender's splash closed:

* **Bringing up** (``Choice.revealing``): the card says so while the reveal this launch asked for is followed on a
  timer, so the window never waits on its main thread (break-it NIT-4). The session's window coming up ends this
  launch; the folder freeing (it ended instead) starts Angelo again; otherwise, after ``REVEAL_SECONDS``, the card
  asks, or, when the reveal couldn't be delivered, says this launch can't reach it (break-it SHOULD-2).
* **Quit This Launch** (Escape, Return, the window's close): the reveal is withdrawn and the launch exits.
* **End That Work**: the session stops, saves beside its source and quits (``Choice.end``/``step``, followed on a
  timer so the card's spinner turns); once the folder is free this launch starts Angelo again as the person launched
  it and exits, so Angelo's start-up runs in its usual order. If it can't be ended the card says so and offers Quit.

Never stuck: an error on the card's path, no 3D view to show it over, or ``DRAW_FRAMES`` frames drawn in the area this
card shows in without it ever laid out falls back to the platform dialog the launch used before
(``headless_window_lock.ask``), with the same outcomes, followed on timers too (break-it NIT-3). Frames count only
while card_host shows this very card (break-it delta3 NIT-1), so a card that never leaves card_host's queue falls back
at ``BACKSTOP`` seconds, the last resort of a window that never draws it.
"""

import atexit
import os
import subprocess
import sys
import time

DRAW_FRAMES = 30   # Frames the window draws, after the card was asked for, without it laid out: it can't draw.
BACKSTOP = 60.0    # Seconds: only a window that never draws a frame waits this long for the platform dialog.
STEP = 0.25        # How often the reveal and End That Work are followed.
_state = {"choice": None, "card": None, "since": None, "acted": False, "maximized": False, "why": set(),
          "frames": 0, "asked_at": None, "fell_back": False, "handle": None}


def waiting():
    """Whether this launch waits for the person's choice (``angelo_default_layout`` stops its start-up then)."""
    return _state["choice"] is not None


def begin(choice, platform=None):
    """Ask the person about ``choice`` (a ``headless_window_lock.Choice``) with Angelo's card."""
    import bpy
    _state.update(choice=choice, since=None, acted=False, platform=platform or sys.platform, frames=0, asked_at=None,
                  fell_back=False)
    atexit.register(_closed)   # The window closed without an answer: as Quit (a signal or event only, never bpy).
    if choice.revealing:
        bpy.app.timers.register(_await_reveal, first_interval=STEP)
    try:
        from . import card_host, chat_view, headless_busy_card, studio_workspaces
        chat_view.reload_fonts()   # The card draws with the canvas's fonts and fill shader (no chat registers).
        card_host.register()
        studio_workspaces.no_startup_build()   # This launch builds no tabs: its card never waits for them.
        _state["card"] = card = headless_busy_card.BusyCard(choice.app, choice.busy, _Actions(), _state["platform"],
                                                            _backdrop())
        if choice.revealing and choice.busy:   # Only a delivered reveal says it comes up (break-it delta2 S5): one
            card.set_phase(headless_busy_card.REVEALING)   # that can't be reached is said so at once, while the
        # folder freeing is still followed (``_await_reveal``), so a session that ends meanwhile starts Angelo again.
        _state["handle"] = bpy.types.SpaceView3D.draw_handler_add(_frame, (), 'WINDOW', 'POST_PIXEL')
        bpy.app.timers.register(_show, first_interval=0.05)
    except Exception as error:   # noqa: BLE001 - the person is asked either way.
        print("Angelo: the busy card can't show; asking with the platform's dialog:", error)
        _fallback()


def _frame():
    """A frame of this card's 3D view while card_host shows this card there: a card that stays unlaid-out over these
    frames can't draw. Frames of any other view (the start-up's own), or of another card, never count."""
    import bpy
    from . import card_host
    active, area = card_host._active, bpy.context.area
    if (active is not None and active.card is _state.get("card") and area is not None
            and area.session_uid == active.area):
        _state["frames"] += 1


def _await_reveal():
    """The reveal, followed (``Choice.reveal_step``): ends this launch, starts Angelo again, or asks."""
    choice = _state["choice"]
    if _state["acted"] or choice is None:
        return None
    try:
        waited = choice.reveal_step()
    except Exception as error:   # noqa: BLE001 - the person is asked.
        print("Angelo: following the reveal failed:", error)
        waited = "ask"
    if waited is None:
        return STEP
    if waited == "free":
        _restart()   # It ended instead: the folder is this launch's; Angelo starts in its usual order.
    elif waited == "revealed":
        _state["acted"] = True
        _exit()   # The session's window is the person's: one Angelo per state folder.
    elif _state["fell_back"]:
        _ask_platform()
    elif _state["card"] is not None:
        from . import headless_busy_card
        _state["card"].set_phase(headless_busy_card.ASK)
    return None


def _backdrop():
    """Angelo's empty viewport colour (``angelo_default_layout.cover_color``)."""
    layout = sys.modules.get("angelo_default_layout")
    try:
        return layout.cover_color()
    except Exception:   # noqa: BLE001 - the dark default.
        return (0.157, 0.157, 0.157, 1.0)


def _show():
    """Until the card is up: Blender's splash closed, the 3D view filling the window, the card asked for."""
    from . import card_host
    if _state["acted"] or _state["fell_back"]:
        return None
    try:
        card = _state["card"]
        if card_host.is_active("headless_busy") and card.laid_out:
            return None   # Up and drawn.
        if _state["since"] is None:   # Counted from the first try: a start-up still busy then never uses it up.
            _state["since"] = time.monotonic()
        drawn = _state["frames"] - (_state["asked_at"] if _state["asked_at"] is not None else _state["frames"])
        if drawn > DRAW_FRAMES or time.monotonic() - _state["since"] > BACKSTOP:
            print("Angelo: the busy card did not draw (%d frames); asking with the platform's dialog." % drawn)
            _fallback()
            return None
        window = _window()
        if window is None:
            _note("no window yet")   # i18n: a log line (stdout) only, never shown
            return 0.1
        _fill(window)
        if not card_host.queued("headless_busy") and not card_host.is_active("headless_busy"):
            card_host.request(_state["card"])
            if _state["asked_at"] is None:
                _state["asked_at"] = _state["frames"]
        if not card_host.pump(lambda: True):
            _note("card_host has not shown it yet")   # i18n: a log line (stdout) only, never shown
        return 0.05
    except Exception as error:   # noqa: BLE001
        print("Angelo: the busy card failed; asking with the platform's dialog:", error)
        _fallback()
        return None


def _note(why):
    """Why the card isn't up yet, said once per reason (a fallback says what kept the card away)."""
    if why not in _state["why"]:
        _state["why"].add(why)
        print("Angelo: the busy card waits: %s (%.1f s)" % (why, time.monotonic() - (_state["since"] or 0.0)))


def _window():
    import bpy
    from . import live_windows
    # Every window: the 3D view made to fill it puts it on a temporary screen, which temporary=False leaves out.
    windows = live_windows.windows(bpy.context.window_manager)
    return windows[0] if windows else None


def _fill(window):
    """Blender's splash closed and the largest 3D view made to fill the window (headers and side panels hidden)."""
    import bpy
    from . import live_windows, splash_setup
    splash_setup.close_popups(window)
    if _state["maximized"]:
        return
    areas = [a for a in live_windows.areas(window) if a.type == 'VIEW_3D']
    area = max(areas, key=lambda a: a.width * a.height, default=None)
    if area is None:
        raise RuntimeError("no 3D view to show the card over")
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.screen.screen_full_area(use_hide_panels=True)
    _state["maximized"] = True


class _Actions:
    def quit(self):
        _quit()

    def end(self):
        _state["choice"].end()
        import bpy
        bpy.app.timers.register(_follow, first_interval=STEP)


def _follow():
    """End it, followed: ``None`` from the choice while the session still ends."""
    from . import headless_busy_card
    try:
        outcome = _state["choice"].step()
    except Exception as error:   # noqa: BLE001 - an error is a failed end: the person can quit.
        print("Angelo: ending the hidden session failed:", error)
        outcome = "kept"
    if outcome is None and _state["choice"].revealing and _state["card"] is not None and not _state["fell_back"] \
            and not _state["acted"]:   # A show won over the end: its window, followed as this launch's reveal on
        _state["card"].set_phase(headless_busy_card.REVEALING)   # the card; the dialog's path follows it in step().
        import bpy
        bpy.app.timers.register(_await_reveal, first_interval=STEP)
        return None
    if outcome is None:
        return STEP   # card_host keeps the animated card's spinner turning.
    if outcome == "ended":
        _restart()
        return None
    if outcome == "revealed":   # Its window came up with the work (a final save that failed): it is the person's.
        _exit()
        return None
    if _state["fell_back"]:   # No card to say so: the platform's dialog tells the person, then this launch ends.
        from . import headless_window_lock
        headless_window_lock.ask(_state["choice"].app, failed=True)   # Reached, but it couldn't be ended.
        _exit()
        return None
    _state["card"].set_phase(headless_busy_card.FAILED)
    return None


def _quit():
    _state["acted"] = True
    try:
        _state["choice"].quit()
    finally:
        _exit()


def _closed():
    if not _state["acted"] and _state["choice"] is not None:
        _state["acted"] = True
        _state["choice"].quit()


def relaunch_command(binary, argv, platform=None):
    """The person's launch again: the same program and arguments (a file they opened included)."""
    return [binary] + list(argv[1:])


def _restart():
    """The folder is this launch's: release it and start Angelo again as the person launched it, then exit."""
    import bpy
    from . import app_launch, headless_window_lock
    _state["acted"] = True
    headless_window_lock.release()
    command = relaunch_command(bpy.app.binary_path, sys.argv, _state["platform"])
    # Another Angelo: on Linux the launcher's library folder and preload come back (app_launch.child_environment).
    options = {"stdin": subprocess.DEVNULL, "stdout": subprocess.DEVNULL, "stderr": subprocess.DEVNULL,
               "close_fds": True, "env": app_launch.child_environment(None, command[0], _state["platform"])}
    if _state["platform"] == "win32":
        options["creationflags"] = 0x00000008 | 0x00000200   # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    else:
        options["start_new_session"] = True
    try:
        subprocess.Popen(command, **options)
    except OSError as error:
        print("Angelo: could not start Angelo again; open it yourself:", error)
    _exit()


def _fallback():
    """The platform's dialog asks instead (the launch's behaviour before 2.2.0), with the same outcomes, followed on
    timers as the card is: the window never waits on its main thread (break-it NIT-3)."""
    _state["fell_back"] = True
    try:   # The card, if it ever showed (its module needs Blender's GPU; never needed to ask).
        from . import card_host
        card_host.close("replaced", wake=False)
    except Exception:   # noqa: BLE001
        pass
    if not _state["choice"].revealing:   # Still bringing the session up: ``_await_reveal`` asks when it's time.
        _ask_platform()


def _ask_platform():
    from . import headless_window_lock
    _state["acted"] = True
    choice = _state["choice"]
    if not headless_window_lock.ask(choice.app, busy=choice.busy):
        choice.quit()
        _exit()
        return
    choice.end()
    try:
        import bpy
        bpy.app.timers.register(_follow, first_interval=STEP)
    except (ImportError, AttributeError):   # No timers (never in a GUI launch): followed here instead.
        while (outcome := choice.step()) is None:
            time.sleep(STEP)
        if outcome == "ended":
            _restart()
        _exit()


def end():
    """The add-on is disabled in a launch that waited (Blender's quit, the window's own close button included): only
    the card was registered. The person's choice comes first: closing this launch is Quit This Launch (``_closed``),
    so a reveal it asked for is withdrawn before the choice goes (Codex b54b5e18e7b MUST 4). Idempotent."""
    try:
        _closed()
    except Exception as error:   # noqa: BLE001 - the card still goes.
        print("Angelo: could not withdraw this launch's reveal:", error)
    from . import card_host
    try:
        card_host.unregister()
    except (RuntimeError, ValueError):
        pass
    if _state["handle"] is not None:
        import bpy
        bpy.types.SpaceView3D.draw_handler_remove(_state["handle"], 'WINDOW')
        _state["handle"] = None
    _state["choice"] = None


def _exit():
    """This launch ends; the hidden session (or the relaunched Angelo) is the person's Angelo."""
    print("Angelo: this launch ends; the Angelo working for the app keeps the folder.")
    os._exit(0)
