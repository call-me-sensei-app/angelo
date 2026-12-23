# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for Track L3: Universal Fields Stack, Cloner & Effectors, Voronoi Fracture, Tracer, 3D Text."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
from pathlib import Path
import tempfile
import traceback

import addon_utils
import bpy
import numpy as np

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-mograph-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "mograph-fields.json"

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
import angelo_agent.mograph_fields_ops as fops  # noqa: E402
import angelo_agent.mograph_fx_ops as fx  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 10
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=8, y_subdivisions=8, size=4.0, location=(0.0, 0.0, 0.0))
    grid = bpy.context.active_object
    grid.name = "FieldPlane"

    bpy.ops.mesh.primitive_cube_add(size=1.2, location=(4.0, 0.0, 0.6))
    brick = bpy.context.active_object
    brick.name = "FractureBrick"

    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(-3.0, 0.0, 0.0))
    cloner_carrier = bpy.context.active_object
    cloner_carrier.name = "ClonerHost"

    bpy.ops.mesh.primitive_cube_add(size=0.4, location=(0.0, 4.0, 0.0))
    text_carrier = bpy.context.active_object
    text_carrier.name = "MotionTextHost"

    # Keyframe mover cube for Tracer
    bpy.ops.mesh.primitive_cube_add(size=0.3, location=(0.0, -3.0, 0.0))
    mover = bpy.context.active_object
    mover.name = "TrackedMover"
    mover.location = (0.0, -3.0, 0.0)
    mover.keyframe_insert("location", frame=1)
    mover.location = (3.0, -1.0, 2.0)
    mover.keyframe_insert("location", frame=10)
    bpy.ops.ed.undo_push(message="mograph_init")

    window = bpy.context.window_manager.windows[0]
    scene_queries.invalidate()
    h_grid = scene_queries.object_handle(grid)
    r_grid = scene_queries.object_revision(window, grid)
    h_brick = scene_queries.object_handle(brick)
    r_brick = scene_queries.object_revision(window, brick)
    h_cloner = scene_queries.object_handle(cloner_carrier)
    r_cloner = scene_queries.object_revision(window, cloner_carrier)
    h_text = scene_queries.object_handle(text_carrier)
    r_text = scene_queries.object_revision(window, text_carrier)
    h_mover = scene_queries.object_handle(mover)
    r_mover = scene_queries.object_revision(window, mover)
    h_scn = scene_settings.scene_handle(scene)
    r_scn = scene_settings.settings_revision(scene)

    wset = [
        {"handle": h_grid, "revision": r_grid},
        {"handle": h_brick, "revision": r_brick},
        {"handle": h_cloner, "revision": r_cloner},
        {"handle": h_text, "revision": r_text},
        {"handle": h_mover, "revision": r_mover},
        {"handle": h_scn, "revision": r_scn},
    ]
    ops = [
        {"kind": "mograph_field_stack", "target": h_grid, "parameters": {
            "operation": "SET_STACK",
            "fields": [
                {"name": "S1", "field_type": "SPHERICAL", "mix_mode": "NORMAL", "center": [0.0, 0.0, 0.0],
                 "inner_radius": 0.3, "outer_radius": 2.2, "strength": 1.0},
                {"name": "N1", "field_type": "NOISE", "mix_mode": "MULTIPLY", "noise_scale": 2.5, "strength": 1.0},
            ],
            "attribute_name": "angelo_field_weight",
            "vertex_group": "AngeloFieldMask",
        }},
        {"kind": "mograph_cloner_effector", "target": h_cloner, "parameters": {
            "mode": "GRID", "count_x": 3, "count_y": 3, "count_z": 1,
            "spacing": [1.2, 1.2, 1.2], "effector": "PLAIN",
            "effector_offset": [0.0, 0.0, 1.0], "field_center": [0.0, 0.0, 0.0],
            "field_radius": 2.5, "realize_instances": True,
        }},
        {"kind": "voronoi_fracture", "target": h_brick, "parameters": {
            "cell_count": 8, "seed": 11, "distribution": "UNIFORM", "explode_gap": 0.04,
        }},
        {"kind": "motion_text_3d", "target": h_text, "parameters": {
            "text": "ANGELO", "font_size": 1.0, "extrude_depth": 0.25, "character_spacing": 1.05,
            "effector_offset_z": 0.4, "field_center": [0.0, 0.0, 0.0], "field_radius": 2.5,
        }},
        {"kind": "mograph_tracer", "target": h_scn, "parameters": {
            "target_objects": [h_mover], "mode": "MOTION_PATHS",
            "frame_start": 1, "frame_end": 10, "step": 1, "bevel_depth": 0.02, "tracer_name": "HeroTracerCurve",
        }},
    ]

    prev = _run_program(window, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", f"Expected preview: {prev}"
    assert "AngeloFieldMask" not in grid.vertex_groups
    assert len(brick.data.polygons) == 6
    assert "HeroTracerCurve" not in bpy.data.objects

    bpy.ops.ed.undo_push(message="before_mograph")
    app = _run_program(window, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", f"Expected committed: {app}"

    # 1. Verify Universal Field Stack attribute + vertex group gradient (center > edge)
    grid = bpy.data.objects["FieldPlane"]
    assert "AngeloFieldMask" in grid.vertex_groups
    attr = grid.data.attributes["angelo_field_weight"]
    vals = np.empty(len(grid.data.vertices), dtype=np.float32)
    attr.data.foreach_get("value", vals)
    assert float(vals.max()) > 0.15 and float(vals.min()) < float(vals.max()) - 0.1

    # 2. Verify Cloner Geometry Nodes realized instances (3x3 cube instances = 9 * 8 = 72 verts!)
    cl_live = bpy.data.objects["ClonerHost"]
    assert fops.CLONER_MOD in cl_live.modifiers
    deps = bpy.context.evaluated_depsgraph_get()
    cl_eval = cl_live.evaluated_get(deps).to_mesh()
    cl_verts = len(cl_eval.vertices)
    cl_live.evaluated_get(deps).to_mesh_clear()
    assert cl_verts == 72, f"Expected 9 realized cubes = 72 verts, got {cl_verts}"

    # 3. Verify Voronoi Fracture increased topology (>6 faces, multiple shards)
    brick_live = bpy.data.objects["FractureBrick"]
    voronoi_faces = len(brick_live.data.polygons)
    assert voronoi_faces >= 24, f"Expected >=24 fractured faces, got {voronoi_faces}"

    # 4. Verify live 3D Motion Text extruded mesh vertices > cube
    txt_live = bpy.data.objects["MotionTextHost"]
    assert fx.MOTION_TEXT_MOD in txt_live.modifiers
    txt_eval = txt_live.evaluated_get(deps).to_mesh()
    txt_verts = len(txt_eval.vertices)
    txt_live.evaluated_get(deps).to_mesh_clear()
    assert txt_verts > 50, f"Expected >50 verts on extruded 3D text ANGELO, got {txt_verts}"

    # 5. Verify Tracer curve created with 10 trajectory points
    tr_obj = bpy.data.objects.get("HeroTracerCurve")
    assert tr_obj is not None and tr_obj.type == "CURVE"
    assert len(tr_obj.data.splines) == 1 and len(tr_obj.data.splines[0].points) == 10

    # Undo cleans up cleanly
    bpy.ops.ed.undo()
    assert "HeroTracerCurve" not in bpy.data.objects
    assert len(bpy.data.objects["FractureBrick"].data.polygons) == 6

    return {
        "field_min": round(float(vals.min()), 4),
        "field_max": round(float(vals.max()), 4),
        "cloner_eval_verts": cl_verts,
        "voronoi_faces": voronoi_faces,
        "motion_text_eval_verts": txt_verts,
        "tracer_points": 10,
        "undo_clean": True,
    }


def main():
    try:
        payload = {"success": True, "ok": True, **_run_suite()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        print(json.dumps(payload, indent=2))
        print("ANGELO_MOGRAPH_FIELDS_TEST_OK")
    except Exception:
        payload = {"ok": False, "traceback": traceback.format_exc()}
        REPORT.write_text(json.dumps(payload, indent=2), encoding="utf-8")
        traceback.print_exc()
        sys.exit(1)


if __name__ == "__main__":
    main()
