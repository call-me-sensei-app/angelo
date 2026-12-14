# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Compiled Blender 5.3 integration suite for Tactile Hand Feel & Full-Body Puppet Posing.

Verifies end-to-end in real Blender:
1. Multi-mesh humanoid character + 5-finger articulated rig (body + separate jacket mesh).
2. Tactile Hand Feel auto-sensing & contour conforming across Suzanne, Torus, Cone, Sphere, and Cube
   with SURFACE_DRAPE, POWER_GRASP, PINCH_GRASP, RESOLVE, and RELEASE modes (zero manual prop picks).
3. Full-Body Puppet Posing: Fit Ground, 16-slot constraints (POSITION, LOOK_AT, FREEZE, LOCK, world_offset),
   torso self-collision avoidance, floor collision clamping, Plant Feet Between Keys, Paste Mirrored Pose,
   and Blender 5.3 layered Action Breakdown/Push/Relax/Blend-to-Neighbor tweening (including Overshoot).
4. Staged ``angelo_scene_program`` PREVIEW -> APPLY -> Undo for both ``tactile_hand_feel`` and ``puppet_body_pose``.
"""

import os, sys  # noqa: E401
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: never sees a real provider login.

import json
import math
import tempfile
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bmesh  # noqa: E402
import bpy  # noqa: E402
from mathutils import Euler, Vector  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-tactile-puppet-pose-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)

from angelo_agent import (  # noqa: E402
    animator_pack_ui as anim_ui,
    puppet_pose_core as pcore,
    puppet_pose_helpers as phelpers,
    puppet_pose_modal as pmodal,
    scene_queries,
    tactile_hand_feel as hand_feel,
    tactile_hand_feel_modal as hmodal,
    ui,
)
from test_blender_cloth_refit import _run_program  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False

REPORT = OUT / "tactile-puppet-pose.json"
state = {"success": False, "checks": {}, "measured": {}}


def check(name, condition, detail=None):
    state["checks"][name] = bool(condition)
    if detail is not None:
        state["measured"][name] = detail
    assert condition, "FAILED CHECK %s (%r)" % (name, detail)


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    return bpy.context.scene


def _build_full_hand_humanoid(scene, name="PuppetHero"):
    """Build a multi-mesh humanoid armature with full 5-finger 3-phalanx chains on both hands."""
    arm_data = bpy.data.armatures.new(name + "_ArmData")
    arm_obj = bpy.data.objects.new(name + "_Rig", arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def add_bone(bname, head, tail, parent=None):
        b = eb.new(bname)
        b.head = Vector(head)
        b.tail = Vector(tail)
        b.use_deform = True
        if parent is not None:
            b.parent = eb[parent]
        return b

    # Spine & Head
    add_bone("Hips", (0.0, 0.0, 0.92), (0.0, 0.0, 1.04))
    add_bone("Spine", (0.0, 0.0, 1.04), (0.0, 0.0, 1.20), "Hips")
    add_bone("Chest", (0.0, 0.0, 1.20), (0.0, 0.0, 1.40), "Spine")
    add_bone("Neck", (0.0, 0.0, 1.40), (0.0, 0.0, 1.49), "Chest")
    add_bone("Head", (0.0, 0.0, 1.49), (0.0, 0.0, 1.68), "Neck")

    # Legs & Feet (+X = Left, -X = Right, character faces -Y)
    for side, sx in (("L", 1.0), ("R", -1.0)):
        add_bone(f"UpperLeg.{side}", (0.10 * sx, 0.0, 0.90), (0.10 * sx, 0.0, 0.48), "Hips")
        add_bone(f"LowerLeg.{side}", (0.10 * sx, 0.0, 0.48), (0.10 * sx, 0.01, 0.08), f"UpperLeg.{side}")
        add_bone(f"Foot.{side}", (0.10 * sx, 0.01, 0.08), (0.10 * sx, -0.10, 0.02), f"LowerLeg.{side}")
        add_bone(f"Toes.{side}", (0.10 * sx, -0.10, 0.02), (0.10 * sx, -0.18, 0.01), f"Foot.{side}")

    # Arms + Hands + 5 Articulated Fingers (pointing forward -Y ready to feel tabletop props!)
    for side, sx in (("L", 1.0), ("R", -1.0)):
        add_bone(f"Shoulder.{side}", (0.06 * sx, 0.0, 1.36), (0.17 * sx, 0.0, 1.35), "Chest")
        add_bone(f"UpperArm.{side}", (0.17 * sx, 0.0, 1.35), (0.28 * sx, -0.14, 1.12), f"Shoulder.{side}")
        add_bone(f"LowerArm.{side}", (0.28 * sx, -0.14, 1.12), (0.24 * sx, -0.34, 1.02), f"UpperArm.{side}")
        add_bone(f"Hand.{side}", (0.24 * sx, -0.34, 1.02), (0.24 * sx, -0.42, 1.01), f"LowerArm.{side}")
        # 5 Fingers (3 phalanges each)
        offsets = [
            ("Thumb", -0.042 * sx, -0.37, 1.00, 0.028),
            ("Index", -0.025 * sx, -0.42, 1.01, 0.032),
            ("Middle", 0.000 * sx, -0.425, 1.01, 0.035),
            ("Ring", 0.022 * sx, -0.42, 1.01, 0.032),
            ("Pinky", 0.042 * sx, -0.415, 1.005, 0.026),
        ]
        for fname, dx, fy, fz, seg in offsets:
            x0 = 0.24 * sx + dx
            p1 = add_bone(f"{fname}1.{side}", (x0, fy, fz), (x0, fy - seg, fz - 0.003), f"Hand.{side}")
            p2 = add_bone(f"{fname}2.{side}", p1.tail, (x0, fy - 2 * seg, fz - 0.008), p1.name)
            add_bone(f"{fname}3.{side}", p2.tail, (x0, fy - 2.8 * seg, fz - 0.014), p2.name)

    bpy.ops.object.mode_set(mode="OBJECT")

    # Mesh 1: Character Body (carries all hand/finger vertex groups)
    bm = bmesh.new()
    bmesh.ops.create_cube(bm, size=0.32)
    for v in bm.verts:
        v.co.z = (v.co.z + 0.16) * 5.0  # spans z = 0.0 .. 1.60
    body_m = bpy.data.meshes.new(name + "_Body")
    bm.to_mesh(body_m)
    bm.free()
    body_obj = bpy.data.objects.new(name + "_Body", body_m)
    scene.collection.objects.link(body_obj)
    for b in arm_data.bones:
        vg = body_obj.vertex_groups.new(name=b.name)
        vg.add([0], 1.0, "REPLACE")
    mod_b = body_obj.modifiers.new("Armature", "ARMATURE")
    mod_b.object = arm_obj

    # Mesh 2: Separate Jacket (multi-mesh character with torso groups only — NO finger groups!)
    bm2 = bmesh.new()
    bmesh.ops.create_cube(bm2, size=0.36)
    for v in bm2.verts:
        v.co.z += 1.20
    jacket_m = bpy.data.meshes.new(name + "_Jacket")
    bm2.to_mesh(jacket_m)
    bm2.free()
    jacket_obj = bpy.data.objects.new(name + "_Jacket", jacket_m)
    scene.collection.objects.link(jacket_obj)
    for bname in ("Hips", "Spine", "Chest"):
        vg = jacket_obj.vertex_groups.new(name=bname)
        vg.add([0], 1.0, "REPLACE")
    mod_j = jacket_obj.modifiers.new("Armature", "ARMATURE")
    mod_j.object = arm_obj

    bpy.context.view_layer.update()
    return arm_obj, body_obj, jacket_obj


def _make_prop(scene, kind, name, loc, scale=0.08):
    bm = bmesh.new()
    if kind == "MONKEY":
        bmesh.ops.create_monkey(bm)
    elif kind == "TORUS":
        # Procedural torus ring
        major, minor, n_maj, n_min = 1.0, 0.35, 20, 12
        rings = []
        for i in range(n_maj):
            u = 2.0 * math.pi * i / n_maj
            ring = []
            for j in range(n_min):
                v = 2.0 * math.pi * j / n_min
                r = major + minor * math.cos(v)
                ring.append(bm.verts.new((r * math.cos(u), r * math.sin(u), minor * math.sin(v))))
            rings.append(ring)
        for i in range(n_maj):
            r0, r1 = rings[i], rings[(i + 1) % n_maj]
            for j in range(n_min):
                j1 = (j + 1) % n_min
                bm.faces.new((r0[j], r1[j], r1[j1], r0[j1]))
    elif kind == "CONE":
        bmesh.ops.create_cone(bm, cap_ends=True, cap_tris=False, segments=20, radius1=1.0, radius2=0.05, depth=1.6)
    elif kind == "SPHERE":
        bmesh.ops.create_uvsphere(bm, u_segments=16, v_segments=12, radius=1.0)
    else:
        bmesh.ops.create_cube(bm, size=1.6)
    bmesh.ops.scale(bm, vec=(scale, scale, scale), verts=bm.verts)
    bm.normal_update()
    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new(name)
    bm.to_mesh(mesh)
    bm.free()
    obj = bpy.data.objects.new(name, mesh)
    scene.collection.objects.link(obj)
    obj.location = Vector(loc)
    return obj


def main():
    scene = reset_scene()
    vl = bpy.context.view_layer
    arm, body, _jacket = _build_full_hand_humanoid(scene)

    # 1. Multi-mesh hand skin discovery (must choose Body with hand/finger groups over Jacket)
    chosen = hand_feel.find_hand_skinned_mesh(scene, arm, side="RIGHT")
    check("multi_mesh_hand_discovery", chosen == body, chosen.name if chosen else None)

    # 2. Five benchmark contour surfaces lined up in front of the right hand (-X side, -Y front)
    props = [
        _make_prop(scene, "MONKEY", "Prop_Suzanne", (-0.24, -0.46, 0.94), scale=0.075),
        _make_prop(scene, "TORUS", "Prop_Torus", (-0.06, -0.46, 0.94), scale=0.065),
        _make_prop(scene, "CONE", "Prop_Cone", (0.12, -0.46, 0.94), scale=0.065),
        _make_prop(scene, "SPHERE", "Prop_Sphere", (0.28, -0.46, 0.94), scale=0.07),
        _make_prop(scene, "CUBE", "Prop_Cube", (-0.40, -0.46, 0.94), scale=0.06),
    ]
    vl.update()

    # Auto-sense & drape over ALL 5 props (Suzanne, Torus, Cone, Sphere, Cube)
    res_suz = hand_feel.solve_tactile_hand_step(
        scene, vl, arm, side="RIGHT", mode="SURFACE_DRAPE", auto_sense_radius_m=0.25, clearance_mm=1.5,
    )
    check(
        "tactile_auto_sense_suzanne",
        "Prop_Suzanne" in res_suz["sensed_surfaces"] and res_suz["phalanx_contacts"] >= 3 and res_suz["bones_posed"] >= 10,
        res_suz,
    )

    # Test spread_to_fit=True vs spread_to_fit=False lateral finger abduction on a wide prop
    pcore.restore_pose_snapshot(arm, pcore.capture_pose_snapshot(arm))
    snap_pre_abduct = pcore.capture_pose_snapshot(arm)
    res_no_spread = hand_feel.solve_tactile_hand_step(
        scene, vl, arm, side="RIGHT", mode="SURFACE_DRAPE",
        explicit_props=[props[0]], clearance_mm=1.5, spread_to_fit=False,
    )
    idx_q_no = arm.pose.bones["Index1.R"].rotation_quaternion.copy()
    pcore.restore_pose_snapshot(arm, snap_pre_abduct)
    vl.update()
    res_spread = hand_feel.solve_tactile_hand_step(
        scene, vl, arm, side="RIGHT", mode="SURFACE_DRAPE",
        explicit_props=[props[0]], clearance_mm=1.5, spread_to_fit=True,
    )
    idx_q_yes = arm.pose.bones["Index1.R"].rotation_quaternion.copy()
    check(
        "tactile_spread_to_fit_abduction",
        res_no_spread.get("abduction_applied", 0) == 0
        and res_spread.get("abduction_applied", 0) >= 2
        and idx_q_no.rotation_difference(idx_q_yes).angle > math.radians(1.0),
        {"no": res_no_spread.get("abduction_applied"), "yes": res_spread.get("abduction_applied"),
         "angle_deg": round(math.degrees(idx_q_no.rotation_difference(idx_q_yes).angle), 2)},
    )

    # 2b. Regression: rotated-wrist lateral finger abduction stays strictly inside the posed palm plane
    snap_rot_abd = pcore.capture_pose_snapshot(arm)
    hand_pb = arm.pose.bones["Hand.R"]
    hand_pb.rotation_quaternion = Euler((0.0, math.radians(90.0), math.radians(90.0)), "XYZ").to_quaternion()
    for fn in ("Index", "Middle", "Ring", "Pinky"):
        for seg_i in (1, 2, 3):
            fpb = arm.pose.bones[f"{fn}{seg_i}.R"]
            fpb.rotation_mode = "QUATERNION"
            fpb.rotation_quaternion = (1.0, 0.0, 0.0, 0.0)
    vl.update()
    mw_a = arm.matrix_world
    idx_pb = arm.pose.bones["Index1.R"]
    pnk_pb = arm.pose.bones["Pinky1.R"]
    idx_dir_pre = ((mw_a @ idx_pb.tail) - (mw_a @ idx_pb.head)).normalized()
    pnk_dir_pre = ((mw_a @ pnk_pb.tail) - (mw_a @ pnk_pb.head)).normalized()
    across_rot = ((mw_a @ pnk_pb.head) - (mw_a @ idx_pb.head)).normalized()
    palm_n_idx = idx_dir_pre.cross(across_rot).normalized()
    palm_n_pnk = pnk_dir_pre.cross(across_rot).normalized()
    sep_pre = ((mw_a @ pnk_pb.tail) - (mw_a @ idx_pb.tail)).dot(across_rot)
    palm_center_w = 0.5 * ((mw_a @ idx_pb.head) + (mw_a @ pnk_pb.head))
    wide_bmin = palm_center_w - Vector((0.20, 0.20, 0.20))
    wide_bmax = palm_center_w + Vector((0.20, 0.20, 0.20))
    digits_r = {
        "index": ["Index1.R", "Index2.R", "Index3.R"],
        "middle": ["Middle1.R", "Middle2.R", "Middle3.R"],
        "ring": ["Ring1.R", "Ring2.R", "Ring3.R"],
        "little": ["Pinky1.R", "Pinky2.R", "Pinky3.R"],
    }
    abd_rot_cnt = phelpers.apply_lateral_finger_abduction(arm, digits_r, [("WideProp", None, wide_bmin, wide_bmax)], vl)
    idx_dir_post = ((mw_a @ idx_pb.tail) - (mw_a @ idx_pb.head)).normalized()
    pnk_dir_post = ((mw_a @ pnk_pb.tail) - (mw_a @ pnk_pb.head)).normalized()
    sep_post = ((mw_a @ pnk_pb.tail) - (mw_a @ idx_pb.tail)).dot(across_rot)
    idx_oop = abs(idx_dir_post.dot(palm_n_idx))
    pnk_oop = abs(pnk_dir_post.dot(palm_n_pnk))
    idx_lat = (idx_dir_post - idx_dir_pre).dot(across_rot)
    pnk_lat = (pnk_dir_post - pnk_dir_pre).dot(across_rot)
    check(
        "tactile_rotated_wrist_abduction_in_palm_plane",
        abd_rot_cnt >= 2 and idx_oop < 0.02 and pnk_oop < 0.02
        and sep_post > sep_pre + 0.003 and idx_lat < -0.05 and pnk_lat > 0.05,
        {"applied": abd_rot_cnt, "idx_oop": round(idx_oop, 4), "pnk_oop": round(pnk_oop, 4),
         "sep_delta_mm": round((sep_post - sep_pre) * 1000.0, 2),
         "idx_lat": round(idx_lat, 4), "pnk_lat": round(pnk_lat, 4)},
    )
    pcore.restore_pose_snapshot(arm, snap_rot_abd)
    vl.update()

    # Move wrist over Torus -> Cone -> Sphere -> Cube so ALL 5 props are empirically verified!
    res_torus = hand_feel.solve_tactile_hand_step(
        scene, vl, arm, side="RIGHT", mode="POWER_GRASP",
        target_wrist_world=(-0.06, -0.38, 1.02), auto_sense_radius_m=0.25,
    )
    check("tactile_reach_and_grasp_torus", "Prop_Torus" in res_torus["sensed_surfaces"] and res_torus["phalanx_contacts"] >= 2, res_torus)

    res_cone = hand_feel.solve_tactile_hand_step(
        scene, vl, arm, side="RIGHT", mode="SURFACE_DRAPE",
        target_wrist_world=(0.12, -0.38, 1.02), auto_sense_radius_m=0.25,
    )
    check("tactile_auto_sense_cone", "Prop_Cone" in res_cone["sensed_surfaces"] and res_cone["bones_posed"] >= 10, res_cone)

    res_sphere = hand_feel.solve_tactile_hand_step(
        scene, vl, arm, side="LEFT", mode="POWER_GRASP",
        target_wrist_world=(0.28, -0.38, 1.02), auto_sense_radius_m=0.25,
    )
    check("tactile_auto_sense_sphere", "Prop_Sphere" in res_sphere["sensed_surfaces"] and res_sphere["phalanx_contacts"] >= 2, res_sphere)

    res_cube = hand_feel.solve_tactile_hand_step(
        scene, vl, arm, side="RIGHT", mode="SURFACE_DRAPE",
        target_wrist_world=(-0.40, -0.38, 1.02), auto_sense_radius_m=0.25,
    )
    check("tactile_auto_sense_cube", "Prop_Cube" in res_cube["sensed_surfaces"] and res_cube["bones_posed"] >= 10, res_cube)

    res_pinch = hand_feel.solve_tactile_hand_step(scene, vl, arm, side="RIGHT", mode="PINCH_GRASP", auto_sense_radius_m=0.25)
    check("tactile_pinch_mode", res_pinch["mode"] == "PINCH_GRASP" and res_pinch["bones_posed"] > 0, res_pinch)

    res_res = hand_feel.solve_tactile_hand_step(scene, vl, arm, side="RIGHT", mode="RESOLVE", auto_sense_radius_m=0.25)
    check("tactile_resolve_mode", res_res["mode"] == "RESOLVE", res_res)

    res_rel = hand_feel.solve_tactile_hand_step(scene, vl, arm, side="RIGHT", mode="RELEASE")
    check("tactile_release_mode", res_rel["phalanx_contacts"] == 0 and res_rel["bones_posed"] > 0, res_rel)

    # 3. Full-Body Puppet Posing: Fit Ground, Torso Avoidance, Look-At, Freeze, Lock, ROTATION target, Handle IK
    g_res = pcore.fit_ground_plane(scene, vl, arm)
    check("puppet_fit_ground", abs(g_res["ground_height"] - 0.0) < 0.02, g_res)

    # Capture pre-solve geometry for LeftFoot (FREEZE), Head gaze (LOOK_AT), and torso capsule clearance
    lfoot_before = (arm.matrix_world @ arm.pose.bones["Foot.L"].head).copy()
    head_pb = arm.pose.bones["Head"]
    aim_tgt = Vector((0.5, -1.5, 1.5))
    head_fwd_before = ((arm.matrix_world @ head_pb.matrix).to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    gaze_before_deg = math.degrees(head_fwd_before.angle((aim_tgt - (arm.matrix_world @ head_pb.head)).normalized()))

    # Ask RightHand to move straight through torso center (0, 0, 1.15) -> torso avoidance must push it clear!
    p_res = pcore.solve_puppet_pose(
        scene, vl, arm,
        constraints=[
            {"role": "RightHand", "kind": "POSITION", "target_xyz": [0.0, 0.0, 1.15]},
            {"role": "Head", "kind": "LOOK_AT", "target_xyz": [0.5, -1.5, 1.5]},
            {"role": "LeftFoot", "kind": "FREEZE"},
            {"role": "LeftHand", "kind": "LOCK"},
        ],
        foot_contact_mode="AUTO",
        floor_collision=True,
        ground_height=0.0,
        avoid_body_collision=True,
    )
    lfoot_drift_mm = ((arm.matrix_world @ arm.pose.bones["Foot.L"].head) - lfoot_before).length * 1000.0
    head_fwd_after = ((arm.matrix_world @ head_pb.matrix).to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    gaze_after_deg = math.degrees(head_fwd_after.angle((aim_tgt - (arm.matrix_world @ head_pb.head)).normalized()))
    rhand_w = arm.matrix_world @ arm.pose.bones["Hand.R"].head
    torso_dist_m = math.hypot(rhand_w.x - (arm.matrix_world @ arm.pose.bones["Hips"].head).x,
                              rhand_w.y - (arm.matrix_world @ arm.pose.bones["Hips"].head).y)
    check(
        "puppet_solve_torso_avoid_lookat_slots",
        p_res["slots_used"] == 4 and p_res["torso_avoidance_pushes"] >= 1 and p_res["look_ats_applied"] == 1
        and lfoot_drift_mm < 25.0 and gaze_after_deg < 2.0 and gaze_after_deg < gaze_before_deg - 10.0
        and torso_dist_m > 0.08,
        {"res": p_res, "lfoot_drift_mm": round(lfoot_drift_mm, 2),
         "gaze_before_deg": round(gaze_before_deg, 2), "gaze_after_deg": round(gaze_after_deg, 2),
         "torso_dist_m": round(torso_dist_m, 4)},
    )

    # Verify ROTATION constraint with explicit target_euler_deg drives bone orientation cleanly
    r_rot = pcore.solve_puppet_pose(
        scene, vl, arm,
        constraints=[{"role": "RightHand", "kind": "ROTATION", "target_euler_deg": [25.0, -15.0, 30.0]}],
        floor_collision=False,
    )
    hand_r_eul = arm.pose.bones["Hand.R"].rotation_quaternion.to_euler("XYZ")
    check(
        "puppet_rotation_target_euler",
        r_rot["rotations_applied"] == 1
        and abs(math.degrees(hand_r_eul.x) - 25.0) < 2.0
        and abs(math.degrees(hand_r_eul.z) - 30.0) < 2.0,
        {"res": r_rot, "eul_deg": [round(math.degrees(c), 2) for c in hand_r_eul]},
    )

    # Verify HANDLE mode isolated 2-bone limb IK moves RightHand without shifting Hips
    roles_m, _, _ = hand_feel.role_map(arm)
    hips_pre_ik = (arm.matrix_world @ arm.pose.bones["Hips"].head).copy()
    hand_pre_ik = (arm.matrix_world @ arm.pose.bones["Hand.R"].head).copy()
    ok_ik = phelpers.solve_local_limb_handle_ik(vl, arm, roles_m, "RightHand", hand_pre_ik + Vector((-0.08, -0.05, 0.08)))
    hips_post_ik = (arm.matrix_world @ arm.pose.bones["Hips"].head).copy()
    hand_post_ik = (arm.matrix_world @ arm.pose.bones["Hand.R"].head).copy()
    check(
        "puppet_handle_mode_local_limb_ik",
        ok_ik and (hips_post_ik - hips_pre_ik).length < 1e-5 and (hand_post_ik - hand_pre_ik).length > 0.02,
        {"hips_shift_mm": round((hips_post_ik - hips_pre_ik).length * 1000.0, 4),
         "hand_move_mm": round((hand_post_ik - hand_pre_ik).length * 1000.0, 2)},
    )

    # World offset moves character cleanly without losing pose
    hips_before = (arm.matrix_world @ arm.pose.bones["Hips"].head).copy()
    pcore.solve_puppet_pose(scene, vl, arm, world_offset=(0.25, 0.0, 0.0), floor_collision=False)
    hips_after = (arm.matrix_world @ arm.pose.bones["Hips"].head).copy()
    check("puppet_world_ring_offset", abs((hips_after.x - hips_before.x) - 0.25) < 0.02, (hips_before.x, hips_after.x))

    # 4. Bilateral Mirror Paste
    arm.pose.bones["UpperArm.L"].rotation_mode = "XYZ"
    arm.pose.bones["UpperArm.R"].rotation_mode = "XYZ"
    arm.pose.bones["UpperArm.L"].rotation_euler = Euler((0.45, 0.15, -0.25), "XYZ")
    arm.pose.bones["UpperArm.R"].rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    vl.update()
    m_res = pcore.paste_mirrored_pose(scene, vl, arm)
    r_after = arm.pose.bones["UpperArm.R"].rotation_euler
    check(
        "puppet_paste_mirrored",
        m_res["mirrored_bones"] >= 20 and abs(r_after.x - 0.45) < 1e-4 and abs(r_after.y + 0.15) < 1e-4,
        (m_res, tuple(r_after)),
    )

    # 5. Plant Feet Between Keys + Blender 5.3 Layered Action Tweening (Breakdown/Overshoot/Push/Relax/Blend)
    arm.pose.bones["UpperArm.L"].rotation_euler = Euler((0.0, 0.0, 0.0), "XYZ")
    arm.pose.bones["UpperArm.L"].keyframe_insert(data_path="rotation_euler", frame=1)
    arm.pose.bones["Hips"].location = Vector((0.0, 0.0, 0.0))
    arm.pose.bones["Hips"].keyframe_insert(data_path="location", frame=1)
    arm.pose.bones["UpperArm.L"].rotation_euler = Euler((1.0, 0.0, 0.0), "XYZ")
    arm.pose.bones["UpperArm.L"].keyframe_insert(data_path="rotation_euler", frame=10)
    arm.pose.bones["Hips"].location = Vector((0.0, -0.05, 0.0))
    arm.pose.bones["Hips"].keyframe_insert(data_path="location", frame=10)

    scene.frame_set(5)
    vl.update()
    tw_bd = pcore.apply_pose_tween(scene, vl, arm, mode="BREAKDOWN", factor=0.5, follow_hips=False, keyframe=False)
    val_bd = float(arm.pose.bones["UpperArm.L"].rotation_euler.x)
    check("puppet_tween_breakdown", tw_bd["bones_tweened"] >= 1 and abs(val_bd - 0.5) < 0.02, (tw_bd, val_bd))

    tw_ov = pcore.apply_pose_tween(scene, vl, arm, mode="BREAKDOWN", factor=1.25, follow_hips=True, keyframe=False)
    val_ov = float(arm.pose.bones["UpperArm.L"].rotation_euler.x)
    check("puppet_tween_overshoot", abs(val_ov - 1.25) < 0.02, (tw_ov, val_ov))

    tw_push = pcore.apply_pose_tween(scene, vl, arm, mode="PUSH", factor=0.75, keyframe=False)
    tw_rel = pcore.apply_pose_tween(scene, vl, arm, mode="RELAX", factor=0.5, keyframe=False)
    tw_nb = pcore.apply_pose_tween(scene, vl, arm, mode="BLEND_NEIGHBOR", factor=0.8, keyframe=True)
    check("puppet_tween_all_modes", tw_push["bones_tweened"] >= 1 and tw_rel["bones_tweened"] >= 1 and tw_nb["keyed_bones"] >= 1)

    pf_res = pcore.plant_feet_between_keys(scene, vl, arm, 1, 5, ground_height=0.08, tolerance_mm=25.0)
    check("puppet_plant_feet_between_keys", pf_res["frames_planted"] >= 1, pf_res)

    # 6. Direct invocation of ALL 3 modal HUD drawers against a real VIEW_3D WINDOW region (B1 regression guard)
    import gpu
    from types import SimpleNamespace
    try:
        gpu.init()
    except Exception:
        pass
    v3d_area = next((a for a in bpy.context.screen.areas if a.type == "VIEW_3D"), None)
    v3d_win = next((r for r in v3d_area.regions if r.type == "WINDOW"), None) if v3d_area is not None else None
    check("real_view3d_window_region_present", v3d_win is not None)
    hud_ctx = SimpleNamespace(region=v3d_win)
    pmodal._draw_puppet_hud(SimpleNamespace(
        _frozen_roles={"LeftFoot"}, _locked_roles=set(), _active_role="RightHand",
        _puppet_mode=True, _foot_mode="AUTO", _live_hand_feel=True, _recording=False,
    ), hud_ctx)
    pmodal._draw_tween_hud(SimpleNamespace(
        mode="BREAKDOWN", _factor=0.5, _overshoot=False, _follow_hips=False,
    ), hud_ctx)
    hmodal._draw_hand_feel_hud(SimpleNamespace(
        side="RIGHT", mode="SURFACE_DRAPE", _surface_count=2, thumb_opposition=True, _recording=False,
    ), hud_ctx)
    check("all_three_modal_huds_draw_without_error", True)

    # 6b. Regression: WorldRing freeze/lock guard & Shift+Drag recording keyframes before frame advance
    snap_wr = pcore.capture_pose_snapshot(arm)
    orig_wr_act = arm.animation_data.action if arm.animation_data is not None else None
    orig_wr_slot = getattr(arm.animation_data, "action_slot", None) if arm.animation_data is not None else None
    scene.frame_set(15)
    if arm.animation_data is not None:
        arm.animation_data.action = None
    vl.update()
    import qa_operator
    wr_op = qa_operator.stand_in(
        pmodal.ANGELO_OT_puppet_pose_modal,
        _armature=arm, _roles=roles_m, _initial_pose=snap_wr, _base_pose=snap_wr,
        _active_role=pmodal.WORLD_RING_ROLE, _dragging=True, _puppet_mode=True,
        _foot_mode="AUTO", _ground_z=0.0, _frozen_roles=set(), _locked_roles=set(),
        _look_at_active=False, _live_hand_feel=False, _recording=True,
        _ring_last_world=None, _ring_last_x=100.0, avoid_body_collision=True,
        _cleanup=lambda _ctx: None,
    )
    wr_ctx = SimpleNamespace(
        scene=scene, view_layer=vl, window_manager=bpy.context.window_manager,
        area=None, region=v3d_win, region_data=object(),
    )
    ev_f = SimpleNamespace(type="F", value="PRESS", shift=False, ctrl=False, alt=False, oskey=False, mouse_region_x=100, mouse_region_y=100)
    ev_sf = SimpleNamespace(type="F", value="PRESS", shift=True, ctrl=False, alt=False, oskey=False, mouse_region_x=100, mouse_region_y=100)
    ev_twist = SimpleNamespace(type="MOUSEMOVE", value="NOTHING", shift=True, ctrl=False, alt=False, oskey=False, mouse_region_x=140, mouse_region_y=100)
    hips_q_pre_wr = arm.pose.bones["Hips"].rotation_quaternion.copy()
    pmodal.ANGELO_OT_puppet_pose_modal.modal(wr_op, wr_ctx, ev_f)
    pmodal.ANGELO_OT_puppet_pose_modal.modal(wr_op, wr_ctx, ev_sf)
    pmodal.ANGELO_OT_puppet_pose_modal.modal(wr_op, wr_ctx, ev_twist)
    hips_q_post_wr = arm.pose.bones["Hips"].rotation_quaternion.copy()
    wr_act = arm.animation_data.action if arm.animation_data is not None else None
    wr_keyed_f15 = False
    if wr_act is not None:
        from angelo_agent.action_object import _fcurves
        for fc in _fcurves(wr_act):
            if fc.data_path.startswith('pose.bones["Hips"].rotation'):
                if any(abs(kp.co.x - 15.0) < 1e-3 for kp in fc.keyframe_points):
                    wr_keyed_f15 = True
                    break
    check(
        "puppet_world_ring_freeze_guard_and_shift_drag_record",
        pmodal.WORLD_RING_ROLE not in wr_op._frozen_roles
        and pmodal.WORLD_RING_ROLE not in wr_op._locked_roles
        and scene.frame_current == 16
        and wr_keyed_f15 is True
        and hips_q_pre_wr.rotation_difference(hips_q_post_wr).angle > math.radians(5.0),
        {"frozen": list(wr_op._frozen_roles), "locked": list(wr_op._locked_roles),
         "frame": scene.frame_current, "keyed_f15": wr_keyed_f15,
         "twist_deg": round(math.degrees(hips_q_pre_wr.rotation_difference(hips_q_post_wr).angle), 2)},
    )
    if arm.animation_data is not None:
        arm.animation_data.action = orig_wr_act
        if orig_wr_slot is not None and hasattr(arm.animation_data, "action_slot"):
            arm.animation_data.action_slot = orig_wr_slot
    if wr_act is not None and wr_act is not orig_wr_act:
        bpy.data.actions.remove(wr_act)
    scene.frame_set(5)
    pcore.restore_pose_snapshot(arm, snap_wr)
    vl.update()

    # Verify AnimatorPackCard modal launcher fails cleanly when Blender cancels modal invocation
    # (e.g. tween_slider invoked on an armature with no Action, or outside VIEW_3D).
    no_act_arm_data = bpy.data.armatures.new("NoActRig")
    no_act_arm = bpy.data.objects.new("NoActRig", no_act_arm_data)
    scene.collection.objects.link(no_act_arm)
    vl.objects.active = no_act_arm
    no_act_arm.select_set(True)
    vl.update()
    anim_src = anim_ui._AnimatorSource()
    ok_cancel, kind_cancel, _msg_cancel, _body_cancel = anim_src.apply("tween_slider", None, {})
    check("animator_card_modal_cancel_returns_error", (ok_cancel is False) and (kind_cancel == "error"),
          (ok_cancel, kind_cancel))
    bpy.data.objects.remove(no_act_arm, do_unlink=True)
    bpy.data.armatures.remove(no_act_arm_data, do_unlink=True)
    vl.objects.active = arm
    arm.select_set(True)
    vl.update()

    # 7. Staged angelo_scene_program PREVIEW -> APPLY -> Undo for both verbs WITH keyframe=True (B10 zero-leak)
    def _pose_channels_snapshot(arm_obj):
        return {
            pb.name: (
                tuple(round(c, 5) for c in pb.location),
                tuple(round(c, 5) for c in pb.rotation_quaternion),
                tuple(round(c, 5) for c in pb.rotation_euler),
                tuple(round(c, 5) for c in pb.scale),
            )
            for pb in arm_obj.pose.bones
        }

    bpy.ops.ed.undo_push(message="Before tactile puppet staged test")
    window = bpy.context.window
    for tag, clear_action, verb, use_prop, base_params in (
        ("hand_feel_keyed_new_act", True, "tactile_hand_feel", True,
         {"side": "RIGHT", "mode": "SURFACE_DRAPE", "auto_sense_radius_m": 0.35, "keyframe": True}),
        ("hand_feel_keyed_existing_act", False, "tactile_hand_feel", True,
         {"side": "RIGHT", "mode": "POWER_GRASP", "auto_sense_radius_m": 0.35, "keyframe": True}),
        ("puppet_pose_keyed_new_act", True, "puppet_body_pose", False,
         {"operation": "PASTE_MIRRORED", "keyframe": True}),
        ("puppet_pose_keyed_existing_act", False, "puppet_body_pose", False,
         {"operation": "PASTE_MIRRORED", "keyframe": True}),
    ):
        live_arm = bpy.data.objects["PuppetHero_Rig"]
        if clear_action and live_arm.animation_data is not None:
            live_arm.animation_data.action = None
            bpy.context.view_layer.update()
        scene_queries.invalidate()
        a_h = scene_queries.object_handle(live_arm)
        a_rev = scene_queries.object_revision(window, live_arm)
        wset = [{"handle": a_h, "revision": a_rev}]
        rset = []
        params = dict(base_params)
        if use_prop:
            suz_obj = bpy.data.objects["Prop_Suzanne"]
            s_h = scene_queries.object_handle(suz_obj)
            s_rev = scene_queries.object_revision(window, suz_obj)
            rset = [{"handle": s_h, "revision": s_rev}]
            params["props"] = [s_h]
        actions_before = {a.name for a in bpy.data.actions}
        live_act_before = live_arm.animation_data.action if live_arm.animation_data else None
        before_snap = _pose_channels_snapshot(live_arm)
        prev = _run_program(window, {
            "mode": "PREVIEW",
            "write_set": wset,
            "read_set": rset,
            "operations": [{"kind": verb, "target": a_h, "parameters": params}],
        })
        actions_after_prev = {a.name for a in bpy.data.actions}
        after_prev_snap = _pose_channels_snapshot(live_arm)
        live_act_after_prev = live_arm.animation_data.action if live_arm.animation_data else None
        check(
            f"staged_preview_{tag}",
            prev.get("status") in {"preview", "preview_ready"}
            and after_prev_snap == before_snap
            and actions_after_prev == actions_before
            and live_act_after_prev == live_act_before,
            {"status": prev.get("status"), "leaked_actions": sorted(actions_after_prev - actions_before)},
        )
        app = _run_program(window, {
            "mode": "APPLY",
            "write_set": wset,
            "read_set": rset,
            "operations": [{"kind": verb, "target": a_h, "parameters": params}],
        })
        live_arm_post = bpy.data.objects["PuppetHero_Rig"]
        has_action = live_arm_post.animation_data is not None and live_arm_post.animation_data.action is not None
        check(f"staged_apply_{tag}", app.get("status") == "committed" and has_action, app)
        with bpy.context.temp_override(window=window):
            if bpy.ops.ed.undo.poll():
                bpy.ops.ed.undo()
        bpy.context.view_layer.update()
        window = bpy.context.window
        live_arm_undo = bpy.data.objects["PuppetHero_Rig"]
        check(f"staged_undo_{tag}", _pose_channels_snapshot(live_arm_undo) == before_snap)

    state["success"] = all(state["checks"].values())
    REPORT.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
    print("ANGELO_TACTILE_PUPPET_POSE_TEST_OK")


if __name__ == "__main__":
    try:
        main()
    except Exception:
        state["traceback"] = traceback.format_exc()
        REPORT.write_text(json.dumps(state, indent=2, default=str), encoding="utf-8")
        raise
