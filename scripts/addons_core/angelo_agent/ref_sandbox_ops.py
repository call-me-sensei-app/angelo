# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reference & Fold Sandbox runtime kernels: roll-invariant hand posing, live pose-coupled cloth drape & scene verbs."""

import math
import bpy
from mathutils import Matrix, Quaternion, Vector
import numpy as np

from . import hand_rig as H, rig_pose_write
from .action_context import _readback
from .cloth_refit_poses import _set_pb_local_quat, _world_axis_for_action, muted_pose_constraints
from .cloth_refit_weights import find_body_armature
from .garment_live_drape_controls import (
    advect_cloth_by_bones,
    extract_garment_skin_table,
    ground_body_to_floor,
    load_fold_shape_key,
    load_pin_group_into_session,
    project_cloth_outside_body,
    save_fold_shape_key,
    snapshot_bone_world_mats,
    sync_session_positions_and_pins,
)
from .garment_live_drape_sim import LiveDrapeSession
from .ref_hand_math import resolve_hand_preset_angles
from .ref_sandbox_build import (
    draft_and_drape_sandbox_garment,
    spawn_duo_mannequins,
    spawn_reference_hand,
    spawn_studio_mannequin,
)
from .ref_sandbox_look import (
    apply_study_lighting,
    apply_study_shading,
    export_reference_pack,
    frame_reference_camera,
)
from .ref_sandbox_spec import BODY_POSE_PRESETS, REF_ROLE_PROP, REF_SANDBOX_PROP
from .refusal_codes import RefusalError


def _build_hand_skeleton(arm_obj):
    bones = list(arm_obj.data.bones)
    pose = arm_obj.pose
    index = {b.name: i for i, b in enumerate(bones)}
    parents = [index[b.parent.name] if b.parent else -1 for b in bones]
    rest = [np.array(b.matrix_local, dtype=np.float64) for b in bones]
    tails = [np.array(b.tail_local, dtype=np.float64) for b in bones]
    basis = [np.array(pose.bones[b.name].matrix_basis, dtype=np.float64) for b in bones]
    posed = [np.array(pose.bones[b.name].matrix, dtype=np.float64) for b in bones]
    deform = [b.use_deform for b in bones]
    return H.Skeleton(
        [b.name for b in bones], parents, rest, tails, basis, posed, deform,
        inherit_rotation=[b.use_inherit_rotation for b in bones],
        inherit_scale=[b.inherit_scale for b in bones],
        local_location=[b.use_local_location for b in bones],
        connect=[b.use_connect for b in bones],
        relative_parent=[b.use_relative_parent for b in bones],
    )


def _side_matches(hand_name, skel_wrist_x, hand_side):
    sd = str(hand_side or "BOTH").upper()
    if sd == "BOTH":
        return True
    low = hand_name.lower()
    is_left = (low.endswith((".l", "_l", "-l", "left")) or "left" in low)
    is_right = (low.endswith((".r", "_r", "-r", "right")) or "right" in low)
    if is_left and not is_right:
        return sd == "LEFT"
    if is_right and not is_left:
        return sd == "RIGHT"
    return (skel_wrist_x >= 0.0) if sd == "LEFT" else (skel_wrist_x <= 0.0)


def apply_hand_pose_to_armature(
    arm_obj, *, hand_pose="RELAXED", hand_side="BOTH",
    curl_scale=1.0, spread_scale=1.0, finger_overrides=None,
):
    """Apply a roll-invariant anatomical hand pose (+ optional finger tweaks) onto ANY rigged hand."""
    if arm_obj is None or arm_obj.type != "ARMATURE" or arm_obj.pose is None:
        raise ValueError("Select a rigged hand or character armature first")
    skel = _build_hand_skeleton(arm_obj)
    raw_hands = H.find_hands(skel)
    # Guard against mistaking torso bones (Chest/Spine/Hips) + Neck/Arms for a palm on fingerless body mannequins!
    _torso_tokens = ("chest", "spine", "hips", "pelvis", "torso", "root", "neck", "head")
    _limb_tokens = ("clavicle", "shoulder", "upperarm", "upper_arm", "forearm", "thigh", "shin", "neck", "head")
    hands = []
    for h in raw_hands:
        hl = str(h.name).lower()
        if any(tok in hl for tok in _torso_tokens):
            continue
        digit_names = [
            skel.names[bi].lower()
            for dg in h.digits for bi in dg.joints
            if 0 <= bi < len(skel.names)
        ]
        if any(any(lt in dn for lt in _limb_tokens) for dn in digit_names):
            continue
        hands.append(h)
    if not hands:
        raise ValueError(f"No rigged hands detected on armature {arm_obj.name!r}")
    if arm_obj.get(REF_ROLE_PROP) == "HAND_ARMATURE":
        # Studio reference hands always stand upright (+Z) with palms facing the camera (-Y) in BOTH single and pair modes.
        given = {h.name: np.array([0.0, -1.0, 0.0], dtype=np.float64) for h in hands}
        H.set_palm_normals(hands, given)
    else:
        try:
            H.set_palm_normals(hands)
        except H.HandError:
            given = {h.name: np.array([0.0, -1.0, 0.0], dtype=np.float64) for h in hands}
            H.set_palm_normals(hands, given)
        for h in hands:
            curl = H.curl_direction(h)
            if h.palm_source == "MIDLINE" and curl is not None and abs(float(h.palm_normal @ curl)) < 0.5:
                H.set_palm_normals([h], {h.name: curl})

    target_angles = resolve_hand_preset_angles(
        hand_pose, finger_overrides=finger_overrides, curl_scale=curl_scale, spread_scale=spread_scale,
    )
    posed_hands = []
    bones_written = 0
    for hand in hands:
        if not _side_matches(hand.name, float(hand.wrist[0]), hand_side):
            continue
        frames = H.joint_frames(hand)
        rels = {}
        for digit in hand.digits:
            ang_list = target_angles.get(digit.role)
            if not ang_list:
                continue
            for ji, bidx in enumerate(digit.joints):
                if ji < len(ang_list):
                    fl, sp, tw = ang_list[ji]
                    rels[bidx] = H.joint_rotation(frames[bidx], fl, sp, tw * frames[bidx].sign)
        bases = {}
        H.forward_kinematics(skel, hand.bone, rels, bases)
        for bidx, rot3 in bases.items():
            pb = arm_obj.pose.bones.get(skel.names[bidx])
            if pb is None:
                continue
            q = Matrix(rot3.tolist()).to_quaternion()
            rig_pose_write._set_rotation(pb, q)
            bones_written += 1
        posed_hands.append(hand.name)
    if not posed_hands:
        raise ValueError(f"No {hand_side} hand found on armature {arm_obj.name!r}")
    return {"armature": arm_obj.name, "hand_pose": str(hand_pose).upper(),
            "hands_posed": posed_hands, "bones_written": bones_written}


_ROLE_PATTERNS = {
    "spine": ("spine",),
    "chest": ("chest", "upperchest", "spine.002", "spine2"),
    "clavicle_l": ("clavicle.l", "shoulder.l", "leftshoulder"),
    "clavicle_r": ("clavicle.r", "shoulder.r", "rightshoulder"),
    "upper_arm_l": ("upperarm.l", "upper_arm.l", "leftarm", "leftupperarm"),
    "upper_arm_r": ("upperarm.r", "upper_arm.r", "rightarm", "rightupperarm"),
    "forearm_l": ("forearm.l", "lowerarm.l", "leftforearm", "leftlowerarm"),
    "forearm_r": ("forearm.r", "lowerarm.r", "rightforearm", "rightlowerarm"),
    "thigh_l": ("thigh.l", "upperleg.l", "leftupleg", "leftupperleg"),
    "thigh_r": ("thigh.r", "upperleg.r", "rightupleg", "rightupperleg"),
    "shin_l": ("shin.l", "lowerleg.l", "leftleg", "leftlowerleg"),
    "shin_r": ("shin.r", "lowerleg.r", "rightleg", "rightlowerleg"),
}


def resolve_body_roles(arm_obj):
    """Map canonical pose roles onto ``arm_obj`` bone names (mannequin, Mixamo, Rigify, VRM)."""
    roles = {}
    if arm_obj is None or arm_obj.type != "ARMATURE":
        return roles
    by_low = {b.name.lower().replace(" ", "").replace("mixamorig:", ""): b.name for b in arm_obj.data.bones}
    for role, pats in _ROLE_PATTERNS.items():
        for pat in pats:
            if pat in by_low:
                roles[role] = by_low[pat]
                break
        if role not in roles:
            for low, orig in by_low.items():
                if any(pat in low for pat in pats):
                    roles[role] = orig
                    break
    return roles


def _apply_role_rotations(arm_obj, targets, rotations):
    roles = resolve_body_roles(arm_obj)
    mw = arm_obj.matrix_world
    for role, axis_code, degrees in rotations:
        if abs(float(degrees)) < 1e-4:
            continue
        bname = roles.get(role)
        rest_b = arm_obj.data.bones.get(bname) if bname else None
        if rest_b is None:
            continue
        rest_dir_w = mw.to_3x3() @ (rest_b.tail_local - rest_b.head_local)
        w_axis = _world_axis_for_action(role, axis_code, rest_dir_world=rest_dir_w)
        r_world = (mw @ rest_b.matrix_local).to_3x3().normalized()
        local_axis = (r_world.inverted() @ w_axis).normalized()
        q_step = Quaternion(local_axis, math.radians(float(degrees)))
        base_q = targets.get(bname, Quaternion((1.0, 0.0, 0.0, 0.0)))
        targets[bname] = (base_q @ q_step).normalized()


def _compute_pose_target_quats(arm_obj, pose_id, *, limb_rotations=None):
    roles = resolve_body_roles(arm_obj)
    if pose_id:
        pkey = str(pose_id).upper()
        if pkey not in BODY_POSE_PRESETS:
            raise ValueError(f"Unknown body pose preset {pose_id!r}")
        targets = {bn: Quaternion((1.0, 0.0, 0.0, 0.0)) for bn in roles.values()}
        _apply_role_rotations(arm_obj, targets, BODY_POSE_PRESETS[pkey]["rotations"])
    else:
        targets = {}
    if limb_rotations:
        # Direct limb sliders overwrite only the active limb's bones while preserving all other bones.
        for role, _ax, _deg in limb_rotations:
            bn = roles.get(role)
            if bn:
                targets[bn] = Quaternion((1.0, 0.0, 0.0, 0.0))
        _apply_role_rotations(arm_obj, targets, limb_rotations)
    return targets


def _current_pb_quat(pb):
    if pb.rotation_mode == "QUATERNION":
        return pb.rotation_quaternion.copy()
    if pb.rotation_mode == "AXIS_ANGLE":
        aa = pb.rotation_axis_angle
        return Quaternion(Vector(aa[1:4]), aa[0])
    return pb.rotation_euler.to_quaternion()


def apply_body_pose_and_drape(
    scene, arm_obj, body_obj, garment_obj, *, body_pose=None, limb_rotations=None, stiffness=0.5, creases=0.5,
    unbutton_top=0, wind_speed=0.0, wind_dir="FRONT", redrape=False, sim_steps=18,
    save_fold_name=None, load_fold_name=None, view_layer=None, on_step=None,
):
    """Apply body pose smoothly with incremental skin-advected live cloth physics & floor grounding."""
    vl = view_layer or bpy.context.view_layer
    if load_fold_name and garment_obj is not None:
        load_fold_shape_key(garment_obj, load_fold_name)
        if vl is not None:
            vl.update()
        return {"loaded_fold": str(load_fold_name), "garment": garment_obj.name}

    targets = (
        _compute_pose_target_quats(arm_obj, body_pose, limb_rotations=limb_rotations)
        if (arm_obj is not None and (body_pose or limb_rotations)) else {}
    )
    starts = {}
    if arm_obj is not None and targets:
        for bn in targets:
            pb = arm_obj.pose.bones.get(bn)
            if pb is not None:
                starts[bn] = _current_pb_quat(pb)

    obstacles = [o for o in scene.objects if o.type == "MESH" and o.get(REF_ROLE_PROP) == "FLOOR_DISC"]
    has_floor_disc = bool(obstacles)

    if garment_obj is None or body_obj is None:
        if arm_obj is not None and targets:
            with muted_pose_constraints(arm_obj, list(targets)):
                for bn, q_end in targets.items():
                    pb = arm_obj.pose.bones.get(bn)
                    if pb is not None:
                        _set_pb_local_quat(pb, q_end)
            if vl is not None:
                vl.update()
                if has_floor_disc:
                    ground_body_to_floor(arm_obj, body_obj, vl)
        return {"body_pose": str(body_pose or "").upper(), "armature": arm_obj.name if arm_obj else "", "draped": False}

    # Mute any ARMATURE modifier on the garment so world-space simulated positions never double-transform.
    for mod in garment_obj.modifiers:
        if mod.type == "ARMATURE":
            mod.show_viewport = False
            mod.show_render = False

    bnames, skin_ids, skin_wts = extract_garment_skin_table(garment_obj, arm_obj)
    is_skirt = "skirt" in garment_obj.name.lower()
    sess = LiveDrapeSession(
        garment_obj, body_obj, obstacles=obstacles, depsgraph=(vl.depsgraph if vl is not None else None),
        clearance_mm=(6.5 if is_skirt else 6.0),
    )
    try:
        load_pin_group_into_session(sess)
        pin_mask = np.zeros(len(sess.pos), dtype=bool)
        if sess.pinned:
            pin_mask[list(sess.pinned)] = True
        sess.set_macro_fabric(stiffness, creases)
        sess.set_wind(wind_speed, wind_dir)
        sess.set_unbutton_count(unbutton_top)
        if redrape:
            sess.redrape()
        n_steps = max(0, int(sim_steps))
        if n_steps > 0 and float(wind_speed) > 0.05:
            n_steps = max(n_steps, 28)
        elif n_steps > 0 and int(unbutton_top) > 0 and not targets:
            n_steps = max(n_steps, 20)
        max_deg = max((math.degrees(starts[bn].rotation_difference(q).angle) for bn, q in targets.items() if bn in starts), default=0.0)
        ramp_stages = max(5, min(18, int(math.ceil(max_deg / 11.0)))) if (targets and n_steps > 0) else (4 if targets else 0)
        per_stage = max(1, (n_steps * 2) // max(1, ramp_stages * 3)) if n_steps > 0 else 0
        # Keep cloth tracking bending knees/elbows during pose deltas so limbs never punch through before drape.
        follow = 0.96 if is_skirt else 0.97
        step_idx = 0
        with muted_pose_constraints(arm_obj, list(targets)):
            m_prev = snapshot_bone_world_mats(arm_obj)
            for stage_i in range(1, ramp_stages + 1):
                t = stage_i / float(ramp_stages)
                t_smooth = t * t * (3.0 - 2.0 * t)
                for bn, q_end in targets.items():
                    pb = arm_obj.pose.bones.get(bn)
                    if pb is not None:
                        _set_pb_local_quat(pb, starts[bn].slerp(q_end, t_smooth))
                if vl is not None:
                    vl.update()
                    if has_floor_disc:
                        ground_body_to_floor(arm_obj, body_obj, vl)
                m_curr = snapshot_bone_world_mats(arm_obj)
                advect_cloth_by_bones(sess.pos, bnames, skin_ids, skin_wts, m_prev, m_curr, pin_mask, free_follow=follow)
                sess.vel[pin_mask] = 0.0
                sess.vel[~pin_mask] *= 0.45
                m_prev = m_curr
                sess.refresh_colliders(vl.depsgraph if vl is not None else None)
                project_cloth_outside_body(sess, pin_mask, margin_scale=1.0, face_pass=True)
                sync_session_positions_and_pins(sess)
                for _ in range(per_stage):
                    sess.step(dt=1.0 / 60.0, substeps=4)
                    step_idx += 1
                    if on_step is not None:
                        project_cloth_outside_body(sess, pin_mask, margin_scale=1.0, face_pass=True)
                        sess.write_to_mesh()
                        on_step(step_idx)
            settle = max(6, n_steps - ramp_stages * per_stage) if n_steps > 0 else 0
            for _ in range(settle):
                sess.step(dt=1.0 / 60.0, substeps=4)
                step_idx += 1
                if on_step is not None:
                    project_cloth_outside_body(sess, pin_mask, margin_scale=1.0, face_pass=True)
                    sess.write_to_mesh()
                    on_step(step_idx)
        # Final vertex + face-centroid clearance polish so bent elbows/knees never chord-cut through cloth.
        project_cloth_outside_body(sess, pin_mask, margin_scale=1.05, face_pass=True)
        sess.write_to_mesh()
        saved_sk = sess.save_fold_snapshot(save_fold_name) if save_fold_name else ""
        res = {
            "body_pose": str(body_pose or "").upper(),
            "garment": garment_obj.name,
            "engine": sess.engine_label,
            "p95_stretch": round(float(sess.p95_stretch_ratio), 4),
            "wind_speed": round(float(wind_speed), 3),
            "unbutton_top": int(unbutton_top),
            "saved_fold": saved_sk,
            "draped": True,
        }
    finally:
        sess.close()
    if vl is not None:
        vl.update()
    return res


def _resolve_opt(context, ptr):
    if ptr is None:
        return None
    return context.resolve(ptr)


def apply_ref_sandbox_stage(context, operation):
    """Staged kernel for ``ref_sandbox_stage``."""
    p = operation["parameters"]
    subj = str(p["subject"]).upper()
    scene = context.scene
    vl = context.view_layer
    created_meshes = []

    if subj == "HANDS":
        arm_obj, hand_obj = spawn_reference_hand(
            scene, hand_mode=p["hand_mode"], hand_side=p["hand_side"], style=p["hand_style"],
            name=p["name"], stage_context=context, alias=p["alias"],
        )
        pose_rec = apply_hand_pose_to_armature(arm_obj, hand_pose=p["hand_pose"], hand_side="BOTH")
        created_meshes.append(hand_obj)
        look_rec = apply_study_shading(created_meshes, shading=p["shading"], context=context)
        light_rec = apply_study_lighting(scene, created_meshes, preset=p["lighting"], context=context)
        if vl is not None:
            vl.update()
        return _readback(
            arm_obj, operation, created=True, subject=subj, armature=arm_obj.name, mesh=hand_obj.name,
            style=p["hand_style"], hand_pose=pose_rec["hand_pose"], shading=look_rec["shading"],
            lighting=light_rec["lighting"],
        )

    if subj == "POSES":
        from .studios.pose_library.pose_bank_apply import apply_starter_pose_to_scene
        from .studios.pose_library.pose_bank_data import get_starter_pose

        pid = str(p.get("pose_id") or "contrapposto_classic").strip().lower()
        pspec = get_starter_pose(pid)
        if pspec is None:
            raise RefusalError(f"Unknown starter pose_id {pid!r}", code="VALIDATION")
        body_obj = _resolve_opt(context, p.get("body_object"))
        arm_obj = _resolve_opt(context, p.get("armature"))
        partner_arm = _resolve_opt(context, p.get("partner_armature"))
        partner_body = None
        floor_obj = None
        if body_obj is None and arm_obj is None:
            if pspec["is_duo"]:
                arm_obj, body_obj, partner_arm, partner_body, floor_obj = spawn_duo_mannequins(
                    scene, cut=p["cut"], name=p["name"], stage_context=context, alias=p["alias"],
                )
            else:
                arm_obj, body_obj, floor_obj = spawn_studio_mannequin(
                    scene, cut=p["cut"], mode="POSES", name=p["name"], stage_context=context, alias=p["alias"],
                )
        elif arm_obj is None and body_obj is not None:
            arm_obj = find_body_armature(body_obj)
        if arm_obj is None:
            raise RefusalError("ref_sandbox_stage (POSES) requires a rigged body or mannequin armature", code="VALIDATION")
        if vl is not None:
            vl.update()
        pose_rec = apply_starter_pose_to_scene(
            scene, arm_obj, pid, partner_armature=partner_arm,
            blend_factor=float(p.get("blend_factor", 1.0)),
            mirror=bool(p.get("mirror", False)),
            view_layer=vl,
        )
        created_meshes = [o for o in (body_obj, partner_body, floor_obj) if o is not None]
        look_rec = apply_study_shading(created_meshes, shading=p["shading"], context=context) if created_meshes else {"shading": p["shading"]}
        light_rec = apply_study_lighting(scene, created_meshes, preset=p["lighting"], context=context) if created_meshes else {"lighting": p["lighting"]}
        if vl is not None:
            vl.update()
        anchor = body_obj or arm_obj
        return _readback(
            anchor, operation, created=True, subject=subj, pose_id=pose_rec["pose_id"],
            title=pose_rec["title"], is_duo=pose_rec["is_duo"],
            armature=arm_obj.name, partner_armature=(partner_arm.name if partner_arm else ""),
            prompt_description=pose_rec["prompt_description"],
            shading=look_rec["shading"], lighting=light_rec["lighting"],
        )

    body_obj = _resolve_opt(context, p.get("body_object"))
    arm_obj = _resolve_opt(context, p.get("armature"))
    floor_obj = None
    if body_obj is None:
        arm_obj, body_obj, floor_obj = spawn_studio_mannequin(
            scene, cut=p["cut"], mode=subj, name=p["name"], stage_context=context,
        )
    elif arm_obj is None:
        arm_obj = find_body_armature(body_obj)
    if vl is not None:
        vl.update()

    g_obj, g_rec = draft_and_drape_sandbox_garment(
        scene, body_obj, arm_obj, garment=p["garment"], fit=p["fit"], sleeves=p["sleeves"],
        skirt_length=p["skirt_length"], unbutton_top=p["unbutton_top"], sim_steps=max(32, int(p["sim_steps"])),
        stage_context=context, alias=p["alias"],
    )
    pose_rec = apply_body_pose_and_drape(
        scene, arm_obj, body_obj, g_obj, body_pose=p["body_pose"], stiffness=p["stiffness"],
        creases=p["creases"], unbutton_top=p["unbutton_top"], sim_steps=int(p["sim_steps"]), view_layer=vl,
    )
    created_meshes = [o for o in (body_obj, g_obj, floor_obj) if o is not None]
    look_rec = apply_study_shading(created_meshes, shading=p["shading"], context=context)
    light_rec = apply_study_lighting(scene, created_meshes, preset=p["lighting"], context=context)
    if vl is not None:
        vl.update()
    return _readback(
        g_obj, operation, created=True, subject=subj, garment=p["garment"],
        body=body_obj.name, armature=(arm_obj.name if arm_obj else ""),
        body_pose=pose_rec.get("body_pose", ""), shading=look_rec["shading"],
        lighting=light_rec["lighting"], tris=g_rec["draft"].get("tri_count", 0),
    )


def apply_ref_sandbox_pose(context, obj, operation):
    """Staged kernel for ``ref_sandbox_pose``."""
    p = operation["parameters"]
    subj = str(p["subject"]).upper()
    scene, vl = context.scene, context.view_layer
    arm_obj = _resolve_opt(context, p.get("armature"))
    if subj == "POSES":
        from .studios.pose_library.pose_bank_apply import apply_starter_pose_to_scene
        from .studios.pose_library.pose_bank_data import get_starter_pose

        pid = str(p.get("pose_id") or "contrapposto_classic").strip().lower()
        pspec = get_starter_pose(pid)
        if pspec is None:
            raise RefusalError(f"Unknown starter pose_id {pid!r}", code="VALIDATION")
        body_obj = _resolve_opt(context, p.get("body_object"))
        arm_obj = _resolve_opt(context, p.get("armature"))
        partner_arm = _resolve_opt(context, p.get("partner_armature"))
        partner_body = None
        floor_obj = None
        if body_obj is None and arm_obj is None:
            if pspec["is_duo"]:
                arm_obj, body_obj, partner_arm, partner_body, floor_obj = spawn_duo_mannequins(
                    scene, cut=p["cut"], name=p["name"], stage_context=context, alias=p["alias"],
                )
            else:
                arm_obj, body_obj, floor_obj = spawn_studio_mannequin(
                    scene, cut=p["cut"], mode="POSES", name=p["name"], stage_context=context, alias=p["alias"],
                )
        elif arm_obj is None and body_obj is not None:
            arm_obj = find_body_armature(body_obj)
        if arm_obj is None:
            raise RefusalError("ref_sandbox_stage (POSES) requires a rigged body or mannequin armature", code="VALIDATION")
        if vl is not None:
            vl.update()
        pose_rec = apply_starter_pose_to_scene(
            scene, arm_obj, pid, partner_armature=partner_arm,
            blend_factor=float(p.get("blend_factor", 1.0)),
            mirror=bool(p.get("mirror", False)),
            view_layer=vl,
        )
        created_meshes = [o for o in (body_obj, partner_body, floor_obj) if o is not None]
        look_rec = apply_study_shading(created_meshes, shading=p["shading"], context=context) if created_meshes else {"shading": p["shading"]}
        light_rec = apply_study_lighting(scene, created_meshes, preset=p["lighting"], context=context) if created_meshes else {"lighting": p["lighting"]}
        if vl is not None:
            vl.update()
        anchor = body_obj or arm_obj
        return _readback(
            anchor, operation, created=True, subject=subj, pose_id=pose_rec["pose_id"],
            title=pose_rec["title"], is_duo=pose_rec["is_duo"],
            armature=arm_obj.name, partner_armature=(partner_arm.name if partner_arm else ""),
            prompt_description=pose_rec["prompt_description"],
            shading=look_rec["shading"], lighting=light_rec["lighting"],
        )

    body_obj = _resolve_opt(context, p.get("body_object"))
    garment_obj = _resolve_opt(context, p.get("garment_object"))

    if subj == "HANDS":
        arm = arm_obj or (obj if obj is not None and obj.type == "ARMATURE" else find_body_armature(obj))
        if arm is None:
            raise RefusalError("ref_sandbox_pose (HANDS) requires a rigged hand or character armature", code="VALIDATION")
        rec = apply_hand_pose_to_armature(
            arm, hand_pose=p.get("hand_pose") or "RELAXED", hand_side=p["hand_side"],
            curl_scale=p["curl_scale"], spread_scale=p["spread_scale"], finger_overrides=p["finger_overrides"],
        )
        if vl is not None:
            vl.update()
        return _readback(arm, operation, **rec)

    if subj == "POSES" or p.get("pose_id"):
        from .studios.pose_library.pose_bank_apply import apply_starter_pose_to_scene
        from .studios.pose_library.pose_bank_data import get_starter_pose

        pid = str(p.get("pose_id") or "contrapposto_classic").strip().lower()
        if get_starter_pose(pid) is None:
            raise RefusalError(f"Unknown starter pose_id {pid!r}", code="VALIDATION")
        arm = arm_obj or (obj if obj is not None and obj.type == "ARMATURE" else find_body_armature(obj))
        if arm is None:
            arm = next((o for o in scene.objects if o.type == "ARMATURE" and o.get(REF_ROLE_PROP) == "MANNEQUIN_ARMATURE"), None)
        if arm is None:
            raise RefusalError("ref_sandbox_pose (POSES) requires an armature target", code="VALIDATION")
        partner_arm = _resolve_opt(context, p.get("partner_armature"))
        if partner_arm is None:
            partner_arm = next(
                (o for o in scene.objects if o.type == "ARMATURE" and o != arm and o.get(REF_ROLE_PROP) == "MANNEQUIN_PARTNER_ARMATURE"),
                None,
            )
        rec = apply_starter_pose_to_scene(
            scene, arm, pid, partner_armature=partner_arm,
            blend_factor=float(p.get("blend_factor", 1.0)),
            mirror=bool(p.get("mirror", False)),
            view_layer=vl,
        )
        if vl is not None:
            vl.update()
        return _readback(arm, operation, **rec)

    if garment_obj is None and obj is not None and obj.type == "MESH" and obj != body_obj:
        garment_obj = obj
    if body_obj is None:
        body_obj = next((o for o in scene.objects if o.type == "MESH" and o.get(REF_ROLE_PROP) == "MANNEQUIN_BODY"), None)
    if arm_obj is None:
        arm_obj = find_body_armature(body_obj) if body_obj is not None else (obj if obj and obj.type == "ARMATURE" else None)
    rec = apply_body_pose_and_drape(
        scene, arm_obj, body_obj, garment_obj, body_pose=p.get("body_pose"), stiffness=p["stiffness"],
        creases=p["creases"], unbutton_top=p["unbutton_top"], wind_speed=p["wind_speed"],
        wind_dir=p["wind_dir"], redrape=p["redrape"], sim_steps=p["sim_steps"],
        save_fold_name=p.get("save_fold_name"), load_fold_name=p.get("load_fold_name"), view_layer=vl,
    )
    anchor = garment_obj or body_obj or arm_obj or obj
    if anchor is None:
        raise RefusalError("ref_sandbox_pose requires a mannequin, garment, or armature target", code="VALIDATION")
    return _readback(anchor, operation, **rec)


def apply_ref_sandbox_look(context, obj, operation):
    """Staged kernel for ``ref_sandbox_look``."""
    p = operation["parameters"]
    scene = context.scene
    staged = hasattr(context, "track_id")
    if staged and obj is not None and obj.type == "MESH":
        targets = [obj]
    else:
        targets = [o for o in scene.objects if o.type == "MESH" and REF_SANDBOX_PROP in o]
        if obj is not None and obj.type == "MESH" and obj not in targets:
            targets.append(obj)
        if not targets:
            targets = [o for o in scene.objects if o.type == "MESH"]
    anchor = obj or (targets[0] if targets else None)
    if anchor is None:
        raise RefusalError("ref_sandbox_look requires at least one mesh object in the scene", code="VALIDATION")
    pack_mode = str(p.get("export_pack") or "SINGLE").upper()
    if pack_mode in ("PASS_PACK", "MULTI_ANGLE_PACK"):
        if staged and getattr(context, "mode", None) == "PREVIEW":
            raise RefusalError("export_pack writes files to disk and is blocked during PREVIEW mode", code="PREVIEW_NO_DISK_MUTATION")
        out_dir = p.get("output_dir") or p.get("capture_path")
        if not out_dir:
            from .studio_command_palette import resolve_project_output_dir
            import time as _t
            out_dir = resolve_project_output_dir(f"Reference/PosePack_{int(_t.time())}")
        pack_rec = export_reference_pack(
            scene, targets, output_dir=out_dir, pack_mode=pack_mode,
            camera_view=p.get("camera_view") or "FRONT", lens_mm=p["lens_mm"],
            resolution=p["resolution"], line_width_mm=p["line_width_mm"],
            lighting=p.get("lighting") or "REMBRANDT",
            pose_description=p.get("pose_description") or "",
            context=context,
        )
        return _readback(anchor, operation, **pack_rec)

    shade_rec = apply_study_shading(
        targets, shading=p["shading"], shadow_threshold=p["shadow_threshold"],
        line_width_mm=p["line_width_mm"], context=context,
    )
    light_rec = apply_study_lighting(scene, targets, preset=p["lighting"], context=context) if p.get("lighting") else {}
    cam_rec = (
        frame_reference_camera(
            scene, targets, camera_view=p["camera_view"], lens_mm=p["lens_mm"],
            capture_path=p.get("capture_path"), resolution=p["resolution"], context=context,
        )
        if (p.get("camera_view") or p.get("capture_path")) else {}
    )
    return _readback(anchor, operation, **shade_rec, **light_rec, **cam_rec)
