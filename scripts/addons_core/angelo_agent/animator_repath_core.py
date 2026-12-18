# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Global Animation Offset and Full-Range Mirror Animation core engines for Angelo Animator Pack."""

import math

from mathutils import Euler, Matrix, Quaternion, Vector

from . import (
    animator_pivot_xform as px,
    animator_sliders as sl,
    animator_sliders_math as smath,
    animator_tools_math as tmath,
)


def _action_frame_bounds(obj, scene):
    fcs = sl._active_slot_fcurves(obj)
    xs = [float(kp.co.x) for fc in fcs for kp in fc.keyframe_points]
    if xs:
        return int(math.floor(min(xs))), int(math.ceil(max(xs)))
    return int(scene.frame_start), int(scene.frame_end)


def _unwrap_entity_euler_curves(obj, bone_names=None):
    fcs = sl._active_slot_fcurves(obj)
    for fc in fcs:
        dp = fc.data_path or ""
        if "rotation_euler" not in dp:
            continue
        if bone_names is not None and not any(dp.startswith(f'pose.bones["{bn}"].') for bn in bone_names):
            continue
        kps = list(fc.keyframe_points)
        if len(kps) < 2:
            continue
        fixed = smath.unwrap_euler_sequence([float(kp.co.y) for kp in kps])
        for kp, ny in zip(kps, fixed):
            dy = ny - float(kp.co.y)
            if abs(dy) > 1e-9:
                kp.co.y = ny
                kp.handle_left.y += dy
                kp.handle_right.y += dy
        fc.update()


def apply_global_offset(
    scene,
    target_obj,
    *,
    bone_names=None,
    delta_location=None,
    delta_rotation_euler_deg=None,
    space="WORLD",
    frame_start=None,
    frame_end=None,
    falloff_frames=0,
    capture_from_current=False,
    preserve_sparse_keys=True,
    camera_obj=None,
    view_layer=None,
):
    """Apply a WORLD, LOCAL, or CAMERA-space transform offset across a frame range with smooth falloff."""
    px._check_not_linked(target_obj)
    vl = view_layer or scene.view_layers[0]
    space_u = str(space or "WORLD").upper()
    if space_u not in ("WORLD", "LOCAL", "CAMERA"):
        raise ValueError(f"Unsupported Global Offset space: {space!r}")

    a0, a1 = _action_frame_bounds(target_obj, scene)
    fs = int(a0 if frame_start is None else frame_start)
    fe = int(a1 if frame_end is None else frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")

    targets = []
    if target_obj.type == "ARMATURE":
        if bone_names:
            targets = [bn for bn in bone_names if bn in target_obj.pose.bones]
        else:
            sel = [pb.name for pb in target_obj.pose.bones if getattr(pb, "select", False)]
            if not sel:
                sel = [b.name for b in target_obj.data.bones if getattr(b, "select", False)]
            if sel:
                targets = sel
            elif target_obj.data.bones.active is not None:
                targets = [target_obj.data.bones.active.name]
            elif target_obj.data.bones:
                targets = [target_obj.data.bones[0].name]
        if not targets:
            raise ValueError("Armature has no pose bones to offset")
    else:
        targets = [""]

    dloc_in = Vector(delta_location) if delta_location is not None else Vector((0.0, 0.0, 0.0))
    drot_deg_in = Vector(delta_rotation_euler_deg) if delta_rotation_euler_deg is not None else Vector((0.0, 0.0, 0.0))

    captured_per_target = {}
    orig_frame = int(scene.frame_current)
    if capture_from_current:
        vl.update()
        live_world = {bn: px._read_world_matrix(target_obj, bone_name=bn) for bn in targets}
        live_local = {}
        for bn in targets:
            ent = target_obj.pose.bones[bn] if bn else target_obj
            live_local[bn] = (
                ent.location.copy(),
                ent.rotation_quaternion.copy() if ent.rotation_mode == "QUATERNION" else ent.rotation_euler.to_quaternion(),
            )
        scene.frame_set(orig_frame)
        vl.update()
        for bn in targets:
            eval_w = px._read_world_matrix(target_obj, bone_name=bn)
            if space_u == "LOCAL":
                ent = target_obj.pose.bones[bn] if bn else target_obj
                eval_q = ent.rotation_quaternion.copy() if ent.rotation_mode == "QUATERNION" else ent.rotation_euler.to_quaternion()
                captured_per_target[bn] = (
                    live_local[bn][0] - ent.location.copy(),
                    (live_local[bn][1] @ eval_q.inverted()).to_euler("XYZ"),
                )
            else:
                captured_per_target[bn] = (
                    live_world[bn].translation - eval_w.translation,
                    (live_world[bn].to_quaternion() @ eval_w.to_quaternion().inverted()).to_euler("XYZ"),
                )

    cam_rot_m = Matrix.Identity(3)
    if space_u == "CAMERA":
        cam = camera_obj if camera_obj is not None else scene.camera
        if cam is None:
            raise ValueError("CAMERA space Global Offset requires an active scene camera")
        cam_rot_m = cam.matrix_world.to_3x3().normalized()

    _action, created_action = px._ensure_action_slot(target_obj)

    if space_u == "LOCAL" and preserve_sparse_keys:
        fcs = sl._active_slot_fcurves(target_obj)
        frames_touched = set()
        for bn in targets:
            if bn in captured_per_target:
                dl, dr = captured_per_target[bn]
            else:
                dl = dloc_in
                dr = Euler((math.radians(drot_deg_in.x), math.radians(drot_deg_in.y), math.radians(drot_deg_in.z)), "XYZ")
            prefix = f'pose.bones["{bn}"].' if bn else ""
            loc_fcs = {fc.array_index: fc for fc in fcs if fc.data_path == prefix + "location"}
            eul_fcs = {fc.array_index: fc for fc in fcs if fc.data_path == prefix + "rotation_euler"}
            quat_fcs = {fc.array_index: fc for fc in fcs if fc.data_path == prefix + "rotation_quaternion"}

            for fc_map, delta_vec in ((loc_fcs, dl), (eul_fcs, dr)):
                for idx, fc in fc_map.items():
                    if fc.mute or fc.lock or abs(delta_vec[idx]) < 1e-9:
                        continue
                    for kp in fc.keyframe_points:
                        fx = float(kp.co.x)
                        if fs - 1e-4 <= fx <= fe + 1e-4:
                            dy = float(delta_vec[idx]) * tmath.range_falloff_weight(fx, fs, fe, falloff_frames=falloff_frames)
                            kp.co.y += dy
                            kp.handle_left.y += dy
                            kp.handle_right.y += dy
                            frames_touched.add(int(round(fx)))
                    fc.update()

            if len(quat_fcs) == 4 and (abs(dr.x) + abs(dr.y) + abs(dr.z)) > 1e-9:
                q_list = [quat_fcs[i] for i in range(4)]
                if len({len(fc.keyframe_points) for fc in q_list}) == 1:
                    for k in range(len(q_list[0].keyframe_points)):
                        fx = float(q_list[0].keyframe_points[k].co.x)
                        if fs - 1e-4 <= fx <= fe + 1e-4:
                            w = tmath.range_falloff_weight(fx, fs, fe, falloff_frames=falloff_frames)
                            dq = Euler((dr.x * w, dr.y * w, dr.z * w), "XYZ").to_quaternion()
                            cur_q = Quaternion([float(q_list[c].keyframe_points[k].co.y) for c in range(4)]).normalized()
                            new_q = (dq @ cur_q).normalized()
                            for c in range(4):
                                kp = q_list[c].keyframe_points[k]
                                dy = new_q[c] - float(kp.co.y)
                                kp.co.y = new_q[c]
                                kp.handle_left.y += dy
                                kp.handle_right.y += dy
                            frames_touched.add(int(round(fx)))
                    for fc in q_list:
                        fc.update()

        if frames_touched:
            _unwrap_entity_euler_curves(target_obj, bone_names=targets if target_obj.type == "ARMATURE" else None)
            vl.update()
            return {
                "target_object": target_obj.name, "bones": [b for b in targets if b], "space": space_u,
                "frames_modified": len(frames_touched), "sparse_preserved": True, "created_action": created_action,
            }

    frames = list(range(fs, fe + 1))
    saved_want = {bn: {} for bn in targets}
    try:
        for f in frames:
            scene.frame_set(f)
            vl.update()
            w = tmath.range_falloff_weight(f, fs, fe, falloff_frames=falloff_frames)
            for bn in targets:
                m_orig = px._read_world_matrix(target_obj, bone_name=bn)
                if bn in captured_per_target:
                    dl, dr = captured_per_target[bn]
                else:
                    dl = dloc_in
                    dr = Euler((math.radians(drot_deg_in.x), math.radians(drot_deg_in.y), math.radians(drot_deg_in.z)), "XYZ")

                if space_u == "CAMERA":
                    dl_w = cam_rot_m @ (dl * w)
                    r_w = (cam_rot_m @ Euler((dr.x * w, dr.y * w, dr.z * w), "XYZ").to_matrix() @ cam_rot_m.inverted()).to_4x4()
                elif space_u == "LOCAL":
                    m_rot3 = m_orig.to_3x3().normalized()
                    dl_w = m_rot3 @ (dl * w)
                    r_w = (m_rot3 @ Euler((dr.x * w, dr.y * w, dr.z * w), "XYZ").to_matrix() @ m_rot3.inverted()).to_4x4()
                else:
                    dl_w = dl * w
                    r_w = Euler((dr.x * w, dr.y * w, dr.z * w), "XYZ").to_matrix().to_4x4()

                p0 = m_orig.translation.copy()
                saved_want[bn][f] = Matrix.Translation(p0 + dl_w) @ r_w @ Matrix.Translation(-p0) @ m_orig

        for f in frames:
            scene.frame_set(f)
            vl.update()
            for bn in targets:
                px._write_world_matrix_and_key(target_obj, saved_want[bn][f], f, bone_name=bn, view_layer=vl)
        _unwrap_entity_euler_curves(target_obj, bone_names=targets if target_obj.type == "ARMATURE" else None)
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    return {
        "target_object": target_obj.name, "bones": [b for b in targets if b], "space": space_u,
        "frames_modified": len(frames), "sparse_preserved": False, "created_action": created_action,
    }


def _mirror_local_basis(loc, quat, scale):
    """Mirror a pose bone's local basis transform across the armature X plane."""
    m_loc = Vector((-float(loc.x), float(loc.y), float(loc.z)))
    m_quat = Quaternion((float(quat.w), float(quat.x), -float(quat.y), -float(quat.z))).normalized()
    m_scale = Vector((float(scale.x), float(scale.y), float(scale.z)))
    return m_loc, m_quat, m_scale


def mirror_animation_range(
    scene,
    armature,
    *,
    mode="MIRROR_CLIP",
    bone_names=None,
    frame_start=None,
    frame_end=None,
    cycle_half_offset=False,
    view_layer=None,
):
    """Mirror an armature's animation across [frame_start, frame_end] with optional half-cycle walk/run phase flip."""
    if armature is None or armature.type != "ARMATURE":
        raise ValueError("Mirror Animation requires an ARMATURE object")
    px._check_not_linked(armature)
    mode_u = str(mode or "MIRROR_CLIP").upper()
    if mode_u not in ("MIRROR_CLIP", "MIRROR_L_TO_R", "MIRROR_R_TO_L"):
        raise ValueError(f"Unsupported mirror animation mode: {mode!r}")

    vl = view_layer or scene.view_layers[0]
    a0, a1 = _action_frame_bounds(armature, scene)
    fs = int(a0 if frame_start is None else frame_start)
    fe = int(a1 if frame_end is None else frame_end)
    if fe < fs:
        raise ValueError("frame_end must be >= frame_start")

    all_bones = [b.name for b in armature.data.bones]
    bone_set = set(all_bones)
    scope = [bn for bn in bone_names if bn in bone_set] if bone_names else all_bones

    dest_to_src = {}
    for bn in scope:
        mir = tmath.mirror_bone_name_extended(bn)
        side = tmath.bone_side(bn)
        if mode_u == "MIRROR_CLIP":
            dest_to_src[bn] = mir if mir in bone_set else bn
        elif mode_u == "MIRROR_L_TO_R":
            if side == "R" and mir in bone_set:
                dest_to_src[bn] = mir
            elif side == "L" and mir in bone_set:
                dest_to_src[mir] = bn
        elif mode_u == "MIRROR_R_TO_L":
            if side == "L" and mir in bone_set:
                dest_to_src[bn] = mir
            elif side == "R" and mir in bone_set:
                dest_to_src[mir] = bn

    if not dest_to_src:
        return {
            "armature": armature.name, "mode": mode_u, "bones_mirrored": 0, "frames_mirrored": 0,
            "cycle_half_offset": bool(cycle_half_offset), "created_action": None,
        }

    frames = list(range(fs, fe + 1))
    src_bones_needed = set(dest_to_src.values())
    orig_frame = int(scene.frame_current)
    _action, created_action = px._ensure_action_slot(armature)

    sampled = {}
    try:
        for f in frames:
            scene.frame_set(f)
            vl.update()
            frame_dict = {}
            for sbn in src_bones_needed:
                loc, rot_q, scl = armature.pose.bones[sbn].matrix_basis.decompose()
                frame_dict[sbn] = (loc.copy(), rot_q.copy(), scl.copy())
            sampled[f] = frame_dict

        prev_q = {}
        for f in frames:
            scene.frame_set(f)
            src_f = max(fs, min(fe, tmath.mirror_frame_source(f, fs, fe, cycle_half_offset=cycle_half_offset)))
            for dbn, sbn in dest_to_src.items():
                pb = armature.pose.bones[dbn]
                m_loc, m_quat, m_scl = _mirror_local_basis(*sampled[src_f][sbn])
                if dbn in prev_q and m_quat.dot(prev_q[dbn]) < 0.0:
                    m_quat = -m_quat
                prev_q[dbn] = m_quat.copy()

                pb.location = m_loc
                pb.scale = m_scl
                if pb.rotation_mode == "QUATERNION":
                    pb.rotation_quaternion = m_quat
                elif pb.rotation_mode == "AXIS_ANGLE":
                    axis, angle = m_quat.to_axis_angle()
                    pb.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
                else:
                    pb.rotation_euler = m_quat.to_euler(pb.rotation_mode)
                pb.keyframe_insert(data_path="location", frame=f)
                pb.keyframe_insert(data_path=px._rot_data_path(pb), frame=f)
                pb.keyframe_insert(data_path="scale", frame=f)
        _unwrap_entity_euler_curves(armature, bone_names=list(dest_to_src.keys()))
    finally:
        scene.frame_set(orig_frame)
        vl.update()

    return {
        "armature": armature.name, "mode": mode_u, "bones_mirrored": len(dest_to_src),
        "frames_mirrored": len(frames), "cycle_half_offset": bool(cycle_half_offset), "created_action": created_action,
    }
