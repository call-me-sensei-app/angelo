# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for Track L4: Group Objects, Collection Modifiers, Live Primitives, Instanced Modifiers, Multi-Edit & Pro Splines."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pro-scene-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "pro-scene.json"

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_rect_curve(name, x0, y0, x1, y1):
    cu = bpy.data.curves.new(name, "CURVE")
    cu.dimensions = "2D"
    sp = cu.splines.new("POLY")
    sp.points.add(3)
    for i, (x, y) in enumerate([(x0, y0), (x1, y0), (x1, y1), (x0, y1)]):
        sp.points[i].co = (x, y, 0.0, 1.0)
    sp.use_cyclic_u = True
    obj = bpy.data.objects.new(name, cu)
    bpy.context.scene.collection.objects.link(obj)
    return obj


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0.0, 0.0, 0.0))
    box_a = bpy.context.active_object
    box_a.name = "BoxA"
    bev = box_a.modifiers.new("SharedBevel", "BEVEL")
    bev.width = 0.07
    bev.segments = 3

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(2.0, 0.0, 0.0))
    box_b = bpy.context.active_object
    box_b.name = "BoxB"

    bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-3.0, 0.0, 0.0))
    prim_obj = bpy.context.active_object
    prim_obj.name = "LiveGear"

    sp_a = _make_rect_curve("SplineA", -1.0, -1.0, 1.0, 1.0)
    sp_b = _make_rect_curve("SplineB", 0.0, -0.5, 2.0, 0.5)
    sp_resamp = _make_rect_curve("SplineResample", -1.0, 3.0, 1.0, 5.0)
    bpy.ops.ed.undo_push(message="pro_scene_init")

    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    handles = {o.name: (scene_queries.object_handle(o), scene_queries.object_revision(window, o))
               for o in (box_a, box_b, prim_obj, sp_a, sp_b, sp_resamp)}
    h_scn = scene_settings.scene_handle(scene)
    r_scn = scene_settings.settings_revision(scene)
    wset = [{"handle": h, "revision": r} for h, r in handles.values()] + [{"handle": h_scn, "revision": r_scn}]

    ops = [
        {"kind": "scene_group_object", "target": h_scn, "parameters": {
            "operation": "GROUP_SELECTION", "group_name": "HeroPropGroup",
            "member_objects": [handles["BoxA"][0], handles["BoxB"][0]], "center_pivot": True,
        }},
        {"kind": "scene_group_object", "target": h_scn, "parameters": {
            "operation": "ADD_COLLECTION_MODIFIER", "group_name": "HeroPropGroup",
            "member_objects": [handles["BoxA"][0], handles["BoxB"][0]],
            "modifier_type": "SOLIDIFY", "modifier_params": {"thickness": 0.08},
        }},
        {"kind": "instanced_modifier_sync", "target": h_scn, "parameters": {
            "operation": "LINK_MODIFIER", "source_object": handles["BoxA"][0],
            "target_objects": [handles["BoxB"][0]], "modifier_name": "SharedBevel",
        }},
        {"kind": "multi_object_property_edit", "target": h_scn, "parameters": {
            "target_objects": [handles["BoxA"][0], handles["BoxB"][0]],
            "property_name": "LOCATION", "mode": "ADD_DELTA", "vector_value": [0.0, 0.0, 2.5],
        }},
        {"kind": "live_primitive_update", "target": handles["LiveGear"][0], "parameters": {
            "primitive_type": "GEAR", "radius": 0.9, "depth": 0.4, "teeth": 10,
        }},
        {"kind": "spline_pro_ops", "target": handles["SplineA"][0], "parameters": {
            "operation": "BOOLEAN_2D", "boolean_op": "UNION", "second_spline_object": handles["SplineB"][0],
        }},
        {"kind": "spline_pro_ops", "target": handles["SplineResample"][0], "parameters": {
            "operation": "RESAMPLE_ARC_LENGTH", "resample_count": 32,
        }},
    ]

    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert "HeroPropGroup" not in bpy.data.objects
    assert "SharedBevel" not in bpy.data.objects["BoxB"].modifiers
    assert abs(bpy.data.objects["BoxA"].location.z - 0.0) < 1e-5
    assert len(bpy.data.objects["LiveGear"].data.vertices) == 8

    bpy.ops.ed.undo_push(message="before_pro_scene")
    app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", f"Expected committed: {app}"

    grp = bpy.data.objects.get("HeroPropGroup")
    assert grp is not None and grp.parent is None
    b_a, b_b = bpy.data.objects["BoxA"], bpy.data.objects["BoxB"]
    assert b_a.parent == grp and b_b.parent == grp
    assert "Angelo_Grp_SOLIDIFY" in b_a.modifiers and "Angelo_Grp_SOLIDIFY" in b_b.modifiers
    assert "SharedBevel" in b_b.modifiers and abs(b_b.modifiers["SharedBevel"].width - 0.07) < 1e-5
    assert abs(b_a.location.z - 2.5) < 1e-4 and abs(b_b.location.z - 2.5) < 1e-4

    # Verify transformable group moves children coherently in world space!
    grp.location.y += 4.0
    bpy.context.view_layer.update()
    assert abs(b_a.matrix_world.translation.y - 4.0) < 1e-4

    # Verify GEAR primitive, 2D UNION Boolean spline (> 4 corners, bounding extends to X=2.0), Resample (32 pts)
    gear_v = len(bpy.data.objects["LiveGear"].data.vertices)
    assert gear_v == 160, f"Expected 10*4*4=160 verts on LiveGear, got {gear_v}"
    sp_union = bpy.data.objects["SplineA"].data.splines[0]
    ux = [pt.co.x for pt in sp_union.points]
    spline_union_points = len(sp_union.points)
    assert max(ux) > 1.99 and min(ux) < -0.99 and spline_union_points >= 6, f"Bad boolean union pts: {ux}"
    resamp_pts = len(bpy.data.objects["SplineResample"].data.splines[0].points)
    assert resamp_pts == 32, f"Expected 32 resampled pts, got {resamp_pts}"

    # Verify clean 1-step Undo
    bpy.ops.ed.undo()
    assert "HeroPropGroup" not in bpy.data.objects
    assert len(bpy.data.objects["LiveGear"].data.vertices) == 8

    # Verify live ProSceneCard honest error handling & live execution
    from angelo_agent import card_scene, pro_scene_ui
    live_gear = bpy.data.objects["LiveGear"]
    bpy.context.view_layer.objects.active = live_gear
    live_gear.select_set(True)
    ps_src = pro_scene_ui._ProSceneSource(card_scene.resolve(bpy.context))
    ok_bad, _k, _t, _b = ps_src.apply("offset_spline", "GEAR")
    assert not ok_bad, "offset_spline on MESH must return honest False"
    ok_prim, _k, _t, _b = ps_src.apply("live_prim", "CAPSULE")
    assert ok_prim and len(live_gear.data.vertices) > 16, "ProSceneCard live_prim CAPSULE failed"

    return {
        "group_members": 2,
        "collection_modifier": "Angelo_Grp_SOLIDIFY",
        "instanced_bevel_width": round(float(0.07), 4),
        "gear_verts": gear_v,
        "spline_union_points": spline_union_points,
        "spline_resample_points": resamp_pts,
        "undo_clean": True,
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_PRO_SCENE_TEST_OK")
    except Exception:
        payload = {"ok": False, "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
