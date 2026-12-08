# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Scatter's paint brush by hand in the running app (doc/angelo/scatter.rst, "Paint").

Real default startup (Director Mode with the chat) and real input (``Window.event_simulate``); no provider, account
or network. On a hill with a scatter system of two layers: the chat bar's + menu opens the Scatter card on the
system, whose Paint starts the brush in the 3D view; a drag paints the first layer where it passes (the view shows
it, the surface is unchanged, the strokes' points lie on the hill), ``]`` widens the brush, Tab picks the next layer
and a drag paints that one; Ctrl and a drag erases that layer's points under it, the other layer's kept; Ctrl+Z
undoes the erase between strokes; Esc ends the brush.

Run through ``run_native_suites.py --gui --include test_blender_scatter_paint_gui``; check ``scatter-paint-gui.json``
for ``success`` and ``phase == "complete"``. The screenshots are the GUI proof (Director, the default view).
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
from bpy_extras import view3d_utils
from mathutils import Euler, Vector

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
import qa_hit  # noqa: E402  (window pixels of a surface's points: scale and right to left)
import qa_input  # noqa: E402  (real input)
import qa_plus_menu  # noqa: E402  (the + menu's pages, read from the chat's canvas state)
import qa_waits  # noqa: E402  (the runner's --timeout-scale)

product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-scatter-paint-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "scatter-paint-gui.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "screenshots": [], "measured": {}}
checks = state["checks"]
started = time.monotonic()


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    area = max((a for a in window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))
    return path


def view3d_pixels(path):
    """The 3D view's pixels in a window screenshot, every 4th (vision: did it change)."""
    area, _region = view3d()
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        width, height = image.size
        pixels = image.pixels[:]
    finally:
        bpy.data.images.remove(image)
    sx, sy = width / window().width, height / window().height
    x0, y0 = int(area.x * sx), int(area.y * sy)
    x1, y1 = int((area.x + area.width) * sx), int((area.y + area.height) * sy)
    return [tuple(round(pixels[(y * width + x) * 4 + c], 2) for c in range(3))
            for y in range(y0, y1, 4) for x in range(x0, x1, 4)]


def changed(before, after):
    a, b = view3d_pixels(Path(before)), view3d_pixels(Path(after))
    return sum(p != q for p, q in zip(a, b)) / max(1, len(b))


def chat():
    from angelo_agent import console
    area = next(a for a in window().screen.areas if console.is_chat(a))
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def view():
    from angelo_agent import chat_view
    return chat_view._views.get(chat()[0].session_uid, {})   # Keyed by session number (chat_view).


def at(rect):
    return qa_input.chat_point(chat()[1], rect)


def card_hit(action):
    from angelo_agent import card_host
    active = card_host._active
    area = next(a for a in window().screen.areas if a.session_uid == active.area)   # card_host keys by session number.
    region = next(r for r in area.regions if r.type == 'WINDOW')
    for rect, name, _value in reversed(active.plan.hits):
        if name == action:
            return qa_hit.point(qa_hit.PIXELS, region, rect)
    raise AssertionError("No %s on the card" % action)


def window_point(world):
    """Window pixels of a world point as the 3D view shows it."""
    _area, region = view3d()
    rv3d = region.data
    x, y = view3d_utils.location_3d_to_region_2d(region, rv3d, Vector(world))
    return qa_hit.xy(qa_hit.RAW, region, x, y)


def hill_z(x, y):
    return 1.5 * math.exp(-(x * x + y * y) / 80.0)


def build_scene():
    """A 30 m hill, a fern and a stone of the person's own (hidden far below), a scatter system of two layers."""
    from angelo_agent import scatter_spec, scatter_system
    for obj in list(bpy.context.scene.objects):
        if obj.type == 'MESH':
            bpy.data.objects.remove(obj)
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=60, y_subdivisions=60, size=30)
    hill = bpy.context.active_object
    hill.name = "Hill"
    for vertex in hill.data.vertices:
        vertex.co.z = hill_z(vertex.co.x, vertex.co.y)
    bpy.ops.mesh.primitive_cone_add(radius1=0.3, depth=0.9, location=(0, 0, -60))
    fern = bpy.context.active_object
    fern.name = "Fern"
    bpy.ops.mesh.primitive_ico_sphere_add(radius=0.2, location=(3, 0, -60))
    stone = bpy.context.active_object
    stone.name = "Stone"
    layers = scatter_spec.check_layers([
        {"name": "Ferns", "assets": [{"object": "x"}], "density": 1.5, "seed": 2},
        {"name": "Stones", "assets": [{"object": "x"}], "density": 1.0, "seed": 3}])
    system, _radii = scatter_system.create(bpy.context, hill, layers, [[fern], [stone]], name="Meadow")
    scatter_system.set_inputs(system, {"Density Scale": 0.0})   # Painted instances only: what the brush did.
    bpy.ops.object.select_all(action='DESELECT')
    system.select_set(True)
    bpy.context.view_layer.objects.active = system
    _area, region = view3d()
    rv3d = region.data
    rv3d.view_perspective = 'PERSP'
    rv3d.view_location = (0.0, 0.0, 0.0)
    rv3d.view_rotation = Euler((math.radians(50), 0.0, math.radians(30))).to_quaternion()
    rv3d.view_distance = 32.0
    return hill, system


def painted(system):
    from angelo_agent import scatter_paint
    return scatter_paint.painted_counts(system)


def stroke(points, **modifiers):
    qa_input.send(window(), qa_input.stroke_path([window_point((x, y, hill_z(x, y))) for x, y in points]),
                  **modifiers)


def key(kind, **modifiers):
    _area, region = view3d()
    x, y = region.x + region.width // 2, region.y + region.height // 2
    for value in ('PRESS', 'RELEASE'):
        window().event_simulate(type=kind, value=value, x=x, y=y, **modifiers)


def finish(error=None):
    if error:
        trace = "".join(traceback.format_exception(error))
        state["error"] = trace.replace("Traceback (most recent", "Trace (most recent")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_SCATTER_PAINT_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def wait(phase, condition, limit=30):
    since = state.setdefault("since", {}).setdefault(phase, time.monotonic())
    if condition():
        return True
    if time.monotonic() - since > limit * qa_waits.timeout_scale():
        raise AssertionError("Timed out in " + phase)
    return False


def tick():
    from angelo_agent import director, scatter_paint_ui
    phase = state["phase"]
    system = bpy.data.objects.get("Meadow")
    try:
        assert time.monotonic() - started < 300 * qa_waits.timeout_scale(), "Suite timed out"
        if phase == "boot":
            if not (qa_boot.started() and director.is_director(window())):
                return .3
            hill, _system = build_scene()
            state["surface"] = (len(hill.data.vertices), round(sum(v.co.z for v in hill.data.vertices), 6))
            rect = next((r for r, a, v in view().get("hits", []) if a == "attach"), None)
            if rect is not None:
                qa_input.press(window(), *at(rect))
            state["phase"] = "plus"
            return .6
        if phase == "plus":
            if not wait(phase, lambda: qa_plus_menu.is_open(view()), limit=6):
                return .2
            kind, rect = qa_plus_menu.step(view(), "popup_add_open", "scatter")
            if kind in ("open", "back", "scroll", "scroll_up", "wait"):
                wait("plus_row", lambda: False, limit=6)
                if kind in ("scroll", "scroll_up"):
                    wheel = 'WHEELUPMOUSE' if kind == "scroll_up" else 'WHEELDOWNMOUSE'
                    for value in ('PRESS', 'RELEASE'):
                        window().event_simulate(type=wheel, value=value, x=at(rect)[0], y=at(rect)[1])
                elif rect is not None:
                    qa_input.press(window(), *at(rect))
                return .4
            checks["the_plus_menu_row_opens_the_card"] = kind == "click"
            qa_input.press(window(), *at(rect))
            state["phase"] = "card"
            return .8
        if phase == "card":
            from angelo_agent import card_host
            active = card_host.active_card
            if not wait(phase, lambda: active() is not None and active().phase == "system"):
                return .2
            capture("paint-0-card.png")
            info = card_host.active_card().info or {}
            checks["the_card_offers_paint"] = not info.get("paint_refusal")
            qa_input.press(window(), *card_hit("paint"))
            state["phase"] = "brush"
            return .6
        if phase == "brush":
            if not wait(phase, lambda: scatter_paint_ui.painting[0] == 1):
                return .2
            state["before"] = str(capture("paint-1-brush.png"))
            stroke([(-8, -4), (-2, -2), (4, -4), (8, 0)])
            state["phase"] = "painted"
            return .8
        if phase == "painted":
            counts = painted(system)
            after = capture("paint-2-painted.png")
            state["measured"]["first_stroke"] = counts
            state["measured"]["view_changed_first"] = round(changed(state["before"], after), 4)
            checks["a_drag_paints_the_first_layer"] = counts["Ferns"] > 0 and counts["Stones"] == 0
            checks["the_view_shows_the_strokes_instances"] = state["measured"]["view_changed_first"] > 0.002
            co = [v.co for v in system.data.vertices]
            checks["painted_points_lie_on_the_hill"] = bool(co) and all(abs(c.z - hill_z(c.x, c.y)) < 0.05 for c in co)
            state["first"] = counts["Ferns"]
            settings = bpy.context.window_manager.angelo_scatter_brush
            state["radius"] = settings.radius
            key('RIGHT_BRACKET')
            key('TAB')
            state["phase"] = "keys"
            return .4
        if phase == "keys":
            settings = bpy.context.window_manager.angelo_scatter_brush
            checks["right_bracket_widens_the_brush"] = settings.radius > state["radius"]
            stroke([(-8, 6), (0, 8), (8, 6)])
            state["phase"] = "second_layer"
            return .8
        if phase == "second_layer":
            counts = painted(system)
            state["measured"]["second_stroke"] = counts
            checks["tab_then_a_drag_paints_the_next_layer"] = counts["Stones"] > 0 and counts["Ferns"] == state["first"]
            capture("paint-3-second-layer.png")
            stroke([(-8, 6), (0, 8), (8, 6)], ctrl=True)   # Over the stones just painted.
            state["phase"] = "erased"
            return .8
        if phase == "erased":
            counts = painted(system)
            state["measured"]["after_erase"] = counts
            capture("paint-4-erased.png")
            # Erase reaches the layer chosen (Stones, after Tab) by default; the first stroke's ferns stay.
            checks["ctrl_and_a_drag_erases"] = (counts["Stones"] < state["measured"]["second_stroke"]["Stones"]
                                                and counts["Ferns"] == state["first"])
            state["erase_total"] = sum(counts.values())
            key('Z', ctrl=True)
            state["phase"] = "undone"
            return 1.0
        if phase == "undone":
            counts = painted(bpy.data.objects["Meadow"])
            state["measured"]["after_undo"] = counts
            checks["ctrl_z_undoes_the_last_stroke"] = counts == state["measured"]["second_stroke"]
            # Review r1 MUST 6: one long move between two events paints along the way, not only where it lands.
            a, b = window_point((-8, -10, hill_z(-8, -10))), window_point((8, -10, hill_z(8, -10)))
            qa_input.send(window(), qa_input.drag_path(a, b, jump=True))
            state["phase"] = "jumped"
            return .8
        if phase == "jumped":
            middle = [v for v in system.data.vertices if abs(v.co.y + 10) < 2.5 and -3 < v.co.x < 3]
            state["measured"]["jump_middle"] = len(middle)
            checks["one_long_move_paints_along_the_way"] = len(middle) > 0
            # Review r1 MUST 3 & E9 r2 SHOULD 3: confirm the initial press placed points before leaving and releasing
            # outside the viewport, then confirm moving back paints nothing.
            area, region = view3d()
            other = next((a for a in window().screen.areas if a.as_pointer() != area.as_pointer()), None)
            away = (other.x + other.width // 2, other.y + other.height // 2) if other is not None else \
                (region.x + region.width // 2, region.y + region.height + 4)
            c, d, e = (window_point((x, 11, hill_z(x, 11))) for x in (-8, 8, 2))
            state["outside_before"] = len(system.data.vertices)
            state["outside_pts"] = (away, d, e)
            qa_input.send(window(), qa_input.drag_path(c, c, release=False, jump=True))
            state["phase"] = "outside_pressed"
            return .6
        if phase == "outside_pressed":
            initial = [v.co for v in system.data.vertices[state["outside_before"]:]]
            state["measured"]["outside_initial_placed"] = len(initial)
            state["outside_after_press"] = len(system.data.vertices)
            away, d, e = state["outside_pts"]
            qa_input.send(window(), [('MOUSEMOVE', 'NOTHING', away), qa_input.release_at(away),
                                     ('MOUSEMOVE', 'NOTHING', d), ('MOUSEMOVE', 'NOTHING', e)])
            state["phase"] = "outside"
            return .8
        if phase == "outside":
            after_release = [v.co for v in system.data.vertices[state["outside_after_press"]:]]
            state["measured"]["painted_after_release_outside"] = len(after_release)
            checks["a_release_outside_the_view_ends_the_stroke"] = (
                state["measured"]["outside_initial_placed"] > 0 and not after_release)
            # Review r2 MUST 2 & E9 r2 SHOULD 3: held out of the view and back elsewhere: pause right after the
            # FIRST return event and require a new point near the return position before sending further moves.
            # Full strength & hardness keep the single fresh return dab deterministic while leaving between == 0 strict.
            brush = bpy.context.window_manager.angelo_scatter_brush
            brush.strength, brush.hardness = 1.0, 1.0
            area, region = view3d()
            other = next((a for a in window().screen.areas if a.as_pointer() != area.as_pointer()), None)
            away = (other.x + other.width // 2, other.y + other.height // 2) if other is not None else \
                (region.x + region.width // 2, region.y + region.height + 4)
            f = window_point((-11, -6, hill_z(-11, -6)))
            back_pts = [window_point((x, -6, hill_z(x, -6))) for x in (10, 11, 12, 13)]
            state["excursion_before"] = len(system.data.vertices)
            state["excursion_rest"] = back_pts[1:]
            qa_input.send(window(), qa_input.drag_path(f, away, release=False, jump=True)
                          + [('MOUSEMOVE', 'NOTHING', back_pts[0])])
            state["phase"] = "excursion_first_return"
            return .6
        if phase == "excursion_first_return":
            added_first = [v.co for v in system.data.vertices[state["excursion_before"]:]]
            at_start_first = [c for c in added_first if abs(c.y + 6) < 2.5 and abs(c.x + 11.0) < 2.5]
            at_first_return = [c for c in added_first if abs(c.y + 6) < 2.5 and 7.5 <= c.x <= 12.5]
            between_first = [c for c in added_first if -6.0 < c.x < 6.0]
            state["measured"]["excursion_first_return"] = {
                "at_start": len(at_start_first), "at_first_return": len(at_first_return),
                "between": len(between_first)}
            rest = state["excursion_rest"]
            qa_input.send(window(), [('MOUSEMOVE', 'NOTHING', pt) for pt in rest]
                          + [qa_input.release_at(rest[-1])])
            state["phase"] = "excursion"
            return .8
        if phase == "excursion":
            # Review r3 SHOULD 5 & E9 r2 SHOULD 3: judge ONLY the current stroke's additions; require a new point
            # near the start AND on the very first return event, and zero points added between the endpoints.
            added = [v.co for v in system.data.vertices[state["excursion_before"]:]]
            at_start = [c for c in added if abs(c.y + 6) < 2.5 and abs(c.x + 11.0) < 2.5]
            at_return = [c for c in added if abs(c.y + 6) < 2.5 and 8.0 <= c.x <= 14.5]
            between = [c for c in added if -6.0 < c.x < 6.0]
            first_ret = state["measured"]["excursion_first_return"]
            state["measured"]["excursion"] = {"added": len(added), "at_start": len(at_start),
                                              "at_return": len(at_return), "between": len(between),
                                              "first_return": first_ret["at_first_return"]}
            checks["a_held_stroke_back_from_outside_paints_no_line_across"] = (
                not first_ret["between"] and first_ret["at_start"] > 0 and first_ret["at_first_return"] > 0
                and not between and len(at_start) > 0 and len(at_return) > 0)
            key('ESC')
            state["phase"] = "ended"
            return .6
        if phase == "ended":
            if not wait(phase, lambda: scatter_paint_ui.painting[0] == 0, limit=5):
                return .2
            checks["esc_ends_the_brush"] = True
            hill = bpy.data.objects["Hill"]
            checks["the_surface_is_unchanged"] = (len(hill.data.vertices), round(
                sum(v.co.z for v in hill.data.vertices), 6)) == state["surface"]
            capture("paint-5-done.png")
            # Review r2 MUST 4: the brush again, then a workspace switch takes its view away: it ends, and a key
            # after that reaches nothing of it.
            area, region = view3d()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.angelo.scatter_paint('INVOKE_DEFAULT', system="Meadow")
            state["phase"] = "reopened"
            return .6
        if phase == "reopened":
            if not wait(phase, lambda: scatter_paint_ui.painting[0] == 1, limit=5):
                return .2
            state["workspace"] = window().workspace.name
            window().workspace = next(w for w in bpy.data.workspaces if w != window().workspace)
            state["phase"] = "switched"
            return .8
        if phase == "switched":
            x, y = window().width // 2, window().height // 2
            for value in ('PRESS', 'RELEASE'):
                window().event_simulate(type='ESC', value=value, x=x, y=y)
            state["phase"] = "switched_away"
            return .6
        if phase == "switched_away":
            if not wait(phase, lambda: scatter_paint_ui.painting[0] == 0, limit=5):
                return .2
            checks["a_workspace_switch_ends_the_brush"] = True
            window().workspace = bpy.data.workspaces[state["workspace"]]
            state["phase"] = "workspace_restored"
            return .4
        if phase == "workspace_restored":
            if not wait(phase, lambda: window().workspace.name == state["workspace"], limit=5):
                return .2
            # Review r3 MUST 2: reopen the brush, switch scenes in the same workspace (retaining area & region),
            # then drag over the new scene's terrain: the brush ends and writes nothing to the old system.
            state["orig_scene"] = window().scene.name
            state["before_scene_switch"] = len(bpy.data.objects["Meadow"].data.vertices)
            area, region = view3d()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.angelo.scatter_paint('INVOKE_DEFAULT', system="Meadow")
            state["phase"] = "scene_reopened"
            return .6
        if phase == "scene_reopened":
            if not wait(phase, lambda: scatter_paint_ui.painting[0] == 1, limit=5):
                return .2
            other = bpy.data.scenes.new("OtherScene")
            mesh = bpy.data.meshes.new("OtherGround")
            mesh.from_pydata([(-20, -20, 0), (20, -20, 0), (20, 20, 0), (-20, 20, 0)], [], [(0, 1, 2, 3)])
            other.collection.objects.link(bpy.data.objects.new("OtherGround", mesh))
            window().scene = other
            state["phase"] = "scene_switched"
            return .6
        if phase == "scene_switched":
            if not wait(phase, lambda: window().scene.name == "OtherScene", limit=5):
                return .2
            _area, region = view3d()
            cx, cy = region.x + region.width // 2, region.y + region.height // 2
            qa_input.send(window(), qa_input.stroke_path([(cx - 40, cy), (cx + 40, cy)]))
            state["phase"] = "scene_dragged"
            return .6
        if phase == "scene_dragged":
            if not wait(phase, lambda: scatter_paint_ui.painting[0] == 0, limit=5):
                return .2
            after = len(bpy.data.objects["Meadow"].data.vertices)
            state["measured"]["scene_switch_verts"] = {"before": state["before_scene_switch"], "after": after}
            checks["a_scene_switch_ends_the_brush_and_never_writes_old_system"] = after == state["before_scene_switch"]
            other = window().scene
            window().scene = bpy.data.scenes[state["orig_scene"]]
            if other.name == "OtherScene":
                bpy.data.scenes.remove(other)
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:   # noqa: BLE001 - the report says why.
        finish(error)
        return None
    return .3


bpy.app.timers.register(qa_input.after_clicks(tick), first_interval=.5)
