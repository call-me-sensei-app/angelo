# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live Blender 5.3 suite for Angelo's native Skinned-Mesh Finger-to-Prop Collision & Grab Engine.

Exercises inside real Blender 5.3 (`--factory-startup --background`):
1. Read-only ``angelo_rig_hand_grab``: zero scene mutation + valid ``bone_set`` ops + zero clipping
   verified directly on Blender's evaluated depsgraph hand mesh after committing the ops.
2. Staged ``hand_grab_prop`` through ``angelo_scene_program``: ``$alias`` prop created in the same
   program, ``WRAP`` (POWER & SURFACE), ``RESOLVE``, ``RELEASE``, and Undo rollback.
3. Multi-frame animation bake (``frame_start=1, frame_end=5, frame_step=2, keyframe=True``) on an
   animated moving prop: confirms keyframes written to Blender 5 channelbags, original frame restored,
   adaptive finger motion across frames and zero clipping on real evaluated mesh at every baked frame.
4. Native Blender operator ``bpy.ops.angelo.hand_grab_prop`` registered via deferred stages.
5. Self-body contact (hand colliding against the same skinned mesh's thigh without colliding with itself).
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
import numpy as np

assert "--factory-startup" in sys.argv, "Use a disposable factory-startup instance"
ROOT = Path(__file__).resolve().parents[3]
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-w25-finger-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
                  ANGELO_STATE_DIR=str(OUT / "state"))
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
sys.path.insert(0, str(Path(__file__).resolve().parent))

import angelo_agent  # noqa: E402
import bmesh  # noqa: E402
import hand_fixture_scenes as scenes  # noqa: E402
from angelo_agent import (  # noqa: E402
    anim_channels, hand_grab_keys, hand_grab_ops, hand_prop_contact as P, native_programs as native,
    rig_host, scene_queries as queries,
)
from angelo_agent.hand_math import Budget  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402
from angelo_agent.rig_read import Rig  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator, no_stages, spent_budget  # noqa: E402

report = {
    "checks": {}, "timings_ms": {}, "metrics": {}, "paid_requests": 0,
    "binary_path": bpy.app.binary_path, "version": bpy.app.version_string,
}
window = bpy.context.window_manager.windows[0]


def check(name, condition, detail=None):
    report["checks"][name] = bool(condition)
    assert condition, f"{name}: {detail}" if detail is not None else name


def _left_palm_anchor(arm):
    """Armature-space reference point (middle knuckle) and palm normal (-X for HANGING left hand)."""
    mid_k = np.array(arm.data.bones["LeftHandMiddle1"].head_local, dtype=np.float64)
    palm_n = np.array([-1.0, 0.0, 0.0], dtype=np.float64)
    return mid_k, palm_n


def _add_cylinder(name, location, radius=0.020, depth=0.14, rot_x=math.pi / 2.0):
    bpy.ops.mesh.primitive_cylinder_add(vertices=24, radius=radius, depth=depth, location=tuple(location))
    obj = bpy.context.view_layer.objects.active
    obj.name = obj.data.name = name
    obj.rotation_euler = (rot_x, 0.0, 0.0)
    window.view_layer.update()
    return obj


def _add_cube(name, location, scale=(0.025, 0.08, 0.08)):
    bpy.ops.mesh.primitive_cube_add(size=2.0, location=tuple(location))
    obj = bpy.context.view_layer.objects.active
    obj.name = obj.data.name = name
    obj.scale = tuple(scale)
    window.view_layer.update()
    return obj


def _measure_blender_evaluated_penetration(arm, body, prop_objs, hand_name="LeftHand"):
    """Measure REAL Blender depsgraph deformed hand mesh penetration (exact max vertex depth, finger radii)."""
    window.view_layer.update()
    rig = Rig.of(window, arm, body, {"hand": hand_name})
    hs = rig.skins[0]
    prop_surf, is_self = hand_grab_ops.read_prop_surface(
        window.view_layer.depsgraph, arm, prop_objs, rig_mesh=body, hand_skin=hs, rig=rig)
    pc = P.PropContact(hs, prop_surf, exclude_rest_inside=is_self)
    # Use Blender's own evaluated deformed vertex positions when topology matches, else posed Armature cage.
    if rig.blender_positions is not None:
        compact_pos = rig.blender_positions[hs.mesh_index]
    else:
        compact_pos = hs.skin.deform(rig.skeleton, rig.skeleton.posed)
    measured = pc.measure_hand(compact_pos)
    max_depth = max(d["max_vertex_depth_finger_radii"] for d in measured.values())
    min_gap = min(d["gap_finger_radii"] for d in measured.values())
    contacted = [d["role"] for d in measured.values() if d["contact_sd_radii"] <= 0.22]
    return max_depth, min_gap, contacted, measured


def _run_program(operations, write_objs, read_objs=()):
    """Execute and commit a validated ``angelo_scene_program`` through the real staging + commit pipeline."""
    write_set = [{"handle": queries.object_handle(o), "revision": queries.object_revision(window, o)} for o in write_objs]
    read_set = [{"handle": queries.object_handle(o), "revision": queries.object_revision(window, o)} for o in read_objs]
    arguments = validate_call("angelo_scene_program", {
        "mode": "APPLY", "write_set": write_set, "read_set": read_set, "operations": operations,
    })
    job = native.begin(window, "angelo_scene_program", arguments)
    with spent_budget():
        for _ in range(400):
            result = job.poll()
            if result.get("final") or result.get("ready_to_commit"):
                break
    committed = bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
    ok = "FINISHED" in committed and job.result.get("status") == "committed" and no_stages()
    return ok, job.result


def test_readonly_rig_hand_grab():
    made = scenes.build("HANGING")
    arm, body = made["armature"], made["mesh"]
    mid_k, palm_n = _left_palm_anchor(arm)
    cyl = _add_cylinder("MugHandle", mid_k + palm_n * 0.036 + np.array([0.0, 0.0, -0.014]), radius=0.020, depth=0.14)

    before = (queries.object_revision(window, arm), queries.object_revision(window, body),
              queries.object_revision(window, cyl))
    args = validate_call("angelo_rig_hand_grab", {
        "armature": queries.object_handle(arm), "props": [queries.object_handle(cyl)],
        "hand": "LeftHand", "mode": "WRAP", "grip_style": "POWER",
    })
    t0 = time.perf_counter()
    res = rig_host.execute(window, "angelo_rig_hand_grab", args)
    ms = (time.perf_counter() - t0) * 1000.0
    after = (queries.object_revision(window, arm), queries.object_revision(window, body),
             queries.object_revision(window, cyl))

    report["timings_ms"]["readonly_rig_hand_grab"] = round(ms, 2)
    check("readonly_no_scene_mutation", before == after and res["scene_changed"] is False)
    left = res["hands"][0]
    report["metrics"]["readonly_grab"] = {
        "contacted_digits": left["contacted_digits"],
        "max_penetration_r": left["max_penetration_finger_radii"],
        "evaluations": left["evaluations"],
        "solve_ms": round(left["seconds"] * 1000.0, 2),
    }
    check("readonly_operations_15_bones", len(res["operations"]) == 15
          and all(op["kind"] == "bone_set" for op in res["operations"]))
    check("readonly_zero_clipping_predicted", left["max_penetration_finger_radii"] <= 0.05
          and left["outside_limits"] == {}, left)
    check("readonly_multiple_digits_contacted", len(left["contacted_digits"]) >= 4, left["contacted_digits"])

    # Apply the returned bone_set ops via angelo_scene_program and verify REAL Blender depsgraph mesh!
    ok, _ = _run_program(res["operations"], write_objs=[arm])
    check("readonly_ops_committed_cleanly", ok)
    real_depth, real_gap, real_contacted, _ = _measure_blender_evaluated_penetration(arm, body, [cyl])
    report["metrics"]["readonly_real_blender"] = {
        "depth_r": round(real_depth, 4), "gap_r": round(real_gap, 4), "contacted": real_contacted,
    }
    check("readonly_real_blender_mesh_zero_clipping", real_depth <= 0.08 and len(real_contacted) >= 4,
          (real_depth, real_contacted))


def test_staged_hand_grab_alias_modes_and_undo():
    made = scenes.build("HANGING")
    arm, body = made["armature"], made["mesh"]
    mid_k, palm_n = _left_palm_anchor(arm)
    mug_loc = (mid_k + palm_n * 0.036 + np.array([0.0, 0.0, -0.014])).tolist()
    bpy.ops.ed.undo_push(message="Before staged hand_grab_prop")
    before_pose = {pb.name: tuple(pb.rotation_quaternion) for pb in arm.pose.bones if "LeftHand" in pb.name}

    # 1. Create $mug primitive AND grab it in one staged program!
    ops = [
        {"kind": "create_primitive", "target": None, "parameters": {
            "primitive": "CYLINDER", "name": "StagedMug", "alias": "mug",
            "location": mug_loc, "rotation": [math.pi / 2.0, 0.0, 0.0],
            "radius": 0.020, "depth": 0.14, "segments": 24,
        }},
        {"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": ["$mug"], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "WRAP", "grip_style": "POWER",
        }},
    ]
    t0 = time.perf_counter()
    ok, prog_res = _run_program(ops, write_objs=[arm], read_objs=[body])
    report["timings_ms"]["staged_alias_wrap_commit"] = round((time.perf_counter() - t0) * 1000.0, 2)
    check("staged_alias_program_committed", ok, prog_res.get("error"))
    mug = bpy.data.objects.get("StagedMug")
    check("staged_alias_mug_created", mug is not None)
    real_depth, _, real_contacted, _ = _measure_blender_evaluated_penetration(arm, body, [mug])
    check("staged_alias_real_blender_zero_clipping", real_depth <= 0.08 and len(real_contacted) >= 4,
          (real_depth, real_contacted))

    # 2. Undo rollback restores armature pose and removes StagedMug!
    arm_name = arm.name
    bpy.ops.ed.undo()
    window.view_layer.update()
    arm_after_undo = bpy.data.objects.get(arm_name)
    after_undo_pose = {pb.name: tuple(pb.rotation_quaternion) for pb in arm_after_undo.pose.bones if "LeftHand" in pb.name}
    check("staged_undo_removes_mug_and_restores_pose",
          bpy.data.objects.get("StagedMug") is None and after_undo_pose == before_pose)

    # 3. SURFACE mode on a cube table, then RESOLVE after forcing clipping, then RELEASE.
    arm, body = bpy.data.objects["Rig"], bpy.data.objects["Body"]
    table = _add_cube("TableSlab", mid_k + palm_n * 0.056 + np.array([0.0, 0.0, -0.025]), scale=(0.025, 0.08, 0.08))
    ok_surf, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(table)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "WRAP", "grip_style": "SURFACE",
        }}],
        write_objs=[arm], read_objs=[body, table],
    )
    check("staged_surface_committed", ok_surf)
    surf_depth, _, surf_contacted, _ = _measure_blender_evaluated_penetration(arm, body, [table])
    check("staged_surface_zero_clipping", surf_depth <= 0.08 and len(surf_contacted) >= 3,
          (surf_depth, surf_contacted))

    # Force index finger deeply into table using angelo_rig_hand_pose, then RESOLVE!
    pose_into = rig_host.execute(window, "angelo_rig_hand_pose", validate_call("angelo_rig_hand_pose", {
        "armature": queries.object_handle(arm), "hand": "LeftHand",
        "angles": [{"bone": "LeftHandIndex1", "flex": 55.0}, {"bone": "LeftHandIndex2", "flex": 20.0}],
    }))
    check("pre_resolve_clip_applied", _run_program(pose_into["operations"], write_objs=[arm])[0])
    pre_depth, _, _, _ = _measure_blender_evaluated_penetration(arm, body, [table])
    check("pre_resolve_actually_clips", pre_depth > 0.25, pre_depth)

    ok_res, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(table)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "RESOLVE",
        }}],
        write_objs=[arm], read_objs=[body, table],
    )
    check("staged_resolve_committed", ok_res)
    post_depth, _, _, _ = _measure_blender_evaluated_penetration(arm, body, [table])
    check("staged_resolve_eliminated_clipping", post_depth <= 0.08, post_depth)

    # RELEASE back to rest.
    ok_rel, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "mesh": queries.object_handle(body), "side": "LEFT", "mode": "RELEASE", "open_factor": 1.0,
        }}],
        write_objs=[arm], read_objs=[body],
    )
    check("staged_release_committed", ok_rel)
    contact_after = rig_host.execute(window, "angelo_rig_hand_contact", validate_call("angelo_rig_hand_contact", {
        "armature": queries.object_handle(arm), "hand": "LeftHand",
    }))
    max_ang = max(abs(v) for ang in contact_after["hands"][0]["angles"].values() for v in ang)
    check("staged_release_returned_to_rest", max_ang < 0.5, max_ang)


def test_multiframe_animation_bake():
    made = scenes.build("HANGING")
    arm, body = made["armature"], made["mesh"]
    mid_k, palm_n = _left_palm_anchor(arm)
    # Animate cylinder moving closer toward palm across frames 1 -> 5.
    cyl = _add_cylinder("MovingBar", mid_k + palm_n * 0.050 + np.array([0.0, 0.0, -0.014]), radius=0.020, depth=0.14)
    for frame, offset in ((1, 0.050), (3, 0.042), (5, 0.034)):
        cyl.location = tuple(mid_k + palm_n * offset + np.array([0.0, 0.0, -0.014]))
        cyl.keyframe_insert("location", frame=frame)
    window.scene.frame_set(2)  # Start on frame 2 to confirm frame restoration!
    window.view_layer.update()

    t0 = time.perf_counter()
    ok, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(cyl)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "WRAP", "grip_style": "POWER",
            "keyframe": True, "frame_start": 1, "frame_end": 5, "frame_step": 2,
        }}],
        write_objs=[arm], read_objs=[body, cyl],
    )
    bake_ms = (time.perf_counter() - t0) * 1000.0
    report["timings_ms"]["multiframe_bake_3frames_total"] = round(bake_ms, 2)
    report["timings_ms"]["multiframe_bake_per_frame"] = round(bake_ms / 3.0, 2)
    check("bake_committed", ok)
    check("bake_restored_original_frame", window.scene.frame_current == 2, window.scene.frame_current)

    bag = anim_channels.channelbag(arm)
    check("bake_wrote_action_channelbag", bag is not None and len(bag.fcurves) >= 15)
    keyed_frames = sorted({int(round(kp.co.x)) for fc in bag.fcurves for kp in fc.keyframe_points})
    check("bake_keyed_exact_frames_1_3_5", keyed_frames == [1, 3, 5], keyed_frames)

    # Scrub Blender to frames 1, 3, 5 and verify ZERO clipping on real evaluated mesh + dynamic adaptation!
    index_quats = []
    frame_depths = {}
    for frame in (1, 3, 5):
        window.scene.frame_set(frame)
        depth, _, contacted, _ = _measure_blender_evaluated_penetration(arm, body, [cyl])
        frame_depths[str(frame)] = round(depth, 4)
        index_quats.append(tuple(arm.pose.bones["LeftHandIndex1"].rotation_quaternion))
        check(f"bake_frame_{frame}_zero_clipping", depth <= 0.08 and len(contacted) >= 4, (depth, contacted))
    # Confirm finger rotation actually adapted between frame 1 and frame 5 as the bar moved closer!
    delta_q = max(abs(a - b) for a, b in zip(index_quats[0], index_quats[-1]))
    report["metrics"]["multiframe_depths"] = frame_depths
    report["metrics"]["multiframe_index_quat_delta"] = round(delta_q, 4)
    check("bake_pose_adapted_across_frames", delta_q > 0.02, delta_q)


def test_native_blender_operator():
    if not hasattr(bpy.types, "ANGELO_OT_hand_grab_prop"):
        angelo_agent.register()
    angelo_agent.ensure_deferred_registered(catch_errors=False)
    check("operator_registered", hasattr(bpy.types, "ANGELO_OT_hand_grab_prop"))
    made = scenes.build("HANGING")
    arm, body = made["armature"], made["mesh"]
    mid_k, palm_n = _left_palm_anchor(arm)
    cyl = _add_cylinder("OpGrip", mid_k + palm_n * 0.036 + np.array([0.0, 0.0, -0.014]), radius=0.020, depth=0.14)

    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    cyl.select_set(True)
    window.view_layer.objects.active = arm
    t0 = time.perf_counter()
    res = bpy.ops.angelo.hand_grab_prop(mode="WRAP", grip_style="POWER", hand_side="LEFT")
    report["timings_ms"]["blender_operator_wrap"] = round((time.perf_counter() - t0) * 1000.0, 2)
    check("operator_finished", "FINISHED" in res)
    depth, _, contacted, _ = _measure_blender_evaluated_penetration(arm, body, [cyl])
    check("operator_real_mesh_zero_clipping", depth <= 0.08 and len(contacted) >= 4, (depth, contacted))


def test_self_body_contact():
    made = scenes.build("THIGH")
    arm, body = made["armature"], made["mesh"]
    ok, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(body)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "WRAP", "grip_style": "SURFACE",
        }}],
        write_objs=[arm], read_objs=[body],
    )
    check("self_body_committed", ok)
    depth, gap, contacted, _ = _measure_blender_evaluated_penetration(arm, body, [body])
    report["metrics"]["self_body"] = {
        "depth_r": round(depth, 4), "gap_r": round(gap, 4), "contacted": contacted,
    }
    check("self_body_zero_clipping_and_contacted_thigh", depth <= 0.08 and len(contacted) >= 2,
          (depth, gap, contacted))


def test_mirrored_and_inward_wound_props():
    made = scenes.build("HANGING")
    arm, body = made["armature"], made["mesh"]
    mid_k, palm_n = _left_palm_anchor(arm)
    # 1. Negative-scale mirrored cylinder prop: scale=(-1, 1, 1).
    mir = _add_cylinder("MirroredCyl", mid_k + palm_n * 0.036 + np.array([0.0, 0.0, -0.014]), radius=0.020, depth=0.14)
    mir.scale = (-1.0, 1.0, 1.0)
    window.view_layer.update()
    ok, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(mir)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "WRAP", "grip_style": "POWER",
        }}],
        write_objs=[arm], read_objs=[body, mir],
    )
    check("mirrored_prop_committed", ok)
    m_depth, _, m_contacted, _ = _measure_blender_evaluated_penetration(arm, body, [mir])
    check("mirrored_prop_zero_clipping", m_depth <= 0.08 and len(m_contacted) >= 4, (m_depth, m_contacted))

    # 2. Inward-wound closed cube (reversed faces): auto-oriented by signed volume!
    inv_box = _add_cube("InwardCube", mid_k + palm_n * 0.056 + np.array([0.0, 0.0, -0.025]), scale=(0.025, 0.08, 0.08))
    bm = bmesh.new()
    bm.from_mesh(inv_box.data)
    bmesh.ops.reverse_faces(bm, faces=bm.faces)
    bm.to_mesh(inv_box.data)
    bm.free()
    inv_box.data.update()
    window.view_layer.update()
    ok2, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(inv_box)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "WRAP", "grip_style": "SURFACE",
        }}],
        write_objs=[arm], read_objs=[body, inv_box],
    )
    check("inward_wound_prop_committed", ok2)
    i_depth, _, i_contacted, _ = _measure_blender_evaluated_penetration(arm, body, [inv_box])
    check("inward_wound_prop_zero_clipping", i_depth <= 0.08 and len(i_contacted) >= 3, (i_depth, i_contacted))


def test_multiframe_resolve_and_release_per_frame_animation():
    made = scenes.build("HANGING")
    arm, body = made["armature"], made["mesh"]
    mid_k, palm_n = _left_palm_anchor(arm)
    table = _add_cube("AnimTable", mid_k + palm_n * 0.056 + np.array([0.0, 0.0, -0.025]), scale=(0.025, 0.08, 0.08))

    def _flex_deg(ang):
        pose_res = rig_host.execute(window, "angelo_rig_hand_pose", validate_call("angelo_rig_hand_pose", {
            "armature": queries.object_handle(arm), "hand": "LeftHand",
            "angles": [{"bone": "LeftHandIndex1", "flex": ang}],
        }))
        return pose_res["operations"][0]["parameters"]["rotation"]

    # Frame 1: clipping (55 deg), Frame 2: clear (2 deg), Frame 3: clipping (55 deg).
    pb = arm.pose.bones["LeftHandIndex1"]
    from mathutils import Euler
    rot_clip = Euler(_flex_deg(55.0), "XYZ").to_quaternion()
    rot_clear = Euler(_flex_deg(2.0), "XYZ").to_quaternion()
    for fr, q in ((1, rot_clip), (2, rot_clear), (3, rot_clip)):
        pb.rotation_quaternion = q
        pb.keyframe_insert("rotation_quaternion", frame=fr)
    window.scene.frame_set(1)
    window.view_layer.update()

    ok_res, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(table)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "RESOLVE", "digits": ["index"],
            "keyframe": True, "frame_start": 1, "frame_end": 3, "frame_step": 1,
        }}],
        write_objs=[arm], read_objs=[body, table],
    )
    check("multiframe_resolve_committed", ok_res)
    for fr in (1, 3):
        window.scene.frame_set(fr)
        _, _, _, measured = _measure_blender_evaluated_penetration(arm, body, [table])
        idx_d = next(v["max_vertex_depth_finger_radii"] for v in measured.values() if v["role"] == "index")
        check(f"multiframe_resolve_frame_{fr}_clear", idx_d <= 0.08, idx_d)
    window.scene.frame_set(2)
    window.view_layer.update()
    c2 = rig_host.execute(window, "angelo_rig_hand_contact", validate_call("angelo_rig_hand_contact", {
        "armature": queries.object_handle(arm), "hand": "LeftHand",
    }))
    idx_f2 = c2["hands"][0]["angles"]["LeftHandIndex1"][0]
    check("multiframe_resolve_preserved_clear_frame_2", abs(idx_f2 - 2.0) < 1.0, idx_f2)

    # Multi-frame RELEASE: constant 40 deg source + open_factor=0.5 must produce ~20 deg on EVERY frame (no compounding!).
    rot_40 = Euler(_flex_deg(40.0), "XYZ").to_quaternion()
    for fr in (1, 2, 3):
        pb.rotation_quaternion = rot_40
        pb.keyframe_insert("rotation_quaternion", frame=fr)
    window.scene.frame_set(1)
    window.view_layer.update()
    ok_rel, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(table)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "RELEASE", "digits": ["index"], "open_factor": 0.5,
            "keyframe": True, "frame_start": 1, "frame_end": 3, "frame_step": 1,
        }}],
        write_objs=[arm], read_objs=[body, table],
    )
    check("multiframe_release_committed", ok_rel)
    rel_angles = []
    for fr in (1, 2, 3):
        window.scene.frame_set(fr)
        window.view_layer.update()
        cr = rig_host.execute(window, "angelo_rig_hand_contact", validate_call("angelo_rig_hand_contact", {
            "armature": queries.object_handle(arm), "hand": "LeftHand",
        }))
        rel_angles.append(cr["hands"][0]["angles"]["LeftHandIndex1"][0])
    check("multiframe_release_no_compounding", all(abs(a - 20.0) < 1.5 for a in rel_angles), rel_angles)


def test_self_body_with_subsurf_modifier():
    made = scenes.build("THIGH")
    arm, body = made["armature"], made["mesh"]
    sub = body.modifiers.new("Subsurf", "SUBSURF")
    sub.levels = 1
    sub.render_levels = 1
    window.view_layer.update()
    ev_verts = len(body.evaluated_get(window.view_layer.depsgraph).data.vertices)
    check("subsurf_changed_vertex_count", ev_verts > len(body.data.vertices), (ev_verts, len(body.data.vertices)))
    ok, _ = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(body)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "WRAP", "grip_style": "SURFACE",
        }}],
        write_objs=[arm], read_objs=[body],
    )
    # Checked on the subdivided body Blender shows (the parts and rest exemptions carried by Subdivision).
    check("self_body_subsurf_committed", ok)
    depth, _, contacted, _ = _measure_blender_evaluated_penetration(arm, body, [body])
    check("self_body_subsurf_zero_clipping_and_contacted", depth <= 0.08 and len(contacted) >= 2, (depth, contacted))


def test_staged_grab_measures_at_the_scene_frame_rate():
    """Codex r14-r16: a staged grab in a 30/1.001 fps scene at frame 30. The stage takes the scene's frame rate with
    its playhead before its first evaluation (no later refresh): the grab commits clear on the surface the live scene
    shows, and no frame-change handler runs for a one-frame grab."""
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    old = (scene.render.fps, scene.render.fps_base, scene.frame_current)
    try:
        made = scenes.build("HANGING")
        arm, body = made["armature"], made["mesh"]
        scene.render.fps, scene.render.fps_base = 30, 1.001
        scene.frame_set(30)
        mid_k, palm_n = _left_palm_anchor(arm)
        cyl = _add_cylinder("RateCyl", mid_k + palm_n * 0.036 + np.array([0.0, 0.0, -0.014]), radius=0.020, depth=0.14)
        window.view_layer.update()
        calls = []

        def _handler(scn):
            calls.append(scn.frame_current)

        bpy.app.handlers.frame_change_pre.append(_handler)
        try:
            ok, result = _run_program(
                [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
                    "props": [queries.object_handle(cyl)], "mesh": queries.object_handle(body),
                    "side": "LEFT", "mode": "WRAP", "grip_style": "SURFACE"}}],
                write_objs=[arm], read_objs=[body, cyl])
        finally:
            bpy.app.handlers.frame_change_pre.remove(_handler)
        check("staged_grab_at_30fps_committed", ok, result.get("error"))
        check("staged_grab_ran_no_frame_handler", not calls, calls)
        depth, _, contacted, _ = _measure_blender_evaluated_penetration(arm, body, [cyl])
        check("staged_grab_at_30fps_clear_on_the_live_surface", depth <= 0.08 and len(contacted) >= 2, (depth, contacted))
    finally:
        scene.render.fps, scene.render.fps_base = old[0], old[1]
        scene.frame_set(old[2])


def test_staged_grab_scene_time_gn_prop():
    """Review 0062 SHOULD: a catalog-backed Geometry Nodes prop whose position depends on Scene Time Seconds,
    exercised through staged APPLY at 30/1.001 fps frame 30 (Seconds=1.001 vs 1.25 at default 24 fps -> 6.2 cm off)."""
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    old = (scene.render.fps, scene.render.fps_base, scene.frame_current)
    try:
        made = scenes.build("HANGING")
        arm, body = made["armature"], made["mesh"]
        scene.render.fps, scene.render.fps_base = 30, 1.001
        scene.frame_set(30)
        mid_k, palm_n = _left_palm_anchor(arm)
        target = mid_k + palm_n * 0.036 + np.array([0.0, 0.0, -0.014])
        speed = 0.25
        seconds_live = 30.0 * 1.001 / 30.0
        gn_cyl = _add_cylinder(
            "SceneTimeGNCyl", target - np.array([speed * seconds_live, 0.0, 0.0]), radius=0.020, depth=0.14)
        gn_params = {
            "name": "SceneTimeShift",
            "nodes": [
                {"id": "in", "type": "GROUP_INPUT"},
                {"id": "time", "type": "GeometryNodeInputSceneTime"},
                {"id": "mul", "type": "ShaderNodeMath", "settings": {"operation": "MULTIPLY"},
                 "inputs": {"Value_001": speed}},
                {"id": "vec", "type": "ShaderNodeCombineXYZ"},
                {"id": "move", "type": "SET_POSITION"},
                {"id": "out", "type": "GROUP_OUTPUT"},
            ],
            "links": [
                {"from_node": "in", "from_socket": "Geometry", "to_node": "move", "to_socket": "Geometry"},
                {"from_node": "time", "from_socket": "Seconds", "to_node": "mul", "to_socket": "Value"},
                {"from_node": "mul", "from_socket": "Value", "to_node": "vec", "to_socket": "X"},
                {"from_node": "vec", "from_socket": "Vector", "to_node": "move", "to_socket": "Offset"},
                {"from_node": "move", "from_socket": "Geometry", "to_node": "out", "to_socket": "Geometry"},
            ],
        }
        ok_add, add_res = _run_program(
            [{"kind": "geometry_nodes", "target": queries.object_handle(gn_cyl), "parameters": gn_params}],
            write_objs=[gn_cyl], read_objs=[])
        check("staged_scene_time_gn_prop_built", ok_add, add_res.get("error"))
        window.view_layer.update()
        ev_gn = gn_cyl.evaluated_get(window.view_layer.depsgraph)
        ev_mesh = ev_gn.to_mesh()
        try:
            gn_world = np.array([ev_gn.matrix_world @ v.co for v in ev_mesh.vertices], dtype=np.float64)
        finally:
            ev_gn.to_mesh_clear()
        gn_center = gn_world.mean(axis=0)
        check("staged_scene_time_gn_live_center_at_target",
              float(np.linalg.norm(gn_center - target)) < 1e-3, (gn_center.tolist(), target.tolist()))
        calls = []

        def _handler(scn):
            calls.append(scn.frame_current)

        bpy.app.handlers.frame_change_pre.append(_handler)
        try:
            ok, result = _run_program(
                [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
                    "props": [queries.object_handle(gn_cyl)], "mesh": queries.object_handle(body),
                    "side": "LEFT", "mode": "WRAP", "grip_style": "SURFACE"}}],
                write_objs=[arm], read_objs=[body, gn_cyl])
        finally:
            bpy.app.handlers.frame_change_pre.remove(_handler)
        check("staged_grab_scene_time_gn_committed", ok, result.get("error"))
        check("staged_grab_scene_time_gn_no_frame_handler", not calls, calls)
        depth, _, contacted, _ = _measure_blender_evaluated_penetration(arm, body, [gn_cyl])
        check("staged_grab_scene_time_gn_clear_on_live_surface",
              depth <= 0.08 and len(contacted) >= 2, (depth, contacted))
    finally:
        scene.render.fps, scene.render.fps_base = old[0], old[1]
        scene.frame_set(old[2])


def test_staged_grab_readonly_animated_prop():
    """Review 0062 SHOULD: a read-only animated prop with an unkeyed transform edit through staged APPLY at
    30/1.001 fps frame 30. Keyed 35 cm away (unreachable); the unkeyed edit places it in the palm and must survive."""
    window = bpy.context.window_manager.windows[0]
    scene = window.scene
    old = (scene.render.fps, scene.render.fps_base, scene.frame_current)
    try:
        made = scenes.build("HANGING")
        arm, body = made["armature"], made["mesh"]
        scene.render.fps, scene.render.fps_base = 30, 1.001
        scene.frame_set(30)
        mid_k, palm_n = _left_palm_anchor(arm)
        target = mid_k + palm_n * 0.036 + np.array([0.0, 0.0, -0.014])
        keyed_loc = target + np.array([-0.35, 0.0, 0.0])
        anim_cyl = _add_cylinder("ReadOnlyAnimCyl", keyed_loc, radius=0.020, depth=0.14)
        for fr in (1, 30):
            anim_cyl.location = tuple(keyed_loc)
            anim_cyl.keyframe_insert("location", frame=fr)
        anim_cyl.location = tuple(target)  # Unkeyed artist edit on the read-only animated prop.
        window.view_layer.update()
        check("staged_readonly_anim_prop_unkeyed_before",
              float(np.linalg.norm(np.array(anim_cyl.location) - target)) < 1e-4, tuple(anim_cyl.location))
        calls = []

        def _handler(scn):
            calls.append(scn.frame_current)

        bpy.app.handlers.frame_change_pre.append(_handler)
        try:
            ok, result = _run_program(
                [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
                    "props": [queries.object_handle(anim_cyl)], "mesh": queries.object_handle(body),
                    "side": "LEFT", "mode": "WRAP", "grip_style": "SURFACE"}}],
                write_objs=[arm], read_objs=[body, anim_cyl])
        finally:
            bpy.app.handlers.frame_change_pre.remove(_handler)
        check("staged_grab_readonly_anim_prop_committed", ok, result.get("error"))
        check("staged_grab_readonly_anim_prop_no_frame_handler", not calls, calls)
        check("staged_grab_readonly_anim_prop_unkeyed_edit_survived",
              float(np.linalg.norm(np.array(anim_cyl.location) - target)) < 1e-4, tuple(anim_cyl.location))
        depth, _, contacted, _ = _measure_blender_evaluated_penetration(arm, body, [anim_cyl])
        check("staged_grab_readonly_anim_prop_clear_on_live_surface",
              depth <= 0.08 and len(contacted) >= 2, (depth, contacted))
    finally:
        scene.render.fps, scene.render.fps_base = old[0], old[1]
        scene.frame_set(old[2])


def test_staged_guards_kept_values_derived_checks_and_operator_safety():
    made = scenes.build("HANGING")
    arm, body = made["armature"], made["mesh"]
    mid_k, palm_n = _left_palm_anchor(arm)
    cyl = _add_cylinder("GuardCyl", mid_k + palm_n * 0.036 + np.array([0.0, 0.0, -0.014]), radius=0.020, depth=0.14)

    # 1. bone_set + hand_grab_prop in one program commits cleanly (derived bone check invalidated!).
    ok_combo, combo_res = _run_program(
        [
            {"kind": "bone_set", "target": queries.object_handle(arm),
             "parameters": {"bone": "LeftHandIndex1", "rotation": [0.3, 0.0, 0.0]}},
            {"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
                "props": [queries.object_handle(cyl)], "mesh": queries.object_handle(body),
                "side": "LEFT", "mode": "WRAP", "grip_style": "POWER",
            }},
        ],
        write_objs=[arm], read_objs=[body, cyl],
    )
    check("derived_checks_bone_set_plus_grab_committed", ok_combo, combo_res.get("error"))

    # 2. Staged multi-frame bake refuses unsafe live frame_change_pre handler BEFORE calling frame_set!
    calls = []

    def _unsafe_handler(scn):
        calls.append(scn.frame_current)

    bpy.app.handlers.frame_change_pre.append(_unsafe_handler)
    try:
        ok_unsafe, unsafe_res = _run_program(
            [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
                "props": [queries.object_handle(cyl)], "mesh": queries.object_handle(body),
                "side": "LEFT", "mode": "WRAP", "keyframe": True, "frame_start": 1, "frame_end": 3,
            }}],
            write_objs=[arm], read_objs=[body, cyl],
        )
        check("staged_frame_handler_refused_without_firing", (not ok_unsafe) and len(calls) == 0,
              (ok_unsafe, calls, unsafe_res.get("error")))
    finally:
        bpy.app.handlers.frame_change_pre.remove(_unsafe_handler)

    # 3. kept_values: keying fingers preserves an unrelated unkeyed edit on the armature's keyed location!
    arm.location = (0.0, 0.0, 0.0)
    arm.keyframe_insert("location", frame=1)
    arm.location = (0.0, 0.0, 0.25)  # Unkeyed artist edit on an animated channel!
    # The rod moves with it, so the hand still reaches it: a wrap that reaches nothing is refused (hand_grab_verdict).
    cyl.location.z += 0.25
    window.view_layer.update()
    ok_kept, kept_res = _run_program(
        [{"kind": "hand_grab_prop", "target": queries.object_handle(arm), "parameters": {
            "props": [queries.object_handle(cyl)], "mesh": queries.object_handle(body),
            "side": "LEFT", "mode": "WRAP", "keyframe": True,
        }}],
        write_objs=[arm], read_objs=[body, cyl],
    )
    check("kept_values_keyed_grab_committed", ok_kept, kept_res.get("error"))
    check("kept_values_preserved_unkeyed_arm_location", abs(arm.location.z - 0.25) < 1e-4, tuple(arm.location))

    # 4. Operator poll rejects Edit Mode; reversed & oversized ranges cancel cleanly.
    if not hasattr(bpy.types, "ANGELO_OT_hand_grab_prop"):
        angelo_agent.register()
    angelo_agent.ensure_deferred_registered(catch_errors=False)
    bpy.ops.object.select_all(action="DESELECT")
    arm.select_set(True)
    cyl.select_set(True)
    window.view_layer.objects.active = arm
    bpy.ops.object.mode_set(mode="EDIT")
    try:
        check("operator_poll_rejects_edit_mode", not bpy.ops.angelo.hand_grab_prop.poll())
    finally:
        bpy.ops.object.mode_set(mode="OBJECT")
    check("operator_poll_accepts_object_mode", bpy.ops.angelo.hand_grab_prop.poll())
    def _op_refused(**kwargs):
        try:
            res_op = bpy.ops.angelo.hand_grab_prop(**kwargs)
            return "CANCELLED" in res_op
        except RuntimeError:
            return True

    check("operator_rejects_reversed_bake_range",
          _op_refused(mode="WRAP", bake_range=True, frame_start=10, frame_end=5))
    check("operator_rejects_oversized_bake_range",
          _op_refused(mode="WRAP", bake_range=True, frame_start=1, frame_end=300, frame_step=1))

    # 5. MAX_KEYS cap (8,000) enforced before mutating Action!
    fake_buf = {('pose.bones["LeftHandIndex1"].rotation_quaternion', i, "LeftHandIndex1"):
                [(float(f), 0.0) for f in range(1, 2100)] for i in range(4)}  # 8,400 keys > 8,000
    max_keys_refused = False
    try:
        hand_grab_keys.flush_rotation_keys(arm, fake_buf)
    except RefusalError as err:
        max_keys_refused = err.code == "LIMIT_EXCEEDED"
    check("max_keys_cap_enforced", max_keys_refused)

    # 6. Budget exhaustion in execute_grab raises LIMIT_EXCEEDED and rolls back live pose completely!
    before_pose = {pb.name: tuple(pb.rotation_quaternion) for pb in arm.pose.bones if "LeftHand" in pb.name}
    budget_refused = False
    try:
        hand_grab_ops.execute_grab(
            window.scene, window.view_layer, arm, body, [cyl],
            {"mode": "WRAP", "side": "LEFT"}, budget=Budget(0.0, started=0.0),
        )
    except RefusalError as err:
        budget_refused = err.code == "LIMIT_EXCEEDED"
    after_pose = {pb.name: tuple(pb.rotation_quaternion) for pb in arm.pose.bones if "LeftHand" in pb.name}
    check("execute_grab_budget_refused_and_rolled_back", budget_refused and before_pose == after_pose,
          (budget_refused, before_pose == after_pose))


def run():
    try:
        bpy.utils.register_class(commit_operator(report))
        test_readonly_rig_hand_grab()
        test_staged_hand_grab_alias_modes_and_undo()
        test_multiframe_animation_bake()
        test_native_blender_operator()
        test_self_body_contact()
        test_mirrored_and_inward_wound_props()
        test_multiframe_resolve_and_release_per_frame_animation()
        test_self_body_with_subsurf_modifier()
        test_staged_guards_kept_values_derived_checks_and_operator_safety()
        test_staged_grab_measures_at_the_scene_frame_rate()
        test_staged_grab_scene_time_gn_prop()
        test_staged_grab_readonly_animated_prop()
        report["success"] = True
    except Exception:
        report.update(success=False, error=traceback.format_exc())
    finally:
        native.cleanup_all()
    (OUT / "results.json").write_text(json.dumps(report, indent=2, default=str))
    print("ANGELO_W25_FINGER_COLLISION", json.dumps({
        "success": report.get("success"),
        "checks_passed": sum(report["checks"].values()),
        "checks_total": len(report["checks"]),
        "timings_ms": report["timings_ms"],
        "metrics": report["metrics"],
    }), flush=True)


if bpy.app.background:
    run()
    assert report.get("success"), report.get("error")
else:
    bpy.app.timers.register(lambda: (run(), bpy.ops.wm.quit_blender()) and None, first_interval=1)
