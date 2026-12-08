# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The chat bar's + menu glyphs in the running app: its top level and every group's page, in the dark and light
themes, at the normal and a small interface scale (test_native_plus_menu_glyphs pins that no destination draws the
placeholder; this captures how they look).

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account or
network. Each page is opened as a person opens it (the + button, a group's tile, Back) and captured. Checks: every
page opens. Run through ``run_native_suites.py --gui --include test_blender_plus_menu_glyphs``; the screenshots are the
proof (plus-<theme>-<scale>-<page>.png).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402
import qa_plus_menu  # noqa: E402
import qa_waits  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-plus-glyphs-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "plus-menu-glyphs.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()
PAGES = (None, "model", "inspect", "rig", "render_tools", "video_tools", "apps_settings")   # None: the top level.
RUNS = (("dark", 1.0), ("dark", 0.8), ("light", 1.0), ("light", 0.8))


def window():
    return bpy.context.window_manager.windows[0]


def chat():
    from angelo_agent import chat_view, console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return chat_view._views.get(area.session_uid, {}), next(r for r in area.regions if r.type == 'WINDOW')


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def press(rect):
    from qa_input import chat_point, press as click
    click(window(), *chat_point(chat()[1], rect))


def theme(name):
    if name == "light":
        presets = [p for folder in bpy.utils.preset_paths("interface_theme") for p in Path(folder).glob("*.xml")
                   if "light" in p.stem.lower()]
        if presets:
            bpy.ops.script.execute_preset(filepath=str(presets[0]), menu_idname="USERPREF_MT_interface_theme_presets")


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_PLUS_MENU_GLYPHS", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(key, condition, limit=15):
    since = state.setdefault("since", {}).setdefault(key, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + key)
    return False


def tick():
    try:
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out"
        from angelo_agent import director
        if state["phase"] == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            state.update(phase="run", run=0, page=0)
            return .2
        run, page = state["run"], state["page"]
        if run >= len(RUNS):
            state["phase"] = "complete"
            finish()
            return None
        name, scale = RUNS[run]
        key = "%s-%s" % (name, scale)
        if state["phase"] == "run":   # Apply the theme and scale, then open the menu.
            if name == "light":
                theme("light")
            bpy.context.preferences.view.ui_scale = scale
            state["phase"] = "open"
            return 1.0
        view, _region = chat()
        if state["phase"] == "open":
            if not qa_plus_menu.is_open(view):
                rect = next((r for r, a, v in view.get("hits", []) if a == "attach"), None)
                if rect is not None and not state.get("pressed_open"):
                    press(rect)
                    state["pressed_open"] = True
                if not wait("open-" + key, lambda: False if not qa_plus_menu.is_open(chat()[0]) else True, 10):
                    return .3
            state["phase"] = "page"
            return .4
        if state["phase"] == "page":
            group = PAGES[page]
            kind, rect = qa_plus_menu.step(view, None, None, group=group)
            if kind == "there":
                label = group or "top"
                checks["%s_%s_opens" % (key, label)] = True
                capture("plus-%s-%s.png" % (key, label))
                state["page"] = page + 1
                if state["page"] >= len(PAGES):   # Close the menu; next theme and scale.
                    for value in ('PRESS', 'RELEASE'):
                        window().event_simulate(type='ESC', value=value, x=10, y=10)
                    state.update(run=run + 1, page=0, phase="run", pressed_open=False)
                return .5
            if kind in ("open", "back") and rect is not None:
                press(rect)
            elif kind == "missing":
                checks["%s_%s_opens" % (key, group)] = False
                state["page"] = page + 1
            wait("page-%s-%s" % (key, group), lambda: False, 12)
            return .4
    except Exception as error:
        finish(error)
        return None
    return .3


import qa_input  # noqa: E402
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
