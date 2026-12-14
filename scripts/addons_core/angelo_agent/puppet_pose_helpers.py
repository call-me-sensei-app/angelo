# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Analytic local 2-bone limb handle IK, rotation target solver, and lateral MCP finger abduction helpers."""

import math

from mathutils import Euler, Quaternion, Vector

HANDLE_ROLES = ("Hips", "Chest", "Head", "LeftHand", "RightHand", "LeftFoot", "RightFoot")
WORLD_RING_ROLE = "WorldRing"
RING_RADIUS = 0.34


def is_linked_armature(arm):
    for blk in (arm, getattr(arm, "data", None)):
        if blk is not None and (blk.library is not None or getattr(blk, "override_library", None) is not None):
            return True
    return False


def circle_pts(center, radius, segs=24):
    return [(center.x + radius * math.cos(2 * math.pi * i / segs),
             center.y + radius * math.sin(2 * math.pi * i / segs),
             center.z) for i in range(segs + 1)]


def world_ring_center(armature, roles, ground_z):
    mw = armature.matrix_world
    hips_b = armature.pose.bones.get(roles.get("Hips", ""))
    ring_c = (mw @ hips_b.head) if hips_b is not None else mw.translation.copy()
    return Vector((ring_c.x, ring_c.y, float(ground_z) + 0.004))


def pick_nearest_role(context, armature, roles, mouse_xy, ground_z=0.0):
    """Pick the role handle or World Root Ring closest in screen space to ``mouse_xy``."""
    from bpy_extras import view3d_utils

    mw = armature.matrix_world
    best_role, best_d = None, 68.0
    mx, my = float(mouse_xy[0]), float(mouse_xy[1])
    for role in HANDLE_ROLES:
        bname = roles.get(role)
        pb = armature.pose.bones.get(bname) if bname else None
        if pb is None:
            continue
        p2d = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, mw @ pb.head)
        if p2d is None:
            continue
        d = math.hypot(p2d.x - mx, p2d.y - my)
        if d < best_d:
            best_role, best_d = role, d
    ring_c = world_ring_center(armature, roles, ground_z)
    ring_d = 32.0
    for pt in circle_pts(ring_c, RING_RADIUS, 24):
        p2d = view3d_utils.location_3d_to_region_2d(context.region, context.region_data, Vector(pt))
        if p2d is None:
            continue
        d = math.hypot(p2d.x - mx, p2d.y - my)
        if d < ring_d and d < best_d:
            best_role, best_d, ring_d = WORLD_RING_ROLE, d, d
    return best_role

_LIMB_CHAINS = {
    "LeftHand": ("LeftUpperArm", "LeftLowerArm", "LeftHand"),
    "RightHand": ("RightUpperArm", "RightLowerArm", "RightHand"),
    "LeftFoot": ("LeftUpperLeg", "LeftLowerLeg", "LeftFoot"),
    "RightFoot": ("RightUpperLeg", "RightLowerLeg", "RightFoot"),
}


def _read_local_quat(pb):
    if pb.rotation_mode == "QUATERNION":
        return pb.rotation_quaternion.copy().normalized()
    if pb.rotation_mode == "AXIS_ANGLE":
        ang, ax, ay, az = pb.rotation_axis_angle
        return Quaternion(Vector((ax, ay, az)), ang).normalized()
    return pb.rotation_euler.to_quaternion().normalized()


def _write_local_quat(pb, quat):
    q = quat.normalized()
    if pb.rotation_mode == "QUATERNION":
        pb.rotation_quaternion = q
    elif pb.rotation_mode == "AXIS_ANGLE":
        ax, ang = q.to_axis_angle()
        pb.rotation_axis_angle = (ang, ax.x, ax.y, ax.z)
    else:
        pb.rotation_euler = q.to_euler(pb.rotation_mode)


def apply_rotation_target(pb, euler_deg, weight=1.0):
    """Drive pose bone ``pb`` smoothly toward ``euler_deg`` (XYZ degrees) blended by ``weight``."""
    if pb is None or euler_deg is None or len(euler_deg) != 3:
        return False
    w = max(0.0, min(1.0, float(weight)))
    rx, ry, rz = (math.radians(float(c)) for c in euler_deg)
    target_q = Euler((rx, ry, rz), "XYZ").to_quaternion().normalized()
    cur_q = _read_local_quat(pb)
    blended = cur_q.slerp(target_q, w)
    _write_local_quat(pb, blended)
    return True


def _rotate_bone_world_delta(armature, pb, cur_vec_w, dst_vec_w):
    if cur_vec_w.length < 1e-5 or dst_vec_w.length < 1e-5:
        return False
    dq_w = cur_vec_w.normalized().rotation_difference(dst_vec_w.normalized())
    if dq_w.angle < 1e-5:
        return False
    rot_w = (armature.matrix_world @ pb.matrix).to_3x3()
    q_local = (rot_w.inverted_safe() @ dq_w.to_matrix() @ rot_w).to_quaternion()
    _write_local_quat(pb, _read_local_quat(pb) @ q_local)
    return True


def solve_local_limb_handle_ik(view_layer, armature, roles, role, target_world):
    """Isolate handle drag to the picked 2-bone limb chain (or single bone) without shifting hips/torso."""
    mw = armature.matrix_world
    tgt = Vector(target_world)
    if role in _LIMB_CHAINS:
        r_up, r_lo, r_end = _LIMB_CHAINS[role]
        pb_up = armature.pose.bones.get(roles.get(r_up, ""))
        pb_lo = armature.pose.bones.get(roles.get(r_lo, ""))
        pb_end = armature.pose.bones.get(roles.get(r_end, ""))
        if pb_up is None or pb_lo is None or pb_end is None:
            return False
        p0 = mw @ pb_up.head
        p1 = mw @ pb_lo.head
        p2 = mw @ pb_end.head
        l1 = (p1 - p0).length
        l2 = (p2 - p1).length
        to_tgt = tgt - p0
        d_raw = to_tgt.length
        if l1 < 1e-5 or l2 < 1e-5 or d_raw < 1e-5:
            return False
        d = min(max(d_raw, abs(l1 - l2) + 1e-4), (l1 + l2) - 1e-4)
        dir_t = to_tgt / d_raw
        v_cur = p1 - p0
        bend = v_cur - dir_t * v_cur.dot(dir_t)
        if bend.length < 1e-4:
            hint = mw.to_3x3() @ Vector((0.0, 1.0 if "Hand" in role else -1.0, 0.0))
            bend = hint - dir_t * hint.dot(dir_t)
            if bend.length < 1e-4:
                bend = dir_t.orthogonal()
        pole = bend.normalized()
        cos_a = max(-1.0, min(1.0, (l1 * l1 + d * d - l2 * l2) / (2.0 * l1 * d)))
        sin_a = math.sqrt(max(0.0, 1.0 - cos_a * cos_a))
        p1_new = p0 + dir_t * (l1 * cos_a) + pole * (l1 * sin_a)
        p2_new = p0 + dir_t * d
        _rotate_bone_world_delta(armature, pb_up, p1 - p0, p1_new - p0)
        view_layer.update()
        p1_cur = mw @ pb_lo.head
        p2_cur = mw @ pb_end.head
        _rotate_bone_world_delta(armature, pb_lo, p2_cur - p1_cur, p2_new - p1_cur)
        view_layer.update()
        return True

    pb = armature.pose.bones.get(roles.get(role, ""))
    if pb is None:
        return False
    if role == "Hips":
        delta_w = tgt - (mw @ pb.head)
        inv3 = (mw.to_3x3() @ pb.bone.matrix_local.to_3x3()).inverted_safe()
        pb.location += inv3 @ delta_w
        view_layer.update()
        return True
    # Head / Chest single-bone aim without moving hips or legs.
    head_w = mw @ pb.head
    bone_mat_w = mw @ pb.matrix
    fwd_w = (bone_mat_w.to_3x3() @ Vector((0.0, 0.0, 1.0))).normalized()
    if abs(fwd_w.z) > 0.7:
        fwd_w = (bone_mat_w.to_3x3() @ Vector((0.0, -1.0, 0.0))).normalized()
    _rotate_bone_world_delta(armature, pb, fwd_w, tgt - head_w)
    view_layer.update()
    return True


def rotate_world_root_z(view_layer, armature, roles, delta_rad):
    """Rotate the whole character cleanly around world Z at the hips (World Root Ring twist)."""
    if abs(delta_rad) < 1e-5:
        return False
    hips_b = armature.pose.bones.get(roles.get("Hips", ""))
    q_z = Quaternion(Vector((0.0, 0.0, 1.0)), float(delta_rad))
    if hips_b is not None:
        rot_w = (armature.matrix_world @ hips_b.matrix).to_3x3()
        q_local = (rot_w.inverted_safe() @ q_z.to_matrix() @ rot_w).to_quaternion()
        _write_local_quat(hips_b, _read_local_quat(hips_b) @ q_local)
    else:
        armature.rotation_euler.z += float(delta_rad)
    view_layer.update()
    return True


def apply_lateral_finger_abduction(armature, digits, bvh_entries, view_layer):
    """Adjust MCP lateral abduction (splay) when fingers wrap a wide prop or adjacent fingers collide."""
    ordered = [r for r in ("index", "middle", "ring", "little") if r in digits and digits[r]]
    if len(ordered) < 2 or not bvh_entries:
        return 0
    mw = armature.matrix_world
    first_pb = armature.pose.bones.get(digits[ordered[0]][0])
    last_pb = armature.pose.bones.get(digits[ordered[-1]][0])
    if first_pb is None or last_pb is None:
        return 0
    span_vec = (mw @ last_pb.head) - (mw @ first_pb.head)
    knuckle_span = span_vec.length
    if knuckle_span < 1e-4:
        return 0
    across_w = span_vec / knuckle_span

    # Measure lateral width of the closest sensed prop along the knuckle axis.
    _name, _bvh, bmin, bmax = bvh_entries[0]
    corners = (
        Vector((x, y, z))
        for x in (bmin.x, bmax.x) for y in (bmin.y, bmax.y) for z in (bmin.z, bmax.z)
    )
    projs = [c.dot(across_w) for c in corners]
    prop_span = max(projs) - min(projs)
    wide_ratio = max(0.0, min(1.0, (prop_span - knuckle_span * 0.85) / max(knuckle_span, 0.05)))

    base_splay = {"index": -12.0, "middle": 0.0, "ring": 7.0, "little": 14.0}
    splay_deg = {r: base_splay.get(r, 0.0) * wide_ratio for r in ordered}

    # Add inter-finger collision separation if adjacent fingertips sit too close (< 18 mm).
    min_sep = 0.018
    for i in range(len(ordered) - 1):
        ra, rb = ordered[i], ordered[i + 1]
        pba = armature.pose.bones.get(digits[ra][-1])
        pbb = armature.pose.bones.get(digits[rb][-1])
        if pba is None or pbb is None:
            continue
        sep = ((mw @ pba.tail) - (mw @ pbb.tail)).length
        if sep < min_sep:
            push_deg = 6.0 * ((min_sep - sep) / min_sep)
            splay_deg[ra] -= push_deg
            splay_deg[rb] += push_deg

    applied = 0
    for role in ordered:
        deg = max(-18.0, min(18.0, splay_deg[role]))
        if abs(deg) < 0.25:
            continue
        mcp = armature.pose.bones.get(digits[role][0])
        if mcp is None:
            continue
        b_dir_w = (mw @ mcp.tail) - (mw @ mcp.head)
        if b_dir_w.length < 1e-5:
            continue
        abd_w = b_dir_w.normalized().cross(across_w)
        if abd_w.length < 1e-5:
            continue
        abd_w.normalize()
        rot_w = (mw @ mcp.matrix).to_3x3()
        q_w = Quaternion(abd_w, math.radians(deg))
        q_abd = (rot_w.inverted_safe() @ q_w.to_matrix() @ rot_w).to_quaternion().normalized()
        _write_local_quat(mcp, _read_local_quat(mcp) @ q_abd)
        applied += 1
    if applied:
        view_layer.update()
    return applied


def _slot_fcurve_containers(armature):
    """Yield fcurve collections belonging strictly to ``armature``'s own Action slot."""
    ad = getattr(armature, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    if act is None:
        return
    layers = getattr(act, "layers", None)
    if layers:
        slot = getattr(ad, "action_slot", None)
        slot_handle = getattr(ad, "action_slot_handle", None)
        if slot_handle is None and slot is not None:
            slot_handle = getattr(slot, "handle", None)
        for ly in layers:
            for st in getattr(ly, "strips", ()):
                bags = list(getattr(st, "channelbags", ()))
                if slot is None and slot_handle is None:
                    if len(bags) == 1:
                        yield bags[0].fcurves
                    continue
                for cb in bags:
                    cb_slot = getattr(cb, "slot", None)
                    cb_handle = getattr(cb, "slot_handle", None)
                    if cb_handle is None and cb_slot is not None:
                        cb_handle = getattr(cb_slot, "handle", None)
                    if (slot is not None and cb_slot == slot) or (
                        slot_handle is not None and cb_handle == slot_handle
                    ):
                        yield cb.fcurves
    elif hasattr(act, "fcurves"):
        yield act.fcurves


def capture_animation_snapshot(armature, scene):
    """Snapshot playhead frame, object transform, and ``armature``'s exact Action slot F-Curves for modal cancel."""
    ad = getattr(armature, "animation_data", None)
    act = getattr(ad, "action", None) if ad is not None else None
    curves = {}
    if act is not None:
        for fcurves in _slot_fcurve_containers(armature):
            for fc in fcurves:
                pts = []
                for kp in fc.keyframe_points:
                    pts.append((
                        float(kp.co.x), float(kp.co.y),
                        float(kp.handle_left.x), float(kp.handle_left.y),
                        float(kp.handle_right.x), float(kp.handle_right.y),
                        str(kp.interpolation), str(kp.handle_left_type), str(kp.handle_right_type),
                    ))
                curves[(fc.data_path, int(fc.array_index))] = pts
    return {
        "frame": int(scene.frame_current) if scene is not None else 1,
        "had_anim_data": ad is not None,
        "action": act,
        "action_slot": getattr(ad, "action_slot", None) if ad is not None else None,
        "obj_loc": tuple(float(v) for v in armature.location),
        "obj_rot_euler": tuple(float(v) for v in armature.rotation_euler),
        "obj_rot_quat": tuple(float(v) for v in armature.rotation_quaternion),
        "obj_scale": tuple(float(v) for v in armature.scale),
        "curves": curves,
    }


def restore_animation_snapshot(armature, scene, snap):
    """Exact rollback of keyframes, created Actions, object transforms, and playhead frame on modal cancel."""
    if not snap or armature is None:
        return
    import bpy
    ad = getattr(armature, "animation_data", None)
    orig_act = snap.get("action")
    if ad is not None:
        cur_act = ad.action
        if orig_act is None:
            if cur_act is not None:
                ad.action = None
                if cur_act.users == 0:
                    bpy.data.actions.remove(cur_act)
            if not snap.get("had_anim_data"):
                armature.animation_data_clear()
        else:
            if cur_act != orig_act:
                ad.action = orig_act
                if cur_act is not None and cur_act.users == 0:
                    bpy.data.actions.remove(cur_act)
            orig_slot = snap.get("action_slot")
            if orig_slot is not None and hasattr(ad, "action_slot"):
                try:
                    ad.action_slot = orig_slot
                except Exception:
                    pass
            saved_curves = snap.get("curves") or {}
            containers = list(_slot_fcurve_containers(armature))
            present_keys = set()
            for fcurves in containers:
                for fc in list(fcurves):
                    key = (fc.data_path, int(fc.array_index))
                    if key not in saved_curves:
                        fcurves.remove(fc)
                        continue
                    present_keys.add(key)
                    pts = saved_curves[key]
                    while len(fc.keyframe_points):
                        fc.keyframe_points.remove(fc.keyframe_points[-1])
                    for co_x, co_y, hl_x, hl_y, hr_x, hr_y, interp, hl_t, hr_t in pts:
                        kp = fc.keyframe_points.insert(co_x, co_y, options={"FAST"})
                        kp.interpolation = interp
                        kp.handle_left_type = hl_t
                        kp.handle_right_type = hr_t
                        kp.handle_left = (hl_x, hl_y)
                        kp.handle_right = (hr_x, hr_y)
                    fc.update()
            if containers:
                target_fcurves = containers[0]
                for (dp, idx), pts in saved_curves.items():
                    if (dp, idx) in present_keys:
                        continue
                    fc = target_fcurves.new(data_path=dp, index=idx)
                    for co_x, co_y, hl_x, hl_y, hr_x, hr_y, interp, hl_t, hr_t in pts:
                        kp = fc.keyframe_points.insert(co_x, co_y, options={"FAST"})
                        kp.interpolation = interp
                        kp.handle_left_type = hl_t
                        kp.handle_right_type = hr_t
                        kp.handle_left = (hl_x, hl_y)
                        kp.handle_right = (hr_x, hr_y)
                    fc.update()
    if scene is not None and int(scene.frame_current) != int(snap.get("frame", scene.frame_current)):
        scene.frame_set(int(snap["frame"]))
    armature.location = snap["obj_loc"]
    armature.rotation_euler = snap["obj_rot_euler"]
    armature.rotation_quaternion = snap["obj_rot_quat"]
    armature.scale = snap["obj_scale"]
