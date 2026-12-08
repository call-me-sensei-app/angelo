# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A sheet taller than its window scrolls (``card_kit.turn``, ``card_kit_fit.auto_scroll``), in the running app on
the AI Providers page at a large interface scale. Real default startup, real wheel turns, Tab presses and clicks
(``Window.event_simulate``); no account or network.

2.2.0: the page's Add connection sheet with Advanced open on an API-key form ran below the Preferences window's
bottom and took no wheel (the page's host never routed one).

For the Add connection sheet (API key, Advanced open) and the Add a model server sheet, each at the first interface
scale that makes it taller than the page's region:

1. It is taller than the region, stays inside it, and draws a scroll bar; its Cancel / primary row is in view.
2. Real wheel turns over it scroll it to its end: every control comes into view, each drawn where it is hit, and the
   wheel back up returns to the top.
3. Real Tab presses walk every control: each one focused is in view when it is (its window followed it).
4. A real click on the action row reaches it (Connect with no key says to enter one, nothing saved; the model
   server's Cancel closes it).

Run through ``run_native_suites.py --gui --include test_blender_sheet_scroll``; check ``sheet-scroll.json``.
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

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_look  # noqa: E402  (the one way a suite changes the interface scale)
import qa_hit  # noqa: E402  (window pixels of a surface's points: scale and right to left)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-sheet-scroll-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "sheet-scroll.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
started = time.monotonic()
SCALES = (2.0, 2.5, 3.0)   # The first that makes the sheet taller than the page's region.
START = qa_look.current()   # The run's own look (a variant's language), put back after each case.


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    qa_look.restore(START)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_SHEET_SCROLL", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def page():
    from angelo_agent import providers_page_host
    return providers_page_host


def prefs():
    return next((w for w in bpy.context.window_manager.windows
                 if any(a.type == 'PREFERENCES' for a in w.screen.areas)), None)


def region_of(win):
    area = next(a for a in win.screen.areas if a.type == 'PREFERENCES')
    return next(r for r in area.regions if r.type == 'WINDOW')


def capture(name, win):
    path = OUT / name
    with bpy.context.temp_override(window=win):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def until(condition, limit=30):
    since = time.monotonic()
    while not condition():
        if time.monotonic() - since > limit * qa_waits.timeout_scale():
            raise AssertionError("Timed out in " + state["phase"])
        yield .2


def redraw(win):
    with bpy.context.temp_override(window=win):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN', iterations=1)


def plan():
    return page()._sheet_plan


def ui():
    return page()._sheet_ui


def window_rect(sheet_plan):
    """The sheet's scrolled window: the card's own (``card``) or a section of its own, whichever scrolls."""
    return next(iter(sheet_plan.scroll.values()))["rect"]


def offset(sheet_plan):
    return sum(ui().scroll.get(key, 0.0) for key in sheet_plan.scroll)


def inside(rect, outer):
    return (rect[0] >= outer[0] - 1 and rect[1] >= outer[1] - 1 and rect[0] + rect[2] <= outer[0] + outer[2] + 1
            and rect[1] + rect[3] <= outer[1] + outer[3] + 1)


def visible(sheet_plan, key):
    """Whether the control ``key`` is hit-testable and in view: inside the window when it lies in it, else in the card
    (the heading's x, the action row)."""
    rect = next((r for r, action, value in reversed(sheet_plan.hits) if (action, value) == key), None)
    if rect is None:
        return False
    window = window_rect(sheet_plan)
    in_band = rect[1] < window[1] + window[3] - 1 and rect[1] + rect[3] > window[1] + 1
    return inside(rect, window) if in_band else inside(rect, sheet_plan.card)


def send(win, kind, at, value='PRESS'):
    x, y = (int(v) for v in at)
    win.event_simulate(type='MOUSEMOVE', value='NOTHING', x=x, y=y)
    win.event_simulate(type=kind, value=value, x=x, y=y)


def sheet_case(name, make, primary, outcome):
    """Steps 1-4 for one sheet (``make()`` opens it), at the first scale that makes it taller than its region."""
    win = prefs()
    for scale in SCALES:
        qa_look.apply(scale=scale)
        page().open_sheet(make())
        yield .6
        yield from until(lambda: plan() is not None and plan().scale >= scale * 0.99)
        if plan().scroll:
            break
    sheet_plan, region = plan(), region_of(win)
    details[name] = {"scale": scale, "region": (region.width, region.height), "card": sheet_plan.card,
                     "full_height": sheet_plan.full_height, "windows": list(sheet_plan.scroll)}
    checks[name + "_is_taller_than_its_region"] = sheet_plan.full_height > region.height
    checks[name + "_stays_inside_the_region"] = inside(sheet_plan.card, (0, 0, region.width, region.height))
    checks[name + "_draws_a_scroll_bar"] = bool(sheet_plan.scroll) and any(
        op[0] == "shape" and op[2] == __import__("angelo_agent.ui_tokens").ui_tokens.SCROLL_THUMB for op in sheet_plan.ops)
    checks[name + "_primary_in_view"] = visible(sheet_plan, primary)
    capture(name + "-1-open.png", win)
    if not sheet_plan.scroll:
        return
    centre = qa_hit.point(qa_hit.PIXELS, region, window_rect(sheet_plan))
    hidden = [key for key in sheet_plan.focus_order if not visible(sheet_plan, key)]
    details[name]["hidden_at_open"] = hidden
    state["phase"] = name + "_wheel"
    seen = set()
    for _ in range(60):   # Real wheel turns down to the end.
        before = offset(plan())
        send(win, 'WHEELDOWNMOUSE', centre)
        yield .15
        redraw(win)
        seen.update(key for key in plan().focus_order if visible(plan(), key))
        if offset(plan()) == before:
            break
    details[name]["wheel_end"] = offset(plan())
    checks[name + "_wheel_scrolls"] = offset(plan()) > 0
    checks[name + "_wheel_reaches_every_control"] = bool(hidden) and all(key in seen for key in hidden)
    checks[name + "_hits_where_drawn_after_wheel"] = all(
        inside(r, plan().card) for r, action, value in plan().hits)
    capture(name + "-2-scrolled.png", win)
    for _ in range(60):
        before = offset(plan())
        send(win, 'WHEELUPMOUSE', centre)
        yield .1
        redraw(win)
        if offset(plan()) == before:
            break
    checks[name + "_wheel_returns_to_the_top"] = offset(plan()) == 0
    state["phase"] = name + "_tab"
    followed, order = [], list(plan().focus_order)
    for _ in order:   # Real Tab presses through every control.
        send(win, 'TAB', centre)
        yield .15
        redraw(win)
        focus = ui().focus
        followed.append((focus, visible(plan(), focus) if focus else False))
    details[name]["tab"] = followed
    checks[name + "_tab_keeps_every_control_in_view"] = bool(followed) and all(ok for _focus, ok in followed)
    checks[name + "_tab_reaches_every_control"] = {focus for focus, _ok in followed} >= set(order)
    capture(name + "-3-tab.png", win)
    state["phase"] = name + "_primary"
    import qa_input
    rect = next(r for r, action, value in reversed(plan().hits) if (action, value) == primary)
    qa_input.press(win, *qa_hit.point(qa_hit.PIXELS, region, rect))
    yield from until(lambda: page()._sheet is None or page()._sheet.status is not None, 10)
    sheet = page()._sheet
    details[name]["primary_status"] = sheet.status if sheet is not None else "closed"
    checks[name + "_primary_click_reaches_it"] = outcome(sheet)
    capture(name + "-4-primary.png", win)
    page().close_sheet("cancel")
    qa_look.restore(START)
    yield .4


def steps():
    from angelo_agent import ui_text
    details["boot"] = "waiting"
    since = time.monotonic()
    while not qa_boot.started():
        details["boot"] = qa_boot.waiting_on()
        assert time.monotonic() - since < 90 * qa_waits.timeout_scale(), "Timed out in boot"
        yield .2
    details["boot"] = "started"

    with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
        bpy.ops.angelo.settings()
    yield from until(lambda: prefs() is not None and page()._plans and prefs().session_uid in page()._modals, 30)
    state["phase"] = "connection"
    records = set(__import__("angelo_agent.ui").ui.connections().records)

    def connection():
        from angelo_agent import providers_sheet
        sheet = providers_sheet.ConnectionSheet(group="CODING", provider="ANTHROPIC", method="API_KEY")
        sheet.advanced = True   # Advanced open: Model ID under the API-key form.
        return sheet

    enter_key = ui_text.iface_("Enter an API key to create this connection")
    yield from sheet_case("connection", connection, ("submit", None),
                          lambda sheet: sheet is not None and sheet.status[1] == enter_key)
    checks["connection_nothing_saved"] = set(__import__("angelo_agent.ui").ui.connections().records) == records
    state["phase"] = "model_server"

    def model_server():
        from angelo_agent import personal_endpoint_sheet
        sheet = personal_endpoint_sheet.PersonalEndpointSheet()
        sheet.address.text = "http://localhost:11434"   # Models as a search found them: the list, runtime and name.
        sheet.found = ["model-%02d" % index for index in range(14)]
        sheet.chosen = sheet.found[:1]
        return sheet

    yield from sheet_case("model_server", model_server, ("cancel", None), lambda sheet: sheet is None)
    state["phase"] = "complete"


RUN = steps()


def tick():
    try:
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out"
        return next(RUN)
    except StopIteration:
        finish()
        return None
    except Exception as error:
        finish(error)
        return None


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
