# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cards asked for from a timer belong to the scene of their own request, never to the timer's window
(``card_scene.bind``; doc/angelo/cards.rst), and a card whose window closes never holds the next one back.

Blender runs a timer with its first window as context (``wm_event_timers_execute``), whatever that window shows. Two
windows here: the first shows scene A, the second scene B. From a timer (this suite's own tick):
* Render Region from the second window with no render window open: the render window it opens (showing B) is found
  by the timer that waits for it (``render_region._draw_when_shown``), whatever the first window shows;
* a region render of B ends (``render_region._render_ended``): its card is about B and shows in the second window;
* an AI render of B ends after its card was closed (``ai_render_card._watch_run``): its result card is about B and
  shows in the second window;
* a notice nobody's scene owns (a background notice): bound to no scene and no window;
* the second window closes while it holds a card (``ANGELO_DISABLE_INTRO=1``: no chat hint closes it otherwise): the
  card closes at once (the operator's ``cancel``), and the next card shows.

Factory-startup GUI, isolated state; no provider, account, network or paid call (the AI render's run is a stand-in
that has ended). Run through ``run_native_suites.py --gui --include test_blender_card_scene_timers``;
``card-scene-timers.json`` has ``success`` and ``phase == "complete"``.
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

import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-card-scene-timers-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("ANGELO_STATE_DIR", str(OUT / "state"))
os.environ.setdefault("ANGELO_CONNECTIONS_DIR", str(OUT / "accounts"))
os.environ["ANGELO_DISABLE_KEYCHAIN"] = "1"
os.environ["ANGELO_DISABLE_INTRO"] = "1"   # No chat hint: nothing but the operator's own cancel closes a lost card.
REPORT = OUT / "card-scene-timers.json"
state = {"phase": "startup", "checks": {}, "details": {}}
held = {}


def finish():
    state["success"] = state["phase"] == "complete" and bool(state["checks"]) and all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_CARD_SCENE_TIMERS", json.dumps(state, default=str), flush=True)
    bpy.ops.wm.quit_blender()


def host():
    from angelo_agent import card_host
    return card_host


def shown():
    """The visible card, its own scene's name (None: bound to none) and the window it shows in (1 or 2)."""
    from angelo_agent import card_scene
    active = host()._active
    if active is None:
        return None
    bound, scene = card_scene._bound(active.card)
    windows = [w.session_uid for w in bpy.context.window_manager.windows]
    where = windows.index(active.window) + 1 if active.window in windows else None
    return active.card.kind, (scene.name if scene is not None else None) if bound else "unbound", where


def note(name, value):
    state["details"][name] = value


def start():
    wm = bpy.context.window_manager
    first = wm.windows[0]
    held["a"] = first.scene
    held["b"] = bpy.data.scenes.new("Card scene B")
    with bpy.context.temp_override(window=first):
        bpy.ops.wm.window_new_main()   # A main window: its own scene (a child window follows its parent's).
    second = next(w for w in wm.windows if w != first)
    second.scene = held["b"]


def render_b_once():
    """A tiny Workbench render of B (a camera added): Render Region needs a last render to draw over."""
    scene, second = held["b"], bpy.context.window_manager.windows[1]
    camera = bpy.data.objects.new("Card scene camera", bpy.data.cameras.new("Card scene camera"))
    scene.collection.objects.link(camera)
    camera.location = (0.0, -6.0, 2.0)
    scene.camera = camera
    scene.render.engine = 'BLENDER_WORKBENCH'
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 64, 48, 100
    with bpy.context.temp_override(window=second):
        bpy.ops.render.render()


def start_region_render():
    """Render Region from the second window's 3D view (not through the camera, no render window): it opens the render
    window and waits for it in a timer. ``_draw_in`` is recorded instead of starting the drawing tool."""
    from angelo_agent import render_region
    held["drawn"] = []

    def drawn(window, area):
        windows = list(bpy.context.window_manager.windows)
        held["drawn"].append((window.scene.name, render_region.shows_render(area), windows.index(window) + 1))
    held["draw_in"], render_region._draw_in = render_region._draw_in, drawn
    second = bpy.context.window_manager.windows[1]
    area = max((a for a in second.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    with bpy.context.temp_override(window=second, area=area, region=region):
        bpy.ops.angelo.render_region('INVOKE_DEFAULT')


def close_render_windows():
    from angelo_agent import render_region
    render_region._draw_in = held.pop("draw_in")
    wm = bpy.context.window_manager
    for window in [w for w in wm.windows if w not in (wm.windows[0], wm.windows[1])]:
        with bpy.context.temp_override(window=window):
            bpy.ops.wm.window_close()


def region_render_ended():
    from angelo_agent import render_region
    render_region._started["by_person"] = True
    render_region._render_ended(held["b"])   # A handler: the card opens from its timer.


def ai_render_ended():
    from angelo_agent import ai_render, ai_render_card, flow_host, live_target
    ai_render.result = lambda run: ("done", None, None)   # The run ended (a stand-in: nothing was started).
    flow_host.run_for = lambda run_id: run_id
    # The run renders scene B: what ``_render`` records when the run starts (ignored by a build without it).
    ai_render_card._watch.update(run="probe", card=None, scene=live_target.scene_ref(held["b"]))
    ai_render_card._watch_run()


def notice():
    from angelo_agent import update_card
    host().request(update_card.NoticeCard("info", "Probe notice", "From a timer", lifetime=30))
    host().pump(lambda: True)


def close_second_window():
    second = bpy.context.window_manager.windows[1]
    with bpy.context.temp_override(window=second):
        bpy.ops.wm.window_close()


started = time.monotonic()
STEPS = ("region", "ai", "notice", "hold", "closed")


def tick():
    global started
    try:
        checks, phase = state["checks"], state["phase"]
        waited = time.monotonic() - started
        if phase == "startup":
            if host()._tabs_pending():
                return 0.2
            start()
            state["phase"], started = "windows", time.monotonic()
            return 0.3
        if phase == "windows":   # A window's new scene is applied at the next event loop pass.
            wm = bpy.context.window_manager
            ready = len(wm.windows) == 2 and wm.windows[1].scene == held["b"] and wm.windows[0].scene == held["a"]
            if not ready and waited < 5:
                return 0.2
            note("windows", [(w.session_uid, w.scene.name) for w in wm.windows])
            checks["two_windows_two_scenes"] = ready
            render_b_once()
            start_region_render()
            state["phase"], started = "render_wait", time.monotonic()
            return 0.3
        if phase == "render_wait":
            if not held["drawn"] and waited < 4:   # The timer gives up after two seconds.
                return 0.2
            note("drawn", held["drawn"])
            checks["region_render_waits_for_its_scenes_render_window"] = (
                len(held["drawn"]) == 1 and held["drawn"][0][:2] == ("Card scene B", True))
            close_render_windows()
            state["phase"], started = "render_closed", time.monotonic()
            return 0.3
        if phase == "render_closed":
            if len(bpy.context.window_manager.windows) > 2 and waited < 5:
                return 0.2
            region_render_ended()
            state["phase"], started = "region", time.monotonic()
            return 0.3
        if phase == "region":
            if shown() is None and waited < 10:
                return 0.2
            note("region_card", shown())
            checks["region_card_is_about_its_scene_and_shows_in_its_window"] = shown() == (
                "render_region", "Card scene B", 2)
            host().close("done")
            ai_render_ended()
            state["phase"], started = "ai", time.monotonic()
            return 0.3
        if phase == "ai":
            if shown() is None and waited < 10:
                return 0.2
            note("ai_card", shown())
            checks["ai_render_result_is_about_its_scene_and_shows_in_its_window"] = shown() == (
                "ai_render", "Card scene B", 2)
            host().close("done")
            notice()
            state["phase"], started = "notice", time.monotonic()
            return 0.3
        if phase == "notice":
            if shown() is None and waited < 10:
                return 0.2
            note("notice_card", shown())
            current = shown()
            checks["background_notice_binds_no_scene"] = current is not None and current[1] == "unbound"
            host().close("done")
            from angelo_agent import render_region_card
            render_region_card.show(render_region_card.RESTORED_PHASE, held["b"])   # Held in the second window.
            state["phase"], started = "hold", time.monotonic()
            return 0.3
        if phase == "hold":
            if shown() is None and waited < 10:
                return 0.2
            note("held_card", shown())
            checks["card_held_in_the_second_window"] = shown() == ("render_region", "Card scene B", 2)
            close_second_window()
            note("after_close", shown())
            checks["closing_its_window_closes_the_card_at_once"] = host()._active is None
            notice()
            state["phase"], started = "closed", time.monotonic()
            return 0.3
        if phase == "closed":
            if shown() is None and waited < 5:
                return 0.2
            note("next_card", shown())
            current = shown()
            checks["the_next_card_shows_after_the_window_closed"] = current is not None and current[0] == "notice"
            host().close("done")
            state["phase"] = "complete"
            finish()
            return None
        return None
    except Exception as error:   # noqa: BLE001 - the report says why.
        state.update(error=repr(error), traceback=traceback.format_exc())
        finish()
        return None


addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.app.timers.register(qa_boot.gated(tick), first_interval=0.5, persistent=True)
