# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's wind and Make Editable on the card in the running app (doc/angelo/scatter.rst, "The card").

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. A terrain gets a scatter of two layers (swaying grass, still stones) through the operator's own path,
and the scatter is active. Checked: the chat bar's + menu row opens the card on the system (its wind and Make
Editable); Moderate makes a wind object and hides the system; a direction arrow (across the view) and Fast set the
wind; a layer's switch turns its sway off and on; the 3D view changes between two frames (it sways) and not on the
same frame twice; EEVEE and Cycles render the same frame's silhouette of the instances (the pose is geometry, so
every engine renders it): the two engines on one frame differ less than half as much as one engine on two frames
(skipped, and said so, on a build without both engines); Make Editable makes one object per instance and the card
moves to the corner with the count; one Undo brings back the scatter with its wind and removes the objects.

Run through ``run_native_suites.py --gui --include test_blender_scatter_wind_card``; check ``scatter-wind-
card.json`` for ``success`` and ``phase == "complete"``. The screenshots and renders are the GUI proof (Director,
the default view).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402  (window pixels of a surface's points: scale and right to left)
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-wind-card-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "scatter-wind-card.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def view3d_pixels(path):
    """The largest 3D view's pixels in a window screenshot (vision: did it change)."""
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = np.array(image.pixels[:]).reshape(height, width, 4)
    finally:
        bpy.data.images.remove(image)
    scale_x, scale_y = width / window().width, height / window().height
    x0, y0 = int(area.x * scale_x), int(area.y * scale_y)
    x1, y1 = int((area.x + area.width) * scale_x), int((area.y + area.height) * scale_y)
    return pixels[y0:y1, x0:x1, :3]


def press(x, y):
    import qa_input
    qa_input.press(window(), x, y)


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})


def at(rect, region=None):
    from qa_input import chat_point   # The chat's points as window pixels (its scale, right to left mirrored).
    return chat_point(region or chat()[1], rect)


def card_hit(action, value=None):
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for rect, name, found in reversed(active.plan.hits):
        if name == action and (value is None or found == value):
            return qa_hit.point(qa_hit.PIXELS, region, rect)   # A card lays out in region pixels, mirrored right to left.
    raise AssertionError("No %s %s on the card" % (action, value))


def card():
    from angelo_agent import card_host
    return card_host.active_card()


def build_scene():
    """A 20 m terrain with a rise, grass blades that sway and stones that do not, scattered and made active."""
    from angelo_agent import scatter_spec, scatter_ui
    scene = bpy.context.scene
    for obj in list(scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=40, y_subdivisions=40, size=20)
    terrain = bpy.context.active_object
    terrain.name = "Terrain"
    for vertex in terrain.data.vertices:
        vertex.co.z = 1.0 * math.exp(-(vertex.co.x ** 2 + vertex.co.y ** 2) / 40.0)
    bpy.ops.mesh.primitive_cone_add(radius1=0.18, depth=1.6, location=(40, 0, 0.8))
    bpy.context.active_object.name = "Blade"
    bpy.ops.mesh.primitive_ico_sphere_add(radius=0.3, location=(44, 0, 0))
    bpy.context.active_object.name = "Stone"
    layers = scatter_spec.check_layers([
        {"name": "Grass", "assets": [{"object_name": "Blade"}], "density": 1.5, "seed": 3,
         "transform": {"scale": [0.8, 1.2], "align": 0.4}},
        {"name": "Stones", "assets": [{"object_name": "Stone"}], "density": 0.1, "seed": 4, "wind": 0.0}])
    bpy.context.view_layer.objects.active = terrain
    receipt = scatter_ui.apply(bpy.context, terrain, layers)
    system = bpy.data.objects[receipt["object"]]
    bpy.ops.object.select_all(action='DESELECT')
    system.select_set(True)
    bpy.context.view_layer.objects.active = system
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    camera.location, camera.rotation_euler = (0.0, -17.0, 7.0), (math.radians(68), 0.0, 0.0)
    scene.camera = camera
    bpy.ops.ed.undo_push(message="Scatter")   # i18n: undo history entry, named in English
    return system, receipt


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_SCATTER_WIND_CARD", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def wind():
    from angelo_agent import scatter_wind
    system = bpy.data.objects.get(state["system"])
    return scatter_wind.wind_of(system) if system is not None else None


def sway(layer):
    """A layer's sway as the wind holds it, found by the layer's binding (``scatter_wind.sway_of``)."""
    from angelo_agent import scatter_wind
    return scatter_wind.sway_of(bpy.data.objects[state["system"]], wind())[layer]


def render(name_of_engine, frame, name):
    """The instances' silhouette (alpha) rendered by ``name_of_engine`` at ``frame``, the terrain left out."""
    scene = bpy.context.scene
    scene.frame_set(frame)
    scene.render.engine = name_of_engine
    scene.render.resolution_x, scene.render.resolution_y, scene.render.resolution_percentage = 960, 540, 100
    scene.render.film_transparent = True
    if name_of_engine == "CYCLES":
        scene.cycles.samples = 4
    else:
        scene.eevee.taa_render_samples = 4
    scene.render.filepath = str(OUT / name)
    with bpy.context.temp_override(window=window()):
        bpy.ops.render.render(write_still=True)
    image = bpy.data.images.load(scene.render.filepath, check_existing=False)
    try:
        return np.array(image.pixels[:]).reshape(-1, 4)[:, 3]
    finally:
        bpy.data.images.remove(image)


def apart(a, b):
    """How far two silhouettes (alpha) differ: the mean absolute difference over the picture."""
    return float(np.abs(a - b).mean())


def engine(*names):
    """The first of ``names`` this build renders with, tried on the scene itself (the RNA enum read without a scene
    lists only EEVEE), or None."""
    render = bpy.context.scene.render
    keep = render.engine
    try:
        for name in names:
            try:
                render.engine = name
                return name
            except TypeError:
                continue
        return None
    finally:
        render.engine = keep


def tick():
    from angelo_agent import card_host, director, scatter_realize, scatter_system, scatter_wind
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            system, receipt = build_scene()
            state["system"], state["instances"] = system.name, receipt["instances"]
            rect = next((r for r, a, v in view().get("hits", []) if a == "attach"), None)
            if rect is not None:
                press(*at(rect))
            state["phase"] = "plus"
            return .6
        if phase == "plus":
            if wait(phase, lambda: qa_plus_menu.is_open(view()), limit=6):
                kind, rect = qa_plus_menu.step(view(), "popup_add_open", "scatter")
                if kind in ("open", "back", "scroll", "scroll_up", "wait"):
                    wait("plus_row", lambda: False, limit=6)   # Raises once the row has not come in 6 s.
                    if kind in ("scroll", "scroll_up"):
                        wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
                        for value in ('PRESS', 'RELEASE'):
                            window().event_simulate(type=wheel, value=value, x=at(rect)[0], y=at(rect)[1])
                    elif rect is not None:
                        press(*at(rect))
                    return .4
                checks["the_plus_menu_row_opens_the_card"] = kind == "click"
                if kind == "click":
                    press(*at(rect))
            state["phase"] = "card"
            return .8
        if phase == "card":
            if not wait(phase, lambda: card_host.is_active("scatter") and card_host._active.plan is not None):
                return .2
            info = card().info or {}
            checks["the_card_opens_on_the_system"] = card().phase == "system" and card().system == state["system"] \
                and info.get("instances") == state["instances"] and info.get("wind") is None
            capture("wind-0-system-card.png")
            press(*card_hit("strength", "moderate"))
            state["phase"] = "moderate"
            return .6
        if phase == "moderate":
            # The wind object exists before the card's next draw lays out its Direction row: wait for both (a slow
            # software GPU draws a frame in ~130 ms, longer than one tick).
            if not wait(phase, lambda: wind() is not None and card_host._active.plan is not None and any(
                    name == "direction" and found == "0" for _rect, name, found in card_host._active.plan.hits)):
                return .2
            system = bpy.data.objects[state["system"]]
            checks["moderate_makes_wind_and_hides_the_system"] = abs(scatter_wind.settings(wind())["strength"] - 7.0) \
                < 1e-3 and system.hide_viewport and system.hide_render
            press(*card_hit("direction", "0"))   # Across the camera's view, so the sway shows in silhouette.
            state["phase"] = "direction"
            return .5
        if phase == "direction":
            checks["an_arrow_sets_the_direction"] = abs(scatter_wind.settings(wind())["direction"] % 360) < 1e-3
            press(*card_hit("speed", "fast"))
            state["phase"] = "speed"
            return .5
        if phase == "speed":
            checks["fast_sets_the_gusts"] = abs(scatter_wind.settings(wind())["frequency"] - 0.9) < 1e-4
            press(*card_hit("sway", "Grass"))
            state["phase"] = "sway_off"
            return .5
        if phase == "sway_off":
            off = sway("Grass")
            capture("wind-1-sway-off.png")
            press(*card_hit("sway", "Grass"))
            state["sway_off"] = off
            state["phase"] = "sway_on"
            return .5
        if phase == "sway_on":
            on = sway("Grass")
            checks["a_layer_switch_turns_its_sway_off_and_on"] = state["sway_off"] == 0.0 and on == 1.0 \
                and sway("Stones") == 0.0
            capture("wind-2-card-with-wind.png")
            bpy.context.scene.frame_set(1)
            state["shots"] = [str(capture("wind-3-frame-01.png"))]
            state["phase"] = "frames"
            return .3
        if phase == "frames":
            frames = {1: 2, 2: 14, 3: 14}   # The view at frame 14, then at frame 14 again.
            index = len(state["shots"])
            bpy.context.scene.frame_set(frames[index])
            state["shots"].append(str(capture("wind-3-frame-%02d-%d.png" % (frames[index], index))))
            if len(state["shots"]) < 4:
                return .3
            first, other, again = (view3d_pixels(Path(state["shots"][i])) for i in (1, 2, 3))
            moved = float((np.abs(first - other).max(axis=2) > 0.03).mean())
            same = float((np.abs(other - again).max(axis=2) > 0.03).mean())
            state["measured"]["view_changed_between_frames"] = round(moved, 4)
            state["measured"]["view_changed_on_the_same_frame"] = round(same, 4)
            checks["the_view_sways_between_frames"] = moved > 0.001 and same < moved / 4
            state["phase"] = "renders"
            return .3
        if phase == "renders":
            cycles, eevee = engine("CYCLES"), engine("BLENDER_EEVEE", "BLENDER_EEVEE_NEXT")
            if cycles is None or eevee is None:   # A development build: the cross-engine step needs both.
                state["skipped"] = {"engines_render_the_same_pose": "this build lacks %s" % (
                    "Cycles" if cycles is None else "EEVEE")}
            else:
                bpy.data.objects["Terrain"].hide_render = True
                try:
                    cycles_a = render(cycles, 9, "wind-4-cycles-09.png")
                    cycles_b = render(cycles, 21, "wind-4-cycles-21.png")
                    eevee_a = render(eevee, 9, "wind-4-eevee-09.png")
                finally:
                    bpy.data.objects["Terrain"].hide_render = False
                # The same frame in two engines differs only by edge sampling; two frames differ by the sway.
                engines, frames = apart(cycles_a, eevee_a), apart(cycles_a, cycles_b)
                state["measured"]["silhouette_difference_cycles_eevee_same_frame"] = round(engines, 5)
                state["measured"]["silhouette_difference_cycles_two_frames"] = round(frames, 5)
                state["measured"]["silhouette_coverage"] = round(float((cycles_a > 0.5).mean()), 4)
                checks["engines_render_the_same_pose"] = (cycles_a > 0.5).mean() > 0.002 and frames > 0 \
                    and engines < frames / 2
            press(*card_hit("realize"))
            state["phase"] = "realized"
            return .5
        if phase == "realized":
            if not wait(phase, lambda: card().phase == "realized", limit=60):
                return .2
            receipt = card().receipt or {}
            made = [obj for obj in bpy.data.objects if scatter_realize.SOURCE["system"] in obj]
            system = bpy.data.objects[state["system"]]
            checks["make_editable_makes_one_object_per_instance"] = receipt.get("objects") == state["instances"] \
                == len(made) and scatter_realize.realized_collection(system).name == receipt.get("collection")
            state["made"] = len(made)
            capture("wind-5-editable.png")
            press(*card_hit("close"))
            state["phase"] = "undo"
            return .5
        if phase == "undo":
            area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
            x, y = area.x + area.width // 2, area.y + area.height // 2
            for value in ('PRESS', 'RELEASE'):
                window().event_simulate(type='Z', value=value, ctrl=True, x=x, y=y)
            state["phase"] = "undone"
            return 1.0
        if phase == "undone":
            system = bpy.data.objects.get(state["system"])
            made = [obj for obj in bpy.data.objects if scatter_realize.SOURCE["system"] in obj]
            back = wind()
            checks["one_undo_brings_the_scatter_back"] = system is not None and not made \
                and not system.get(scatter_system.REALIZED) and back is not None \
                and all(m.show_viewport for m in back.modifiers)
            capture("wind-6-undone.png")
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
