# SPDX-FileCopyrightText: 2026 Angelo Contributors
# SPDX-License-Identifier: GPL-2.0-or-later
"""Fab's person-facing states on Linux, captured in the running app for the UI/UX audit (QA tool, not a suite).

Run on the Fab QA machine (doc/angelo/fab.rst, "Linux") in an X11 or Wayland session, with a HOME of its own so the
kept sign-in is never touched, never through run_native_suites:

    FAB_QA_LANGUAGE=de_DE angelo --factory-startup --enable-event-simulate \
        --python tests/python/angelo_agent/fab_linux_ui_capture.py

Through the Library's own controls: the Library pill, the Fab source (captured), a query and Return (Search), then
whatever Fab shows next, captured once it settles: with no supported browser installed, the refusal and what it
offers; with Chrome present and no sign-in, "Finish signing in" with its Check Sign-in button, plus the whole screen
(``FAB_QA_SCREEN_COMMAND``, default ``import -window root``) so the sign-in window Fab opened is in the record.
Nothing is signed in, bought or added. The run ends with a normal quit, which purges a profile no account was verified
in (Connection.close_normal_shutdown). Writes ``fab-linux-ui.json`` and PNGs named ``fab-<language>-<session>-<n>-<state>.png`` to
``ANGELO_QA_DIR``.
"""
import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import json
import shlex
import subprocess
import tempfile
import time
import traceback
from pathlib import Path

import bpy

import qa_boot  # noqa: E402
import qa_hit  # noqa: E402
import qa_input  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-fab-linux-ui"))
OUT.mkdir(parents=True, exist_ok=True)
LANGUAGE = os.environ.get("FAB_QA_LANGUAGE", "en_US")
QUERY = os.environ.get("FAB_QA_QUERY", "wooden barrel")
SESSION = os.environ.get("XDG_SESSION_TYPE") or ("wayland" if os.environ.get("WAYLAND_DISPLAY") else "x11")
SCREEN = shlex.split(os.environ.get("FAB_QA_SCREEN_COMMAND", "import -window root"))
LABEL = os.environ.get("FAB_QA_STATE", "run")
REPORT = OUT / ("fab-linux-ui-%s-%s-%s.json" % (LABEL, LANGUAGE, SESSION))
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "language": LANGUAGE, "session": SESSION, "states": [],
         "screenshots": []}
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def region():
    from angelo_agent import library_overlay
    return library_overlay.main_region(view3d())


def overlay():
    from angelo_agent import library_overlay
    return library_overlay.state_for(view3d())


def view():
    from angelo_agent import fab_ui
    return fab_ui.snapshot() or {}


def name(step, label):
    return "fab-%s-%s-%s-%d-%s.png" % (LABEL, LANGUAGE, SESSION, step, label)


def note_open_failures():
    """Each failed open's closed codes and the end of its traceback (no page or account data is in either)."""
    from angelo_agent import fab_host
    host = getattr(fab_host._host, "driver", None)   # Its Driver keeps the startup factory (fab_host.register).
    if host is None or getattr(host.factory, "noted", False):
        return
    original = host.factory

    def noted(*args, **kwargs):
        try:
            return original(*args, **kwargs)
        except BaseException as error:
            state.setdefault("open_failures", []).append(dict(
                type=type(error).__name__, code=getattr(error, "code", None), reason=getattr(error, "reason", None),
                cleanup_code=getattr(error, "cleanup_code", None),
                trace="".join(traceback.format_exception(error))[-1500:]))
            raise
    noted.noted = True
    host.factory = noted
    from angelo_agent import fab_browser_profile
    checked = fab_browser_profile.ProfileLease._inactive_checked

    def inactive_noted(self, program):
        wall, cpu = time.monotonic(), time.thread_time()
        try:
            return checked(self, program)
        except BaseException as error:   # What lies under PROFILE_INSPECTION_UNPROVED: closed codes and the trace.
            state.setdefault("inspection_failures", []).append(dict(
                type=type(error).__name__, code=getattr(error, "code", None), message=str(error)[:120],
                trace="".join(traceback.format_exception(error))[-900:]))
            raise
        finally:   # Wall time against this thread's own CPU time: a large gap is time spent waiting to run.
            state.setdefault("inspection_timing", []).append(dict(
                wall_s=round(time.monotonic() - wall, 3), thread_cpu_s=round(time.thread_time() - cpu, 3)))
    fab_browser_profile.ProfileLease._inactive_checked = inactive_noted


def capture(step, label):
    path = OUT / name(step, label)
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def capture_screen(step, label):
    """The whole screen (the browser window Fab opened is another program's): the session's own capture tool."""
    path = OUT / name(step, label + "-screen")
    try:
        done = subprocess.run(SCREEN + [str(path)], capture_output=True, timeout=20)
        if done.returncode == 0 and path.exists():
            state["screenshots"].append(str(path))
            return
        state.setdefault("screen_failures", []).append([label, done.returncode, done.stderr[-300:].decode(errors="replace")])
    except (OSError, subprocess.SubprocessError) as error:
        state.setdefault("screen_failures", []).append([label, type(error).__name__])


def centre(rect):
    return qa_hit.point(qa_hit.RAW, region(), rect)


def hit(action, match=lambda value: True):
    for rect, kind, value in overlay().get("hits", ()):
        if kind == action and match(value):
            return centre(rect), value
    return None


def press(action, match=lambda value: True):
    found = hit(action, match)
    if found is None:
        return None
    qa_input.press(window(), lambda: hit(action, match)[0])
    return found[1]


def type_text(text):
    x, y = centre(overlay()["rects"]["pill"])
    for char in text:
        key = 'SPACE' if char == " " else char.upper()
        window().event_simulate(type=key, value='PRESS', x=int(x), y=int(y), unicode=char)
        window().event_simulate(type=key, value='RELEASE', x=int(x), y=int(y))


def key(kind):
    x, y = centre(overlay()["rects"]["pill"])
    window().event_simulate(type=kind, value='PRESS', x=int(x), y=int(y))
    window().event_simulate(type=kind, value='RELEASE', x=int(x), y=int(y))


def record(step, label):
    current = view()
    state["states"].append(dict(step=step, label=label, status=current.get("status"),
                                reason=current.get("reason_code"),
                                buttons=sorted({kind for _rect, kind, _value in overlay().get("hits", ())})))


def wait(phase, condition, limit):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit:
        raise AssertionError("Timed out in %s (Fab status %s, reason %s, query %r)" % (
            phase, view().get("status"), view().get("reason_code"), overlay().get("query")))
    return False


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete"
    state["seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_FAB_LINUX_UI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


SETTLED = {'sign_in_required', 'error', 'unavailable', 'connected', 'cleanup_required'}


def tick():
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 600, "Run timed out"
        if phase == "boot":
            if not qa_boot.started():
                return .3
            note_open_failures()
            view_prefs = bpy.context.preferences.view
            if LANGUAGE != "en_US":
                view_prefs.language, view_prefs.use_translate_interface = LANGUAGE, True
                view_prefs.use_translate_reports = view_prefs.use_translate_tooltips = True
            view3d().tag_redraw()
            state["phase"] = "pill"
            return .8
        if phase == "pill":
            if not wait(phase, lambda: (overlay().get("rects") or {}).get("pill") is not None, 30):
                view3d().tag_redraw()
                return .2
            qa_input.press(window(), lambda: centre(overlay()["rects"]["pill"]))
            state["phase"] = "source"
            return .5
        if phase == "source":
            if not wait(phase, lambda: hit("source", lambda v: v == "fab") is not None, 30):
                view3d().tag_redraw()
                return .2
            press("source", lambda v: v == "fab")
            state["phase"] = "query"
            return .5
        if phase == "query":
            if not wait(phase, lambda: overlay().get("source") == "fab", 10):
                return .2
            view3d().tag_redraw()
            record(0, "fab-source")
            capture(0, "fab-source")
            qa_input.press(window(), lambda: centre(overlay()["rects"]["pill"]))   # Focus the search field.
            state["phase"] = "type"
            return .5
        if phase == "type":
            type_text(QUERY)
            state["phase"] = "search"
            return .8
        if phase == "search":
            view3d().tag_redraw()
            if not wait(phase, lambda: (overlay().get("query") or "").strip() == QUERY and hit("fab_search") is not None,
                        10):
                return .3
            state["request_before"] = view().get("request_id")
            press("fab_search")   # Search connects, which opens the sign-in window when nothing is signed in.
            state["searched_at"] = time.monotonic()
            state["phase"] = "settle"
            return 1.0
        if phase == "settle":
            view3d().tag_redraw()
            if not wait(phase, lambda: view().get("status") in SETTLED and view().get("search_status") != "searching"
                        and view().get("request_id") != state["request_before"], 120):   # This click's own request.
                return .5
            state["settled_s"] = round(time.monotonic() - state["searched_at"], 2)
            state["phase"] = "after"
            return 4.0   # Let the browser window, if any, map and paint.
        if phase == "after":
            view3d().tag_redraw()
            label = {"sign_in_required": "signed-out"}.get(view().get("status"), "refused-" + str(view().get("reason_code")))
            record(1, label)
            capture(1, label)
            capture_screen(1, label)
            state["browser_opened"] = view().get("status") == "sign_in_required"
            if state["browser_opened"]:
                state["phase"] = "check"
                return .3
            state["phase"] = "complete"
            finish()
            return None
        if phase == "check":   # Check Sign-in, never signed in: its hit is required, never optional.
            view3d().tag_redraw()
            if not wait(phase, lambda: hit("fab_connect") is not None, 10):
                return .3
            state["request_before"] = view().get("request_id")
            press("fab_connect")
            state["phase"] = "checked"
            state["checked_at"] = time.monotonic()
            return 3.0
        if phase == "checked":
            view3d().tag_redraw()
            if not wait(phase, lambda: view().get("status") in SETTLED
                        and view().get("request_id") != state["request_before"], 60):
                return .5
            label = "check-" + str(view().get("status")) + "-" + str(view().get("reason_code"))
            record(2, label)
            capture(2, label)
            capture_screen(2, label)
            state["phase"] = "complete"
            finish()
            return None
    except BaseException as error:  # noqa: BLE001
        finish(error)
        return None
    return .5


bpy.app.timers.register(tick, first_interval=2.0)
