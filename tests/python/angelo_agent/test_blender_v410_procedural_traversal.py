# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 E2E suite for v4.1.0 Goal-Directed Procedural Traversal, BVH Stairs & Ballistic Jumps.

Verifies inside live headless Blender/Angelo:
1. Real Blender ``BVHTree`` terrain foot placement against a ``level_blockout_ops`` 10-step staircase mesh +
   elevated landing platform mesh across a gap.
2. Scene object/marker waypoint resolution (``Gate``, ``Bend``, ``StairBase``, ``LandingPad``).
3. ``proc_motion_ops(COMPOSE_TRAVERSAL, dry_run=True)`` read-only preview returns clean Traversal Critic with
   zero scene mutation.
4. Full live ``COMPOSE_TRAVERSAL`` chaining ``arrive -> stairs -> jump`` onto a role-mapped humanoid armature
   with ``plant_feet=True`` and ``emit_footsteps=True`` — verifying multi-elevation retargeting preserves stair
   ascent & jump platform height (never crushing elevated feet to ``Z = 0``), emits ``Angelo_CharStep_*`` timeline
   markers, and passes all Traversal Critic invariants.
5. ``GENERATE_GAIT`` with world-space ``waypoints`` + ``arrival_seconds`` arrives on mark cleanly.
6. Audit P0/P1 regressions: colliding user armature safety, non-origin rotated/scaled target rig world-space
   retargeting, enclosed ceiling-over-floor multi-hit BVH, outer ``target`` + ``root_motion=False`` + zero-mutation ``dry_run``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json  # noqa: E402
import math  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402
from pathlib import Path  # noqa: E402
from types import SimpleNamespace  # noqa: E402

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-proc-traversal-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import ui  # noqa: E402
from angelo_agent.procedural_motion import clip_bridge, gait as pm_gait  # noqa: E402
from angelo_agent.studios.level_blockout import ops as lb_ops  # noqa: E402
from angelo_agent.studios.procedural_motion import ops as pm_ops  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False


def _make_box(scene, name, center, size):
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=1.0)
    for v in bm.verts:
        v.co.x *= size[0]
        v.co.y *= size[1]
        v.co.z *= size[2]
    me = bpy.data.meshes.new(name)
    bm.to_mesh(me)
    bm.free()
    me.update()
    obj = bpy.data.objects.new(name, me)
    obj.location = center
    scene.collection.objects.link(obj)
    return obj


def _make_marker(scene, name, loc):
    emp = bpy.data.objects.new(name, None)
    emp.location = loc
    scene.collection.objects.link(emp)
    return emp


def _make_humanoid_armature(scene, name="RunnerRig"):
    """Build a clean rest-pose humanoid armature from Angelo's neutral skeleton."""
    from angelo_agent import motion_clip

    res = pm_gait.generate_gait("walk", speed=1.1, seconds=1.2, fps=24)
    clip = clip_bridge.poses_to_motion_clip(res["poses"][:2], fps=24.0, contacts=res["contacts"][:2], source="rest_ref")
    arm = None
    for step in motion_clip.build_source_steps(clip, name, scene.collection, scene, start_frame=1):
        if isinstance(step, bpy.types.Object):
            arm = step
    arm = arm or bpy.data.objects.get(name)
    assert arm is not None
    arm.animation_data_clear()
    for pb in arm.pose.bones:
        pb.location = (0.0, 0.0, 0.0)
        pb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
        pb.rotation_euler = (0.0, 0.0, 0.0)
    return arm


def _ctx(scene):
    return SimpleNamespace(
        scene=scene,
        view_layer=bpy.context.view_layer,
        evaluated_depsgraph_get=bpy.context.evaluated_depsgraph_get,
        is_live_card=True,
    )


def run_suite():
    report = {"tests": [], "success": False}
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.fps = 30
    scene.frame_start = 1
    scene.frame_end = 260
    ctx = _ctx(scene)

    # 1. Build ground floor, Level Blockout 10-step staircase, and elevated landing platform across a gap
    _make_box(scene, "GroundFloor", (0.0, -3.0, -0.1), (14.0, 12.0, 0.2))
    lb_res = lb_ops.apply_level_blockout_ops(ctx, {
        "kind": "level_blockout_ops",
        "target": None,
        "parameters": {
            "action": "CREATE_SHAPE",
            "shape": "STAIRS_STRAIGHT",
            "name": "BlockoutStairs",
            "location": [0.0, 0.0, 0.0],
            "width": 1.8,
            "steps": 10,
            "step_depth": 0.30,
            "step_height": 0.17,
            "create_ramp_collision": False,
        },
    })
    assert lb_res.get("created"), f"Level blockout stairs failed: {lb_res}"
    stairs_obj = bpy.data.objects.get("BlockoutStairs")
    assert stairs_obj is not None
    # Measure exact top-of-stairs bounding box in Blender world space so waypoints match live mesh geometry!
    bb_world = [stairs_obj.matrix_world @ Vector(c) for c in stairs_obj.bound_box]
    st_min_y = min(p.y for p in bb_world)
    st_max_y = max(p.y for p in bb_world)
    st_top_z = max(p.z for p in bb_world)
    # Place top landing slab right past the top step and elevated jump target platform across a 2.0 m gap!
    _make_box(scene, "TopLanding", (0.0, st_max_y + 0.55, st_top_z - 0.1), (2.2, 1.2, 0.2))
    jump_pad_y = st_max_y + 2.85
    jump_pad_z = st_top_z + 0.35
    _make_box(scene, "ElevatedPad", (0.0, jump_pad_y + 0.4, jump_pad_z - 0.1), (3.0, 2.4, 0.2))

    # Waypoint markers in Blender world space
    _make_marker(scene, "GateMark", (0.0, st_min_y - 5.0, 0.0))
    _make_marker(scene, "BendMark", (1.6, st_min_y - 2.5, 0.0))
    _make_marker(scene, "StairFootMark", (0.0, st_min_y - 0.25, 0.0))
    _make_marker(scene, "StairTopMark", (0.0, st_max_y + 0.55, st_top_z))
    _make_marker(scene, "JumpPadMark", (0.0, jump_pad_y, jump_pad_z))

    arm = _make_humanoid_armature(scene, "RunnerRig")
    bpy.context.view_layer.update()

    # 2. INSPECT verifies traversal metadata exposed
    insp = pm_ops.apply_proc_motion_ops(ctx, {"operation": "INSPECT"})
    assert insp["ok"] and "jump" in insp["traversal_segment_kinds"]
    assert "AUTO_SCENE" in insp["terrain_modes"]
    report["tests"].append({"name": "inspect_traversal_contract", "passed": True})

    # 3. Read-only dry_run COMPOSE_TRAVERSAL against live Blender BVHTree meshes (zero scene mutations!)
    obj_count_before = len(scene.objects)
    segments = [
        {"kind": "arrive", "gait": "run", "waypoints": ["GateMark", "BendMark", "StairFootMark"], "arrival_seconds": 2.6},
        {"kind": "walk", "waypoints": ["StairFootMark", "StairTopMark"]},
        {"kind": "jump", "target": "JumpPadMark", "apex_clearance": 0.42},
    ]
    dry = pm_ops.apply_proc_motion_ops(ctx, {
        "operation": "COMPOSE_TRAVERSAL",
        "target": arm.name,
        "segments": segments,
        "terrain_mode": "AUTO_SCENE",
        "fps": 30.0,
        "dry_run": True,
    })
    assert dry["ok"] and dry["dry_run"] is True
    assert len(scene.objects) == obj_count_before, "dry_run must not mutate scene objects"
    assert "BlockoutStairs" in dry["terrain_meshes"]
    assert "ElevatedPad" in dry["terrain_meshes"]
    assert dry["critic"]["passed"] is True, f"dry_run critic failed: {dry['critic']}"
    assert dry["critic"]["riser_clip_count"] == 0
    assert dry["critic"]["elevation_gain_m"] > 1.8
    report["tests"].append({"name": "bvh_dry_run_critic", "passed": True, "terrain_meshes": dry["terrain_meshes"]})

    # 4. Live COMPOSE_TRAVERSAL retargeted onto RunnerRig with plant_feet=True & emit_footsteps=True!
    live = pm_ops.apply_proc_motion_ops(ctx, {
        "operation": "COMPOSE_TRAVERSAL",
        "target": arm.name,
        "segments": segments,
        "terrain_mode": "AUTO_SCENE",
        "fps": 30.0,
        "start_frame": 1,
        "plant_feet": True,
        "emit_footsteps": True,
        "action_name": "Traversal_E2E",
    })
    assert live["ok"] and live["retargeted"] is True
    assert live["critic"]["passed"] is True, live["critic"]
    assert live["footstep_markers_added"] >= 8
    assert any(m.name.startswith("Angelo_CharStep_") for m in scene.timeline_markers)

    # Evaluate RunnerRig at start frame vs final frame: verify multi-elevation climb + jump preserved!
    hips_pb = arm.pose.bones["hips"]
    lfoot_pb = arm.pose.bones["leftFoot"]
    scene.frame_set(1)
    bpy.context.view_layer.update()
    hips_start = arm.matrix_world @ hips_pb.matrix.translation
    foot_start = arm.matrix_world @ lfoot_pb.matrix.translation

    end_f = int(live["frames"])
    scene.frame_set(end_f)
    bpy.context.view_layer.update()
    hips_end = arm.matrix_world @ hips_pb.matrix.translation
    foot_end = arm.matrix_world @ lfoot_pb.matrix.translation

    assert (hips_end.z - hips_start.z) > 1.75, f"Expected climb+jump hip rise > 1.75 m, got {hips_end.z - hips_start.z:.3f}"
    assert (foot_end.z - foot_start.z) > 1.75, f"Expected multi-elevation foot planting > 1.75 m (not crushed to Z=0), got {foot_end.z - foot_start.z:.3f}"
    assert abs(hips_end.y - jump_pad_y) < 0.30, f"Expected landing near Y={jump_pad_y:.2f}, got {hips_end.y:.2f}"
    report["tests"].append({
        "name": "live_bvh_stairs_jump_retarget",
        "passed": True,
        "hips_rise_m": round(float(hips_end.z - hips_start.z), 3),
        "foot_rise_m": round(float(foot_end.z - foot_start.z), 3),
        "markers": live["footstep_markers_added"],
    })

    # 5. GENERATE_GAIT with world-space object waypoints + arrival_seconds
    arr = pm_ops.apply_proc_motion_ops(ctx, {
        "operation": "GENERATE_GAIT",
        "target": arm.name,
        "gait": "run",
        "waypoints": ["GateMark", "BendMark", "StairFootMark"],
        "arrival_seconds": 2.4,
        "terrain_mode": "AUTO_SCENE",
        "fps": 30.0,
        "start_frame": 1,
    })
    assert arr["ok"] and arr["critic"]["passed"] is True
    assert abs(arr["duration_s"] - 2.4) < 0.05
    assert arr["critic"]["arrival_error_mm"] < 30.0
    report["tests"].append({"name": "generate_gait_waypoints_arrival", "passed": True, "duration_s": arr["duration_s"]})

    # 6. P0-01 Armature name collision safety: pre-existing user armature "Angelo_traversal_Src" must survive untouched!
    sentinel_arm_data = bpy.data.armatures.new("Angelo_traversal_Src")
    sentinel_arm = bpy.data.objects.new("Angelo_traversal_Src", sentinel_arm_data)
    scene.collection.objects.link(sentinel_arm)
    actions_before = set(bpy.data.actions.keys())
    safe_live = pm_ops.apply_proc_motion_ops(ctx, {
        "operation": "COMPOSE_TRAVERSAL",
        "target": arm.name,
        "segments": [{"kind": "walk", "waypoints": ["GateMark", "StairFootMark"]}],
        "terrain_mode": "AUTO_SCENE",
        "fps": 30.0,
        "start_frame": 1,
        "action_name": "CollisionSafety_E2E",
    })
    assert safe_live["ok"] and safe_live["retargeted"] is True
    assert bpy.data.objects.get("Angelo_traversal_Src") is sentinel_arm, "User armature Angelo_traversal_Src was deleted!"
    leaked_src_actions = [nm for nm in (set(bpy.data.actions.keys()) - actions_before) if nm.startswith("Angelo_traversal_Src")]
    assert not leaked_src_actions, f"Temp source actions leaked: {leaked_src_actions}"
    report["tests"].append({"name": "armature_collision_safety", "passed": True})

    # 7. P0-07 Non-origin, rotated (45 deg), scaled (0.75x) target rig world-space retargeting!
    offset_arm = _make_humanoid_armature(scene, "OffsetScaledRig")
    offset_arm.location = (1.5, -1.0, 0.25)
    offset_arm.rotation_euler = (0.0, 0.0, math.radians(45.0))
    offset_arm.scale = (0.75, 0.75, 0.75)
    bpy.context.view_layer.update()
    off_live = pm_ops.apply_proc_motion_ops(ctx, {
        "operation": "COMPOSE_TRAVERSAL",
        "target": offset_arm.name,
        "segments": segments,
        "terrain_mode": "AUTO_SCENE",
        "fps": 30.0,
        "start_frame": 1,
        "plant_feet": True,
        "action_name": "OffsetWorld_E2E",
    })
    assert off_live["ok"] and off_live["retargeted"] is True
    scene.frame_set(int(off_live["frames"]))
    bpy.context.view_layer.update()
    off_hips_end = offset_arm.matrix_world @ offset_arm.pose.bones["hips"].matrix.translation
    assert abs(off_hips_end.y - jump_pad_y) < 0.40, f"OffsetScaledRig landed off-target Y={off_hips_end.y:.2f} vs {jump_pad_y:.2f}"
    assert off_hips_end.z > (jump_pad_z + 0.45), f"OffsetScaledRig elevation crushed: Z={off_hips_end.z:.2f} vs pad {jump_pad_z:.2f}"
    report["tests"].append({"name": "offset_rotated_scaled_world_retarget", "passed": True, "end_z": round(float(off_hips_end.z), 3)})

    # 8. P0-08 Multi-hit BVH enclosed room (floor Z=0 + ceiling Z=2.4 in one mesh): walks on floor, never teleports to ceiling!
    bm_room = bmesh.new()
    bmesh.ops.create_cube(bm_room, size=1.0)
    for v in bm_room.verts:
        v.co.x = v.co.x * 8.0 + 25.0
        v.co.y = v.co.y * 8.0
        v.co.z = 0.0 if v.co.z < 0.0 else 2.4
    me_room = bpy.data.meshes.new("EnclosedRoom")
    bm_room.to_mesh(me_room)
    bm_room.free()
    me_room.update()
    room_obj = bpy.data.objects.new("EnclosedRoom", me_room)
    scene.collection.objects.link(room_obj)
    bpy.context.view_layer.update()
    room_res = pm_ops.apply_proc_motion_ops(ctx, {
        "operation": "COMPOSE_TRAVERSAL",
        "target": arm.name,
        "segments": [{"kind": "walk", "waypoints": [[25.0, -2.0, 0.0], [25.0, 2.0, 0.0]]}],
        "terrain_mode": "OBJECTS",
        "ground_objects": ["EnclosedRoom"],
        "fps": 30.0,
        "dry_run": True,
    })
    assert room_res["ok"] and room_res["critic"]["passed"] is True, room_res["critic"]
    assert abs(room_res["critic"]["end_position"][2] - 0.885) < 0.15, f"Walk teleported to ceiling: {room_res['critic']['end_position']}"
    report["tests"].append({"name": "bvh_enclosed_ceiling_floor_walk", "passed": True})

    # 9. P0-09 & P0-10: outer envelope target + root_motion=False stays in place + GENERATE_GAIT(dry_run=True) zero mutations
    obj_cnt_dry = len(bpy.data.objects)
    act_cnt_dry = len(bpy.data.actions)
    gait_dry = pm_ops.apply_proc_motion_ops(ctx, {
        "kind": "proc_motion_ops",
        "target": arm.name,
        "parameters": {"operation": "GENERATE_GAIT", "gait": "walk", "seconds": 1.5, "fps": 30.0, "dry_run": True},
    })
    assert gait_dry["ok"] and gait_dry["dry_run"] is True
    assert len(bpy.data.objects) == obj_cnt_dry and len(bpy.data.actions) == act_cnt_dry
    inplace_res = pm_ops.apply_proc_motion_ops(ctx, {
        "kind": "proc_motion_ops",
        "target": arm.name,
        "parameters": {"operation": "GENERATE_GAIT", "gait": "walk", "seconds": 1.5, "fps": 30.0, "root_motion": False, "action_name": "InPlace_E2E"},
    })
    assert inplace_res["ok"] and inplace_res["retargeted"] is True
    scene.frame_set(1)
    bpy.context.view_layer.update()
    ip_start = (arm.matrix_world @ arm.pose.bones["hips"].matrix.translation).copy()
    scene.frame_set(int(inplace_res["frames"]))
    bpy.context.view_layer.update()
    ip_end = (arm.matrix_world @ arm.pose.bones["hips"].matrix.translation).copy()
    assert math.hypot(ip_end.x - ip_start.x, ip_end.y - ip_start.y) < 0.25, f"root_motion=False drifted XY: {ip_start} -> {ip_end}"
    report["tests"].append({"name": "dry_run_outer_target_and_in_place", "passed": True})

    report["success"] = True
    out_path = OUT / "procedural-traversal.json"
    out_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print(json.dumps(report, indent=2))
    print("ANGELO_PROC_TRAVERSAL_E2E_OK")


if __name__ == "__main__":
    try:
        run_suite()
    except Exception:
        traceback.print_exc()
        sys.exit(1)
