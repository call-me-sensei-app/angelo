# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Edit Bevels by hand in a real window (doc/angelo/bevel_edit.rst, "The drag").

Edit Mode's Edge > Edit Bevels (``mesh.bevel_edit``) on a beveled crate, driven by synthetic events as a person drives
it (the + menu's card is ``test_blender_bevel_edit_card_gui``):

* the drag starts in Edit Mode with nothing selected (every bevel); moving the pointer away from the bevels widens them, two scroll steps
  up add two segments, P and an upward move round the profile, a click keeps the result: the facts on the object say
  Rebuild, every strip edited, the new segments, and the mesh equals Blender's bevel of the sharp crate at the
  segments asked (its face count);
* one Undo puts the crate's bevels back as they were;
* a second drag cancelled with Esc leaves the mesh exactly as it was (positions and counts);
* screenshots before, during and after the drag.

Run through ``run_native_suites.py --gui --include test_blender_bevel_edit_gui``; check ``bevel-edit-gui.json`` for
``success`` and ``phase == "complete"``. No provider, account or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bmesh
import bpy

import qa_hit  # noqa: E402
from bevel_edit_mixed_scene import (MIXED_CORNERS, connected_strips, edit_geometry,  # noqa: E402
                                    set_uv_selection, uv_selection)

assert not bpy.app.background
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-bevel-edit-gui-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "bevel-edit-gui.json"
bpy.context.preferences.view.show_splash = False
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True
state = {"phase": "boot", "success": False, "checks": {}, "observed": {}, "screenshots": []}
started = time.monotonic()
SEGMENTS = 3


def window():
    return bpy.context.window_manager.windows[0]


def view3d():
    area = max((a for a in window().screen.areas if a.type == "VIEW_3D"), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == "WINDOW")


def crate_bmesh(segments):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=2.0)
    if segments:
        bmesh.ops.bevel(bm, geom=list(bm.edges), offset=0.12, offset_type="OFFSET", segments=segments, profile=0.5,
                        affect="EDGES", clamp_overlap=True)
    return bm


def face_count(segments):
    bm = crate_bmesh(segments)
    count = len(bm.faces)
    bm.free()
    return count


def snapshot(obj):
    return (len(obj.data.polygons), sorted(tuple(round(c, 5) for c in v.co) for v in obj.data.vertices))


def build():
    scene = window().scene
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    mesh = bpy.data.meshes.new("Crate")
    bm = crate_bmesh(SEGMENTS)
    bm.to_mesh(mesh)
    bm.free()
    crate = bpy.data.objects.new("Crate", mesh)
    scene.collection.objects.link(crate)
    window().view_layer.objects.active = crate
    crate.select_set(True)
    area, region = view3d()
    with bpy.context.temp_override(window=window(), area=area, region=region):
        bpy.ops.view3d.view_axis(type="FRONT")
        bpy.ops.view3d.view_orbit(angle=0.5, type="ORBITUP")
        bpy.ops.view3d.view_orbit(angle=0.6, type="ORBITLEFT")
        bpy.ops.view3d.view_selected()
        bpy.ops.ed.undo_push(message="Build the crate")
    return crate


def pointer(dx, dy):
    """Window pixels of the 3D view's centre moved by (dx, dy): the viewport is never mirrored or scaled."""
    _area, region = view3d()
    x, y = qa_hit.xy(qa_hit.RAW, region, region.width // 2 + dx, region.height // 2 + dy)
    return int(x), int(y)


def move(dx, dy):
    x, y = pointer(dx, dy)
    window().event_simulate(type="MOUSEMOVE", value="NOTHING", x=x, y=y)


def tap(kind, dx=0, dy=0, **modifiers):
    x, y = pointer(dx, dy)
    for value in ("PRESS", "RELEASE"):
        window().event_simulate(type=kind, value=value, x=x, y=y, **modifiers)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=window()):
        bpy.ops.wm.redraw_timer(type="DRAW_WIN_SWAP", iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def start_tool(with_uv_selection=False):
    """Edit Mode's Edge > Edit Bevels: the native drag, on every bevel (nothing selected)."""
    area, region = view3d()
    with bpy.context.temp_override(window=window(), area=area, region=region):
        if bpy.context.mode != "EDIT_MESH":
            bpy.ops.object.mode_set(mode="EDIT")
        bpy.ops.mesh.select_all(action="DESELECT")
        if with_uv_selection:
            state["uv_before"] = set_uv_selection(bpy.context.edit_object)
        return bpy.ops.mesh.bevel_edit("INVOKE_DEFAULT", action="REBUILD")


def to_object_mode():
    area, region = view3d()
    with bpy.context.temp_override(window=window(), area=area, region=region):
        if bpy.context.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["elapsed_seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_BEVEL_EDIT_GUI", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 180, "timed out in " + state["phase"]
        checks, phase = state["checks"], state["phase"]
        crate = bpy.data.objects.get("Crate")
        if phase == "boot":
            crate = build()
            state["before"] = snapshot(crate)
            capture("1-before.png")
            move(40, 0)
            state["phase"] = "drag"
            return 0.5
        if phase == "drag":
            result = start_tool()
            checks["tool_started_the_drag"] = "FINISHED" in result or "RUNNING_MODAL" in result
            checks["entered_edit_mode"] = bpy.context.mode == "EDIT_MESH"
            move(140, 0)            # Further from the bevels: wider.
            tap("WHEELUPMOUSE", 140, 0)
            tap("WHEELUPMOUSE", 140, 0)
            tap("P", 140, 0)
            move(140, 60)           # Up: rounder, towards a square.
            state["phase"] = "dragging"
            return 0.5
        if phase == "dragging":
            capture("2-during.png")
            tap("LEFTMOUSE", 140, 60)
            state["phase"] = "kept"
            return 0.5
        if phase == "kept":
            to_object_mode()
            facts = crate["_angelo_bevel_edit"].to_dict() if "_angelo_bevel_edit" in crate else {}
            state["observed"]["kept"] = facts
            checks["kept_a_rebuild_of_every_strip"] = facts.get("action") == "REBUILD" and facts.get("strips") == 12
            checks["two_scroll_steps_added_two_segments"] = len(crate.data.polygons) == face_count(SEGMENTS + 2)
            checks["dragging_away_widened_the_bevels"] = facts.get("deviation_max_of_size", 0) > 0
            capture("3-after.png")
            area, region = view3d()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.ed.undo()
            state["phase"] = "undone"
            return 0.5
        if phase == "undone":
            to_object_mode()
            crate = bpy.data.objects["Crate"]
            checks["one_undo_puts_the_bevels_back"] = snapshot(crate)[0] == state["before"][0]
            move(40, 0)
            start_tool(with_uv_selection=True)
            move(200, 0)
            tap("WHEELUPMOUSE", 200, 0)
            state["phase"] = "cancel"
            return 0.5
        if phase == "cancel":
            tap("ESC", 200, 0)
            state["phase"] = "cancelled"
            return 0.5
        if phase == "cancelled":
            checks["esc_restores_uv_sync_and_selection"] = uv_selection(crate) == state.pop("uv_before")
            to_object_mode()
            crate = bpy.data.objects["Crate"]
            checks["esc_leaves_the_mesh_as_it_was"] = snapshot(crate) == state["before"]
            state["phase"] = "mixed_setup"
            state["mixed_index"] = 0
        if state["phase"] == "mixed_setup":
            if state["mixed_index"] == len(MIXED_CORNERS):
                finish()
                return None
            setting, axes = MIXED_CORNERS[state["mixed_index"]]
            bm = connected_strips(setting, axes)
            mesh = bpy.data.meshes.new("Mixed corner")
            bm.to_mesh(mesh)
            bm.free()
            crate.data = mesh
            move(40, 0)
            state["phase"] = "mixed_invoke"
            return 0.5
        if phase == "mixed_invoke":
            area, region = view3d()
            with bpy.context.temp_override(window=window(), area=area, region=region):
                bpy.ops.mesh.bevel_edit('EXEC_DEFAULT', action='MEASURE')
                bpy.ops.object.mode_set(mode='EDIT')
                bpy.ops.mesh.select_all(action='DESELECT')
            state["mixed_geometry"] = edit_geometry(crate.data)
            state["mixed_receipt"] = crate["_angelo_bevel_edit"].to_dict()
            state["mixed_started"] = start_tool() == {'RUNNING_MODAL'}
            tap("LEFTMOUSE", 40, 0)
            state["phase"] = "mixed_confirmed"
            return 0.5
        if phase == "mixed_confirmed":
            setting, axes = MIXED_CORNERS[state["mixed_index"]]
            checks["immediate_confirm_leaves_mixed_%s_at_%d_strip_corner" % (setting, axes)] = (
                # Confirming before any drag changes nothing, whatever the bevels' own settings are.
                state["mixed_started"] and state["mixed_receipt"].get("strips", 0) > 0 and
                edit_geometry(crate.data) == state.pop("mixed_geometry") and
                crate["_angelo_bevel_edit"].to_dict() == state.pop("mixed_receipt"))
            to_object_mode()
            state["mixed_index"] += 1
            state["phase"] = "mixed_setup"
    except Exception as error:   # noqa: BLE001  Any failure ends the suite with its reason.
        finish(error)
        return None
    return 0.5


bpy.app.timers.register(tick, first_interval=1.0)
