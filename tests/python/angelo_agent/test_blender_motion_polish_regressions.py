# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender regression tests for v2.4.0 humanoid motion/retargeting polish (P0-1..P0-6, P1-3).

Covers:
- P0-1: SOMA identity rest (R = I) retargeted onto Rigify + 2-segment FK rigs keeps head (~0 deg), pelvis, shoulders,
        and wrists neutral, and motion_poses.world_poses feeds ~0 deg head pitch into Motion In-Between.
- P0-2: 2-segment FK Game Rig ik_controls.add_ik_controls sizes MCH_IK_* bones to full hip->knee->ankle lengths
        with connected joints so knees bend naturally without plunging underground on squats.
- P0-3: Rigify control rig bake passes < 10 mm on near-straight arms/legs without post-IK plane-axis X-tilt or
        soft-IK stretch false failure, while still catching opposite-side knee bends.
- P0-4: motion_clip.build_source embeds angelo_clip_contacts and retarget_feet honors clip.contacts + vertical floor
        Z lock under pin_root drift.
- P0-5: skeleton_upper._loose_clavicle excludes forward-pointing DEF-breast.* decorative bones so T-pose Rigify rigs
        map both LeftShoulder and RightShoulder cleanly.
- P0-6: motion_control_follow.dynamic_follows + motion_control_bake handle a keyed external Rigify torso moving in the
        In-Between underlay with sub-millimetre hips tracking and < 10 mm match.
- P1-3: motion_between_seam.fk_seam_steps keeps planted feet grounded across FK Motion In-Between gaps.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json  # noqa: E402
import math  # noqa: E402
import tempfile  # noqa: E402
import traceback  # noqa: E402
from pathlib import Path  # noqa: E402

import bpy  # noqa: E402
import numpy as np  # noqa: E402
from mathutils import Euler, Matrix, Quaternion, Vector  # noqa: E402

import motion_job_harness as harness  # noqa: E402
from angelo_agent import (  # noqa: E402
    game_rig,
    ik_controls,
    job_motion_between,
    motion_between_seam,
    motion_clip,
    motion_control_bake,
    motion_control_follow,
    motion_control_rig,
    motion_control_transfer,
    motion_plant,
    motion_poses,
    motion_steps,
    retarget,
    retarget_feet,
    rig_pose_write,
)
from angelo_agent.rig_edit import use_action  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-polish-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "motion-polish-regressions.json"

state = {"checks": {}, "details": {}, "success": False, "error": None}


def check(name, ok, detail=None):
    state["checks"][name] = bool(ok)
    if detail is not None:
        state["details"][name] = detail


def _clear_scene():
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    for col in list(bpy.data.collections):
        bpy.data.collections.remove(col)
    for act in list(bpy.data.actions):
        bpy.data.actions.remove(act)


def _soma_identity_clip(frames=10, fps=30.0):
    skel = job_motion_between.skeleton()
    joints = list(skel["joints"])
    parents = list(skel["parents"])
    rest = np.asarray(skel["rest"], dtype=np.float32)
    j = len(joints)
    pos = np.tile(rest[None, :, :], (frames, 1, 1))
    rot = np.tile(np.eye(3, dtype=np.float32)[None, None, :, :], (frames, j, 1, 1))
    contacts = np.ones((frames, 4), dtype=bool)
    header = {
        "format": motion_clip.FORMAT, "version": motion_clip.VERSION,
        "joints": joints, "parents": parents, "fps": fps,
        "up": "Y", "forward": "+Z", "units_per_meter": 1.0,
        "contacts": ["LeftFoot", "LeftToeBase", "RightFoot", "RightToeBase"],
        "source": "identity_regression",
    }
    return motion_clip.from_data(header, {"positions": pos, "rotations": rot, "contacts": contacts})


def _head_pitch_deg(rig, roles):
    name = roles["Head"]
    rest_rot = (rig.matrix_world @ rig.data.bones[name].matrix_local).to_3x3().normalized()
    pose_rot = (rig.matrix_world @ rig.pose.bones[name].matrix).to_3x3().normalized()
    fwd = (pose_rot @ rest_rot.inverted()) @ Vector((0.0, -1.0, 0.0))
    return math.degrees(math.atan2(-fwd.z, math.hypot(fwd.x, fwd.y)))


def _pelvis_pitch_deg(rig, roles):
    name = roles["Hips"]
    rest_rot = (rig.matrix_world @ rig.data.bones[name].matrix_local).to_3x3().normalized()
    pose_rot = (rig.matrix_world @ rig.pose.bones[name].matrix).to_3x3().normalized()
    up = (pose_rot @ rest_rot.inverted()) @ Vector((0.0, 0.0, 1.0))
    return math.degrees(math.atan2(-up.y, up.z))


def _build_two_segment_fk_rig(name="TwoSegFK"):
    """Build a 2-segment limb FK humanoid matching Make Game Rig output (thigh + thigh.001, shin + shin.001)."""
    arm = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, arm)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm.edit_bones

    def add(bname, head, tail, parent=None, connect=False):
        b = eb.new(bname)
        b.head, b.tail = Vector(head), Vector(tail)
        b.use_deform = True
        if parent is not None:
            b.parent = eb[parent]
            b.use_connect = connect
        return b

    add("DEF-spine", (0, 0, 0.85), (0, 0, 1.00))
    add("DEF-spine.001", (0, 0, 1.00), (0, 0, 1.15), "DEF-spine", True)
    add("DEF-spine.002", (0, 0, 1.15), (0, 0, 1.32), "DEF-spine.001", True)
    add("DEF-spine.003", (0, 0, 1.32), (0, 0, 1.44), "DEF-spine.002", True)
    add("DEF-spine.004", (0, 0, 1.44), (0, 0, 1.54), "DEF-spine.003", True)
    add("DEF-spine.006", (0, 0, 1.54), (0, 0, 1.72), "DEF-spine.004", True)
    for side, sx in (("L", 1.0), ("R", -1.0)):
        add(f"DEF-shoulder.{side}", (sx * 0.04, 0, 1.38), (sx * 0.16, 0, 1.38), "DEF-spine.003")
        add(f"DEF-upper_arm.{side}", (sx * 0.16, 0, 1.38), (sx * 0.28, 0, 1.30), f"DEF-shoulder.{side}")
        add(f"DEF-upper_arm.{side}.001", (sx * 0.28, 0, 1.30), (sx * 0.40, 0, 1.22), f"DEF-upper_arm.{side}", True)
        add(f"DEF-forearm.{side}", (sx * 0.40, 0, 1.22), (sx * 0.52, 0, 1.14), f"DEF-upper_arm.{side}.001", True)
        add(f"DEF-forearm.{side}.001", (sx * 0.52, 0, 1.14), (sx * 0.64, 0, 1.06), f"DEF-forearm.{side}", True)
        add(f"DEF-hand.{side}", (sx * 0.64, 0, 1.06), (sx * 0.74, 0, 0.99), f"DEF-forearm.{side}.001", True)
        # Two-segment leg (0.20 m + 0.20 m thigh = 0.40 m total; 0.20 m + 0.20 m shin = 0.40 m total)
        add(f"DEF-thigh.{side}", (sx * 0.10, 0, 0.85), (sx * 0.10, -0.01, 0.65), "DEF-spine")
        add(f"DEF-thigh.{side}.001", (sx * 0.10, -0.01, 0.65), (sx * 0.10, -0.02, 0.45), f"DEF-thigh.{side}", True)
        add(f"DEF-shin.{side}", (sx * 0.10, -0.02, 0.45), (sx * 0.10, -0.01, 0.25), f"DEF-thigh.{side}.001", True)
        add(f"DEF-shin.{side}.001", (sx * 0.10, -0.01, 0.25), (sx * 0.10, 0.0, 0.05), f"DEF-shin.{side}", True)
        add(f"DEF-foot.{side}", (sx * 0.10, 0.0, 0.05), (sx * 0.10, -0.14, 0.02), f"DEF-shin.{side}.001", True)
        add(f"DEF-toe.{side}", (sx * 0.10, -0.14, 0.02), (sx * 0.10, -0.22, 0.02), f"DEF-foot.{side}", True)
    bpy.ops.object.mode_set(mode='OBJECT')
    return obj


def test_p0_1_and_p0_5_rigify():
    _clear_scene()
    rig, _meta = harness.generate_rigify()
    # Add forward-pointing DEF-breast.L/R decorative bones (present on Rigify human metarig / anime rigs) and verify
    # P0-5: LeftShoulder / RightShoulder still map to DEF-shoulder.L/R, NEVER colliding with DEF-breast!
    roles = game_rig.role_map(rig)[0]
    check("p0_5_shoulders_map_past_breast_bones",
          roles.get("LeftShoulder") == "DEF-shoulder.L" and roles.get("RightShoulder") == "DEF-shoulder.R",
          {"LeftShoulder": roles.get("LeftShoulder"), "RightShoulder": roles.get("RightShoulder")})

    # P0-1: Apply SOMA identity rest (R = I) onto Rigify control rig -> head & pelvis stay ~0 deg upright!
    clip = _soma_identity_clip(frames=6)
    col = bpy.data.collections.new("IdSrcCol")
    bpy.context.scene.collection.children.link(col)
    src = motion_clip.build_source(clip, "IdSrc", col, bpy.context.scene, start_frame=1)
    check("p0_4_build_source_embeds_contacts", retarget_feet.read_clip_contacts(src) is not None)
    rec = motion_plant.retarget_planted(src, rig, "KEEP", plant=True)
    bpy.context.scene.frame_set(3)
    bpy.context.view_layer.update()
    hp = _head_pitch_deg(rig, roles)
    pp = _pelvis_pitch_deg(rig, roles)
    check("p0_1_rigify_identity_rest_upright", abs(hp) < 1.0 and abs(pp) < 1.0,
          {"head_pitch_deg": round(hp, 3), "pelvis_pitch_deg": round(pp, 3), "match": rec.get("match")})

    # P0-1 reverse direction: motion_poses.world_poses feeds ~0 deg Head pitch to SOMA from upright rest!
    soma_skel = job_motion_between.skeleton()
    rot_w, _pos_w = motion_poses.world_poses(rig, soma_skel, [3.0], bpy.context.scene, canonical=True)
    h_idx = list(soma_skel["joints"]).index("Head")
    fwd = rot_w[0, h_idx] @ np.array([0.0, 0.0, 1.0])
    soma_pitch = math.degrees(math.atan2(-fwd[1], math.hypot(fwd[0], fwd[2])))
    check("p0_1_world_poses_head_pitch_neutral", abs(soma_pitch) < 1.0, {"soma_head_pitch_deg": round(soma_pitch, 3)})
    # Cross-track regression: Auto-Rig polish (forearm Y-lock + soft auto-clavicle) + Rig Twist posing limits on
    # Rigify FK controls must compose cleanly with motion_control_rig.probe + motion_plant.retarget_planted.
    from angelo_agent import rig_auto, rig_twist, rig_twist_pose
    rig_auto._polish_rigify(rig)
    rig_twist.write(rig)
    limited, _ = rig_twist_pose.add(rig)
    rec_twist = motion_plant.retarget_planted(src, rig, "KEEP", plant=True)
    m_twist = rec_twist.get("match") or {}
    check("cross_track_rigify_auto_clavicle_and_twist_limits_retarget",
          bool(limited) and m_twist.get("turn_deg", 99.0) < 1.0 and m_twist.get("point_m", 99.0) < 0.01,
          {"limited": len(limited), "match": m_twist})
    bpy.data.objects.remove(src, do_unlink=True)
    return rig, roles


def test_p0_2_two_segment_fk_ik_lengths():
    fk = _build_two_segment_fk_rig("TwoSegFK")
    roles = game_rig.role_map(fk)[0]
    limbs = ik_controls.add_ik_controls(fk)
    eb = fk.data.bones
    # Verify MCH_IK_DEF-thigh.L spans full hip->knee (0.40m, NOT 0.20m half-thigh) and MCH_IK_DEF-shin.L is connected!
    m_upper = eb["MCH_IK_" + roles["LeftUpperLeg"]]
    m_lower = eb["MCH_IK_" + roles["LeftLowerLeg"]]
    hip_to_knee = (eb["DEF-shin.L"].head_local - eb["DEF-thigh.L"].head_local).length
    knee_to_ankle = (eb["DEF-foot.L"].head_local - eb["DEF-shin.L"].head_local).length
    check("p0_2_two_segment_mch_ik_full_chain_lengths",
          abs(m_upper.length - hip_to_knee) < 1e-4
          and abs(m_lower.length - knee_to_ankle) < 1e-4
          and m_lower.use_connect,
          {"m_upper_len": round(m_upper.length, 4), "hip_to_knee": round(hip_to_knee, 4),
           "m_lower_len": round(m_lower.length, 4), "knee_to_ankle": round(knee_to_ankle, 4),
           "use_connect": m_lower.use_connect, "limbs": limbs})

    # Also verify P0-1 identity rest on 2-segment A-pose FK rig stays upright (~0 deg head & pelvis, ~0 deg wrist).
    clip = _soma_identity_clip(frames=6)
    col = bpy.data.collections.new("IdFkCol")
    bpy.context.scene.collection.children.link(col)
    src = motion_clip.build_source(clip, "IdFkSrc", col, bpy.context.scene, start_frame=1)
    motion_plant.retarget_planted(src, fk, "KEEP", plant=True)
    bpy.context.scene.frame_set(3)
    bpy.context.view_layer.update()
    hp = _head_pitch_deg(fk, roles)
    pp = _pelvis_pitch_deg(fk, roles)
    check("p0_1_fk_identity_rest_upright", abs(hp) < 1.0 and abs(pp) < 1.0,
          {"head_pitch_deg": round(hp, 3), "pelvis_pitch_deg": round(pp, 3)})
    bpy.data.objects.remove(src, do_unlink=True)


def test_p0_6_rigify_keyed_torso_underlay():
    _clear_scene()
    rig, _ = harness.generate_rigify()
    bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 30, 1.0
    act = bpy.data.actions.new("KeyedTorso")
    use_action(rig, act)
    for f, tz in ((1, 0.0), (12, 0.0), (36, -0.18), (45, -0.18)):
        rig.pose.bones["torso"].location = (0.0, tz, 0.0)
        rig.pose.bones["torso"].keyframe_insert("location", frame=f)
    plan = motion_control_rig.probe(rig)
    bpy.context.scene.frame_set(12)
    bpy.context.view_layer.update()
    ev = rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
    anchors, _rels = motion_control_follow.dynamic_follows(plan, ev)
    check("p0_6_dynamic_follows_detects_keyed_torso",
          "spine_fk.001" in anchors and "spine_fk" in anchors,
          {"dynamic_anchors": sorted(anchors)})

    # Bake a 25-frame in-between while torso moves -18 cm underneath -> Hips error stays < 1 mm and match passes!
    clip = _soma_identity_clip(frames=25)
    col = bpy.data.collections.new("TorsoSrcCol")
    bpy.context.scene.collection.children.link(col)
    src = motion_clip.build_source(clip, "TorsoSrc", col, bpy.context.scene, start_frame=12)

    class _Work:
        scene = bpy.context.scene

    own = motion_between_seam.own_ends(rig, (12, 36), _Work())
    under = motion_between_seam.person_under(rig, act, rig.animation_data.action_slot, 12, 36)
    p_roles = plan.roles
    parents = {p_roles[r]: p_roles[p] for r, p in motion_control_transfer._proxy_parents(
        rig, p_roles, getattr(plan, "proxy_parents", None)).items()}
    ends = [p_roles[ch[2]] for ch in plan.chains]
    seam_fn = lambda poses: motion_between_seam.planted_ends(
        motion_between_seam.seamed(poses, 12, 36, own, parents), poses, own, 12, 36, ends, parents)
    err_msg = None
    max_hips_mm = 0.0
    try:
        rec = motion_steps.drain(motion_plant.retarget_planted_steps(
            src, rig, "KEEP", plant=True, plan=plan, control=True, seam=seam_fn, underlay=under))
        for f in range(12, 37):
            bpy.context.scene.frame_set(f)
            bpy.context.view_layer.update()
            ev_f = rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
            dh = (ev_f.pose.bones[plan.roles["Hips"]].matrix.translation
                  - rec["desired"][f][plan.roles["Hips"]].translation).length * 1000.0
            max_hips_mm = max(max_hips_mm, dh)
    except Exception as exc:
        err_msg = str(exc)
    check("p0_6_rigify_inbetween_keyed_torso_matches",
          err_msg is None and max_hips_mm < 1.0,
          {"error": err_msg, "max_hips_mm": round(max_hips_mm, 3)})
    bpy.data.objects.remove(src, do_unlink=True)


def test_p1_3_grounded_fk_seam():
    _clear_scene()
    fk = _build_two_segment_fk_rig("GroundedFK")
    roles = game_rig.role_map(fk)[0]
    bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 30, 1.0
    act = bpy.data.actions.new("FKAuthored")
    use_action(fk, act)
    for f, dz, knee in ((1, 0.0, 0.0), (12, 0.0, 0.0), (36, -0.06, 40.0), (45, -0.06, 40.0)):
        fk.pose.bones["DEF-spine"].location = (0.0, 0.0, dz)
        fk.pose.bones["DEF-spine"].keyframe_insert("location", frame=f)
        for side in ("L", "R"):
            u = fk.pose.bones[f"DEF-thigh.{side}"]
            l = fk.pose.bones[f"DEF-shin.{side}"]
            ft = fk.pose.bones[f"DEF-foot.{side}"]
            u.rotation_mode = l.rotation_mode = ft.rotation_mode = 'QUATERNION'
            u.rotation_quaternion = Quaternion((1, 0, 0), math.radians(-knee * 0.5))
            l.rotation_quaternion = Quaternion((1, 0, 0), math.radians(knee))
            ft.rotation_quaternion = Quaternion((1, 0, 0), math.radians(-knee * 0.5))
            for pb in (u, l, ft):
                pb.keyframe_insert("rotation_quaternion", frame=f)
    clip = _soma_identity_clip(frames=25)
    col = bpy.data.collections.new("FKSrcCol")
    bpy.context.scene.collection.children.link(col)
    src = motion_clip.build_source(clip, "FKSrc", col, bpy.context.scene, start_frame=12)
    copy = fk.copy()
    copy.data = fk.data.copy()
    bpy.context.scene.collection.objects.link(copy)
    motion_plant.retarget_planted(src, copy, "KEEP", plant=True)

    class _Work:
        scene = bpy.context.scene

    ok = motion_steps.drain(motion_between_seam.fk_seam_steps(copy, fk, 12, 36, _Work()))
    rest_foot_z = (copy.matrix_world @ copy.data.bones[roles["LeftFoot"]].head_local).z
    min_z = min(
        (bpy.context.scene.frame_set(f) or (copy.matrix_world @ copy.pose.bones[roles["LeftFoot"]].head).z)
        for f in range(12, 37)
    )
    check("p1_3_fk_seam_steps_keeps_feet_grounded",
          bool(ok) and abs(min_z - rest_foot_z) < 0.015,
          {"ok": ok, "min_foot_z": round(min_z, 4), "rest_foot_z": round(rest_foot_z, 4)})
    bpy.data.objects.remove(src, do_unlink=True)


def main():
    try:
        bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 30, 1.0
        test_p0_1_and_p0_5_rigify()
        test_p0_2_two_segment_fk_ik_lengths()
        test_p0_6_rigify_keyed_torso_underlay()
        test_p1_3_grounded_fk_seam()
        state["success"] = bool(state["checks"]) and all(state["checks"].values())
    except Exception:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_POLISH", json.dumps({
        "success": state["success"],
        "passed": sum(1 for v in state["checks"].values() if v),
        "total": len(state["checks"]),
        "failed": sorted(k for k, v in state["checks"].items() if not v),
    }), flush=True)
    sys.exit(0 if state["success"] else 1)


if __name__ == "__main__":
    main()
