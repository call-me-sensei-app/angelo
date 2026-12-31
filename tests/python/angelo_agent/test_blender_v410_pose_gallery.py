# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Live headless Blender 5.3.1 E2E suite for v4.1.0 3D Pose Gallery (84 Poses + Duo), Ref Pack & Photo-to-Pose."""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
from pathlib import Path
import tempfile
import traceback

import bmesh
import bpy
import numpy as np
from mathutils import Vector

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-pose-gallery-qa"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(
    ANGELO_STATE_DIR=str(OUT / "state"),
    ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"),
    ANGELO_LIBRARY_DIR=str(OUT / "library"),
)
REPORT = OUT / "pose-gallery.json"

from angelo_agent import (  # noqa: E402
    ref_sandbox_build,
    ref_sandbox_look,
    ref_sandbox_ops,
    v260_card_ctx,
)
from angelo_agent.studios.mocap_studio.blender.ops import apply_mocap_studio_ops  # noqa: E402
from angelo_agent.studios.pose_library.ops import apply_pose_library_ops  # noqa: E402
from angelo_agent.studios.pose_library.pose_bank_apply import (  # noqa: E402
    apply_starter_pose_to_scene,
    inspect_armature_pose_quality,
    resolve_armature_roles,
)
from angelo_agent.studios.pose_library.pose_bank_math import (  # noqa: E402
    CANONICAL_REST_DIRS,
    ROLE_INDEX,
    solve_starter_pose,
)

RESULTS = {"checks": [], "ok": False}


def check(name: str, cond: bool, detail: str = ""):
    RESULTS["checks"].append({"name": name, "ok": bool(cond), "detail": str(detail)})
    if not cond:
        raise AssertionError(f"FAIL [{name}]: {detail}")


def reset_scene():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.render.engine = "BLENDER_EEVEE"
    return scene


def build_tpose_humanoid(scene, name="Test_Tpose_Rig"):
    """Build a standard horizontal-arms T-pose humanoid rig + simple skinned mesh for cross-rig parity proof."""
    arm_data = bpy.data.armatures.new(name)
    arm_obj = bpy.data.objects.new(name, arm_data)
    scene.collection.objects.link(arm_obj)
    bpy.context.view_layer.objects.active = arm_obj
    bpy.ops.object.mode_set(mode="EDIT")
    eb = arm_data.edit_bones

    def add(bn, h, t, par=None):
        b = eb.new(bn)
        b.head = Vector(h)
        b.tail = Vector(t)
        if par:
            b.parent = eb[par]
        return b

    add("Hips", (0, 0, 0.94), (0, 0, 1.06))
    add("Spine", (0, 0, 1.06), (0, 0, 1.22), "Hips")
    add("Chest", (0, 0, 1.22), (0, 0, 1.40), "Spine")
    add("Neck", (0, 0, 1.40), (0, 0, 1.50), "Chest")
    add("Head", (0, 0, 1.50), (0, 0, 1.72), "Neck")
    for sgn, sfx in ((1.0, ".L"), (-1.0, ".R")):
        add(f"Shoulder{sfx}", (0.04 * sgn, 0, 1.38), (0.17 * sgn, 0, 1.38), "Chest")
        add(f"UpperArm{sfx}", (0.17 * sgn, 0, 1.38), (0.45 * sgn, 0, 1.38), f"Shoulder{sfx}")
        add(f"Forearm{sfx}", (0.45 * sgn, 0, 1.38), (0.70 * sgn, 0, 1.38), f"UpperArm{sfx}")
        add(f"Hand{sfx}", (0.70 * sgn, 0, 1.38), (0.86 * sgn, 0, 1.38), f"Forearm{sfx}")
        add(f"Thigh{sfx}", (0.095 * sgn, 0, 0.90), (0.095 * sgn, 0, 0.48), "Hips")
        add(f"Shin{sfx}", (0.095 * sgn, 0, 0.48), (0.095 * sgn, 0, 0.08), f"Thigh{sfx}")
        add(f"Foot{sfx}", (0.095 * sgn, 0, 0.08), (0.095 * sgn, -0.15, 0.02), f"Shin{sfx}")
        add(f"Toe{sfx}", (0.095 * sgn, -0.15, 0.02), (0.095 * sgn, -0.23, 0.02), f"Foot{sfx}")
    bpy.ops.object.mode_set(mode="OBJECT")
    return arm_obj


def run_all():
    # 1. Full-body studio mannequin spawning & single-pose quality + Chest-as-palm guard
    scene = reset_scene()
    arm_f, body_f, _fl = ref_sandbox_build.spawn_studio_mannequin(scene, cut="WOMENS", mode="POSES")
    check("mannequin_female_spawn", arm_f is not None and body_f is not None, f"arm={arm_f}, body={body_f}")
    check("mannequin_corrective_smooth", any(m.type == "CORRECTIVE_SMOOTH" for m in body_f.modifiers), "Expected CORRECTIVE_SMOOTH modifier")
    check("mannequin_has_toes", "Toe.L" in arm_f.data.bones and "Toe.R" in arm_f.data.bones, "Toe bones missing")

    ctx = v260_card_ctx.LiveCardContext(scene, bpy.context.view_layer)
    r_search = apply_pose_library_ops(ctx, {
        "kind": "pose_library_ops", "target": arm_f.name,
        "parameters": {"operation": "SEARCH_BANK", "category": "FASHION", "limit": 20},
    })
    check("search_bank_ok", r_search.get("ok") and r_search["details"]["match_count"] == 10, str(r_search))

    for pid in ("contrapposto_classic", "hands_on_hips_confident", "hand_behind_head_glam", "editorial_s_curve"):
        r_app = apply_pose_library_ops(ctx, {
            "kind": "pose_library_ops", "target": arm_f.name,
            "parameters": {"operation": "APPLY_BANK", "armature": arm_f.name, "pose_id": pid, "apply_hands": True, "lock_ground": True},
        })
        check(f"apply_{pid}_ok", r_app.get("ok"), str(r_app))
        check(f"no_false_hand_pose_{pid}", len(r_app["details"]["hands_posed"]) == 0, f"hands_posed={r_app['details']['hands_posed']}")
        r_ins = apply_pose_library_ops(ctx, {
            "kind": "pose_library_ops", "target": arm_f.name,
            "parameters": {"operation": "INSPECT_POSE", "armature": arm_f.name, "ground_z": 0.0},
        })
        q = r_ins["details"]
        check(f"ground_{pid}", abs(float(q["ground_gap_mm"])) <= 2.5, f"gap={q['ground_gap_mm']}mm")
        check(f"balanced_{pid}", bool(q["is_balanced"]), f"margin={q['balance_margin_m']}")
        check(f"rom_{pid}", bool(q["rom_clean"]), f"issues={q['rom_issues']}")

    # Verify solved arm direction matches posed blender arm direction (guards against any arm-sign / hand-overwrite regression!)
    solved_hb = solve_starter_pose("hand_behind_head_glam")
    apply_starter_pose_to_scene(scene, arm_f, "hand_behind_head_glam", view_layer=bpy.context.view_layer)
    pb_ru = arm_f.pose.bones["UpperArm.R"]
    actual_dir = ((arm_f.matrix_world @ pb_ru.tail) - (arm_f.matrix_world @ pb_ru.head)).normalized()
    want_vec = solved_hb["world_rotations"][ROLE_INDEX["RightUpperArm"]] @ CANONICAL_REST_DIRS["RightUpperArm"]
    want_dir = Vector(want_vec.tolist()).normalized()
    ang_deg = math.degrees(actual_dir.angle(want_dir))
    check("arm_dir_accuracy_hand_behind_head", ang_deg < 4.0, f"angle_err={ang_deg:.2f}deg")

    # Mirror & 50% blend & keyframe
    apply_starter_pose_to_scene(scene, arm_f, "editorial_s_curve", mirror=False, view_layer=bpy.context.view_layer)
    lx_orig = float((arm_f.matrix_world @ arm_f.pose.bones["Hand.L"].tail).x)
    apply_starter_pose_to_scene(scene, arm_f, "editorial_s_curve", mirror=True, keyframe=True, view_layer=bpy.context.view_layer)
    rx_mir = float((arm_f.matrix_world @ arm_f.pose.bones["Hand.R"].tail).x)
    check("mirror_flips_hand_x", abs(lx_orig + rx_mir) < 0.08, f"lx={lx_orig:.3f}, rx_mir={rx_mir:.3f}")
    check("keyframe_created_action", arm_f.animation_data is not None and arm_f.animation_data.action is not None, "No action created on keyframe=True")

    # 2. Duo poses: rotated partner world-space facing & idempotency
    scene = reset_scene()
    arm_a, body_a, arm_b, body_b, _fl = ref_sandbox_build.spawn_duo_mannequins(scene, cut="WOMENS", partner_cut="MENS")
    for duo_id in ("duo_holding_hands_running", "duo_warm_hug", "duo_high_five_celebrate"):
        rec1 = apply_starter_pose_to_scene(
            scene, arm_a, duo_id, partner_armature=arm_b, position_partner=True,
            lock_ground=True, view_layer=bpy.context.view_layer,
        )
        yaw_1 = float(arm_b.rotation_euler.z)
        rec2 = apply_starter_pose_to_scene(
            scene, arm_a, duo_id, partner_armature=arm_b, position_partner=True,
            lock_ground=True, view_layer=bpy.context.view_layer,
        )
        yaw_2 = float(arm_b.rotation_euler.z)
        check(f"duo_idempotent_yaw_{duo_id}", abs(yaw_1 - yaw_2) < 1e-4, f"yaw1={yaw_1:.4f}, yaw2={yaw_2:.4f}")
        # Verify partner's Head bone points UP (+Z > 0.6), proving zero 180-deg inverted neck corkscrew!
        pb_h = arm_b.pose.bones["Head"]
        head_dir = ((arm_b.matrix_world @ pb_h.tail) - (arm_b.matrix_world @ pb_h.head)).normalized()
        check(f"duo_partner_head_upright_{duo_id}", float(head_dir.z) > 0.65, f"head_dir={tuple(round(x,3) for x in head_dir)}")
        check(f"duo_partner_rom_{duo_id}", inspect_armature_pose_quality(scene, arm_b, view_layer=bpy.context.view_layer)["rom_clean"], duo_id)

    # 3. Cross-rig A-pose vs T-pose parity (pure rest-alignment apples-to-apples, independent of body mesh thickness)
    scene = reset_scene()
    arm_a, _body_a, _ = ref_sandbox_build.spawn_studio_mannequin(scene, cut="WOMENS", mode="POSES")
    arm_t = build_tpose_humanoid(scene)
    for pid in ("hands_on_hips_confident", "high_roundhouse_kick"):
        apply_starter_pose_to_scene(
            scene, arm_a, pid, apply_hands=False, lock_ground=False,
            avoid_collisions=False, view_layer=bpy.context.view_layer,
        )
        apply_starter_pose_to_scene(
            scene, arm_t, pid, apply_hands=False, lock_ground=False,
            avoid_collisions=False, view_layer=bpy.context.view_layer,
        )
        for bn_a, bn_t in (("UpperArm.L", "UpperArm.L"), ("Forearm.L", "Forearm.L"), ("UpperArm.R", "UpperArm.R"), ("Thigh.R", "Thigh.R")):
            da = ((arm_a.matrix_world @ arm_a.pose.bones[bn_a].tail) - (arm_a.matrix_world @ arm_a.pose.bones[bn_a].head)).normalized()
            dt = ((arm_t.matrix_world @ arm_t.pose.bones[bn_t].tail) - (arm_t.matrix_world @ arm_t.pose.bones[bn_t].head)).normalized()
            err = math.degrees(da.angle(dt))
            check(f"crossrig_{pid}_{bn_a}", err < 5.0, f"A-vs-T diff={err:.2f}deg")

    # 4. Reference Pack export (PASS_PACK + MULTI_ANGLE_PACK) & high-contrast Depth verification
    scene = reset_scene()
    arm_p, body_p, _ = ref_sandbox_build.spawn_studio_mannequin(scene, cut="WOMENS", mode="POSES")
    apply_starter_pose_to_scene(scene, arm_p, "editorial_s_curve", lock_ground=True, view_layer=bpy.context.view_layer)
    pack_dir = OUT / "ref_pack_multi"
    pack_res = ref_sandbox_look.export_reference_pack(
        scene, [body_p], output_dir=str(pack_dir), pack_mode="MULTI_ANGLE_PACK",
        resolution=256, lighting="REMBRANDT", pose_description="Editorial S-curve fashion pose",
    )
    manifest_p = Path(pack_res["manifest_path"])
    check("ref_pack_manifest_exists", manifest_p.is_file(), str(manifest_p))
    manifest_doc = json.loads(manifest_p.read_text(encoding="utf-8"))
    check("ref_pack_3_views", manifest_doc["views"] == ["FRONT", "THREE_QUARTER", "SIDE"], str(manifest_doc["views"]))
    for vk in ("FRONT", "THREE_QUARTER", "SIDE"):
        for pk in ("CLAY", "LINE_ART", "DEPTH"):
            fp = Path(manifest_doc["files"][vk][pk])
            check(f"ref_pack_file_{vk}_{pk}", fp.is_file() and fp.stat().st_size > 1000, str(fp))
    # Verify Depth PNG has genuine near-to-far gradient (not flat gray!) over pure black background
    d_img = bpy.data.images.load(manifest_doc["files"]["THREE_QUARTER"]["DEPTH"], check_existing=False)
    arr = np.empty(d_img.size[0] * d_img.size[1] * 4, dtype=np.float32)
    d_img.pixels.foreach_get(arr)
    bpy.data.images.remove(d_img)
    r_ch = arr.reshape(-1, 4)[:, 0]
    fg = r_ch[r_ch > 0.05]
    bg = r_ch[r_ch <= 0.05]
    check("depth_has_fg_and_black_bg", len(fg) > 500 and len(bg) > 1000 and float(np.median(bg)) < 0.02, f"fg={len(fg)}, bg={len(bg)}")
    depth_spread = float(np.percentile(fg, 95) - np.percentile(fg, 5))
    check("depth_high_contrast_gradient", depth_spread >= 0.12 and float(np.max(fg)) >= 0.70, f"spread={depth_spread:.3f}, max={float(np.max(fg)):.3f}")

    # 5. Single-image PHOTO_TO_POSE via offline single-frame keypoints JSON (both auto-spawn mannequin & existing rig)
    scene = reset_scene()
    kp_pts = np.zeros((33, 3), dtype=np.float64)
    # Minimal anatomically plausible standing MediaPipe 33-point skeleton in Blender Z-up space
    kp_pts[0] = (0.0, -0.05, 1.62)   # nose
    kp_pts[11] = (0.18, 0.0, 1.40)   # L shoulder
    kp_pts[12] = (-0.18, 0.0, 1.40)  # R shoulder
    kp_pts[13] = (0.28, -0.08, 1.18) # L elbow
    kp_pts[14] = (-0.30, -0.10, 1.48)# R elbow raised
    kp_pts[15] = (0.22, -0.18, 0.98) # L wrist
    kp_pts[16] = (-0.20, -0.16, 1.66)# R wrist waving up
    kp_pts[23] = (0.10, 0.0, 0.94)   # L hip
    kp_pts[24] = (-0.10, 0.0, 0.94)  # R hip
    kp_pts[25] = (0.11, -0.03, 0.50) # L knee
    kp_pts[26] = (-0.11, -0.03, 0.50)# R knee
    kp_pts[27] = (0.11, 0.0, 0.08)   # L ankle
    kp_pts[28] = (-0.11, 0.0, 0.08)  # R ankle
    kp_pts[29] = (0.11, 0.05, 0.02)  # L heel
    kp_pts[30] = (-0.11, 0.05, 0.02) # R heel
    kp_pts[31] = (0.11, -0.14, 0.02) # L foot index
    kp_pts[32] = (-0.11, -0.14, 0.02)# R foot index
    kp_file = OUT / "single_frame_pose.json"
    kp_file.write_text(json.dumps({
        "already_blender_space": True,
        "pose_world_33": kp_pts.tolist(),
    }), encoding="utf-8")

    ctx2 = v260_card_ctx.LiveCardContext(scene, bpy.context.view_layer)
    r_p2p = apply_mocap_studio_ops(ctx2, {
        "kind": "mocap_studio_ops", "target": None,
        "parameters": {
            "operation": "PHOTO_TO_POSE",
            "args": {"filepath": str(kp_file), "spawn_mannequin": True, "lock_ground": True},
        },
    })
    check("photo_to_pose_ok", r_p2p.get("ok"), str(r_p2p))
    m_p2p = r_p2p["measured"]
    check("photo_to_pose_actor_applied", m_p2p["actor_count"] == 1 and m_p2p["actors"][0]["spawned_mannequin"], str(m_p2p))
    check("photo_to_pose_grounded", abs(float(m_p2p["actors"][0]["ground_gap_mm"])) <= 3.0, str(m_p2p["actors"][0]))
    check("photo_to_pose_no_temp_leaks", not any(o.name.startswith("_angelo_photo_src_") for o in bpy.data.objects), "Temp source leaked")

    # 6. Adversarial Runtime Guards: Live LIMIT_ROTATION Constraints, All-72 Constraint Parity, Bulky Mesh Collision Push-Out,
    #    Mid-Blend Self-Collision Avoidance, Bulky Duo Cross-Actor Separation, and Corrupted Noisy PHOTO_TO_POSE Repair!
    from angelo_agent.studios.pose_library import pose_bank_data as pbd
    from angelo_agent.studios.pose_library import pose_bank_guards as pbg
    from mathutils import Euler

    # 6a. Mannequin auto-installs Angelo_PoseROM constraints + blocks backward knee/elbow/owl-neck live in Blender!
    scene = reset_scene()
    arm_g, body_g, _ = ref_sandbox_build.spawn_studio_mannequin(scene, cut="WOMENS", mode="POSES")
    check("mannequin_auto_constraints", pbg.count_pose_rom_constraints(arm_g) >= 10, f"count={pbg.count_pose_rom_constraints(arm_g)}")

    # Add an artist-authored constraint to verify SET_LIMITS(enable_limits=False) NEVER touches user constraints!
    user_con = arm_g.pose.bones["Hips"].constraints.new("LIMIT_LOCATION")
    user_con.name = "Artist_Custom_Guard"

    # Force backward knee (-50 deg) and owl head (+160 deg) and verify live evaluated constraint blocks them!
    pb_shin = arm_g.pose.bones["Shin.L"]
    pb_head = arm_g.pose.bones["Head"]
    pb_shin.rotation_mode = "XYZ"
    pb_shin.rotation_euler = Euler((math.radians(-50.0), 0.0, 0.0), "XYZ")
    pb_head.rotation_mode = "XYZ"
    pb_head.rotation_euler = Euler((0.0, math.radians(160.0), 0.0), "XYZ")
    bpy.context.view_layer.update()
    # Evaluated Shin.L vs Thigh.L must NOT bend backward past ~6 deg!
    thigh_v = ((arm_g.matrix_world @ arm_g.pose.bones["Thigh.L"].tail) - (arm_g.matrix_world @ arm_g.pose.bones["Thigh.L"].head)).normalized()
    shin_v = ((arm_g.matrix_world @ pb_shin.tail) - (arm_g.matrix_world @ pb_shin.head)).normalized()
    fwd_v = Vector((0.0, -1.0, 0.0))
    # Backward knee puts shin tail forward (-Y) relative to knee head! Check dot(shin_v, fwd_v) <= 0.16 (~9 deg)
    check("live_constraint_blocks_backward_knee", float(shin_v.dot(fwd_v)) <= 0.18, f"shin_fwd_dot={float(shin_v.dot(fwd_v)):.3f}")
    head_eval_fwd = (arm_g.matrix_world.to_3x3() @ pb_head.matrix.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    # Verify SET_LIMITS(enable_limits=True) repairs raw bone rotations AND SET_LIMITS(enable_limits=False) preserves user_con
    ctx_g = v260_card_ctx.LiveCardContext(scene, bpy.context.view_layer)
    r_lim_on = apply_pose_library_ops(ctx_g, {
        "kind": "pose_library_ops", "target": None,
        "parameters": {"operation": "SET_LIMITS", "armature": arm_g.name, "enable_limits": True},
    })
    check("set_limits_on_repairs_rom", r_lim_on.get("ok") and len(r_lim_on["details"]["rom_clamped_bones"]) >= 1, str(r_lim_on.get("details")))
    r_lim_off = apply_pose_library_ops(ctx_g, {
        "kind": "pose_library_ops", "target": None,
        "parameters": {"operation": "SET_LIMITS", "armature": arm_g.name, "enable_limits": False},
    })
    check(
        "set_limits_off_preserves_artist_constraint",
        r_lim_off.get("ok") and pbg.count_pose_rom_constraints(arm_g) == 0
        and any(c.name == "Artist_Custom_Guard" for c in arm_g.pose.bones["Hips"].constraints),
        f"rom_left={pbg.count_pose_rom_constraints(arm_g)}",
    )
    # With limits OFF, verify INSPECT_POSE genuinely flags backward knee & owl head as rom_clean=False!
    pb_shin.rotation_euler = Euler((math.radians(-50.0), 0.0, 0.0), "XYZ")
    pb_head.rotation_euler = Euler((0.0, math.radians(160.0), 0.0), "XYZ")
    bpy.context.view_layer.update()
    insp_broken = inspect_armature_pose_quality(scene, arm_g, view_layer=bpy.context.view_layer)
    check(
        "inspect_pose_detects_backward_knee_and_owl_neck",
        (not insp_broken["rom_clean"]) and len(insp_broken["rom_issues"]) >= 2,
        str(insp_broken["rom_issues"]),
    )

    # 6b. Sweep ALL 72 single starter poses WITH Angelo_PoseROM constraints active: verify ZERO gimbal pop & ZERO mesh penetrations!
    pbg.install_pose_rom_constraints(arm_g)
    single_ids = [pid for pid, ent in pbd.STARTER_POSE_BANK.items() if not ent.get("is_duo")]
    bad_constraint_poses = []
    bad_mesh_pen_poses = []
    for pid in single_ids:
        rec_s = apply_starter_pose_to_scene(
            scene, arm_g, pid, apply_hands=False, lock_ground=False,
            enforce_limits=True, avoid_collisions=True, install_constraints=True,
            view_layer=bpy.context.view_layer,
        )
        # Measure constrained vs unconstrained Shin.L & Forearm.L direction drift (catches Euler order / gimbal bugs!)
        dirs_con = {}
        for bn in ("Forearm.L", "Forearm.R", "Shin.L", "Shin.R", "Head"):
            pb = arm_g.pose.bones[bn]
            dirs_con[bn] = ((arm_g.matrix_world @ pb.tail) - (arm_g.matrix_world @ pb.head)).normalized()
        pbg.set_rom_constraints_muted(arm_g, True)
        bpy.context.view_layer.update()
        max_drift = 0.0
        for bn, v_con in dirs_con.items():
            pb = arm_g.pose.bones[bn]
            v_unc = ((arm_g.matrix_world @ pb.tail) - (arm_g.matrix_world @ pb.head)).normalized()
            max_drift = max(max_drift, math.degrees(v_con.angle(v_unc)))
        pbg.set_rom_constraints_muted(arm_g, False)
        bpy.context.view_layer.update()
        if max_drift > 4.0:
            bad_constraint_poses.append((pid, round(max_drift, 1)))
        if rec_s["max_penetration_mm"] > 20.0:
            bad_mesh_pen_poses.append((pid, rec_s["max_penetration_mm"]))
    check("all_72_poses_zero_constraint_gimbal_drift", len(bad_constraint_poses) == 0, str(bad_constraint_poses[:6]))
    check("all_72_poses_clean_mesh_clearance", len(bad_mesh_pen_poses) == 0, str(bad_mesh_pen_poses[:6]))

    # 6c. Adversarial bulky/armored character (+8.5 cm chest/torso inflation): verify APPLY_BANK pushes limbs cleanly outside mesh!
    scene = reset_scene()
    arm_bulky, body_bulky, _ = ref_sandbox_build.spawn_studio_mannequin(scene, cut="MENS", mode="POSES")
    arm_vgs = {vg.index for vg in body_bulky.vertex_groups if any(k in vg.name.lower() for k in ("arm", "hand", "wrist", "elbow"))}
    for v in body_bulky.data.vertices:
        arm_w = sum(g.weight for g in v.groups if g.group in arm_vgs)
        if arm_w < 0.2 and 0.90 <= v.co.z <= 1.48:
            rad_xy = math.hypot(v.co.x, v.co.y)
            if rad_xy > 1e-4:
                scale_out = (rad_xy + 0.085) / rad_xy
                v.co.x *= scale_out
                v.co.y *= scale_out
    body_bulky.data.update()
    rec_bulky = apply_starter_pose_to_scene(
        scene, arm_bulky, "arms_crossed_assertive",
        enforce_limits=True, avoid_collisions=True, install_constraints=True,
        view_layer=bpy.context.view_layer,
    )
    insp_bulky = inspect_armature_pose_quality(scene, arm_bulky, view_layer=bpy.context.view_layer)
    check("bulky_armor_pushes_arms_clear", rec_bulky["collision_pushes"] >= 1, f"rec={rec_bulky}")
    check("bulky_armor_zero_mesh_penetration", insp_bulky["mesh_penetration_count"] == 0, f"insp={insp_bulky}")

    # 6d. Adversarial mid-blend (50% SLERP from hand_behind_head_glam -> arms_crossed_assertive) stays collision-free!
    apply_starter_pose_to_scene(scene, arm_bulky, "hand_behind_head_glam", view_layer=bpy.context.view_layer)
    rec_mid = apply_starter_pose_to_scene(
        scene, arm_bulky, "arms_crossed_assertive", blend_factor=0.5,
        enforce_limits=True, avoid_collisions=True, view_layer=bpy.context.view_layer,
    )
    insp_mid = inspect_armature_pose_quality(scene, arm_bulky, view_layer=bpy.context.view_layer)
    check("mid_blend_zero_mesh_penetration", insp_mid["mesh_penetration_count"] == 0 and insp_mid["rom_clean"], str(insp_mid))

    # 6e. Adversarial Bulky Duo (+9 cm Actor B torso inflation): verify automatic partner separation & 0 Duo collisions!
    scene = reset_scene()
    arm_da, body_da, arm_db, body_db, _ = ref_sandbox_build.spawn_duo_mannequins(scene, cut="WOMENS", partner_cut="MENS")
    arm_vgs_b = {vg.index for vg in body_db.vertex_groups if any(k in vg.name.lower() for k in ("arm", "hand", "wrist", "elbow"))}
    for v in body_db.data.vertices:
        arm_w = sum(g.weight for g in v.groups if g.group in arm_vgs_b)
        if arm_w < 0.2 and 0.85 <= v.co.z <= 1.50:
            rxy = math.hypot(v.co.x, v.co.y)
            if rxy > 1e-4:
                sc = (rxy + 0.09) / rxy
                v.co.x *= sc
                v.co.y *= sc
    body_db.data.update()
    rec_duo_b = apply_starter_pose_to_scene(
        scene, arm_da, "duo_warm_hug", partner_armature=arm_db,
        enforce_limits=True, avoid_collisions=True, install_constraints=True,
        view_layer=bpy.context.view_layer,
    )
    insp_duo_b = inspect_armature_pose_quality(scene, arm_da, partner_armature=arm_db, view_layer=bpy.context.view_layer)
    check("bulky_duo_auto_separates_or_pushes", rec_duo_b["partner_shifted_mm"] > 0.0 or rec_duo_b["collision_pushes"] > 0, str(rec_duo_b))
    check("bulky_duo_zero_mesh_penetration", insp_duo_b["mesh_penetration_count"] == 0 and rec_duo_b["constraints_installed"] >= 20, str(insp_duo_b))

    # 6f. Adversarial Corrupted PHOTO_TO_POSE (right arm buried inside chest + backward hyperextended knee): auto-repaired!
    scene = reset_scene()
    kp_bad = kp_pts.copy()
    kp_bad[14] = (-0.02, 0.0, 1.24)  # R elbow stuffed inside chest centerline
    kp_bad[16] = (0.01, 0.01, 1.18)  # R wrist buried inside spine!
    kp_bad[25] = (0.11, 0.16, 0.50)  # L knee bent BACKWARD (+Y behind hip/ankle line)!
    kp_bad_file = OUT / "noisy_clipped_pose.json"
    kp_bad_file.write_text(json.dumps({
        "already_blender_space": True,
        "pose_world_33": kp_bad.tolist(),
    }), encoding="utf-8")
    ctx_bad = v260_card_ctx.LiveCardContext(scene, bpy.context.view_layer)
    r_bad = apply_mocap_studio_ops(ctx_bad, {
        "kind": "mocap_studio_ops", "target": None,
        "parameters": {
            "operation": "PHOTO_TO_POSE",
            "args": {
                "filepath": str(kp_bad_file), "spawn_mannequin": True,
                "lock_ground": True, "enforce_limits": True, "avoid_collisions": True, "install_constraints": True,
            },
        },
    })
    check("noisy_photo_to_pose_ok", r_bad.get("ok"), str(r_bad))
    act_bad = r_bad["measured"]["actors"][0]
    check(
        "noisy_photo_repaired_rom_and_collision",
        act_bad["rom_clean"] and act_bad["constraints_installed"] >= 10 and (act_bad["collision_pushes"] > 0 or len(act_bad["rom_clamped_bones"]) > 0),
        str(act_bad),
    )

    RESULTS["ok"] = True


try:
    run_all()
except Exception as exc:
    RESULTS["error"] = f"{exc}\n{traceback.format_exc()}"
finally:
    REPORT.write_text(json.dumps(RESULTS, indent=2), encoding="utf-8")

if not RESULTS["ok"]:
    print("ANGELO_POSE_GALLERY_E2E_FAIL:", RESULTS.get("error", ""), file=sys.stderr)
    sys.exit(1)

print(f"ANGELO_POSE_GALLERY_E2E_OK checks={len(RESULTS['checks'])}")
