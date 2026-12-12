# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Full-body interactive puppet posing, torso self-collision avoidance, foot contact / ground plane,
bilateral mirror paste, pose checkpoints, and Blender 5.3 layered Action tweening."""

import math
import re

import bpy
from mathutils import Matrix, Quaternion, Vector

from . import body_pose, puppet_pose_helpers as _helpers
from .action_object import _fcurves
from .animator_space_switch import _ensure_action_and_slot
from .game_rig import role_map
from .puppet_pose_spec import (
    LOOK_AT_ROLES, evaluate_tween_scalar, mirror_bone_name, validate_constraint_slots,
)

_BONE_PATH_RE = re.compile(r'^pose\.bones\["([^"]+)"\]\.(location|rotation_quaternion|rotation_euler|scale)$')


def capture_pose_snapshot(armature):
    """Capture full pose-bone transforms for checkpointing (`Set Base` / `Restore` / cancel rollback)."""
    snap = {}
    for pb in armature.pose.bones:
        snap[pb.name] = (
            pb.location.copy(),
            pb.rotation_quaternion.copy(),
            pb.rotation_euler.copy(),
            tuple(pb.rotation_axis_angle),
            pb.scale.copy(),
        )
    return snap


def restore_pose_snapshot(armature, snap, *, skip_bones=None):
    """Restore a previously captured pose snapshot (optionally preserving ``skip_bones``)."""
    skip = set(skip_bones or ())
    for name, (loc, rq, re_v, raa, sc) in snap.items():
        if name in skip:
            continue
        pb = armature.pose.bones.get(name)
        if pb is not None:
            pb.location = loc.copy()
            pb.rotation_quaternion = rq.copy()
            pb.rotation_euler = re_v.copy()
            pb.rotation_axis_angle = raa
            pb.scale = sc.copy()


def _armature_meshes(scene, armature):
    return [
        obj for obj in scene.objects
        if obj.type == "MESH" and any(m.type == "ARMATURE" and m.object == armature for m in obj.modifiers)
    ]


def fit_ground_plane(scene, view_layer, armature):
    """Measure the lowest evaluated vertex Z across meshes deformed by ``armature`` (or lowest foot bone)."""
    depsgraph = view_layer.depsgraph
    min_z = None
    for obj in _armature_meshes(scene, armature):
        ev = obj.evaluated_get(depsgraph)
        mw = ev.matrix_world
        mesh = ev.data
        if isinstance(mesh, bpy.types.Mesh) and len(mesh.vertices) > 0:
            zs = [(mw @ v.co).z for v in mesh.vertices]
            lo = min(zs)
            min_z = lo if min_z is None else min(min_z, lo)
    if min_z is None:
        mw = armature.matrix_world
        zs = [min((mw @ pb.head).z, (mw @ pb.tail).z) for pb in armature.pose.bones]
        min_z = min(zs) if zs else 0.0
    armature["angelo_puppet_ground_z"] = round(float(min_z), 5)
    return {"ground_height": round(float(min_z), 5)}


def _torso_capsule_world(armature, roles):
    """Build world-space torso avoidance capsule ``(p_hips, p_chest, radius)`` from current rig."""
    mw = armature.matrix_world
    hips_b = armature.pose.bones.get(roles.get("Hips", ""))
    chest_b = armature.pose.bones.get(roles.get("Chest", "") or roles.get("Spine", ""))
    l_sh = armature.pose.bones.get(roles.get("LeftUpperArm", ""))
    r_sh = armature.pose.bones.get(roles.get("RightUpperArm", ""))
    if hips_b is None or chest_b is None:
        return None
    p0 = mw @ hips_b.head
    p1 = mw @ chest_b.tail
    if l_sh is not None and r_sh is not None:
        radius = max(0.08, ((mw @ l_sh.head) - (mw @ r_sh.head)).length * 0.44)
    else:
        radius = max(0.09, (p1 - p0).length * 0.34)
    return p0, p1, radius


def avoid_torso_penetration(armature, roles, targets_dict, clearance_m=0.03):
    """Route reaching hand/arm targets around the torso capsule so limbs never clip through the body."""
    cap = _torso_capsule_world(armature, roles)
    if cap is None:
        return dict(targets_dict), 0
    p0, p1, radius = cap
    axis = p1 - p0
    axis_len2 = max(axis.length_squared, 1e-8)
    safe_r = radius + float(clearance_m)
    adjusted = dict(targets_dict)
    pushed = 0
    for role in ("LeftHand", "RightHand", "LeftLowerArm", "RightLowerArm"):
        if role not in adjusted:
            continue
        pt = Vector(adjusted[role])
        t = max(0.0, min(1.0, (pt - p0).dot(axis) / axis_len2))
        closest = p0 + axis * t
        diff = pt - closest
        dist = diff.length
        if dist < safe_r:
            if dist < 1e-5:
                side_x = -1.0 if role.startswith("Right") else 1.0
                nrm = Vector((side_x * 0.6, -0.8, 0.0)).normalized()
            else:
                nrm = diff / dist
            new_pt = closest + nrm * safe_r
            adjusted[role] = (float(new_pt.x), float(new_pt.y), float(new_pt.z))
            pushed += 1
    return adjusted, pushed


def _apply_look_at_bone(armature, pb, target_world, weight=1.0):
    """Orient ``pb`` smoothly toward ``target_world`` around its shortest-arc delta."""
    mw = armature.matrix_world
    head_w = mw @ pb.head
    tail_w = mw @ pb.tail
    # For Head/Chest/Hips, face direction is perpendicular to bone up (+Z) toward character front (-Y).
    bone_mat_w = mw @ pb.matrix
    fwd_w = (bone_mat_w.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    # If bone points vertically, use character-facing -Y in bone frame as gaze forward.
    if abs(fwd_w.z) > 0.7:
        fwd_w = (bone_mat_w.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized()
    desired = (Vector(target_world) - head_w)
    if desired.length < 1e-5:
        return False
    desired.normalize()
    delta_w = fwd_w.rotation_difference(desired)
    angle_clamped = min(delta_w.angle, math.radians(55.0)) * max(0.0, min(1.0, float(weight)))
    if angle_clamped < 1e-4:
        return False
    q_step_w = Quaternion(delta_w.axis, angle_clamped)
    # Express world rotation delta in pose bone local space.
    rot_w = bone_mat_w.to_3x3()
    q_local = (rot_w.inverted_safe() @ q_step_w.to_matrix() @ rot_w).to_quaternion()
    if pb.rotation_mode == "QUATERNION":
        pb.rotation_quaternion = (pb.rotation_quaternion @ q_local).normalized()
    else:
        cur_q = pb.rotation_euler.to_quaternion()
        pb.rotation_euler = (cur_q @ q_local).to_euler(pb.rotation_mode)
    return True


def _enforce_floor_and_foot_contact(armature, roles, targets, ground_z, foot_mode, floor_collision):
    """Clamp target coordinates above ``ground_z`` and apply foot contact target locks (FLAT/TOE/HEEL)."""
    mw = armature.matrix_world
    clamped_targets = {}
    clamped_count = 0
    for role, xyz in targets.items():
        x, y, z = float(xyz[0]), float(xyz[1]), float(xyz[2])
        if floor_collision and z < ground_z:
            z = ground_z
            clamped_count += 1
        clamped_targets[role] = (x, y, z)

    if foot_mode == "OFF":
        return clamped_targets, clamped_count, False

    pin_feet = True
    for side in ("Left", "Right"):
        f_role = f"{side}Foot"
        t_role = f"{side}Toes"
        fb = armature.pose.bones.get(roles.get(f_role, ""))
        tb = armature.pose.bones.get(roles.get(t_role, ""))
        if fb is None:
            continue
        fw = mw @ fb.head
        if foot_mode == "FLAT" and f_role not in clamped_targets:
            clamped_targets[f_role] = (fw.x, fw.y, max(fw.z, ground_z))
        elif foot_mode == "TOE_PIVOT" and tb is not None and f_role not in clamped_targets:
            tw = mw @ tb.head
            clamped_targets[t_role] = (tw.x, tw.y, ground_z)
        elif foot_mode == "HEEL_PIVOT" and f_role not in clamped_targets:
            clamped_targets[f_role] = (fw.x, fw.y, ground_z)
    return clamped_targets, clamped_count, pin_feet


def _keyframe_armature_bones(armature, frame, bone_names=None):
    _ensure_action_and_slot(armature)
    names = list(bone_names) if bone_names is not None else [pb.name for pb in armature.pose.bones]
    count = 0
    for name in names:
        pb = armature.pose.bones.get(name)
        if pb is None:
            continue
        pb.keyframe_insert(data_path="location", frame=frame)
        prop = "rotation_quaternion" if pb.rotation_mode == "QUATERNION" else (
            "rotation_axis_angle" if pb.rotation_mode == "AXIS_ANGLE" else "rotation_euler"
        )
        pb.keyframe_insert(data_path=prop, frame=frame)
        count += 1
    return count


def solve_puppet_pose(
    scene,
    view_layer,
    armature,
    *,
    constraints=(),
    world_offset=None,
    foot_contact_mode="AUTO",
    floor_collision=True,
    ground_height=None,
    avoid_body_collision=True,
    limits=True,
    balance=True,
    keyframe=False,
):
    """Solve a full-body puppet pose with up to 16 constraint slots, torso avoidance & foot contact."""
    slots_used = validate_constraint_slots(constraints)
    roles, _mapping, _facts = role_map(armature)
    before_snap = capture_pose_snapshot(armature)

    # 1. Optional World Ring whole-character translation without altering relative pose.
    if world_offset is not None:
        dx, dy, dz = float(world_offset[0]), float(world_offset[1]), float(world_offset[2])
        hips_b = armature.pose.bones.get(roles.get("Hips", ""))
        if hips_b is not None:
            inv3 = (armature.matrix_world.to_3x3() @ hips_b.bone.matrix_local.to_3x3()).inverted_safe()
            hips_b.location += inv3 @ Vector((dx, dy, dz))
        else:
            armature.location += Vector((dx, dy, dz))
        view_layer.update()

    # 2. Separate POSITION, FREEZE, LOCK, ROTATION, and LOOK_AT constraints.
    mw = armature.matrix_world
    pos_targets = {}
    look_ats = []
    locked_bones = []
    rot_hold_bones = []
    rot_targets = []
    for item in constraints or ():
        role = item["role"]
        kind = item.get("kind", "POSITION")
        bname = roles.get(role)
        if kind == "POSITION" and item.get("target_xyz") is not None:
            pos_targets[role] = tuple(float(v) for v in item["target_xyz"])
        elif kind == "FREEZE" and bname and bname in armature.pose.bones:
            pos_targets[role] = tuple(mw @ armature.pose.bones[bname].head)
            rot_hold_bones.append(bname)
        elif kind == "LOCK" and bname:
            locked_bones.append(bname)
        elif kind == "ROTATION" and bname:
            if item.get("target_euler_deg") is not None:
                rot_targets.append((bname, item["target_euler_deg"], float(item.get("weight", 1.0))))
            else:
                rot_hold_bones.append(bname)
        elif kind == "LOOK_AT" and role in LOOK_AT_ROLES and item.get("target_xyz") is not None:
            look_ats.append((role, item["target_xyz"], float(item.get("weight", 1.0))))

    gz = float(ground_height) if ground_height is not None else float(armature.get("angelo_puppet_ground_z", 0.0))
    torso_pushes = 0
    if avoid_body_collision and pos_targets:
        pos_targets, torso_pushes = avoid_torso_penetration(armature, roles, pos_targets)

    pos_targets, floor_clamps, pin_feet = _enforce_floor_and_foot_contact(
        armature, roles, pos_targets, gz, foot_contact_mode, floor_collision,
    )

    ik_reached = True
    if pos_targets:
        solved = body_pose.pose_body(armature, pos_targets, pin_feet, limits=limits, balance=balance)
        body_pose.apply(armature, solved)
        ik_reached = bool(solved.get("reached", True))
        view_layer.update()

    # Restore strictly locked bones or frozen rotations.
    for bname in locked_bones:
        if bname in before_snap:
            restore_pose_snapshot(armature, {bname: before_snap[bname]})
    for bname in rot_hold_bones:
        pb = armature.pose.bones.get(bname)
        if pb is not None and bname in before_snap:
            _loc, rq, re_v, raa, _sc = before_snap[bname]
            pb.rotation_quaternion = rq.copy()
            pb.rotation_euler = re_v.copy()
            pb.rotation_axis_angle = raa

    # 3. Apply explicit ROTATION targets and Look-At aims (Head / Chest / Hips) on top of body solve.
    rotations_applied = 0
    for bname, euler_deg, w in rot_targets:
        pb = armature.pose.bones.get(bname)
        if pb is not None and _helpers.apply_rotation_target(pb, euler_deg, weight=w):
            rotations_applied += 1
    look_applied = 0
    for role, aim_xyz, w in look_ats:
        bname = roles.get(role)
        pb = armature.pose.bones.get(bname) if bname else None
        if pb is not None and _apply_look_at_bone(armature, pb, aim_xyz, weight=w):
            look_applied += 1

    view_layer.update()
    # Final floor clamp on root/hips if floor_collision is active and feet dipped below ground.
    if floor_collision:
        lowest = None
        for f_role in ("LeftFoot", "RightFoot", "LeftToes", "RightToes"):
            pb = armature.pose.bones.get(roles.get(f_role, ""))
            if pb is not None:
                z = (armature.matrix_world @ pb.head).z
                lowest = z if lowest is None else min(lowest, z)
        if lowest is not None and lowest < gz - 1e-4:
            hips_b = armature.pose.bones.get(roles.get("Hips", ""))
            if hips_b is not None:
                lift = gz - lowest
                inv3 = (armature.matrix_world.to_3x3() @ hips_b.bone.matrix_local.to_3x3()).inverted_safe()
                hips_b.location += inv3 @ Vector((0.0, 0.0, lift))
                floor_clamps += 1
                view_layer.update()

    keyed = _keyframe_armature_bones(armature, scene.frame_current) if keyframe else 0
    return {
        "operation": "SOLVE_POSE",
        "slots_used": slots_used,
        "targets_solved": len(pos_targets),
        "rotations_applied": rotations_applied,
        "look_ats_applied": look_applied,
        "torso_avoidance_pushes": torso_pushes,
        "floor_clamps": floor_clamps,
        "ground_height": round(gz, 5),
        "ik_reached": ik_reached,
        "keyed_bones": keyed,
    }


def plant_feet_between_keys(scene, view_layer, armature, frame_start, frame_end, *, ground_height=None, tolerance_mm=5.0):
    """Eliminate foot skate across ``[frame_start, frame_end]`` by holding grounded feet at anchor XZ+ground_z."""
    roles, _mapping, _facts = role_map(armature)
    gz = float(ground_height) if ground_height is not None else float(armature.get("angelo_puppet_ground_z", 0.0))
    tol_m = max(0.0005, float(tolerance_mm) * 0.001)
    orig_frame = scene.frame_current
    anchors = {}
    frames_planted = 0
    max_residual_mm = 0.0
    try:
        for f in range(int(frame_start), int(frame_end) + 1):
            scene.frame_set(f)
            view_layer.update()
            mw = armature.matrix_world
            targets = {}
            for side in ("Left", "Right"):
                role = f"{side}Foot"
                pb = armature.pose.bones.get(roles.get(role, ""))
                if pb is None:
                    continue
                pos = mw @ pb.head
                if abs(pos.z - gz) <= tol_m + 0.02:
                    if role not in anchors:
                        anchors[role] = (pos.x, pos.y, gz)
                    targets[role] = anchors[role]
                else:
                    anchors.pop(role, None)
            if targets:
                solved = body_pose.pose_body(armature, targets, True, limits=True, balance=False)
                body_pose.apply(armature, solved)
                view_layer.update()
                _keyframe_armature_bones(armature, f)
                frames_planted += 1
                for role, tgt in targets.items():
                    pb = armature.pose.bones.get(roles[role])
                    if pb is not None:
                        err = ((armature.matrix_world @ pb.head) - Vector(tgt)).length * 1000.0
                        max_residual_mm = max(max_residual_mm, err)
    finally:
        scene.frame_set(orig_frame)
        view_layer.update()
    return {
        "operation": "PLANT_FEET",
        "frame_start": int(frame_start),
        "frame_end": int(frame_end),
        "frames_planted": frames_planted,
        "ground_height": round(gz, 5),
        "max_residual_mm": round(max_residual_mm, 3),
    }


def paste_mirrored_pose(scene, view_layer, armature, *, keyframe=False):
    """Bilaterally mirror pose across X in armature space (handles arbitrary bone roll cleanly)."""
    m_mirror_x = Matrix.Diagonal((-1.0, 1.0, 1.0, 1.0))
    snap_mats = {pb.name: (pb.matrix.copy(), pb.bone.matrix_local.copy()) for pb in armature.pose.bones}
    want_mats = {}
    for pb in armature.pose.bones:
        src_name = mirror_bone_name(pb.name)
        if src_name not in snap_mats:
            continue
        m_src, r_src = snap_mats[src_name]
        # Mirror armature-space deformation delta across X and map onto target bone's rest matrix.
        m_delta_mir = m_mirror_x @ (m_src @ r_src.inverted_safe()) @ m_mirror_x
        want_mats[pb.name] = m_delta_mir @ pb.bone.matrix_local

    mirrored_bones = 0
    for pb in armature.pose.bones:
        if pb.name not in want_mats:
            continue
        if pb.parent is not None:
            p_want = want_mats.get(pb.parent.name, pb.parent.matrix)
            m_rel = pb.parent.bone.matrix_local.inverted_safe() @ pb.bone.matrix_local
            m_basis = (p_want @ m_rel).inverted_safe() @ want_mats[pb.name]
        else:
            m_basis = pb.bone.matrix_local.inverted_safe() @ want_mats[pb.name]
        loc, rot, sc = m_basis.decompose()
        pb.location = Vector((0.0, 0.0, 0.0)) if pb.bone.use_connect else loc
        _helpers._write_local_quat(pb, rot)
        pb.scale = sc
        mirrored_bones += 1
    view_layer.update()
    keyed = _keyframe_armature_bones(armature, scene.frame_current) if keyframe else 0
    return {"operation": "PASTE_MIRRORED", "mirrored_bones": mirrored_bones, "keyed_bones": keyed}


def _neighbor_keys(ks, frame):
    prev_ks = [k for k in ks if k < frame - 1e-4]
    next_ks = [k for k in ks if k > frame + 1e-4]
    return (prev_ks[-1] if prev_ks else ks[0]), (next_ks[0] if next_ks else ks[-1])


def apply_pose_tween(scene, view_layer, armature, *, mode="BREAKDOWN", factor=0.5, follow_hips=False, keyframe=False):
    """Evaluate Breakdown, Push, Relax, or Blend-to-Neighbor between surrounding keyframes on the active Action."""
    ad = armature.animation_data
    if ad is None or ad.action is None:
        raise ValueError("Armature has no active Action with surrounding keyframes to tween")
    frame = float(scene.frame_current)
    try:
        hips_name = role_map(armature)[0].get("Hips", "")
    except Exception:
        hips_name = ""

    grouped = {}
    for fc in _fcurves(ad.action):
        m = _BONE_PATH_RE.match(fc.data_path or "")
        if not m:
            continue
        bname, attr = m.group(1), m.group(2)
        if (follow_hips or bname != hips_name or attr != "location") and bname in armature.pose.bones:
            grouped.setdefault((bname, attr), []).append(fc)

    channels_updated, bones_touched = 0, set()
    for (bname, attr), fcs in grouped.items():
        pb = armature.pose.bones[bname]
        if attr == "rotation_quaternion":
            q_fcs = {int(fc.array_index): fc for fc in fcs if 0 <= int(fc.array_index) < 4}
            ks = sorted({float(kp.co.x) for fc in q_fcs.values() for kp in fc.keyframe_points})
            if len(ks) < 2:
                continue
            f_prev, f_next = _neighbor_keys(ks, frame)
            q_cur = pb.rotation_quaternion.copy()
            q_prev = Quaternion(tuple(float(q_fcs[i].evaluate(f_prev)) if i in q_fcs else float(q_cur[i]) for i in range(4)))
            q_next = Quaternion(tuple(float(q_fcs[i].evaluate(f_next)) if i in q_fcs else float(q_cur[i]) for i in range(4)))
            if q_prev.dot(q_next) < 0.0:
                q_next = -q_next
            if q_prev.dot(q_cur) < 0.0:
                q_cur = -q_cur
            q_out = Quaternion([evaluate_tween_scalar(q_prev[i], q_cur[i], q_next[i], mode=mode, factor=factor) for i in range(4)])
            pb.rotation_quaternion = q_out.normalized() if q_out.magnitude > 1e-8 else q_prev.normalized()
            channels_updated += len(q_fcs)
            bones_touched.add(bname)
            continue
        vec = getattr(pb, attr)
        for fc in fcs:
            ks = sorted(float(kp.co.x) for kp in fc.keyframe_points)
            if len(ks) < 2:
                continue
            f_prev, f_next = _neighbor_keys(ks, frame)
            idx = int(fc.array_index)
            vec[idx] = evaluate_tween_scalar(float(fc.evaluate(f_prev)), float(vec[idx]), float(fc.evaluate(f_next)), mode=mode, factor=factor)
            channels_updated += 1
            bones_touched.add(bname)

    view_layer.update()
    keyed = _keyframe_armature_bones(armature, scene.frame_current, bones_touched) if keyframe and bones_touched else 0
    return {
        "operation": "TWEEN_POSE", "tween_mode": mode, "tween_factor": round(float(factor), 4),
        "follow_hips": bool(follow_hips), "channels_updated": channels_updated,
        "bones_tweened": len(bones_touched), "keyed_bones": keyed,
    }
