# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A drawn overlay takes every interaction inside it (2.2.0 final audit, overlay click-through), by real window events.

* **The picture viewer's chrome** (``markup_layout.covered``): in Markup with the Pen, a press and release on the
  palette's padding (between its swatches) and on the bar's padding draw no mark and leave the palette open; the
  wheel there zooms nothing. Controls: a wheel on the picture zooms it, a drag on it draws a mark (the events land).
* **The AI Providers page's ⋯ menu** (``providers_menu_input``), opened by a real click on a connection's ⋯ button:
  Tab and Shift+Tab move the menu's own focus, never the page's; the wheel inside the menu scrolls nothing (control:
  the same wheel outside it scrolls the page); a right press inside keeps it open, a right press outside closes it.
  Each check starts from the menu freshly open, nothing focused, so none rides on an earlier one.

Points come from each surface's layout through ``qa_hit`` (both surfaces are region pixels mirrored right to left:
``PIXELS``), so the Arabic variant presses the mirrored controls. Each step waits for the surface to handle its events
before reading the state. Default Director startup, stand-in Claude connected; no provider, account or inference. Run
through ``run_native_suites.py --gui --include test_blender_overlay_input_gui``; ``overlay-input.json`` has
``success`` and ``phase == "complete"``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-overlay-input-qa"))
OUT.mkdir(parents=True, exist_ok=True)
import fake_provider_cli  # noqa: E402
import qa_boot  # noqa: E402
import qa_hit  # noqa: E402
import qa_input  # noqa: E402
from angelo_agent import product_env  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')
os.environ["ANGELO_FAKE_CLI_STATE"] = str(OUT / "fake-cli")
os.environ["PATH"] = str(fake_provider_cli.install(OUT / "bin")) + os.pathsep + os.environ.get("PATH", "")
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
LANGUAGE = os.environ.get("ANGELO_OVERLAY_QA_LANGUAGE", "")
REPORT = OUT / "overlay-input.json"
state = {"phase": "boot", "success": False, "checks": {}, "steps": {}, "language": LANGUAGE}
started = time.monotonic()


def main_window():
    return bpy.context.window_manager.windows[0]


def viewer():
    from angelo_agent import markup_overlay
    return markup_overlay.current()


def viewer_region():
    shown = viewer()
    area = next(a for a in main_window().screen.areas if shown is not None and a.session_uid == shown.area)
    return next(r for r in area.regions if r.type == 'WINDOW')


def redraw(window):
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN', iterations=1)


def free_point(rect, hits, step=2.0, margin=2.0):
    """A point inside ``rect`` (x, y, w, h) on no hit (with ``margin`` around each): the overlay's padding."""
    x0, y0, w, h = rect
    y = y0 + h / 2.0
    for row in (0.5, 0.15, 0.85):
        y = y0 + h * row
        x = x0 + margin
        while x < x0 + w - margin:
            if not any(rx - margin <= x <= rx + rw + margin and ry - margin <= y <= ry + rh + margin
                       for (rx, ry, rw, rh), *_rest in hits):
                return x, y
            x += step
    raise AssertionError("no padding found in %r" % (rect,))


def at_window(region, x, y):
    return tuple(int(v) for v in qa_hit.xy(qa_hit.PIXELS, region, x, y))


def send(window, kind, value, x, y, **extra):
    window.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    window.event_simulate(type=kind, value=value, x=x, y=y, **extra)


# --- The picture viewer -------------------------------------------------------------------------------------------

def markup_snapshot():
    shown = viewer()
    if shown is None:
        return {"open": False}
    view = shown.session.view
    return {"open": True, "mode": shown.session.mode, "marks": len(shown.session.doc.marks),
            "palette": bool(shown.palette), "view": (round(view.scale, 6), round(view.left, 3), round(view.top, 3))}


def open_viewer():
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.angelo.markup_picture('INVOKE_DEFAULT')


def click_markup(action, value=None):
    def run():
        redraw(main_window())
        rect = next((r for r, a, v in viewer().plan["hits"] if a == action and (value is None or v == value)), None)
        assert rect is not None, "not drawn: %s %s" % (action, value)
        qa_input.press(main_window(), *at_window(viewer_region(), rect[0] + rect[2] / 2, rect[1] + rect[3] / 2))
    return run


def chrome_point(which):
    redraw(main_window())
    plan = viewer().plan
    return at_window(viewer_region(), *free_point(plan[which], plan["hits"]))


def press_on(which):
    def run():
        x, y = chrome_point(which)
        send(main_window(), 'LEFTMOUSE', 'PRESS', x, y)
        main_window().event_simulate(type='LEFTMOUSE', value='RELEASE', x=x, y=y)
    return run


def wheel_on(which):
    def run():
        if which == "palette_rect" and not viewer().palette:   # Set up, not tested: an earlier step may close it.
            viewer().palette = True
        if which == "picture":
            r = viewer_region()
            x, y = qa_hit.ipoint(qa_hit.RAW, r, (0, 0, r.width, r.height))
        else:
            x, y = chrome_point(which)
        send(main_window(), 'WHEELUPMOUSE', 'PRESS', x, y)
    return run


def drag_on_picture():
    r = viewer_region()
    centre = qa_hit.ipoint(qa_hit.RAW, r, (0, 0, r.width, r.height))
    points = [(centre[0] + dx, centre[1] + dy) for dx, dy in ((-60, -30), (-30, -10), (0, 10), (30, 20))]
    qa_input.send(main_window(), qa_input.stroke_path(points))


# --- The AI Providers page's ⋯ menu -------------------------------------------------------------------------------

def prefs_window():
    return next((w for w in bpy.context.window_manager.windows if any(a.type == 'PREFERENCES' for a in w.screen.areas)),
                None)


def page_region():
    area = next(a for a in prefs_window().screen.areas if a.type == 'PREFERENCES')
    return next(r for r in area.regions if r.type == 'WINDOW')


def page():
    from angelo_agent import providers_page_host
    return providers_page_host


def page_snapshot():
    window = prefs_window()
    if window is None:
        return {"open": False}
    region = page_region()
    plan = page().plan_for(region)
    ui = page()._ui.get(region.session_uid)
    menu = page()._menu
    menu_plan = menu.get("plan") if menu else None
    return {"open": True, "page_focus": getattr(ui, "focus", None), "card_y": round(plan.card[1], 2) if plan else None,
            "menu": menu is not None, "menu_focus": menu["ui"].focus if menu and "ui" in menu else None,
            "menu_order": list(menu_plan.focus_order) if menu_plan else [], "sheet": page()._sheet is not None}


def open_settings():
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.angelo.settings()


def visible_menu_button(value=False):
    """A connection's ⋯ button drawn wholly inside the page's region now (its rect; ``value``: its connection), or
    None (the page may be scrolled)."""
    region = page_region()
    plan = page().plan_for(region)
    found = next(((r, v) for r, a, v in (plan.hits if plan else ()) if a == "menu" and r[1] >= 0
                  and r[1] + r[3] <= region.height), None)
    return found if value or found is None else found[0]


def scroll_to_a_menu_button():
    """The page scrolled, a page at a time from its top, until a connection's ⋯ button is shown."""
    window, region = prefs_window(), page_region()
    area = next(a for a in window.screen.areas if a.type == 'PREFERENCES')
    with bpy.context.temp_override(window=window, area=area, region=region):
        for _ in range(12):
            bpy.ops.view2d.scroll_up(page=True)
    for _ in range(24):
        redraw(window)
        if visible_menu_button() is not None:
            return
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.view2d.scroll_down(page=True)


def click_menu_button():
    region = page_region()
    found = visible_menu_button(value=True)
    assert found is not None, "no connection's ⋯ button shown on the page"
    rect, state["menu_id"] = found
    qa_input.press(prefs_window(), lambda: qa_hit.ipoint(qa_hit.PIXELS, region, visible_menu_button() or rect))


def menu_point(outside=False):
    region = page_region()
    plan = page()._menu["plan"]
    if outside:   # On the page, on none of its controls, away from the menu.
        page_plan = page().plan_for(region)
        x, y = free_point((8, 8, region.width - 16, 40), list(page_plan.hits) + [(tuple(plan.card), None, None)])
        return at_window(region, x, y)
    return at_window(region, *free_point(plan.card, plan.hits))


def fresh_menu():
    """Set up, not tested: the menu open for the connection the click opened it for, nothing focused on the page or
    in the menu, so each check reads its own events alone."""
    region, host = page_region(), page()
    ui = host._ui.get(region.session_uid)
    if ui is not None:
        ui.focus = None
    host._keyboard.discard(region.session_uid)
    if host._menu is None or host._menu.get("id") != state["menu_id"]:
        host._menu = None
        host._open_menu(state["menu_id"])
    else:
        host._menu.setdefault("ui", __import__("angelo_agent.card_kit").card_kit.UiState()).focus = None
        host._menu["keyboard"] = False
    redraw(prefs_window())


def wheel_kind():
    """The wheel that can scroll the page now: down while content lies below the region, else up."""
    return 'WHEELDOWNMOUSE' if page().plan_for(page_region()).card[1] < 0 else 'WHEELUPMOUSE'


def menu_key(kind, **mods):
    def run():
        fresh_menu()
        x, y = menu_point()
        send(prefs_window(), kind, 'PRESS', x, y, **mods)
        prefs_window().event_simulate(type=kind, value='RELEASE', x=x, y=y, **mods)
    return run


def menu_wheel(outside=False):
    def run():
        fresh_menu()
        x, y = menu_point(outside)
        send(prefs_window(), wheel_kind(), 'PRESS', x, y)
    return run


def right_press(outside):
    def run():
        fresh_menu()
        x, y = menu_point(outside)
        send(prefs_window(), 'RIGHTMOUSE', 'PRESS', x, y)
        prefs_window().event_simulate(type='RIGHTMOUSE', value='RELEASE', x=x, y=y)
    return run


def unchanged_marks(b, a):
    return a["open"] and a["marks"] == b["marks"] and a["mode"] == "markup"


STEPS = (
    # (name, surface snapshot, run, test(before, after), wait)
    ("viewer_opens", markup_snapshot, open_viewer, lambda b, a: a["open"], 6.0),
    ("markup_mode", markup_snapshot, click_markup("mode", "markup"), lambda b, a: a["mode"] == "markup", 4.0),
    ("palette_opens", markup_snapshot, click_markup("palette"), lambda b, a: a["palette"], 4.0),
    ("palette_padding_press_draws_nothing", markup_snapshot, press_on("palette_rect"),
     lambda b, a: unchanged_marks(b, a) and a["palette"], 2.0),
    ("palette_wheel_zooms_nothing", markup_snapshot, wheel_on("palette_rect"),
     lambda b, a: a["view"] == b["view"], 2.0),
    ("bar_padding_press_draws_nothing", markup_snapshot, press_on("bar_rect"),
     lambda b, a: unchanged_marks(b, a), 2.0),
    ("bar_wheel_zooms_nothing", markup_snapshot, wheel_on("bar_rect"), lambda b, a: a["view"] == b["view"], 2.0),
    # Controls: the same events on the picture land (the steps above are not vacuous).
    ("control_picture_wheel_zooms", markup_snapshot, wheel_on("picture"), lambda b, a: a["view"] != b["view"], 4.0),
    ("control_picture_drag_draws", markup_snapshot, drag_on_picture, lambda b, a: a["marks"] == b["marks"] + 1, 4.0),
    ("settings_open", page_snapshot, open_settings,
     lambda b, a: a["open"] and prefs_window().session_uid in page()._modals and page().plan_for(page_region()), 10.0),
    ("menu_button_shown", page_snapshot, scroll_to_a_menu_button, lambda b, a: visible_menu_button() is not None, 4.0),
    ("menu_opens_by_a_click", page_snapshot, click_menu_button, lambda b, a: a["menu"] and a["menu_order"], 6.0),
    ("tab_moves_the_menus_focus_only", page_snapshot, menu_key('TAB'),
     lambda b, a: a["menu"] and a["page_focus"] is None and a["menu_focus"] in a["menu_order"], 3.0),
    ("shift_tab_too", page_snapshot, menu_key('TAB', shift=True),
     lambda b, a: a["menu"] and a["page_focus"] is None and a["menu_focus"] in a["menu_order"], 3.0),
    ("menu_wheel_scrolls_nothing", page_snapshot, menu_wheel(),
     lambda b, a: a["menu"] and a["card_y"] == b["card_y"] and a["page_focus"] is None, 2.0),
    ("control_wheel_outside_scrolls_the_page", page_snapshot, menu_wheel(outside=True),
     lambda b, a: a["card_y"] != b["card_y"], 4.0),
    ("right_press_inside_keeps_it", page_snapshot, right_press(False),
     lambda b, a: a["menu"] and a["page_focus"] is None and not a["sheet"], 2.0),
    ("right_press_outside_closes_it", page_snapshot, right_press(True), lambda b, a: not a["menu"], 3.0),
)


def save():
    REPORT.write_text(json.dumps(state, indent=2, default=str))


def capture(name, window):
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(OUT / name))


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state["phase"] = "complete"
        state["success"] = bool(state["steps"]) and all(s["passed"] for s in state["steps"].values()) \
            and len(state["steps"]) == len(STEPS)
    state["failed_steps"] = [name for name, s in state["steps"].items() if not s["passed"]]
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    save()
    print("ANGELO_OVERLAY_INPUT", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 360, "Overlay input fixture timed out in " + state["phase"]
        from angelo_agent import director, ui
        if state["phase"] == "boot":
            if not director.is_director(main_window()) or not qa_boot.started():
                return .2
            if LANGUAGE:
                import qa_look   # The one way a suite changes the interface language (its variant's).
                qa_look.apply(language=LANGUAGE)
            __import__("angelo_agent.grant_guard").grant_guard.stand_in().quick_connect(mode="claude_subscription")
            state["phase"] = "connect"
            return .2
        if state["phase"] == "connect":
            if not ui.connection_available():
                return .2
            state["phase"], state["index"], state["pending"] = "step", 0, None
            return .5
        if state["phase"] == "step":
            if state["pending"]:
                name, snap, test, before, sent, wait = state["pending"]
                after = snap()
                try:
                    passed = bool(test(before, after))
                except Exception:   # noqa: BLE001 - a surface not there yet reads as not yet.
                    passed = False
                if not passed and time.monotonic() - sent < wait:
                    return .1   # Events take a few event-loop passes to be handled.
                state["steps"][name] = {"passed": passed, "before": before, "after": after}
                state["pending"] = None
                state["index"] += 1
                window = prefs_window() if snap is page_snapshot and prefs_window() else main_window()
                capture("%02d-%s.png" % (state["index"], name), window)
                save()
                if not passed and name in ("viewer_opens", "markup_mode", "settings_open", "menu_button_shown",
                                           "menu_opens_by_a_click"):
                    finish()   # A setup step: what follows would read nothing.
                    return None
            if state["index"] >= len(STEPS):
                finish()
                return None
            name, snap, run, test, wait = STEPS[state["index"]]
            before = snap()
            try:
                run()
            except Exception as error:   # noqa: BLE001 - this step fails (a control not drawn); the rest still run.
                state["steps"][name] = {"passed": False, "before": before, "error": repr(error)}
                state["index"] += 1
                save()
                return .2
            state["pending"] = (name, snap, test, before, time.monotonic(), wait)
            return .4
    except Exception as error:   # noqa: BLE001
        finish(error)
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5, persistent=True)
