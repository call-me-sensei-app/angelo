# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real Blender 5.3 suite for Angelo v3.0.0 Pro Studio White-Space Pack (MPM, Wedge DAG, .angelo-asset, Procedural Poly, Rail Sweep, Frustum Scatter, Anim Polish)."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import shutil
import tempfile
import traceback

import addon_utils
import bmesh
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-v300-pro-dcc-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import scene_queries, scene_settings, ui  # noqa: E402
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_cube(scene, name, size=1.0, loc=(0.0, 0.0, 0.0)):
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=size)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    ob.location = loc
    scene.collection.objects.link(ob)
    return ob


def _make_ground(scene, name="ScatterGround"):
    me = bpy.data.meshes.new(name + "_Mesh")
    bm = bmesh.new()
    bmesh.ops.create_grid(bm, x_segments=10, y_segments=10, size=10.0)
    bm.to_mesh(me)
    bm.free()
    ob = bpy.data.objects.new(name, me)
    scene.collection.objects.link(ob)
    return ob


def _run_suite():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    win = bpy.context.window_manager.windows[0]

    hero = _make_cube(scene, "HeroBox", size=1.0, loc=(0.0, 0.0, 0.5))
    ground = _make_ground(scene, "ScatterGround")
    # Camera looking along +Y at ground center from (0, -8, 3)
    cd = bpy.data.cameras.new("MainCamData")
    cam = bpy.data.objects.new("MainCam", cd)
    cam.location = (0.0, -8.0, 3.0)
    cam.rotation_euler = (math.radians(72.0), 0.0, 0.0)
    scene.collection.objects.link(cam)
    scene.camera = cam

    # Animated object with intentional 360-deg Euler gimbal jump for Euler Filter + Motion Arc!
    mover = _make_cube(scene, "AnimMover", size=0.4, loc=(0.0, 0.0, 1.0))
    mover.location = (0.0, 0.0, 1.0)
    mover.rotation_euler = (0.0, 0.0, math.radians(170.0))
    mover.keyframe_insert("location", frame=1)
    mover.keyframe_insert("rotation_euler", frame=1)
    mover.location = (2.0, 1.0, 2.0)
    mover.rotation_euler = (0.0, 0.0, math.radians(-170.0))  # 340-deg flip -> should unwrap to +190 deg!
    mover.keyframe_insert("location", frame=12)
    mover.keyframe_insert("rotation_euler", frame=12)

    # Armature for Pose Library Save/Apply
    ad = bpy.data.armatures.new("PoseRigData")
    arm = bpy.data.objects.new("PoseRig", ad)
    scene.collection.objects.link(arm)
    bpy.context.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    eb = ad.edit_bones.new("Spine")
    eb.head = (0.0, 0.0, 0.0)
    eb.tail = (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    arm.pose.bones["Spine"].rotation_euler = (0.5, 0.0, 0.0)

    # Vertex groups on HeroBox for Skin Weight Hammer & Prune/Lock
    for gi in range(6):
        vg = hero.vertex_groups.new(name=f"W_{gi}")
        for vi in range(len(hero.data.vertices)):
            vg.add([vi], 0.005 if gi >= 4 else 0.25, "REPLACE")

    out_dir = OUT / "pro_dcc_out"
    if out_dir.exists():
        shutil.rmtree(out_dir)
    asset_file = out_dir / "hero_box.angelo-asset"

    bpy.ops.ed.undo_push(message="pro_dcc_init")
    scene_queries.invalidate()
    h_hero, r_hero = scene_queries.object_handle(hero), scene_queries.object_revision(win, hero)
    h_gnd, r_gnd = scene_queries.object_handle(ground), scene_queries.object_revision(win, ground)
    h_cam, r_cam = scene_queries.object_handle(cam), scene_queries.object_revision(win, cam)
    h_mov, r_mov = scene_queries.object_handle(mover), scene_queries.object_revision(win, mover)
    h_arm, r_arm = scene_queries.object_handle(arm), scene_queries.object_revision(win, arm)
    h_s, r_s = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)

    wset = [
        {"handle": h_hero, "revision": r_hero},
        {"handle": h_gnd, "revision": r_gnd},
        {"handle": h_cam, "revision": r_cam},
        {"handle": h_mov, "revision": r_mov},
        {"handle": h_arm, "revision": r_arm},
        {"handle": h_s, "revision": r_s},
    ]

    ops = [
        {"kind": "mpm_continuum_sim", "target": h_s, "parameters": {
            "continuum_material": "SNOW", "sim_name": "SnowPileV3", "particle_count": 256,
            "grid_res": 16, "frames": 8, "substeps": 4, "emitter_center": [0.0, 0.0, 1.2],
        }},
        {"kind": "wedge_dependency_graph", "target": h_s, "parameters": {
            "target_object": h_hero, "wedge_param": "scale_z", "wedge_values": [0.5, 1.0, 2.0],
            "output_dir": str(out_dir), "max_workers": 2,
        }},
        {"kind": "digital_asset_package", "target": h_s, "parameters": {
            "operation": "PACKAGE_ASSET", "filepath": str(asset_file), "source_object": h_hero,
        }},
        {"kind": "edit_poly_stack", "target": h_hero, "parameters": {
            "operation": "QUAD_CHAMFER", "selection_name": "HardEdges", "selection_criteria": "SHARP_EDGES",
            "angle_deg": 35.0, "chamfer_width_m": 0.05, "chamfer_segments": 2,
        }},
        {"kind": "edit_poly_stack", "target": h_hero, "parameters": {
            "operation": "WEIGHTED_NORMALS", "keep_sharp": True,
        }},
        {"kind": "modular_rail_sweep", "target": h_s, "parameters": {
            "path_points": [[0.0, 0.0, 0.0], [3.0, 0.0, 0.0], [3.0, 3.0, 0.0]],
            "rail_name": "BalconyRail", "segment_length_m": 1.0, "corner_angle_deg": 30.0,
        }},
        {"kind": "frustum_scatter", "target": h_s, "parameters": {
            "surface_object": h_gnd, "camera_object": h_cam, "scatter_name": "FoliageScatter",
            "candidate_count": 300, "min_spacing_m": 0.5, "max_slope_deg": 30.0,
        }},
        {"kind": "anim_polish_ops", "target": h_s, "parameters": {
            "operation": "EULER_GIMBAL_FILTER", "target_object": h_mov,
        }},
        {"kind": "anim_polish_ops", "target": h_s, "parameters": {
            "operation": "MOTION_ARC_TRAIL", "target_object": h_mov, "frame_start": 1, "frame_end": 12, "step": 2,
        }},
        {"kind": "anim_polish_ops", "target": h_s, "parameters": {
            "operation": "POSE_LIBRARY_SAVE", "target_object": h_arm, "pose_name": "ActionTilt",
        }},
        {"kind": "anim_polish_ops", "target": h_s, "parameters": {
            "operation": "SKIN_WEIGHT_TOOL", "target_object": h_hero,
            "weight_mode": "PRUNE_AND_LOCK", "prune_threshold": 0.01, "max_influences": 4,
        }},
    ]

    # 1. PREVIEW must NOT write disk files or mutate live scene
    prev = _run_program(win, {"mode": "PREVIEW", "write_set": wset, "operations": ops})
    assert prev.get("status") == "preview", prev
    assert not out_dir.exists(), "PREVIEW wrote files!"
    assert "SnowPileV3" not in bpy.data.objects
    assert "BalconyRail" not in bpy.data.objects

    # 2. APPLY
    bpy.ops.ed.undo_push(message="before_pro_dcc_apply")
    app = _run_program(win, {"mode": "APPLY", "write_set": wset, "operations": ops})
    assert app.get("status") == "committed", app

    snow_o = bpy.data.objects.get("SnowPileV3")
    assert snow_o is not None and len(snow_o.data.vertices) == 256
    assert "angelo_plastic_strain" in snow_o.data.attributes
    assert (out_dir / "wedge_dag_scale_z.json").is_file()
    wdata = json.loads((out_dir / "wedge_dag_scale_z.json").read_text(encoding="utf-8"))
    assert len(wdata["wedges"]) == 3
    assert (out_dir / ".angelo_wedge_cache.json").is_file()
    assert asset_file.is_file()
    hero_live = bpy.data.objects["HeroBox"]
    assert any(m.type == "BEVEL" for m in hero_live.modifiers)
    assert any(m.type == "WEIGHTED_NORMAL" for m in hero_live.modifiers)
    assert len(hero_live.data.vertices[0].groups) <= 4
    assert bpy.data.objects.get("BalconyRail") is not None
    scat = bpy.data.objects.get("FoliageScatter")
    assert scat is not None and len(scat.data.vertices) > 0
    assert bpy.data.objects.get("AnimMover_MotionArc") is not None

    # Verify Euler Gimbal Filter unwrapped -170 deg -> +190 deg (diff from 170 deg is ~20 deg, not 340 deg!)
    from angelo_agent.pro_dcc_anim_ops import _iter_action_fcurves
    z_fc = [fc for fc in _iter_action_fcurves(bpy.data.objects["AnimMover"].animation_data.action)
            if "rotation_euler" in fc.data_path and fc.array_index == 2][0]
    vals = [kp.co.y for kp in sorted(z_fc.keyframe_points, key=lambda k: k.co.x)]
    assert abs(vals[1] - vals[0]) < math.radians(40.0), f"Gimbal flip not unwrapped: {vals}"

    # 3. Digital Asset Instantiate + Pose Library Apply round-trip!
    bpy.data.objects["PoseRig"].pose.bones["Spine"].rotation_euler = (0.0, 0.0, 0.0)
    bpy.ops.ed.undo_push(message="before_roundtrip_apply")
    scene_queries.invalidate()
    h_arm2, r_arm2 = scene_queries.object_handle(bpy.data.objects["PoseRig"]), scene_queries.object_revision(win, bpy.data.objects["PoseRig"])
    h_s2, r_s2 = scene_settings.scene_handle(scene), scene_settings.settings_revision(scene)
    rt = _run_program(win, {
        "mode": "APPLY",
        "write_set": [{"handle": h_s2, "revision": r_s2}, {"handle": h_arm2, "revision": r_arm2}],
        "operations": [
            {"kind": "digital_asset_package", "target": h_s2, "parameters": {
                "operation": "INSTANTIATE_ASSET", "filepath": str(asset_file), "instance_name": "HeroBox_Inst",
                "param_overrides": [{"name": "scale", "value": 2.0}],
            }},
            {"kind": "anim_polish_ops", "target": h_s2, "parameters": {
                "operation": "POSE_LIBRARY_APPLY", "target_object": h_arm2, "pose_name": "ActionTilt", "pose_blend": 1.0,
            }},
        ],
    })
    assert rt.get("status") == "committed", rt
    assert bpy.data.objects.get("HeroBox_Inst") is not None
    assert abs(bpy.data.objects["PoseRig"].pose.bones["Spine"].rotation_euler[0] - 0.5) < 1e-4

    # 4. Verify Undo cleans up round-trip instantiate & restores PoseRig pose!
    bpy.ops.ed.undo()
    assert bpy.data.objects.get("HeroBox_Inst") is None
    assert abs(bpy.data.objects["PoseRig"].pose.bones["Spine"].rotation_euler[0]) < 1e-4

    print("ANGELO_PRO_DCC_TEST_OK")


if __name__ == "__main__":
    try:
        _run_suite()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
