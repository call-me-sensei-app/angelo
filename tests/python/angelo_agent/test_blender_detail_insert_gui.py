# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Insert Detail in a real window (doc/angelo/bevel_edit.rst, "Inserting a detail").

Real default startup (Director). A smooth tank and a vent placed on its side: the + menu lists Insert Detail and its
operator runs as the menu runs it (INVOKE_DEFAULT): the vent becomes part of the tank (one object, more faces), one
Undo puts both back; then a second vent with nothing else selected is refused with the reason and nothing changes.
Screenshots before, after and after Undo, framed on the vent.

Run through ``run_native_suites.py --gui --include test_blender_detail_insert_gui``; receipt
``detail-insert-gui.json``. No provider, account or network.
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

import bmesh
import bpy
from mathutils import Matrix, Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-insert-qa"))
OUT.mkdir(parents=True, exist_ok=True)
for name, folder in (("ANGELO_STATE_DIR", "state"), ("ANGELO_CONNECTIONS_DIR", "accounts"), ("ANGELO_LIBRARY_DIR", "library")):
    os.environ.setdefault(name, str(OUT / folder))
from angelo_agent import product_env  # noqa: E402
sys.path.insert(0, str(Path(__file__).resolve().parent))
import qa_boot  # noqa: E402

product_env.clear('DISABLE_DEFAULT_CHAT')
REPORT = OUT / "detail-insert-gui.json"
bpy.context.preferences.use_preferences_save = False
bpy.context.preferences.edit.use_global_undo = True
state = {"phase": "boot", "success": False, "checks": {}, "details": {}, "screenshots": []}
checks, details = state["checks"], state["details"]
started = time.monotonic()


def check(name, value, detail=None):
    checks[name] = bool(value)
    if detail is not None:
        details[name] = detail
    return bool(value)


def main_window():
    return bpy.context.window_manager.windows[0]


def view3d():
    area = max((a for a in main_window().screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    return area, next(r for r in area.regions if r.type == 'WINDOW')


def override(**extra):
    area, region = view3d()
    return bpy.context.temp_override(window=main_window(), area=area, region=region, **extra)


def capture(name):
    path = OUT / name
    with bpy.context.temp_override(window=main_window()):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    state["screenshots"].append(str(path))


def make(name, bm, matrix=Matrix()):
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    obj.matrix_world = matrix
    bpy.context.scene.collection.objects.link(obj)
    return obj


def tank():
    bm = bmesh.new()
    bmesh.ops.create_cone(bm, cap_ends=True, segments=32, radius1=1.0, radius2=1.0, depth=2.0)
    side = [e for e in bm.edges if abs(e.verts[0].co.z - e.verts[1].co.z) > 1.0]
    bmesh.ops.subdivide_edges(bm, edges=side, cuts=16, use_grid_fill=True)
    for face in bm.faces:
        face.smooth = abs(face.normal.z) < 0.5
    return make("Tank", bm)


def vent(name, angle):
    """A vent: a frame with three slats, standing out of the tank's side (its Z out of the surface)."""
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Diagonal((0.5, 0.35, 0.06, 1.0)) @ Matrix.Translation((0, 0, 0.5)))
    for i in (-1, 0, 1):
        bmesh.ops.create_cube(bm, size=1.0, matrix=Matrix.Translation((0, i * 0.1, 0.07)) @
                              Matrix.Diagonal((0.42, 0.04, 0.05, 1.0)))
    out = Vector((math.cos(angle), math.sin(angle), 0.0))
    frame = Matrix.Translation(out) @ out.to_track_quat('Z', 'Y').to_matrix().to_4x4()
    return make(name, bm, frame)


def select(objects, active):
    layer = main_window().view_layer
    for obj in bpy.context.scene.objects:
        obj.select_set(obj in objects, view_layer=layer)
    layer.objects.active = active


def step_boot():
    import addon_utils
    if not addon_utils.check("angelo_agent")[1]:
        addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    return True


def step_settle():
    if not (qa_boot.started() and any(a.type == 'VIEW_3D' for a in main_window().screen.areas)):
        return False
    from angelo_agent import chat_destinations
    feature = chat_destinations.feature("insert_detail")
    check("plus_menu_lists_insert_detail", feature is not None and feature.operator == "angelo.insert_detail")
    for obj in list(bpy.context.scene.objects):
        bpy.data.objects.remove(obj)
    surface, part = tank(), vent("Vent", -0.8)
    state["faces_before"] = len(surface.data.polygons)
    select([part], part)
    # Look at the vent from 35 degrees off its axis, a little from above, with the tank's curve in view.
    out = part.matrix_world.to_3x3() @ Vector((0.0, 0.0, 1.0))
    side = out.cross(Vector((0.0, 0.0, 1.0))).normalized()
    eye_dir = (out * math.cos(0.6) + side * math.sin(0.6) + Vector((0.0, 0.0, 0.45))).normalized()
    area, _region = view3d()
    rv3d = area.spaces.active.region_3d
    rv3d.view_perspective = 'PERSP'
    rv3d.view_location = part.matrix_world.translation
    rv3d.view_rotation = (-eye_dir).to_track_quat('-Z', 'Z')
    rv3d.view_distance = 2.2
    with override():
        bpy.ops.ed.undo_push(message="Build the tank and the vent")
    capture("1-before.png")
    select([surface, part], surface)
    from unittest.mock import patch
    from angelo_agent import detail_insert_tool
    with override(), patch.object(detail_insert_tool, "rpt_", wraps=detail_insert_tool.rpt_) as warned, \
            patch.object(detail_insert_tool, "iface_", wraps=detail_insert_tool.iface_) as reported:
        result = bpy.ops.angelo.insert_detail('INVOKE_DEFAULT', True)   # As the + menu runs it (undo=True).
    said = [call.args[0] for call in (*warned.call_args_list, *reported.call_args_list)]
    check("insert_ran", result == {'FINISHED'}, detail=f"{result} {said}")
    return True


def step_inserted():
    surface = bpy.data.objects.get("Tank")
    facts = dict(surface.get("_angelo_insert_detail", {})) if surface else {}
    details["facts"] = facts
    check("vent_is_part_of_the_tank", "Vent" not in bpy.data.objects and
          len(surface.data.polygons) > state["faces_before"] and facts.get("non_manifold_after", 1) == 0)
    check("seam_blended", facts.get("blended_corners", 0) > 0)
    select([], surface)
    capture("2-inserted.png")
    with override():
        bpy.ops.ed.undo()
    return True


def step_undone():
    surface = bpy.data.objects.get("Tank")
    check("one_undo_puts_both_back", surface is not None and "Vent" in bpy.data.objects and
          len(surface.data.polygons) == state["faces_before"])
    capture("3-undone.png")
    select([surface], surface)
    faces = len(surface.data.polygons)
    with override():
        try:
            result = bpy.ops.angelo.insert_detail('INVOKE_DEFAULT', True)
        except RuntimeError as error:   # The operator's ERROR report.
            result = str(error)
    check("refused_without_a_detail_and_nothing_changed", "detail" in str(result).lower() and
          len(surface.data.polygons) == faces, detail=str(result))
    return True


STEPS = [step_boot, step_settle, step_inserted, step_undone]


def finish(error=None):
    if error:
        state.update(success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(checks) and all(checks.values()))
    state["seconds"] = round(time.monotonic() - started, 1)
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_DETAIL_INSERT_GUI", json.dumps({"success": state["success"], "phase": state["phase"],
                                                 "failed": [k for k, v in checks.items() if not v]}), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        assert time.monotonic() - started < 180, "timed out in " + state["phase"]
        index = state.setdefault("step", 0)
        state["phase"] = STEPS[index].__name__
        if STEPS[index]():
            state["step"] = index + 1
            if state["step"] == len(STEPS):
                finish()
                return None
        return 0.6
    except Exception as error:   # noqa: BLE001
        finish(error)
        return None


bpy.app.timers.register(tick, first_interval=1.0)
