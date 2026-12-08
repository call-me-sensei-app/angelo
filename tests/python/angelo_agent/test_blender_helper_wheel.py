# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Quick Helpers wheel in the running app: its key, a flick, a click, a sub-wheel, a dimmed choice, the + menu row.

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account or
network. Checked against doc/angelo/helpers.rst, "The wheel": Shift+Q over the 3D view opens the wheel at the pointer
with every choice that can run lit; pointing toward Set Down and letting go of the keys sets the floating crate down on
the floor, as one Undo step; tapping the keys keeps the wheel open, a click on Origin opens its wheel in the same place
and a click on Bottom puts the origin at the crate's bottom; with nothing selected Set Down is dimmed and its number
key does nothing; Esc closes; the chat bar's + menu row (Model > Quick Helpers) opens the wheel over the 3D view.

Every state is captured: open, aimed, set down, a sub-wheel, dimmed with the hint saying how to choose, a dimmed
choice pointed at saying why, the keyboard's focus ring (arrow keys), the + menu row, Blender's light theme, a 3D view
too short for a radial wheel (all compact choices and the hint fit), Edit Mode (Selected Points lit) and, where the build
translates, Arabic.

Run through ``run_native_suites.py --gui --include test_blender_helper_wheel``; check ``helper-wheel.json`` for
``success`` and ``phase == "complete"``. The screenshots are the GUI proof.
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

from angelo_agent import helper_wheel_spec, product_env  # noqa: E402  (bundled add-on path)
from angelo_agent.ui_text import iface_  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_look  # noqa: E402  (interface language and scale, restored on exit)
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-helper-wheel-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "helper-wheel.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def largest_view():
    return max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)


def view_region():
    return next(r for r in largest_view().regions if r.type == 'WINDOW')


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def event(kind, value, x, y, **modifiers):
    window().event_simulate(type=kind, value=value, x=int(x), y=int(y), **modifiers)


def wheel():
    from angelo_agent import helper_wheel
    return helper_wheel.state(window())


def pill_point(index):
    """Window pixels of the middle of pill ``index`` of the open wheel: its pills are laid out in region pixels
    around the wheel's centre and picked unmirrored (helper_wheel_spec.pick), so qa_hit.RAW."""
    import qa_hit
    return qa_hit.point(qa_hit.RAW, view_region(), wheel()["pills"][index])


def choice_index(choice_id):
    from angelo_agent import helper_wheel_spec as spec
    return [c.id for c in spec.WHEELS[wheel()["wheel"]].choices].index(choice_id)


def crate():
    return bpy.data.objects["Crate"]


def low_z(obj):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    owner = obj.evaluated_get(depsgraph)
    mesh = owner.to_mesh()
    value = min((owner.matrix_world @ v.co).z for v in mesh.vertices)
    owner.to_mesh_clear()
    return value


def build_scene():
    scene = bpy.context.scene
    for obj in list(scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_cube_add(size=0.8, location=(0.0, 0.0, 1.6), rotation=(0.0, 0.0, 0.5))
    bpy.context.active_object.name = "Crate"
    bpy.ops.mesh.primitive_cylinder_add(radius=0.3, depth=1.2, location=(1.6, 0.4, 0.6))
    bpy.context.active_object.name = "Post"
    select(crate())
    bpy.ops.ed.undo_push(message="Build the scene")   # A script's edits push no step: Undo would remove the scene.


def select(obj):
    for other in bpy.context.view_layer.objects:
        other.select_set(False)
    if obj is not None:
        obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def open_wheel():
    """Shift+Q over the middle of the 3D view, tapped: the wheel stays open."""
    region = view_region()
    middle = (region.x + region.width / 2, region.y + region.height / 2)
    event('MOUSEMOVE', 'NOTHING', *middle)
    event('Q', 'PRESS', *middle, shift=True)
    event('Q', 'RELEASE', *middle, shift=True)


def close_wheel():
    """Esc goes back one wheel, then closes: once per open wheel."""
    region = view_region()
    depth = wheel()["depth"] if wheel() else 0
    for _ in range(depth):
        event('ESC', 'PRESS', region.x + 10, region.y + 10)
        event('ESC', 'RELEASE', region.x + 10, region.y + 10)


def finish(error=None):
    if "look" in state:
        qa_look.restore(state.pop("look"))
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_HELPER_WHEEL", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=20):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def chat_view_state():
    from angelo_agent import chat_view, console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return chat_view._views.get(area.session_uid, {}), area


def tick():
    from angelo_agent import director
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 300 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            build_scene()
            region = view_region()
            state["centre"] = (region.x + region.width / 2, region.y + region.height / 2)
            chat_region = _area_region()   # The composer keeps typing focus until Esc (input_policy): give it up.
            import qa_hit
            middle = qa_hit.ipoint(qa_hit.RAW, chat_region, (0, 0, chat_region.width, chat_region.height))
            event('MOUSEMOVE', 'NOTHING', *middle)
            event('ESC', 'PRESS', *middle)
            event('ESC', 'RELEASE', *middle)
            event('MOUSEMOVE', 'NOTHING', *state["centre"])
            state["phase"] = "open"
            return .4
        if phase == "open":
            event('Q', 'PRESS', *state["centre"], shift=True)
            state["phase"] = "opened"
            return .4
        if phase == "opened":
            if not wait(phase, lambda: wheel() is not None):
                return .2
            region = view_region()
            cx, cy = wheel()["centre"]
            checks["shift_q_opens_at_the_pointer"] = abs(region.x + cx - state["centre"][0]) < 2 and \
                abs(region.y + cy - state["centre"][1]) < 2 and wheel()["wheel"] == "helpers"
            checks["set_down_is_lit_with_the_crate_selected"] = wheel()["enabled"][choice_index("set_down")]
            capture("wheel-1-open.png")
            x, y = pill_point(choice_index("set_down"))
            state["before"] = low_z(crate())
            event('MOUSEMOVE', 'NOTHING', x, y, shift=True)
            state["phase"] = "aimed"
            return .3
        if phase == "aimed":
            checks["pointing_lights_set_down"] = wheel()["hover"] == choice_index("set_down")
            capture("wheel-2-aim-set-down.png")
            event('Q', 'RELEASE', *pill_point(choice_index("set_down")))
            state["phase"] = "flicked"
            return .6
        if phase == "flicked":
            if not wait(phase, lambda: wheel() is None):
                return .2
            checks["letting_go_sets_the_crate_down"] = abs(low_z(crate())) < 1e-4 and state["before"] > 1.0
            state["measured"]["crate_bottom"] = low_z(crate())
            capture("wheel-3-set-down.png")
            event('Z', 'PRESS', *state["centre"], ctrl=True)
            event('Z', 'RELEASE', *state["centre"], ctrl=True)
            state["phase"] = "undone"
            return .8
        if phase == "undone":
            checks["one_undo_lifts_it_back"] = abs(low_z(crate()) - state["before"]) < 1e-4
            select(crate())
            event('MOUSEMOVE', 'NOTHING', *state["centre"])
            event('Q', 'PRESS', *state["centre"], shift=True)
            event('Q', 'RELEASE', *state["centre"], shift=True)   # A tap: the wheel stays for a click.
            state["phase"] = "sticky"
            return .5
        if phase == "sticky":
            if not wait(phase, lambda: wheel() is not None and wheel()["sticky"]):
                return .2
            x, y = pill_point(choice_index("origin"))
            event('MOUSEMOVE', 'NOTHING', x, y)
            event('LEFTMOUSE', 'PRESS', x, y)
            event('LEFTMOUSE', 'RELEASE', x, y)
            state["phase"] = "origin_wheel"
            return .4
        if phase == "origin_wheel":
            if not wait(phase, lambda: wheel() is not None and wheel()["wheel"] == "origin"):
                return .2
            checks["origin_opens_its_wheel"] = True
            checks["selected_points_is_dimmed_in_object_mode"] = not wheel()["enabled"][choice_index("origin_selection")]
            capture("wheel-4-origin.png")
            x, y = pill_point(choice_index("origin_bottom"))
            event('MOUSEMOVE', 'NOTHING', x, y)
            event('LEFTMOUSE', 'PRESS', x, y)
            event('LEFTMOUSE', 'RELEASE', x, y)
            state["phase"] = "bottom"
            return .6
        if phase == "bottom":
            if not wait(phase, lambda: wheel() is None):
                return .2
            checks["bottom_puts_the_origin_at_the_crates_bottom"] = \
                abs(crate().matrix_world.translation.z - low_z(crate())) < 1e-4
            select(None)
            event('MOUSEMOVE', 'NOTHING', *state["centre"])
            event('Q', 'PRESS', *state["centre"], shift=True)
            event('Q', 'RELEASE', *state["centre"], shift=True)
            state["phase"] = "dimmed"
            return .5
        if phase == "dimmed":
            if not wait(phase, lambda: wheel() is not None):
                return .2
            idle = wheel()
            hint = helper_wheel_spec.COMPACT_HOW if idle["layout"] == "compact" else helper_wheel_spec.HOW
            checks["the_hint_says_how_to_choose"] = idle["hint_kind"] == "how" and idle["hint"] == iface_(hint)
            checks["set_down_is_dimmed_with_nothing_selected"] = not wheel()["enabled"][choice_index("set_down")]
            capture("wheel-5-dimmed.png")
            state["crate_z"] = crate().matrix_world.translation.z
            event('TWO', 'PRESS', *state["centre"])
            event('TWO', 'RELEASE', *state["centre"])
            state["phase"] = "dimmed_key"
            return .4
        if phase == "dimmed_key":
            checks["a_dimmed_choice_never_runs"] = wheel() is not None and \
                crate().matrix_world.translation.z == state["crate_z"]
            x, y = pill_point(choice_index("set_down"))
            event('MOUSEMOVE', 'NOTHING', x, y)
            state["phase"] = "reason"
            return .4
        if phase == "reason":
            checks["a_dimmed_choice_says_why"] = wheel()["hover"] == choice_index("set_down") and \
                wheel()["hint_kind"] == "reason" and wheel()["reasons"][choice_index("set_down")] == "set_down_no_objects"
            state["measured"]["reason"] = wheel()["hint"]
            capture("wheel-5b-reason.png")
            for _ in range(2):
                event('RIGHT_ARROW', 'PRESS', *state["centre"])
                event('RIGHT_ARROW', 'RELEASE', *state["centre"])
            state["phase"] = "keyboard"
            return .4
        if phase == "keyboard":
            # From the pointed-at Set Down (2), two steps clockwise: Line Up (4), with the focus ring.
            checks["the_arrow_keys_walk_the_ring"] = wheel()["keyboard"] and \
                wheel()["hover"] == choice_index("line_up")
            capture("wheel-5c-keyboard.png")
            event('ESC', 'PRESS', *state["centre"])
            event('ESC', 'RELEASE', *state["centre"])
            state["phase"] = "closed"
            return .4
        if phase == "closed":
            checks["esc_closes"] = wheel() is None
            view, _area = chat_view_state()
            rect = next((r for r, a, v in view.get("hits", []) if a == "attach"), None)
            if rect is not None:
                from qa_input import chat_point, press
                press(window(), *chat_point(_area_region(), rect))
            state["phase"] = "plus"
            return 1.0
        if phase == "plus":
            view, _area = chat_view_state()
            if not wait(phase, lambda: qa_plus_menu.is_open(view), limit=8):
                return .2
            kind, rect = qa_plus_menu.step(view, "popup_add_open", "helpers")
            from qa_input import chat_point, press
            if kind in ("open", "back"):
                press(window(), *chat_point(_area_region(), rect))
                return .5
            if kind in ("wait", "scroll", "scroll_up"):
                if kind != "wait":
                    point = chat_point(_area_region(), rect)
                    for value in ('PRESS', 'RELEASE'):
                        event('WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE', value, *point)
                wait("plus_row", lambda: False, limit=10)
                return .4
            checks["the_plus_menu_has_the_row"] = kind == "click"
            capture("wheel-6-plus-menu.png")
            if kind == "click":
                press(window(), *chat_point(_area_region(), rect))
            state["phase"] = "from_menu"
            return .8
        if phase == "from_menu":
            if not wait(phase, lambda: wheel() is not None):
                return .2
            region = view_region()
            cx, cy = wheel()["centre"]
            checks["the_row_opens_the_wheel_over_the_3d_view"] = wheel()["sticky"] and \
                0 < cx < region.width and 0 < cy < region.height
            capture("wheel-7-from-menu.png")
            event('ESC', 'PRESS', region.x + 10, region.y + 10)
            event('ESC', 'RELEASE', region.x + 10, region.y + 10)
            select(crate())
            area = largest_view()
            scale = bpy.context.preferences.system.ui_scale
            with bpy.context.temp_override(window=window(), area=area, region=view_region()):
                bpy.ops.screen.area_split(direction='HORIZONTAL', factor=min(0.49, 115 * scale / area.height))
            state["phase"] = "small"
            return .8
        if phase == "light":   # Blender's light theme: the card palette's light variant.
            presets = [p for folder in bpy.utils.preset_paths("interface_theme") for p in Path(folder).glob("*.xml")
                       if "light" in p.stem.lower()]
            state["measured"]["light_theme"] = presets[0].name if presets else None
            if presets:
                bpy.ops.script.execute_preset(filepath=str(presets[0]), menu_idname="USERPREF_MT_interface_theme_presets")
            open_wheel()
            state["phase"] = "light_shot"
            return .6
        if phase == "light_shot":
            if not wait(phase, lambda: wheel() is not None):
                return .2
            from angelo_agent import ui_tokens
            checks["the_light_theme_draws_the_light_variant"] = ui_tokens._theme.get("variant") == "light"
            capture("wheel-12-light.png")
            close_wheel()
            state["phase"] = "complete"   # Last: the light theme stays on for the rest of this run.
            finish()
            return None
        if phase == "small":
            area = min((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.height)
            area.spaces.active.show_region_toolbar = False
            area.spaces.active.show_region_ui = False
            area.spaces.active.show_region_tool_header = False
            area.spaces.active.show_region_header = False
            state["short_area"] = area.as_pointer()
            state["phase"] = "small_open"
            return .4
        if phase in {"small_open", "small_shot"}:
            area = next(a for a in window().screen.areas if a.as_pointer() == state["short_area"])
            region = next(r for r in area.regions if r.type == 'WINDOW')
            middle = (region.x + region.width / 2, region.y + region.height / 2)
            if phase == "small_open":
                event('MOUSEMOVE', 'NOTHING', *middle)
                event('Q', 'PRESS', *middle, shift=True)
                event('Q', 'RELEASE', *middle, shift=True)
                state["phase"] = "small_shot"
                return .6
            if not wait(phase, lambda: wheel() is not None):
                return .2
            draw = wheel()
            rectangles = draw["pills"] + [draw["hint_rect"]]
            checks["the_short_view_forces_compact_choices_and_draws_every_pill_and_hint"] = (
                region.height <= 130 * bpy.context.preferences.system.ui_scale and
                draw["layout"] == "compact" and len(draw["pills"]) == 8 and bool(draw["hint_rows"]) and
                all(0 <= x < x + w <= region.width and 0 <= y < y + h <= region.height
                    for x, y, w, h in rectangles))
            state["measured"]["small"] = {"region": (region.width, region.height), "pills": draw["pills"],
                                          "hint": draw["hint_rows"], "hint_rect": draw["hint_rect"]}
            capture("wheel-9-small.png")
            event('ESC', 'PRESS', *middle)
            event('ESC', 'RELEASE', *middle)
            state["phase"] = "edit"
            return .5
        if phase == "edit":
            select(crate())
            with bpy.context.temp_override(window=window(), area=largest_view(), region=view_region()):
                bpy.ops.object.mode_set(mode='EDIT')
            open_wheel()
            state["phase"] = "edit_origin"
            return .6
        if phase == "edit_origin":
            if not wait(phase, lambda: wheel() is not None):
                return .2
            x, y = pill_point(choice_index("origin"))
            event('MOUSEMOVE', 'NOTHING', x, y)
            event('LEFTMOUSE', 'PRESS', x, y)
            event('LEFTMOUSE', 'RELEASE', x, y)
            state["phase"] = "edit_shot"
            return .5
        if phase == "edit_shot":
            if not wait(phase, lambda: wheel() is not None and wheel()["wheel"] == "origin"):
                return .2
            checks["selected_points_is_lit_in_edit_mode"] = wheel()["enabled"][choice_index("origin_selection")]
            capture("wheel-10-edit-mode.png")
            close_wheel()
            with bpy.context.temp_override(window=window(), area=largest_view(), region=view_region()):
                bpy.ops.object.mode_set(mode='OBJECT')
            state["phase"] = "arabic"
            return .5
        if phase == "arabic":   # Right to left, where the build translates (WITH_INTERNATIONAL).
            if not bpy.app.build_options.international:
                state["measured"]["arabic"] = "this build has no translations (WITH_INTERNATIONAL off)"
                state["phase"] = "light"
                return .2
            state["look"] = qa_look.apply(language='ar_EG')
            open_wheel()
            state["phase"] = "arabic_shot"
            return 1.0
        if phase == "arabic_shot":
            if not wait(phase, lambda: wheel() is not None):
                return .2
            checks["the_wheel_speaks_arabic"] = wheel()["hint"] != "" and not wheel()["hint"].isascii() and \
                wheel()["wheel"] == "helpers"
            capture("wheel-11-arabic.png")
            close_wheel()
            state["phase"] = "japanese_hint"
            return .5
        if phase == "japanese_hint":
            qa_look.apply(language='ja_JP')
            open_wheel()
            state["phase"] = "japanese_move"
            return .5
        if phase == "japanese_move":
            if not wait(phase, lambda: wheel() is not None):
                return .2
            event('MOUSEMOVE', 'NOTHING', *pill_point(choice_index("origin")))
            state["phase"] = "japanese_shot"
            return .5
        if phase == "japanese_shot":
            labels = ("Bottom", "Center", "Selected Points", "3D Cursor", "World Origin", "Cursor to Selected")
            expected = "開く: " + "、".join(map(iface_, labels))
            actual = wheel()
            checks["the_drawn_japanese_hint_lists_the_inner_choices_in_order"] = (
                actual["hint"] == expected and
                "".join(actual["hint_rows"]).replace(" ", "") == expected.replace(" ", ""))
            state["measured"]["japanese_inner_hint"] = actual["hint_rows"]
            capture("wheel-11-japanese-inner.png")
            close_wheel()
            if "look" in state:
                qa_look.restore(state.pop("look"))
            state["phase"] = "light"
            return .5
    except Exception as error:
        finish(error)
        return None
    return .2


def _area_region():
    _view, area = chat_view_state()
    return next(r for r in area.regions if r.type == 'WINDOW')


import qa_input  # noqa: E402  (synthetic clicks; after_clicks)
bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
