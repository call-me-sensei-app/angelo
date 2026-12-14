# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation layers in the running app, in Director (doc/angelo/animation_layers.rst, "People").

Real default startup (Director). A ball bouncing on two keys. Covered, each with a screenshot: the + menu lists
Animation layers under Rig and its row opens the 3D view's sidebar on the Animation tab with the panel; the panel's
Add button (its operator, as the button runs it) adds an Offset layer on top that becomes active; a key set in the
viewport on that layer gives the posed location while the bounce below keeps playing; the Dope Sheet's sidebar shows
the same panel and its channels are the active layer's; mute takes the layer out; Merge Down bakes it into the base
keeping every frame, and one Undo brings the layer back. Receipt: ``anim-layers-gui.json``.

Run through ``run_native_suites.py --gui --include test_blender_anim_layers_gui``.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layers-qa"))
OUT.mkdir(parents=True, exist_ok=True)
for name, folder in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"), ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(name, str(OUT / folder))   # run_native_suites sets them before the add-on starts.
from angelo_agent import product_env  # noqa: E402  (bundled add-on path)
sys.path.insert(0, str(Path(__file__).resolve().parent))  # qa_boot, inside the app.
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_look  # noqa: E402  (the one way a suite changes the language, restored after)

product_env.clear('DISABLE_DEFAULT_CHAT')
LANGUAGE = os.environ.get("ANGELO_ANIM_LAYERS_QA_LANGUAGE", "")   # A variant's interface language; English otherwise.
SUFFIX = ("-" + LANGUAGE) if LANGUAGE else ""
REPORT = OUT / "anim-layers-gui.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
phase_started = {}
start_look = []   # qa_look's token of the run's own look, when a variant changes the language.


def log(*parts):
    print("ANGELO_ANIM_LAYERS_QA", *parts, flush=True)


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        details[name] = detail
    return bool(value)


def wait(phase, ready, limit=20.0):
    phase_started.setdefault(phase, time.monotonic())
    if ready():
        return True
    if time.monotonic() - phase_started[phase] > limit:
        raise TimeoutError(f"{phase}: timed out after {limit:.0f} s")
    return False


def main_window():
    return bpy.context.window_manager.windows[0]


def area_of(kind):
    areas = [a for a in main_window().screen.areas if a.type == kind]
    return max(areas, key=lambda a: a.width * a.height) if areas else None


def override(kind='VIEW_3D'):
    area = area_of(kind)
    region = next(r for r in area.regions if r.type == 'WINDOW')
    return bpy.context.temp_override(window=main_window(), area=area, region=region)


def capture(name):
    path = OUT / name.replace(".png", SUFFIX + ".png")
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def location(obj, frame):
    bpy.context.scene.frame_set(frame)
    return list(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).location)


def close(a, b, eps=1e-3):
    return all(abs(x - y) <= eps for x, y in zip(a, b))


def ball():
    for obj in list(bpy.context.scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_uv_sphere_add(radius=0.5, location=(0, 0, 0.5))
    obj = bpy.context.active_object
    obj.name = "Ball"
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    for frame, z in ((1, 0.5), (12, 3.0), (24, 0.5)):
        obj.location.z = z
        obj.keyframe_insert("location", index=2, frame=frame)
    return obj


def finish(error=None):
    if error is not None:
        state["error"] = "".join(traceback.format_exception(error))
    state["failed"] = [name for name, passed in checks.items() if not passed]
    state["success"] = error is None and bool(checks) and not state["failed"]
    state["phase"] = "complete" if error is None else state["phase"]
    REPORT.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")
    log("PASS" if state["success"] else "FAIL", json.dumps({"failed": state["failed"]}))
    if start_look:
        qa_look.restore(start_look.pop())
    bpy.ops.wm.quit_blender()


def tick():
    from angelo_agent import chat_destinations, director
    phase = state["phase"]
    try:
        if phase == "boot":
            import addon_utils
            if not addon_utils.check("angelo_agent")[1]:
                addon_utils.enable("angelo_agent", default_set=False, persistent=False)
            state["phase"] = "settle"
            return .5
        if phase == "settle":
            if not wait(phase, lambda: qa_boot.started() and area_of('VIEW_3D') is not None, limit=60):
                state["waiting_on"] = qa_boot.waiting_on()
                return .3
            check("runs_in_director", director.is_director(main_window()))
            if LANGUAGE:   # Only a variant's own language, and the starting look comes back at finish.
                start_look.append(qa_look.apply(language=LANGUAGE))
                # A stale catalogue falls back to English and the captures would prove nothing (native-autorig, 11-27).
                from angelo_agent import anim_layers_ui as ui
                from angelo_agent.ui_text import iface_
                english = [text for text in (ui.MENU_LABEL, ui.MENU_WHY, ui.NO_OBJECT, ui.NO_ANIMATION, ui.BOTTOM_NOTE,
                                             ui.NOTHING_BELOW, ui.UNMUTE_TO_MERGE, ui.ONE_PLAYING, ui.CLEAR_SOLO,
                                             ui.ZERO_BELOW, ui.ZERO_PLAYING, ui.NO_VIEW, ui.LINKED_ACTION, ui.TWEAK)
                           if iface_(text) == text]
                state["untranslated"] = english
                check("every_hint_and_label_is_translated", LANGUAGE.startswith("en") or not english)
            feature = chat_destinations.feature("anim_layers")
            check("plus_menu_lists_animation_layers_under_rig", feature is not None
                  and feature.operator == "angelo.anim_layers_show"
                  and chat_destinations.PARENTS.get("anim_layers") == chat_destinations.RIG_GROUP)
            for obj in list(bpy.context.scene.objects):
                if obj.type == 'MESH':
                    bpy.data.objects.remove(obj)
            bpy.ops.mesh.primitive_cube_add(size=1, location=(0, 0, 0.5))   # Selected, never animated.
            with override():   # What the + menu row runs (INVOKE_DEFAULT on its operator).
                bpy.ops.angelo.anim_layers_show('INVOKE_DEFAULT')
            state["phase"] = "empty_states"
            return .5
        if phase == "empty_states":
            area = area_of('VIEW_3D')
            region = next(r for r in area.regions if r.type == 'UI')
            if not wait(phase, lambda: region.active_panel_category == "Animation", limit=5):
                return .1
            check("no_animation_offers_add", not bpy.context.active_object.animation_data)
            capture("anim-layers-0a-no-animation.png")
            bpy.data.objects.remove(bpy.context.active_object)
            bpy.context.view_layer.objects.active = None
            state["phase"] = "no_object"
            return .3
        if phase == "no_object":
            capture("anim-layers-0b-no-object.png")
            obj = ball()
            state["ball"] = obj.name
            check("one_layer_to_start", len(obj.animation_data.action.layers) == 1)
            with override():
                check("merge_down_disabled_on_the_bottom_layer", not bpy.ops.angelo.anim_layer_merge.poll())
                check("merge_all_disabled_with_one_layer", not bpy.ops.angelo.anim_layer_flatten.poll())
            state["phase"] = "panel"
            return .5
        obj = bpy.data.objects[state["ball"]]
        action = obj.animation_data.action
        if phase == "panel":
            area = area_of('VIEW_3D')
            region = next(r for r in area.regions if r.type == 'UI')
            if not wait(phase, lambda: region.active_panel_category == "Animation", limit=5):
                return .1
            region = next(r for r in area.regions if r.type == 'UI')
            check("sidebar_shown_on_the_animation_tab", area.spaces.active.show_region_ui
                  and region.active_panel_category == "Animation", region.active_panel_category)
            # The bottom layer only: the panel explains it plays whole instead of offering mix and influence.
            check("panel_registered", hasattr(bpy.types, "ANGELO_PT_anim_layers_view3d"))
            capture("anim-layers-1-panel.png")
            state["bounce"] = [location(obj, f) for f in range(1, 25)]
            with override():   # The panel's + button.
                bpy.ops.angelo.anim_layer_add('INVOKE_DEFAULT')
            state["phase"] = "added"
            return .4
        if phase == "added":
            layer = action.layers.active
            check("add_puts_an_offset_layer_on_top_and_activates_it",
                  len(action.layers) == 2 and layer == action.layers[1] and layer.mix_mode == 'OFFSET',
                  [(item.name, item.mix_mode) for item in action.layers])
            check("an_empty_layer_changes_nothing",
                  all(close(a, location(obj, f)) for f, a in zip(range(1, 25), state["bounce"])))
            bpy.context.scene.frame_set(12)
            obj.location = (1.5, 0.0, 3.0)
            with override():   # The viewport's I key on the location.
                bpy.ops.anim.keyframe_insert_by_name(type="Location")
            state["phase"] = "keyed"
            return .4
        if phase == "keyed":
            check("a_key_on_the_layer_gives_the_pose", close(location(obj, 12), (1.5, 0.0, 3.0)), location(obj, 12))
            # X, which nothing animated, is anchored in the base at the posed value; the bounce keeps playing.
            check("the_bounce_below_keeps_playing", abs(location(obj, 1)[2] - 0.5) < 1e-3
                  and abs(location(obj, 1)[0] - 1.5) < 1e-3, location(obj, 1))
            # A sideways move on the layer: x 0 at frame 1, 1.5 at frame 12, over the base's bounce.
            bpy.context.scene.frame_set(1)
            obj.location = (0.0, 0.0, 0.5)
            with override():
                bpy.ops.anim.keyframe_insert_by_name(type="Location")
            check("the_layer_moves_sideways_over_the_bounce",
                  close(location(obj, 1), (0.0, 0.0, 0.5)) and close(location(obj, 12), (1.5, 0.0, 3.0)),
                  [location(obj, 1), location(obj, 12)])
            # The I key with no keying set keys several channels at once (Blender's batch path): with layers each
            # value is solved through the stack too, never written raw into the Offset layer (AUD-AL-01).
            bpy.context.scene.frame_set(6)
            obj.location = (0.7, 0.0, 2.0)
            with override():
                bpy.ops.anim.keyframe_insert()
            check("keying_several_channels_at_once_gives_the_pose", close(location(obj, 6), (0.7, 0.0, 2.0)),
                  location(obj, 6))
            bpy.context.scene.frame_set(12)
            with override():
                check("merge_down_enabled_on_a_layer_above", bpy.ops.angelo.anim_layer_merge.poll())
            capture("anim-layers-2-keyed-on-the-layer.png")
            dopesheet = area_of('VIEW_3D')
            dopesheet.type = 'DOPESHEET_EDITOR'   # The same panel in the Dope Sheet's sidebar.
            dopesheet.spaces.active.show_region_ui = True
            state["phase"] = "dopesheet"
            return .6
        if phase == "dopesheet":
            from bpy_extras import anim_utils
            bag = anim_utils.action_get_channelbag_for_slot(action, obj.animation_data.action_slot)
            check("dope_sheet_channels_are_the_active_layers",
                  bag is not None and bag == action.layers.active.strips[0].channelbag(obj.animation_data.action_slot))
            check("dope_sheet_panel_registered", hasattr(bpy.types, "ANGELO_PT_anim_layers_dopesheet"))
            capture("anim-layers-3-dope-sheet.png")
            area_of('DOPESHEET_EDITOR').type = 'VIEW_3D'
            action.layers.active.mute = True
            state["phase"] = "muted"
            return .4
        if phase == "muted":
            # Without the layer the base plays: its bounce, and x where the first key anchored it.
            check("mute_takes_the_layer_out", close(location(obj, 1), (1.5, 0.0, 0.5)), location(obj, 1))
            capture("anim-layers-4-muted.png")
            action.layers.active.mute = False
            state["before_merge"] = [location(obj, f) for f in range(1, 25)]
            with override():
                bpy.ops.ed.undo_push(message="Before merge")
                bpy.ops.angelo.anim_layer_merge('INVOKE_DEFAULT', True)
            state["phase"] = "merged"
            return .4
        if phase == "merged":
            check("merge_down_leaves_one_layer", len(action.layers) == 1)
            check("merge_down_keeps_every_frame",
                  all(close(a, location(obj, f)) for f, a in zip(range(1, 25), state["before_merge"])))
            capture("anim-layers-5-merged.png")
            with override():
                bpy.ops.ed.undo()
            obj = bpy.data.objects[state["ball"]]
            check("one_undo_brings_the_layer_back", len(obj.animation_data.action.layers) == 2)
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=1.0)
