# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Pixel Pencil by hand in a real window (doc/angelo/pixel_art.rst, "The Pixel Pencil").

A cube set up as pixel art, Texture Paint mode with the Pixel Pencil, and real mouse events through the window:

* hovering shows the outline of the texel a click would paint, on the face's plane;
* a drag across the front face paints one unbroken line of whole texels in the palette's colour, one texel thick;
* Ctrl+Z takes the whole stroke back in one step and Ctrl+Shift+Z brings it back (native image Undo);
* Ctrl-click picks a texel's colour into the palette; Fill floods the touching texels of one colour; Erase makes
  whole texels transparent;
* guarded work waits for the native stroke, a seam splits its line, and both tool keymaps claim modified LMB;
* the Image Editor checks Shift-click, Undo, random hover footprints, canvas refusal and cancellation;
* screenshots for the proof and the review: the painted cube (pixel-art-gui.png), the cursor and the Image Editor.
  The set-up card by hand, in Director and in several languages, is test_blender_pixel_art_card_director_gui.py.

Run through ``run_native_suites.py --gui --include test_blender_pixel_art_gui``; check ``pixel-art-gui.json`` for
``success`` and ``phase == "complete"``. No provider, account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from itertools import product
from pathlib import Path
from random import Random
from types import SimpleNamespace as NS

import bmesh
import bpy
import numpy as np
from bpy_extras import view3d_utils
from bl_ui.space_toolsystem_common import keymap_from_id
from mathutils import Quaternion, Vector

assert not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pixel-art-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "scripts/addons_core"))
from angelo_agent import edit_tool_hold, pixel_art, pixel_art_cursor, pixel_art_layout, pixel_art_math as pam  # noqa: E402
from angelo_agent import pixel_art_history, pixel_art_paint as pp, pixel_art_ui, uv_layout_snapshot  # noqa: E402
from angelo_agent.ui_text import rpt_  # noqa: E402
import qa_hit  # noqa: E402  (window pixels of a surface's points: a 3D view's projection is RAW region pixels)
import qa_input  # noqa: E402  (the one way a suite drags: drag_path, send)

state = {"success": False, "checks": {}, "observed": {}, "phase": "setup"}
checks, observed = state["checks"], state["observed"]
INK_BYTES = (230, 26, 153)   # The cube's original palette has none of these texels.
INK = tuple(byte / 255 for byte in INK_BYTES)
run = {}


def write():
    (OUT / "pixel-art-gui.json").write_text(json.dumps(state, indent=2, default=lambda o: getattr(o, "item", lambda: str(o))()))


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    area = max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == "WINDOW")


def image_editor():
    area = next(a for a in window().screen.areas if a.type == "IMAGE_EDITOR")
    return area, next(r for r in area.regions if r.type == "WINDOW")


def pixels(alpha=False):
    image, _node = pixel_art.pixel_image(bpy.data.objects["Crate"])
    out = np.empty(image.size[0] * image.size[1] * 4, dtype=np.float32)
    image.pixels.foreach_get(out)
    out = out.reshape(image.size[1], image.size[0], 4)
    return out[..., 3] if alpha else np.round(out[..., :3] * 255).astype(int)


def inked(texture):
    return np.argwhere((texture == INK_BYTES).all(axis=2))


def swatch_bytes(entry):
    return tuple(round(v * 255) for v in pam.palette_from_linear(entry.color))


def screen_point(world):
    area, region = view3d()
    point = view3d_utils.location_3d_to_region_2d(region, area.spaces.active.region_3d, Vector(world))
    x, y = qa_hit.xy(qa_hit.RAW, region, point.x, point.y)
    return int(x), int(y)


def press(x, y, **modifiers):
    win = window()
    win.event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)
    win.event_simulate(type="LEFTMOUSE", value="PRESS", x=x, y=y, **modifiers)


def release(x, y):
    window().event_simulate(type="LEFTMOUSE", value="RELEASE", x=x, y=y)


def key(name, ctrl=False, shift=False):
    win = window()
    win.event_simulate(type=name, value="PRESS", ctrl=ctrl, shift=shift)
    win.event_simulate(type=name, value="RELEASE", ctrl=ctrl, shift=shift)


def refused_start_painting(obj, area, region):
    """Review r4 SHOULD / r6 MUST: a card Make with Start Painting whose Undo push is refused leaves the object as it
    was and gives back what entering Texture Paint changed: each unpinned UV Editor's picture, still unpinned (an
    active one and an inactive one in an area that now shows another editor), the Solid colour and the paint tool."""
    picture = bpy.data.images.new("Person's picture", 8, 8)
    # The factory layout has no UV Editor: the two smallest other areas show one each; the second goes back to its
    # own editor at once, so its UV space is inactive (Blender's sync still sets its image).
    hosts = sorted((a for a in window().screen.areas if a.type != "VIEW_3D"), key=lambda a: a.width * a.height)[:2]
    kinds = [host.ui_type for host in hosts]
    editors = []
    for host in hosts:
        host.ui_type = "UV"
        space = host.spaces.active
        space.image = picture   # RNA pins a UV Editor when it sets the image: unpin it, as a person's follows faces.
        space.use_image_pin = False
        editors.append(space)
    hosts[1].ui_type = kinds[1]
    shading = area.spaces.active.shading
    shading.type, shading.color_type = "SOLID", "MATERIAL"
    tool = bpy.context.workspace.tools.from_space_view3d_mode("PAINT_TEXTURE", create=False)
    tool_before = tool.idname if tool is not None else None
    real_push = pixel_art_ui._undo_make

    fired = []   # The refusal comes after Texture Paint and the Pixel Pencil were set, as in a real refused push.

    def refused():
        tool_now = bpy.context.workspace.tools.from_space_view3d_mode("PAINT_TEXTURE", create=False)
        shown = [getattr(space.image, "name", None) for space in editors]
        fired.append((obj.mode, tool_now.idname if tool_now is not None else None, shown))
        raise RuntimeError("undo push refused")

    pixel_art_ui._undo_make = refused
    try:
        with bpy.context.temp_override(window=window(), area=area, region=region):
            pixel_art_ui.CardActions(obj).run({"density": 16, "source": "BLANK", "start_painting": True})
        raised = False
    except Exception:   # The refusal reaches the card (whatever type the set-up's rollback gives it).
        raised = True
    finally:
        pixel_art_ui._undo_make = real_push
    tool = bpy.context.workspace.tools.from_space_view3d_mode("PAINT_TEXTURE", create=False)
    given_back = [(getattr(space.image, "name", None), space.use_image_pin) for space in editors]
    observed["refused_start_painting"] = {"mode": obj.mode, "editors": given_back, "colour": shading.color_type,
                                          "tool": [tool_before, tool and tool.idname],
                                          "uv_maps": len(obj.data.uv_layers), "fired": fired}
    painting = fired and fired[0][:2] == ("TEXTURE_PAINT", "angelo.pixel_pencil")
    synced = painting and all(name not in (None, picture.name) for name in fired[0][2])   # Texture Paint showed its canvas.
    checks["a_refused_start_painting_gives_back_mode_editor_shading_and_tool"] = (
        raised and painting and synced and obj.mode == "OBJECT"
        and given_back == [(picture.name, False), (picture.name, False)] and shading.color_type == "MATERIAL"
        and (tool and tool.idname) == (tool_before or "builtin.brush") and len(obj.data.uv_layers) == 1)
    # Codex r5/r7 SHOULD: an editor that cannot be given back never keeps the object in Texture Paint and never
    # replaces the refusal: its failure is noted on it.
    real_kept = pixel_art_history.editors_kept

    def failing_kept(context, view):
        def put_back():
            raise RuntimeError("editor gone")
        return put_back

    pixel_art_ui._undo_make, pixel_art_history.editors_kept = refused, failing_kept
    caught = None
    try:
        with bpy.context.temp_override(window=window(), area=area, region=region):
            pixel_art_ui.CardActions(obj).run({"density": 16, "source": "BLANK", "start_painting": True})
    except Exception as error:
        caught = error
    finally:
        pixel_art_ui._undo_make, pixel_art_history.editors_kept = real_push, real_kept
    chain, link = [], caught
    while link is not None and link not in chain:
        chain.append(link)
        link = link.__cause__ or link.__context__
    notes = " ".join(note for error in chain for note in getattr(error, "__notes__", []))
    observed["refused_start_painting_editor_failure"] = {"mode": obj.mode, "notes": notes, "caught": repr(caught)}
    checks["a_failed_editor_give_back_still_leaves_texture_paint"] = (
        caught is not None and obj.mode == "OBJECT" and "editors not given back" in notes)
    for space in editors:
        space.image = None
    hosts[0].ui_type = kinds[0]
    bpy.data.images.remove(picture)


def set_up():
    bpy.context.preferences.view.show_splash = False
    if not hasattr(bpy.types, "ANGELO_OT_pixel_paint"):
        pixel_art_ui.register()
    bpy.data.batch_remove(tuple(bpy.data.objects))
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    mesh = bpy.data.meshes.new("Crate")
    bm.to_mesh(mesh)
    bm.free()
    mesh.uv_layers.new(name="UVMap")
    obj = bpy.data.objects.new("Crate", mesh)
    bpy.context.scene.collection.objects.link(obj)
    material = bpy.data.materials.new("Wood")
    material.node_tree.nodes["Principled BSDF"].inputs["Base Color"].default_value = (0.3, 0.15, 0.05, 1.0)
    mesh.materials.append(material)
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj
    area, region = view3d()
    refused_start_painting(obj, area, region)
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.angelo.pixel_art("EXEC_DEFAULT", density=16.0, colours=4, unwrap="SMART", snap="ISLANDS")
        pixel_art_ui._start_painting(bpy.context, obj)
        bpy.ops.ed.undo_push(message="Pixel Art set up")   # As the person's dialog leaves the stack.
    rv3d = area.spaces.active.region_3d
    rv3d.view_perspective = "ORTHO"
    rv3d.view_rotation = Quaternion((1, 0, 0), 1.5707963)   # Front view: looking along +Y at the -Y face.
    rv3d.view_location, rv3d.view_distance = (0, 0, 0), 4.0
    palette = bpy.context.scene.tool_settings.image_paint.palette
    entry = palette.colors.new()
    entry.color = tuple(pam.palette_to_linear(INK))
    palette.colors.active = entry
    observed["tool"] = bpy.context.workspace.tools.from_space_view3d_mode("PAINT_TEXTURE").idname


def connected(texels):
    """Whether the texels form one 8-connected piece."""
    if not texels:
        return False
    todo, seen = [next(iter(texels))], set()
    while todo:
        x, y = todo.pop()
        if (x, y) in seen:
            continue
        seen.add((x, y))
        todo += [(x + i, y + j) for i in (-1, 0, 1) for j in (-1, 0, 1) if (x + i, y + j) in texels]
    return seen == texels


def undo_state():
    stack = bpy.context.window_manager.undo_stack
    return stack.active_index, [(step.name, step.type, step.is_substep) for step in stack.steps]


def guarded_probe():
    run["guard_attempts"], run["guard_calls"] = [], []
    guarded = edit_tool_hold.guarded(lambda: run["guard_calls"].append(pp.texels.is_open()))

    def attempt():
        run["guard_attempts"].append(pp.texels.is_open())
        return guarded()

    bpy.app.timers.register(attempt, first_interval=0.0)


def pencil_press_matches(context, tool_id):
    """Resolve real Event instances with the active tool map, before the mode map is searched."""
    config = context.window_manager.keyconfigs.user
    name = keymap_from_id(context, context.space_data.type, tool_id)
    tool_map = config.keymaps[name].keymap_items
    mode_map = config.keymaps["Image Paint"].keymap_items
    modifiers = ("shift", "ctrl", "alt", "oskey", "hyper")
    stock_brush = any(item.active and item.type == "LEFTMOUSE" and item.idname == "paint.image_paint" for item in mode_map)
    found = []
    for values in product((False, True), repeat=len(modifiers)):
        keys = dict(zip(modifiers, values))
        # Queue away from the editors. Match this event against the tool map in the supplied context.
        event = window().event_simulate(type="LEFTMOUSE", value="PRESS", x=-1, y=-1, **keys)
        tool = tool_map.match_event(event)
        found.append(tool.idname if tool is not None else None)
        window().event_simulate(type="LEFTMOUSE", value="RELEASE", x=-1, y=-1, **keys)
    return stock_brush and all(operator == "angelo.pixel_paint" for operator in found)


def paint_across_seam(context):
    """Two adjacent quads, with a short UV gap that the distance limit alone would bridge."""
    mesh = bpy.data.meshes.new("Pencil seam mesh")
    obj = bpy.data.objects.new("Pencil seam surface", mesh)
    context.scene.collection.objects.link(obj)
    mesh.from_pydata([(-1, -1, -1), (0, -1, -1), (1, -1, -1), (-1, -1, 1), (0, -1, 1), (1, -1, 1)],
                     [], [(0, 1, 4, 3), (1, 2, 5, 4)])
    image = bpy.data.images.new("Pencil seam canvas", 32, 24)
    coords = [(2.25, 3.25), (7.75, 3.25), (7.75, 15.75), (2.25, 15.75),
              (12.25, 3.25), (17.75, 3.25), (17.75, 15.75), (12.25, 15.75)]
    layer = mesh.uv_layers.new()
    layer.uv.foreach_set("vector", [c for x, y in coords for c in (x / 32, y / 24)])
    mesh.update()
    context.view_layer.update()
    surface = pp.surface(context, obj, layer.name)
    region, rv3d = context.region, context.region_data
    points = [view3d_utils.location_3d_to_region_2d(region, rv3d, Vector((x, -1, 0.1))) for x in (-0.7, 0.6)]
    stroke = pp.Stroke(image, 1, False, False, INK)
    try:
        hits = [stroke.sample(context, surface, p) for p in [points[0], *pp.samples(*points)]]
        only_hits = [(hit, island) for hit, island in hits if hit is not None]
        crossing = [(a, b) for (a, i), (b, j) in zip(only_hits, only_hits[1:]) if i != j]
        stroke.begin("3D")
        stroke.paint(hits)
    finally:
        stroke.close()
    data = np.empty(32 * 24 * 4, dtype=np.float32)
    image.pixels.foreach_get(data)
    painted = inked(np.rint(data.reshape(24, 32, 4)[..., :3] * 255))
    xs = set(painted[:, 1])
    observed["seam"] = {"columns": sorted(xs), "transitions": len(crossing)}
    return (any(1 < b.texel[0] - a.texel[0] <= pp.MAX_JOIN for a, b in crossing)
            and any(x < 8 for x in xs) and any(x >= 12 for x in xs)
            and all(3 <= y < 16 and (2 <= x < 8 or 12 <= x < 18) for y, x in painted))


def hover_matches_first_footprint(context):
    """Compare the displayed border to the actual planner's first write list on a non-square image."""
    space, view = context.space_data, context.region.view2d
    image = bpy.data.images.new("Pencil hover canvas", 19, 11)
    props = context.workspace.tools.from_space_image_mode("PAINT").operator_properties("angelo.pixel_paint")
    previous = (space.image, props.size, props.round_tip)
    space.image = image
    rng = Random(763)
    coords = [(rng.random(), rng.random()) for _ in range(20)] + [(0, 0), (0.02, 0.97), (0.97, 0.02)]
    width, height = image.size
    comparisons = 0
    try:
        for size, round_tip in product(range(1, 9), (False, True)):
            props.size, props.round_tip = size, round_tip
            for u, v in coords:
                xy = view.view_to_region(u, v, clip=False)
                stroke = pp.Stroke(image, size, round_tip, False, INK, repeat=False)
                actions = stroke.texels_for(view.region_to_view(*xy)).get(0, [])
                border = [view.view_to_region(x / width, y / height, clip=False)
                          for edge in pam.outline([p for p, paint in actions if paint]) for x, y in edge]
                if sorted(border) != sorted(pixel_art_cursor.outline_at(context, xy)):
                    return False
                comparisons += bool(border)
    finally:
        space.image, props.size, props.round_tip = previous
    return comparisons >= 20 * 16


class InvokeProbe:
    """Use the registered operator's invoke and reports at exact fixture coordinates."""
    invoke = pixel_art_ui.ANGELO_OT_pixel_paint.invoke
    cancel = pixel_art_ui.ANGELO_OT_pixel_paint.cancel
    _refused = pixel_art_ui.ANGELO_OT_pixel_paint._refused
    _track_apply = pixel_art_ui.ANGELO_OT_pixel_paint._track_apply
    size, round_tip, pixel_perfect = 1, False, True

    def __init__(self, mode):
        self.mode, self.reports = mode, []

    def report(self, levels, message):
        self.reports.append((levels, message))


def canvas_domains(context):
    """The flat editor's bounds are shared by Pencil, Fill and hover."""
    space = context.space_data
    previous = (space.image, space.show_repeat)
    view = context.region.view2d
    image = bpy.data.images.new("Pencil bounds canvas", 13, 9)
    space.image, space.show_repeat = image, False
    try:
        xy = view.view_to_region(1.25, -0.5, clip=False)
        event = NS(mouse_region_x=xy[0], mouse_region_y=xy[1], ctrl=False)
        start = undo_state()
        checks["outside_an_unrepeated_image_creates_no_footprint_fill_cursor_or_undo"] = (
            InvokeProbe("PENCIL").invoke(context, event) == {"CANCELLED"}
            and InvokeProbe("FILL").invoke(context, event) == {"CANCELLED"}
            and not pixel_art_cursor.outline_at(context, xy) and undo_state() == start and not pp.texels.is_open())
        missing = bpy.data.images.new("Missing Pencil canvas", 8, 9)
        missing.source = "FILE"
        missing.filepath = str(OUT / "absent" / "unavailable-paint.png")
        missing.reload()
        assert tuple(missing.size) == (0, 0)
        space.image = missing
        xy = view.view_to_region(0.5, 0.5, clip=False)
        probe = InvokeProbe("PENCIL")
        start = undo_state()
        checks["missing_file_invocation_leaves_no_open_stroke_or_undo_step"] = (
            probe.invoke(context, NS(mouse_region_x=xy[0], mouse_region_y=xy[1], ctrl=False)) == {"CANCELLED"}
            and probe.reports == [({"ERROR"}, rpt_(pp.NO_BUFFER))]
            and undo_state() == start and not pp.texels.is_open())
    finally:
        space.image, space.show_repeat = previous


def tick():
    try:
        phase = state["phase"]
        if phase == "setup":
            set_up()
            state["phase"] = "hover"
            return 1.5   # The view redraws first, so its matrices are the front view's.
        if phase == "hover":   # The pointer enters the view before the press, as a person's does.
            run["start"], run["end"] = screen_point((-0.7, -1.0, 0.1)), screen_point((0.7, -1.0, 0.3))
            window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=run["start"][0] - 5, y=run["start"][1])
            # The window's first click only activates it under Xvfb: a pick first, which changes nothing kept.
            press(*run["start"], ctrl=True)
            release(*run["start"])
            state["phase"] = "probe"
            return 0.5
        if phase == "probe":
            observed["probe"] = dict(pp.last_stroke)
            window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=run["start"][0], y=run["start"][1])
            state["phase"] = "hovered"
            return 0.5
        if phase == "hovered":
            points = list(pixel_art_cursor._outline["points"])
            observed["cursor"] = {"points": len(points)}
            bpy.ops.screen.screenshot(filepath=str(OUT / "pixel-art-gui-cursor.png"))
            # One texel's square on the front face (y = -1): four edges, every corner on the face's plane.
            checks["the_cursor_outlines_the_texel_under_the_pointer"] = len(points) == 8 and all(
                abs(p[1] + 1.0) < 1e-3 for p in points)
            palette = bpy.context.scene.tool_settings.image_paint.palette
            palette.colors.active = next(c for c in palette.colors if swatch_bytes(c) == INK_BYTES)
            state["phase"] = "stroke"
            return 0.5
        if phase == "stroke":
            observed["mode_before_stroke"] = bpy.context.mode
            run["before"] = pixels()
            run["drag"] = qa_input.drag_path(run["start"], run["end"])
            qa_input.send(window(), run["drag"][:3])   # The pointer arrives and presses, then holds.
            state["phase"] = "stroke_down"
            return 0.3
        if phase == "stroke_down":
            run["stroke_open_while_pressed"] = pp.texels.is_open()
            guarded_probe()
            state["phase"] = "stroke_waiting"
            return 0.3
        if phase == "stroke_waiting":
            run["guard_waited"] = bool(run["guard_attempts"]) and all(run["guard_attempts"]) and not run["guard_calls"]
            qa_input.send(window(), run["drag"][3:])
            state["phase"] = "stroked"
            return 0.5
        if phase == "stroked":
            painted = inked(pixels())
            run["painted"] = pixels()
            chain = set(map(tuple, painted.tolist()))
            joined = connected(chain)
            span = max(np.ptp(painted[:, 0]), np.ptp(painted[:, 1])) + 1 if len(chain) else 0
            thin = bool(len(chain) == span)   # An 8-connected line one texel thick: one texel per step of its long axis.
            changed = (run["painted"] != run["before"]).any(axis=2)
            observed["stroke"] = {"texels": len(chain), "span": int(span), "chain": sorted(chain), "start": run["start"], "end": run["end"],
                                  "operator": dict(pp.last_stroke), "changed": int(changed.sum()),
                                  "changed_to": sorted({tuple(c) for c in run["painted"][changed].tolist()})[:5],
                                  "ops": [op.bl_idname for op in bpy.context.window_manager.operators][-5:]}
            checks["a_drag_paints_one_unbroken_line_of_whole_texels"] = len(chain) >= 16 and joined
            checks["the_line_is_one_texel_thick"] = thin
            observed["hold"] = {"attempted_while_open": run["guard_attempts"], "ran_while_open": run["guard_calls"]}
            checks["guarded_work_runs_once_after_release"] = (run["stroke_open_while_pressed"] and run["guard_waited"]
                                                              and run["guard_calls"] == [False])
            bpy.ops.screen.screenshot(filepath=str(OUT / "pixel-art-gui.png"))
            key("Z", ctrl=True)
            state["phase"] = "undone"
            return 0.5
        if phase == "undone":
            checks["ctrl_z_takes_the_stroke_back_in_one_step"] = bool((pixels() == run["before"]).all())
            key("Z", ctrl=True, shift=True)
            state["phase"] = "redone"
            return 0.5
        if phase == "redone":
            checks["ctrl_shift_z_brings_it_back"] = bool((pixels() == run["painted"]).all())
            palette = bpy.context.scene.tool_settings.image_paint.palette
            run["colours"] = len(palette.colors)
            press(*screen_point((0.0, -1.0, -0.6)), ctrl=True)   # Below the line: the cube's own colour.
            release(*screen_point((0.0, -1.0, -0.6)))
            state["phase"] = "picked"
            return 0.5
        if phase == "picked":
            palette = bpy.context.scene.tool_settings.image_paint.palette
            active = swatch_bytes(palette.colors.active)
            checks["ctrl_click_picks_a_texel_colour"] = active != INK_BYTES and \
                len(palette.colors) == run["colours"]
            palette.colors.active = next(c for c in palette.colors if swatch_bytes(c) == INK_BYTES)
            tool = bpy.context.workspace.tools.from_space_view3d_mode("PAINT_TEXTURE")
            tool.operator_properties("angelo.pixel_paint").mode = "FILL"
            run["before_fill"] = len(inked(pixels()))
            press(*screen_point((0.0, -1.0, -0.6)))
            release(*screen_point((0.0, -1.0, -0.6)))
            state["phase"] = "filled"
            return 0.5
        if phase == "filled":
            grown = len(inked(pixels())) - run["before_fill"]
            observed["fill"] = {"texels": int(grown)}
            checks["fill_floods_the_touching_texels"] = grown > 4
            bpy.ops.screen.screenshot(filepath=str(OUT / "pixel-art-gui-filled.png"))
            tool = bpy.context.workspace.tools.from_space_view3d_mode("PAINT_TEXTURE")
            tool.operator_properties("angelo.pixel_paint").mode = "ERASE"
            run["clear_before"] = int((pixels(alpha=True) < 0.5).sum())
            a, b = screen_point((-0.5, -1.0, 0.5)), screen_point((0.5, -1.0, 0.5))
            qa_input.send(window(), qa_input.drag_path(a, (b[0], a[1])))
            state["phase"] = "erased"
            return 0.5
        if phase == "erased":
            cleared = int((pixels(alpha=True) < 0.5).sum()) - run["clear_before"]
            observed["erase"] = {"texels": cleared}
            bpy.ops.screen.screenshot(filepath=str(OUT / "pixel-art-gui-erased.png"))
            checks["erase_makes_whole_texels_transparent"] = cleared >= 8
            area, region = view3d()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                checks["the_texture_paint_keymap_claims_every_modified_lmb"] = pencil_press_matches(
                    bpy.context, "angelo.pixel_pencil")
                checks["crossing_a_seam_leaves_the_uv_gap_unpainted"] = paint_across_seam(bpy.context)
            tool = bpy.context.workspace.tools.from_space_view3d_mode("PAINT_TEXTURE")
            tool.operator_properties("angelo.pixel_paint").mode = "PENCIL"
            run["focus_points"] = [screen_point((-0.6, -1.0, -0.3)), screen_point((-0.2, -1.0, -0.3)),
                                   screen_point((0.6, -1.0, -0.3))]
            # A drag starts; focus will leave before its button is released.
            qa_input.send(window(), qa_input.drag_path(run["focus_points"][0], run["focus_points"][1], release=False))
            state["phase"] = "focus_leave"
            return 0.3
        if phase == "focus_leave":   # Review: a lost release kept painting on pointer moves until the next click.
            run["focus_before"], run["focus_open"] = len(inked(pixels())), pp.texels.is_open()
            window().event_simulate(type="WINDOW_DEACTIVATE", value="NOTHING", x=run["focus_points"][1][0],
                                    y=run["focus_points"][1][1])
            state["phase"] = "focus_left"
            return 0.3
        if phase == "focus_left":
            window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=run["focus_points"][2][0],
                                    y=run["focus_points"][2][1])
            state["phase"] = "focus_checked"
            return 0.3
        if phase == "focus_checked":
            after = len(inked(pixels()))
            observed["focus_lost"] = {"open_mid_drag": run["focus_open"], "before": run["focus_before"],
                                      "after": after, "open_after": pp.texels.is_open()}
            checks["a_stroke_ends_when_focus_leaves_mid_drag"] = (
                run["focus_open"] and after == run["focus_before"] and not pp.texels.is_open())
            qa_input.send(window(), [qa_input.release_at(run["focus_points"][2])])
            state["phase"] = "image_transition"
            return 0.3
        if phase == "image_transition":
            area, _region = view3d()   # The same tool in the Image Editor's paint mode.
            area.ui_type = "IMAGE_EDITOR"
            space = area.spaces.active
            space.image, _node = pixel_art.pixel_image(bpy.data.objects["Crate"])
            space.mode = "PAINT"
            state["phase"] = "image_editor"
            return 0.5
        if phase == "image_editor":
            area, region = image_editor()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.wm.tool_set_by_id(name="angelo.pixel_pencil_image", space_type="IMAGE_EDITOR")
                tool = bpy.context.workspace.tools.from_space_image_mode("PAINT")
                tool.operator_properties("angelo.pixel_paint").mode = "PENCIL"
                bpy.ops.image.view_all(fit_view=True)
            state["phase"] = "image_editor_paint"
            return 0.5
        if phase == "image_editor_paint":
            area, region = image_editor()
            image = area.spaces.active.image
            alpha = pixels(alpha=True)
            ys, xs = np.nonzero(alpha < 0.5)   # A clear texel: whatever paints it opaque is this stroke.
            pick = len(xs) // 2
            run["texel"] = (int(xs[pick]), int(ys[pick]))
            u, v = (run["texel"][0] + 0.5) / image.size[0], (run["texel"][1] + 0.5) / image.size[1]
            x, y = qa_hit.xy(qa_hit.RAW, region, *region.view2d.view_to_region(u, v, clip=False))
            run["image_point"] = int(x), int(y)
            press(*run["image_point"], shift=True)
            state["phase"] = "image_editor_painted"
            return 0.5
        if phase == "image_editor_painted":
            x, y = run["texel"]
            painted = bool(pixels(alpha=True)[y, x] > 0.5 and (pixels()[y, x] == INK_BYTES).all())
            observed["image_editor"] = {"texel": [x, y], "painted": painted}
            checks["shift_click_paints_a_whole_texel_with_the_pixel_pencil"] = painted and pp.last_stroke.get("mode") == "PENCIL"
            area, region = image_editor()
            operator = next((op for op in window().modal_operators if op.bl_idname == "ANGELO_OT_pixel_paint"), None)
            was_open = pp.texels.is_open()
            if operator is not None:
                with bpy.context.temp_override(window=window(), area=area, region=region):
                    operator.cancel(bpy.context)
            checks["the_cancel_callback_closes_a_held_stroke"] = operator is not None and was_open and not pp.texels.is_open()
            release(*run["image_point"])
            key("Z", ctrl=True)
            state["phase"] = "image_editor_undone"
            return 0.5
        if phase == "image_editor_undone":
            x, y = run["texel"]
            checks["ctrl_z_takes_the_image_editor_stroke_back"] = bool(pixels(alpha=True)[y, x] < 0.5)
            bpy.ops.screen.screenshot(filepath=str(OUT / "pixel-art-gui-image-editor.png"))
            area, region = image_editor()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                checks["the_image_editor_keymap_claims_every_modified_lmb"] = pencil_press_matches(
                    bpy.context, "angelo.pixel_pencil_image")
                checks["random_hover_outlines_equal_the_first_footprint_for_sizes_one_to_eight"] = \
                    hover_matches_first_footprint(bpy.context)
                canvas_domains(bpy.context)
            area.ui_type = "VIEW_3D"
            state["phase"] = "two_window_setup"
            return 0.3
        if phase == "two_window_setup":
            # Integrated F5+E7 two-real-window Local View fixture: window 2 edits B (custom UVs, selected face +
            # isolated edge + history) and B_no_uv (no UV maps) in Edge Select while both stay visible in layer_a's
            # default view; window 1 isolates A (cube) and A_curved (monkey with saved select_history) in Local View
            # and runs Make Pixel Art -> Blank (Smart Project), plus a UV Editor unfold check on A_uv_ed.
            with bpy.context.temp_override(window=window()):
                if bpy.context.mode != "OBJECT":
                    bpy.ops.object.mode_set(mode="OBJECT")
            scene_tw = bpy.data.scenes.new("Pixel Art Two Windows")
            window().scene = scene_tw
            layer_a = scene_tw.view_layers[0]
            layer_b = scene_tw.view_layers.new("PixelArtOtherEdit")
            col_a = bpy.data.collections.new("PixelArtWindowA")
            col_b = bpy.data.collections.new("PixelArtWindowB")
            scene_tw.collection.children.link(col_a)
            scene_tw.collection.children.link(col_b)
            # Target A (0-fold cube) in col_a.
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=2.0)
            mesh_a = bpy.data.meshes.new("PixelArtTargetA")
            bm.to_mesh(mesh_a)
            bm.free()
            obj_a = bpy.data.objects.new("PixelArtTargetA", mesh_a)
            col_a.objects.link(obj_a)
            # B (custom UV map) and B_no_uv (no UV map) in col_b, both visible in layer_a default view.
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=2.0)
            uv_l = bm.loops.layers.uv.new("CustomB")
            for f in bm.faces:
                for i, loop in enumerate(f.loops):
                    loop[uv_l].uv = (5.0 + 0.1 * i, 3.0 + 0.2 * f.index)
            mesh_b = bpy.data.meshes.new("PixelArtEditB")
            bm.to_mesh(mesh_b)
            bm.free()
            obj_b = bpy.data.objects.new("PixelArtEditB", mesh_b)
            col_b.objects.link(obj_b)
            bm = bmesh.new()
            bmesh.ops.create_cube(bm, size=2.0)
            mesh_bn = bpy.data.meshes.new("PixelArtEditBNoUV")
            bm.to_mesh(mesh_bn)
            bm.free()
            obj_bn = bpy.data.objects.new("PixelArtEditBNoUV", mesh_bn)
            col_b.objects.link(obj_bn)
            # Curved targets A_curved (monkey for Local View + saved select_history) and A_uv_ed (for UV Editor).
            window().view_layer = layer_a
            curved_objs = []
            for cname in ("PixelArtTargetCurved", "PixelArtTargetUvEditor"):
                with bpy.context.temp_override(window=window()):
                    bpy.ops.mesh.primitive_monkey_add()
                cobj = bpy.context.active_object
                cobj.name = cname
                for col in list(cobj.users_collection):
                    col.objects.unlink(cobj)
                col_a.objects.link(cobj)
                curved_objs.append(cobj)
            obj_a_curved, obj_a_uv_ed = curved_objs
            layer_b.layer_collection.children[col_a.name].exclude = True
            area, _region = view3d()
            with bpy.context.temp_override(window=window(), area=area):
                bpy.ops.wm.window_new_main()
            win2 = bpy.context.window_manager.windows[-1]
            win2.scene = scene_tw
            win2.view_layer = layer_b
            run.update(tw_scene=scene_tw.name, tw_win2=win2, tw_layer_a=layer_a.name, tw_layer_b=layer_b.name,
                       tw_a=obj_a.name, tw_a_curved=obj_a_curved.name, tw_a_uv_ed=obj_a_uv_ed.name,
                       tw_b=obj_b.name, tw_bn=obj_bn.name)
            state["phase"] = "two_window_run"
            return 0.3
        if phase == "two_window_run":
            scene_tw = bpy.data.scenes[run["tw_scene"]]
            layer_a = scene_tw.view_layers[run["tw_layer_a"]]
            layer_b = scene_tw.view_layers[run["tw_layer_b"]]
            win2 = run["tw_win2"]
            obj_a = bpy.data.objects[run["tw_a"]]
            obj_a_curved = bpy.data.objects[run["tw_a_curved"]]
            obj_a_uv_ed = bpy.data.objects[run["tw_a_uv_ed"]]
            obj_b = bpy.data.objects[run["tw_b"]]
            obj_bn = bpy.data.objects[run["tw_bn"]]

            def edit_state(target):
                edit = bmesh.from_edit_mesh(target.data)
                edit.verts.ensure_lookup_table()
                edit.edges.ensure_lookup_table()
                edit.faces.ensure_lookup_table()
                uv_names = list(edit.loops.layers.uv.keys())
                uvs = {}
                for uname in uv_names:
                    ulayer = edit.loops.layers.uv[uname]
                    uvs[uname] = [(round(loop[ulayer].uv.x, 6), round(loop[ulayer].uv.y, 6))
                                  for f in edit.faces for loop in f.loops]
                return {
                    "life": uv_layout_snapshot.edit_lifetime(target),
                    "uv_layers": uv_names,
                    "uvs": uvs,
                    "verts": [v.index for v in edit.verts if v.select],
                    "edges": [e.index for e in edit.edges if e.select],
                    "faces": [f.index for f in edit.faces if f.select],
                    "history": [(type(elem).__name__, elem.index) for elem in edit.select_history],
                }

            try:
                # Seed saved select_history on obj_a_curved before returning to Object Mode (review 0084 MUST 2).
                for o in layer_a.objects:
                    o.select_set(o == obj_a_curved, view_layer=layer_a)
                layer_a.objects.active = obj_a_curved
                with bpy.context.temp_override(window=window()):
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="DESELECT")
                bm_ac = bmesh.from_edit_mesh(obj_a_curved.data)
                bm_ac.faces.ensure_lookup_table()
                bm_ac.select_history.clear()
                for idx in (0, 1, 2):
                    bm_ac.faces[idx].select_set(True)
                    bm_ac.select_history.add(bm_ac.faces[idx])
                bm_ac.select_flush_mode()
                bmesh.update_edit_mesh(obj_a_curved.data, loop_triangles=False, destructive=False)
                with bpy.context.temp_override(window=window()):
                    bpy.ops.object.mode_set(mode="OBJECT")

                # Edit BOTH obj_b (custom UVs + 1 selected face + 1 isolated edge + history) and obj_bn (0 UV maps)
                # in window 2 on layer_b while both remain visible in layer_a's default view.
                for o in layer_b.objects:
                    o.select_set(o in (obj_b, obj_bn), view_layer=layer_b)
                layer_b.objects.active = obj_b
                scene_tw.tool_settings.use_uv_select_sync = False
                scene_tw.tool_settings.mesh_select_mode = (False, True, False)
                with bpy.context.temp_override(window=win2):
                    bpy.ops.object.mode_set(mode="EDIT")
                    bpy.ops.mesh.select_all(action="DESELECT")
                bm_b = bmesh.from_edit_mesh(obj_b.data)
                bm_b.faces.ensure_lookup_table()
                bm_b.edges.ensure_lookup_table()
                bm_b.select_history.clear()
                face0 = bm_b.faces[0]
                for edge in face0.edges:
                    edge.select_set(True)
                iso_edge = next(
                    e for e in bm_b.edges
                    if not (set(e.verts) & set(face0.verts)) and not (set(e.link_faces) & {face0}))
                iso_edge.select_set(True)
                bm_b.select_history.add(face0.edges[0])
                bm_b.select_history.add(iso_edge)
                bm_b.select_flush_mode()
                bmesh.update_edit_mesh(obj_b.data, loop_triangles=False, destructive=False)
                bm_bn = bmesh.from_edit_mesh(obj_bn.data)
                bm_bn.edges.ensure_lookup_table()
                bm_bn.select_history.clear()
                bm_bn.edges[0].select_set(True)
                bm_bn.select_history.add(bm_bn.edges[0])
                bm_bn.select_flush_mode()
                bmesh.update_edit_mesh(obj_bn.data, loop_triangles=False, destructive=False)

                before_b = edit_state(obj_b)
                before_bn = edit_state(obj_bn)
                before_mode = tuple(scene_tw.tool_settings.mesh_select_mode)

                # Isolate A and A_curved in Local View in window 1 (B and B_no_uv stay visible in default view).
                area, region = view3d()
                for o in layer_a.objects:
                    o.select_set(o in (obj_a, obj_a_curved), view_layer=layer_a)
                layer_a.objects.active = obj_a_curved
                with bpy.context.temp_override(window=window(), area=area, region=region):
                    bpy.ops.view3d.localview()
                v3d = area.spaces.active
                lv_setup = {
                    "active": v3d.local_view is not None,
                    "b_vis_default": obj_b.visible_get(view_layer=layer_a),
                    "b_vis_local": obj_b.visible_get(view_layer=layer_a, viewport=v3d),
                    "bn_vis_default": obj_bn.visible_get(view_layer=layer_a),
                    "bn_vis_local": obj_bn.visible_get(view_layer=layer_a, viewport=v3d),
                }
                window_count = len(bpy.context.window_manager.windows)

                def run_blank(target, density, call_area, call_region):
                    for o in layer_a.objects:
                        o.select_set(o == target, view_layer=layer_a)
                    layer_a.objects.active = target
                    with bpy.context.temp_override(window=window(), area=call_area, region=call_region):
                        res = bpy.ops.angelo.pixel_art("EXEC_DEFAULT", density=density, source="BLANK",
                                                       unwrap="SMART", snap="ISLANDS")
                    img, _node = pixel_art.pixel_image(target)
                    overlap, stacks = pixel_art_layout.inspect(target, "PixelArt", img.size[0]) if img else (-1, -1)
                    return {
                        "result": sorted(res),
                        "mode": target.mode,
                        "image": img.name if img else None,
                        "overlap": overlap,
                        "stacks": stacks,
                    }

                cube_outcome = run_blank(obj_a, 16.0, area, region)
                after_cube_b = edit_state(obj_b) if obj_b.mode == "EDIT" else None
                after_cube_bn = edit_state(obj_bn) if obj_bn.mode == "EDIT" else None
                after_cube_mode = tuple(scene_tw.tool_settings.mesh_select_mode)

                unfolded, stale_history = [], []
                real_unfold = pixel_art_layout._unfold
                real_update = bmesh.update_edit_mesh

                def spy_unfold(work, each_face):
                    faces = real_unfold(work, each_face)
                    unfolded.append(len(faces))
                    return faces

                def spy_update(mesh, *args, **kwargs):
                    bm_cur = bmesh.from_edit_mesh(mesh)
                    stale = [(type(e).__name__, e.index) for e in bm_cur.select_history if not e.select]
                    if stale:
                        stale_history.append((mesh.name, stale))
                    return real_update(mesh, *args, **kwargs)

                pixel_art_layout._unfold = spy_unfold
                bmesh.update_edit_mesh = spy_update
                try:
                    curved_outcome = run_blank(obj_a_curved, 32.0, area, region)
                finally:
                    pixel_art_layout._unfold = real_unfold
                    bmesh.update_edit_mesh = real_update
                after_curved_b = edit_state(obj_b) if obj_b.mode == "EDIT" else None
                after_curved_bn = edit_state(obj_bn) if obj_bn.mode == "EDIT" else None
                after_curved_mode = tuple(scene_tw.tool_settings.mesh_select_mode)

                # Exit Local View, hide B/B_no_uv in layer_a, and verify UV Editor (IMAGE_EDITOR) fold-repair branch.
                with bpy.context.temp_override(window=window(), area=area, region=region):
                    bpy.ops.view3d.localview()
                obj_b.hide_set(True, view_layer=layer_a)
                obj_bn.hide_set(True, view_layer=layer_a)
                area.ui_type = "UV"
                uv_region = next(r for r in area.regions if r.type == "WINDOW")
                uv_area_type = area.type
                unfolded_uv_ed = []

                def spy_unfold_uv(work, each_face):
                    faces = real_unfold(work, each_face)
                    unfolded_uv_ed.append(len(faces))
                    return faces

                pixel_art_layout._unfold = spy_unfold_uv
                try:
                    uv_ed_outcome = run_blank(obj_a_uv_ed, 32.0, area, uv_region)
                finally:
                    pixel_art_layout._unfold = real_unfold
                    area.ui_type = "VIEW_3D"
                after_uv_ed_b = edit_state(obj_b) if obj_b.mode == "EDIT" else None
                after_uv_ed_bn = edit_state(obj_bn) if obj_bn.mode == "EDIT" else None

                observed["two_window_edge_select"] = {
                    "windows": window_count,
                    "local_view_setup": lv_setup,
                    "before_mode": list(before_mode),
                    "before_b_summary": {k: v for k, v in before_b.items() if k != "uvs"},
                    "before_bn_summary": {k: v for k, v in before_bn.items() if k != "uvs"},
                    "cube": cube_outcome,
                    "after_cube_mode": list(after_cube_mode),
                    "curved": curved_outcome,
                    "unfolded_counts": unfolded,
                    "stale_select_history": stale_history,
                    "after_curved_mode": list(after_curved_mode),
                    "b_unchanged_after_cube": after_cube_b == before_b,
                    "b_unchanged_after_curved": after_curved_b == before_b,
                    "bn_unchanged_after_cube": after_cube_bn == before_bn,
                    "bn_unchanged_after_curved": after_curved_bn == before_bn,
                    "b_mode": obj_b.mode,
                    "bn_mode": obj_bn.mode,
                    "sync": scene_tw.tool_settings.use_uv_select_sync,
                    "uv_editor_area_type": uv_area_type,
                    "uv_editor_curved": uv_ed_outcome,
                    "uv_editor_unfolded": unfolded_uv_ed,
                    "b_unchanged_after_uv_ed": after_uv_ed_b == before_b and after_uv_ed_bn == before_bn,
                }
                checks["two_window_blank_smart_project_succeeds"] = (
                    window_count == 2
                    and lv_setup["active"] and lv_setup["b_vis_default"] and not lv_setup["b_vis_local"]
                    and lv_setup["bn_vis_default"] and not lv_setup["bn_vis_local"]
                    and cube_outcome["result"] == ["FINISHED"] and cube_outcome["mode"] == "OBJECT"
                    and bool(cube_outcome["image"]) and cube_outcome["overlap"] == 0 and cube_outcome["stacks"] == 0
                    and curved_outcome["result"] == ["FINISHED"] and curved_outcome["mode"] == "OBJECT"
                    and bool(curved_outcome["image"]) and curved_outcome["overlap"] == 0
                    and curved_outcome["stacks"] == 0 and sum(unfolded) > 0)
                checks["two_window_other_edit_edge_selection_and_history_unchanged"] = (
                    window_count == 2
                    and before_mode == (False, True, False)
                    and len(before_b["edges"]) == 5 and len(before_b["faces"]) == 1 and len(before_b["history"]) == 2
                    and obj_b.mode == "EDIT" and obj_b.data.is_editmode
                    and obj_bn.mode == "EDIT" and obj_bn.data.is_editmode
                    and after_cube_mode == (False, True, False) and after_curved_mode == (False, True, False)
                    and after_cube_b is not None and after_curved_b is not None
                    and after_cube_b["edges"] == before_b["edges"] and after_curved_b["edges"] == before_b["edges"]
                    and after_cube_b["faces"] == before_b["faces"] and after_curved_b["faces"] == before_b["faces"]
                    and after_cube_b["history"] == before_b["history"]
                    and after_curved_b["history"] == before_b["history"]
                    and after_cube_bn == before_bn and after_curved_bn == before_bn
                    and scene_tw.tool_settings.use_uv_select_sync is False)
                checks["two_window_local_view_keeps_other_uv_layers_coords_and_lifetime"] = (
                    after_cube_b == before_b and after_curved_b == before_b
                    and before_b["uv_layers"] == ["CustomB"] and before_bn["uv_layers"] == []
                    and after_curved_b is not None and after_curved_b["life"] == before_b["life"]
                    and after_curved_b["uv_layers"] == before_b["uv_layers"]
                    and after_curved_b["uvs"] == before_b["uvs"]
                    and after_curved_bn is not None and after_curved_bn["life"] == before_bn["life"]
                    and after_curved_bn["uv_layers"] == [])
                checks["saved_select_history_target_unfolds_without_stale_history"] = (
                    curved_outcome["result"] == ["FINISHED"] and sum(unfolded) > 0 and not stale_history)
                checks["uv_editor_curved_unfold_succeeds_without_sync"] = (
                    uv_area_type == "IMAGE_EDITOR"
                    and uv_ed_outcome["result"] == ["FINISHED"] and uv_ed_outcome["mode"] == "OBJECT"
                    and bool(uv_ed_outcome["image"]) and uv_ed_outcome["overlap"] == 0
                    and uv_ed_outcome["stacks"] == 0 and sum(unfolded_uv_ed) > 0
                    and after_uv_ed_b == before_b and after_uv_ed_bn == before_bn)
            finally:
                if win2 in list(bpy.context.window_manager.windows):
                    with bpy.context.temp_override(window=win2):
                        bpy.ops.wm.window_close()
            state["success"] = all(checks.values()) and len(checks) == 26
            state["phase"] = "complete"
            write()
            print("ANGELO_PIXEL_ART_GUI_OK" if state["success"] else "ANGELO_PIXEL_ART_GUI_FAILED",
                  json.dumps(sorted(k for k, v in checks.items() if not v)), flush=True)
            if os.environ.get("ANGELO_QA_KEEP_OPEN") != "1":
                bpy.ops.wm.quit_blender()
            return None
    except Exception as error:
        state.update(success=False, phase="failed", error=str(error), traceback=traceback.format_exc())
        write()
        print(state["traceback"], flush=True)
        bpy.ops.wm.quit_blender()
        return None


bpy.app.timers.register(tick, first_interval=1)
