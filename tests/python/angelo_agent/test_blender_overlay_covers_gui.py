# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Media Studio's notice takes every press inside it, in the running app, through the window as a person presses
(2.2.0 final audit of F5final16: the notice painted over the columns but only its close strip took a click, so a click
on its sentence ran the control under it; studio.py's notice, studio_input's click).

The control is Generate, made ready with a fixture connection (no key, no network: the transport is replaced and
nothing is confirmed). A three-row notice is shown, then:

* no Studio hit and no C consent region lies under the notice except its close (every point of it sampled);
* the pointer over it hovers nothing;
* the person's press on the notice, where Generate is drawn without one, runs nothing: no Generate confirmation;
* the press on its close clears it (the press path works here: the check above is not vacuous);
* with the notice shown, Generate is still drawn whole and its press opens its confirmation (the notice's height is
  kept clear below the columns, so nothing is hidden behind it).

Negative control: the add-on of F5final16 (6434e7ca097) fails the first three checks (a press on the notice opened
Generate's confirmation). Run: run_native_suites.py --gui --include test_blender_overlay_covers_gui (report
overlay-covers.json).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils
import bpy

assert not bpy.app.background
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-overlay-covers-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_STATE_DIR=str(OUT / "state"), ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_LIBRARY_DIR=str(OUT / "library"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
from angelo_agent import ui, studio, studio_input, grant_guard  # noqa: E402
from angelo_agent.api_connections import CheckResult  # noqa: E402
from angelo_agent.editor_registry import GENERATIVE_AI  # noqa: E402
from angelo_agent.provider_registry import SPECS  # noqa: E402
import qa_canvas_grant  # noqa: E402
import qa_hit  # noqa: E402
import qa_input  # noqa: E402

LANGUAGE = os.environ.get("ANGELO_OVERLAY_QA_LANGUAGE", "")   # The Arabic variant's "ar_EG": Studio mirrors.
SHORT_PIXELS = 300   # The "over" variant's Studio area height: below where the notice is kept clear (studio_notice).
LAYOUT = os.environ.get("ANGELO_OVERLAY_QA_LAYOUT", "clear")   # The layout the variant's window must give: "clear"
# (the notice kept clear below the columns) or "over" (an editor too short: over the columns' bottom).
if LANGUAGE:
    import qa_look   # The one way a suite changes the interface language (test_native_gui_look_pin).
    qa_look.apply(language=LANGUAGE)
ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.view.show_splash = False
state = {"phase": "boot", "checks": {}, "details": {}, "success": False,
         "fixture": "Local fixture connection only; no key, network or provider call"}
pointer = None
calls, activated, regions = [], [], {}
NOTICE = ("A long notice that wraps to every row Media Studio gives it, so its strip is as tall as it ever is: "
          "the provider refused this request for a reason that takes many words to say, and then some more words, "
          "and more again, until the sentence is cut.")

_activate = studio_input.ANGELO_OT_studio_input.activate


def recording_activate(context, state_, area_, region_, target, keyed=None):
    activated.append((target[1], target[2]))
    return _activate(context, state_, area_, region_, target, keyed)


studio_input.ANGELO_OT_studio_input.activate = staticmethod(recording_activate)
_canvas_regions = grant_guard.canvas_regions


def recording_regions(window, region, surface, hits, *args, **kwargs):
    if str(surface).startswith("studio:"):
        regions["hits"] = list(hits)
    return _canvas_regions(window, region, surface, hits, *args, **kwargs)


grant_guard.canvas_regions = recording_regions
_modal = studio_input.ANGELO_OT_studio_input.modal
seen = []   # The presses Studio's input received (a dropped event never passes the "runs nothing" check).


def recording_modal(self, context, event):
    if event.type == 'LEFTMOUSE' and event.value == 'PRESS':
        seen.append((event.mouse_x, event.mouse_y))
    return _modal(self, context, event)


studio_input.ANGELO_OT_studio_input.modal = recording_modal


def window():
    return bpy.context.window_manager.windows[0]


def area():
    """The Studio's area: the one switched to it, else (a layout rebuilt under the suite) whichever shows Studio now."""
    global pointer
    found = next((a for a in window().screen.areas if a.as_pointer() == pointer), None) or next(
        (a for a in window().screen.areas if studio.is_studio(a)), None)
    assert found is not None, "No area shows Media Studio"
    pointer = found.as_pointer()
    return found


def region():
    return next(r for r in area().regions if r.type == 'WINDOW')


def redraw():
    with bpy.context.temp_override(window=window(), area=area(), region=region()):
        area().tag_redraw()
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
    assert studio.last_error is None, studio.last_error


def inside(rect, x, y):
    return rect[0] <= x <= rect[0] + rect[2] and rect[1] <= y <= rect[1] + rect[3]


def overlap(a, b):
    return min(a[0] + a[2], b[0] + b[2]) > max(a[0], b[0]) and min(a[1] + a[3], b[1] + b[3]) > max(a[1], b[1])


def generate_dialog_open():
    """Whether the confirmation drawn now is Generate's (its operator's label, in the interface language)."""
    from _bpy import _angelo_jobs
    label = "Generate with API Credits"   # studio_ops.ANGELO_OT_studio_generate.bl_label
    names = {label, bpy.app.translations.pgettext_iface(label), bpy.app.translations.pgettext_iface(label, "Operator")}
    texts = [str(text) for text in _angelo_jobs.close_dialog_texts()]
    state["details"].setdefault("dialog_texts", texts[:4])
    return any(name in text for text in texts for name in names)


def kept_clear(view):
    """Whether the notice is kept clear below the columns now (F5final16's never was)."""
    try:
        from angelo_agent import studio_notice
    except ImportError:
        return False
    scale = view.get("scale") or 1.0
    return studio_notice.measure(view, region().width / scale, region().height / scale)[2]


def cover(view):
    """The notice's rectangle, layout units, as Studio draws it now."""
    scale = view.get("scale") or 1.0
    width, height = region().width / scale, region().height / scale
    try:
        from angelo_agent import studio_notice
    except ImportError:   # The negative control's add-on: the notice as F5final16 drew it (studio.py).
        from angelo_agent import chat_view as canvas
        from angelo_agent.display_text import shown
        from angelo_agent.studio_state import notice_rows
        rows = notice_rows(shown(view["notice"]), lambda part: canvas.measure(part, 11), max(100, width - 58))
        return (14, 15, width - 28, 21 + 14 * len(rows))
    return studio_notice.cover(width, studio_notice.measure(view, width, height))


def rect_of(view, action):
    return next((r for r, a, _v in view["hits"] if a == action), None)


def surface():
    """Studio's layout as drawn now: scaled and mirrored about its axis in RTL (qa_hit, the one mapping)."""
    return qa_hit.mirrored_about(studio.view(area()).get("mirror"), scaled=True)


def window_point(x, y):
    return qa_hit.xy(surface(), region(), x, y)


def press_point(x, y):
    """The person's press at Studio's layout point (x, y), through the window."""
    qa_input.press(window(), *window_point(x, y))


def press_rect(rect):
    press_point(rect[0] + rect[2] / 2, rect[1] + rect[3] / 2)


def waited(phase, seconds):
    return time.monotonic() - state.setdefault("since", {}).setdefault(phase, time.monotonic()) >= seconds


def tick():
    global pointer
    try:
        v = studio.view(area()) if pointer else None
        if v is not None:   # What each phase saw: an area swapped or a notice gone explains a failure itself.
            state.setdefault("trace", []).append((state["phase"], pointer == state.get("studio_area"),
                                                  bool(v.get("notice")), studio.draw_count))
        if state["phase"] == "boot":
            import qa_boot
            if not qa_boot.started():
                return .2
            # Angelo's start-up layout can still be replaced after it reports started: the areas must hold still
            # for two seconds first, so the suite's Studio area is never swapped for a fresh one mid-check.
            areas = tuple(a.as_pointer() for a in window().screen.areas)
            if state.get("areas") != areas:
                state["areas"], state["areas_since"] = areas, time.monotonic()
                return .2
            if time.monotonic() - state["areas_since"] < 2.0:
                return .2
            view3d = next(a for a in window().screen.areas if a.type == 'VIEW_3D')
            if LAYOUT == "over" and not state.get("split"):
                # A short Studio on any display (a window's size is in points, a region's in pixels): the 3D view is
                # split so the Studio area is SHORT_PIXELS tall, under the height that keeps the notice clear.
                state["split"] = True
                with bpy.context.temp_override(window=window(), area=view3d):
                    bpy.ops.screen.area_split(direction='HORIZONTAL', factor=min(0.9, SHORT_PIXELS / view3d.height))
                state.pop("areas", None)   # Wait for the split layout to hold still too.
                return .3
            pointer = min((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.height).as_pointer()
            with bpy.context.temp_override(window=window(), area=area(), region=region()):
                bpy.ops.angelo.editor_type(ui_type=GENERATIVE_AI)
            state["studio_area"] = pointer
            state["phase"] = "ready"
            return .5
        if state["phase"] == "ready":
            v.update(collapsed=False, kind="IMAGE", notice=None)
            record = ui.connections().add("GOOGLE", "API_KEY", "Fixture Gemini", group="GENAI")
            ui._memory_keys[record["id"]] = "fixture-key-not-a-real-account"
            ui._api_connections.results[record["id"]] = CheckResult("verified", "Fixture", True,
                                                                     SPECS[record["mode"]]["models"])
            v["models"]["IMAGE"] = (record["id"], "gemini-3.1-flash-image")
            studio._jobs.transport = lambda url, **kwargs: calls.append(url) or b"{}"
            v["prompt"] = "[Local UI fixture] overlay cover"
            redraw()
            bare = rect_of(v, "generate")
            state["details"]["generate_without_notice"] = bare
            assert bare, "Generate is not ready: the fixture connection did not take"
            v["notice"] = NOTICE
            redraw()
            notice = cover(v)
            state["details"]["notice"] = notice
            state["details"]["region"] = (region().width, region().height)
            # Where Generate is drawn without a notice and the notice now is: the press that ran it (the audit).
            under = (max(bare[0], notice[0]), max(bare[1], notice[1]),
                     min(bare[0] + bare[2], notice[0] + notice[2]), min(bare[1] + bare[3], notice[1] + notice[3]))
            assert under[2] > under[0] and under[3] > under[1], "Generate never lay where the notice is: no test"
            state["target"] = ((under[0] + under[2]) / 2, (under[1] + under[3]) / 2)
            close = rect_of(v, "clear_notice")
            beneath, consented = [], []
            for i in range(1, 40):
                for j in range(1, 12):
                    x, y = notice[0] + notice[2] * i / 40, notice[1] + notice[3] * j / 12
                    if close and inside(close, x, y):
                        continue
                    top = next(((a, val) for r, a, val in reversed(v["hits"]) if inside(r, x, y)), None)
                    if top is not None:
                        beneath.append((round(x), round(y), top[0]))
                    consented += [(round(x), round(y), a) for r, a, _val in regions.get("hits", ())
                                  if a != "clear_notice" and inside(r, x, y)]
            state["checks"]["no_hit_lies_under_the_notice"] = not beneath
            state["checks"]["no_consent_region_lies_under_the_notice"] = bool(regions) and not consented
            state["details"]["beneath"], state["details"]["consented"] = beneath[:6], consented[:6]
            shown = rect_of(v, "generate")
            state["kept_clear"] = kept_clear(v)
            state["checks"]["the_window_gives_the_variants_layout"] = state["kept_clear"] == (LAYOUT == "clear")
            if LANGUAGE.startswith("ar"):   # The press, hover and close are mapped through the mirror it drew with.
                state["checks"]["studio_drew_mirrored"] = v.get("mirror") is not None
            if state["kept_clear"]:   # Kept clear: Generate is whole beside it. Over the columns: checked after its close.
                state["checks"]["generate_is_drawn_whole_beside_the_notice"] = bool(shown) and not overlap(shown, notice)
            state["details"]["generate_with_notice"] = shown
            close_rect = rect_of(v, "clear_notice")   # First onto its close (a hover there), then onto its sentence:
            wx, wy = (int(c) for c in window_point(close_rect[0] + close_rect[2] / 2, close_rect[1] + close_rect[3] / 2))
            window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=wx, y=wy)   # the hover must change.
            state["phase"] = "hover_close"
            return .4
        if state["phase"] == "hover_close":
            state["details"]["hover_on_close"] = v.get("hover")
            wx, wy = (int(c) for c in window_point(*state["target"]))
            window().event_simulate(type='MOUSEMOVE', value='NOTHING', x=wx, y=wy)
            state["phase"] = "hover"
            return .4
        if state["phase"] == "hover":
            hover = v.get("hover")
            state["details"]["hover_on_notice"] = hover
            state["checks"]["the_pointer_on_the_notice_hovers_nothing"] = (
                state["details"]["hover_on_close"] == ("clear_notice", None) and hover is None)
            activated.clear()
            seen.clear()
            press_point(*state["target"])
            state["phase"] = "pressed_notice"
            return .3
        if state["phase"] == "pressed_notice":
            if not waited("pressed_notice", 2.0):
                return .2
            opened = qa_canvas_grant.dialog_open()
            state["details"]["activated_by_the_notice_press"] = activated[:]
            state["details"]["presses_studio_received"] = seen[:]
            aimed = tuple(int(c) for c in window_point(*state["target"]))
            state["checks"]["studio_received_the_press_on_the_notice"] = aimed in [tuple(s) for s in seen]
            state["checks"]["a_press_on_the_notice_runs_nothing_under_it"] = (
                aimed in [tuple(s) for s in seen] and not opened and not activated and not calls)
            if opened:   # The negative control: Generate's confirmation, opened by a press on the notice.
                for value in ('PRESS', 'RELEASE'):
                    window().event_simulate(type='ESC', value=value)
                state["phase"] = "dismissed"
                return .5
            state["phase"] = "dismissed"
            return .1
        if state["phase"] == "dismissed":
            if qa_canvas_grant.dialog_open():
                return .2
            redraw()
            press_rect(rect_of(v, "clear_notice"))
            state["phase"] = "closed"
            return .3
        if state["phase"] == "closed":
            if not waited("closed", 1.5):
                return .2
            state["checks"]["its_close_clears_it"] = not v.get("notice")
            if state["kept_clear"]:   # Generate is pressed with the notice shown; else with it cleared.
                v["notice"] = NOTICE
            redraw()
            activated.clear()
            press_rect(rect_of(v, "generate"))
            state["phase"] = "generate"
            return .3
        if state["phase"] == "generate":
            since = state.setdefault("since", {}).setdefault("generate", time.monotonic())
            opened = generate_dialog_open()
            if not opened and time.monotonic() - since < 15:
                return .2
            state["checks"]["generate_takes_its_press"] = opened and activated == [("generate", None)] and not calls
            state["details"]["activated_by_generate"] = activated[:]
            for value in ('PRESS', 'RELEASE'):
                window().event_simulate(type='ESC', value=value)
            state["phase"] = "finish"
            return .5
        if state["phase"] == "finish":
            if qa_canvas_grant.dialog_open() and not waited("finish", 5):
                return .2
            state["checks"]["the_confirmation_closed_unconfirmed"] = not qa_canvas_grant.dialog_open()
            state["checks"]["no_provider_call"] = not calls
            state["checks"]["no_canvas_error"] = studio.last_error is None
            state["success"] = all(state["checks"].values())
            state["phase"] = "complete"
            (OUT / "overlay-covers.json").write_text(json.dumps(state, indent=2, default=str))
            print("ANGELO_OVERLAY_COVERS", json.dumps({"success": state["success"], "checks": state["checks"]}),
                  flush=True)
            bpy.ops.wm.quit_blender()
            return None
    except Exception as error:   # noqa: BLE001 - reported, the suite fails.
        state.update(phase="failed", error=str(error), traceback=traceback.format_exc())
        (OUT / "overlay-covers.json").write_text(json.dumps(state, indent=2, default=str))
        print(state["traceback"], flush=True)
        bpy.ops.wm.quit_blender()
        return None
    return .2


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=1)   # Never ahead of a press.
