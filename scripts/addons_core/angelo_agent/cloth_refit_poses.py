# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Yaw-invariant pose-battery application, IK constraint muting, and batched SVD inverse-LBS push.

Re-exports evaluated world surface queries from ``cloth_pose_eval`` and mask helpers from
``cloth_refit_mask`` so every module stays strictly under the 500-line ceiling.
"""

import contextlib
import math

from .cloth_clipping_skin import (
    decompose_bone_rot_scale, garment_extra_deform_modifiers, garment_uses_dual_quaternion,
    invert_dq_skinning_jacobians, invert_push_via_one_ring_jacobian,
)
from .cloth_pose_eval import (  # noqa: F401
    close_world_surface, eval_garment_world, eval_world_bvh, eval_world_surface,
    measure_pose_penetration, measure_surface_penetration, muted_body_masks,
)
from .cloth_refit_mask import (  # noqa: F401
    active_mask_specs, classify_masked_tris, is_smooth_masked_hit,
    mask_viewport_driver_fcurves, update_covered_body_mask,
)
from .cloth_refit_pose_spec import BODY_REGIONS, REGION_TO_ID
from .cloth_refit_spec import POSE_DEFINITIONS
from .cloth_refit_state import check_invertible_matrix

_BLOCKING_CONSTRAINTS = frozenset({"IK", "COPY_ROTATION", "COPY_TRANSFORMS", "DAMPED_TRACK", "LOCKED_TRACK", "TRACK_TO"})


def armature_bones_world(armature_obj):
    if armature_obj is None or armature_obj.type != "ARMATURE":
        return []
    mw = armature_obj.matrix_world
    out = []
    for b in armature_obj.data.bones:
        h, t = mw @ b.head_local, mw @ b.tail_local
        out.append({
            "name": b.name,
            "head": (float(h.x), float(h.y), float(h.z)),
            "tail": (float(t.x), float(t.y), float(t.z)),
            "parent": b.parent.name if b.parent else None,
            "deform": bool(b.use_deform),
        })
    return out


def snapshot_pose(armature_obj, scene):
    snap = {}
    if armature_obj is not None and armature_obj.pose is not None:
        for pb in armature_obj.pose.bones:
            snap[pb.name] = (
                pb.location.copy(), pb.rotation_mode, pb.rotation_quaternion.copy(),
                pb.rotation_euler.copy(), tuple(pb.rotation_axis_angle), pb.scale.copy(),
            )
    saved_time = (
        (int(scene.frame_current), float(getattr(scene, "frame_subframe", 0.0)))
        if scene is not None else None
    )
    return snap, saved_time


def restore_pose(armature_obj, scene, saved, *, restore_frame=False):
    """Restore timeline frame/subframe (only if changed) FIRST, then restore captured pose channels."""
    snap, saved_time = saved
    if scene is not None and saved_time is not None:
        sf, ssub = (int(saved_time[0]), float(saved_time[1])) if isinstance(saved_time, tuple) else (int(saved_time), 0.0)
        cur_f, cur_sub = int(scene.frame_current), float(getattr(scene, "frame_subframe", 0.0))
        if restore_frame or cur_f != sf or abs(cur_sub - ssub) > 1e-6:
            scene.frame_set(sf, subframe=ssub)
    if armature_obj is not None and armature_obj.pose is not None:
        for name, (loc, mode, quat, euler, aa, scl) in snap.items():
            pb = armature_obj.pose.bones.get(name)
            if pb is None:
                continue
            pb.location, pb.rotation_mode = loc, mode
            pb.rotation_quaternion, pb.rotation_euler = quat, euler
            pb.rotation_axis_angle, pb.scale = aa, scl


@contextlib.contextmanager
def muted_pose_constraints(armature_obj, bone_names):
    """Temporarily mute IK/rotation constraints on targeted pose bones so FK battery poses evaluate cleanly."""
    saved = []
    try:
        if armature_obj is not None and armature_obj.pose is not None:
            for bname in bone_names:
                pb = armature_obj.pose.bones.get(bname)
                if pb is None:
                    continue
                for con in getattr(pb, "constraints", ()):
                    if getattr(con, "type", "") in _BLOCKING_CONSTRAINTS and not getattr(con, "mute", False):
                        saved.append((con, bool(con.mute)))
                        con.mute = True
        yield
    finally:
        for con, prev in saved:
            con.mute = prev


def calibrated_adduct_to_side_degrees(rest_dir_world, target_down_deg, *, orient=None, is_left=True):
    """Calibrate negative ABDUCT rotation (degrees) so T-pose or A-pose arms lower to side without hip collision."""
    if rest_dir_world is None:
        return -float(target_down_deg)
    rx, ry, rz = float(rest_dir_world[0]), float(rest_dir_world[1]), float(rest_dir_world[2])
    if orient is not None and not orient.is_canonical:
        c, s = float(orient.cos_yaw), float(orient.sin_yaw)
        rx, ry = c * rx + s * ry, -s * rx + c * ry
    horiz = (rx if is_left else -rx)
    down = -rz
    if math.hypot(horiz, down) < 1e-5:
        return 0.0
    rest_down_deg = math.degrees(math.atan2(down, max(horiz, 1e-5)))
    # Clamp target safely below 82 deg (leaving >= 8 deg clearance off vertical so hands/wrists never crash into hips).
    safe_target = max(10.0, min(82.0, float(target_down_deg)))
    delta = safe_target - rest_down_deg
    if delta <= 0.0:
        return 0.0
    return -min(115.0, delta)


def _world_axis_for_action(role, axis_code, orient=None, rest_dir_world=None):
    from mathutils import Vector

    is_left = role.endswith("_l")
    if axis_code in ("ABDUCT", "ADDUCT_TO_SIDE", "SHRUG"):
        v = Vector((0.0, -1.0, 0.0)) if is_left else Vector((0.0, 1.0, 0.0))
    elif axis_code == "FLEX_FWD" or axis_code == "BEND_ELBOW":
        if axis_code == "BEND_ELBOW" or "arm" in role or "clavicle" in role:
            # Swing any T-pose OR A-pose arm cleanly forward toward -Y (never smash A-pose hands into pelvis!).
            if rest_dir_world is not None and rest_dir_world.length > 1e-5:
                rd = rest_dir_world
                if orient is not None and not orient.is_canonical:
                    import numpy as np
                    rc = orient.to_canonical_vecs(np.array([[rd.x, rd.y, rd.z]], dtype=np.float64))[0]
                    rd = Vector((float(rc[0]), float(rc[1]), float(rc[2])))
                a_xz = Vector((rd.x, 0.0, rd.z))
                if a_xz.length > 1e-4:
                    v = a_xz.normalized().cross(Vector((0.0, -1.0, 0.0))).normalized()
                else:
                    v = Vector((0.0, 0.0, -1.0)) if is_left else Vector((0.0, 0.0, 1.0))
            else:
                v = Vector((0.0, 0.0, -1.0)) if is_left else Vector((0.0, 0.0, 1.0))
        elif "thigh" in role or "shin" in role:
            v = Vector((-1.0, 0.0, 0.0))
        else:
            v = Vector((1.0, 0.0, 0.0))
    elif axis_code == "BEND_KNEE":
        v = Vector((1.0, 0.0, 0.0))
    elif axis_code == "REACH_ACROSS":
        v = Vector((0.0, 0.25, -0.968)).normalized() if is_left else Vector((0.0, -0.25, 0.968)).normalized()
    elif axis_code == "TWIST":
        v = Vector((0.0, 0.0, 1.0))
    else:
        v = Vector((1.0, 0.0, 0.0))
    if orient is not None and not orient.is_canonical:
        import numpy as np
        rot = orient.from_canonical_vecs(np.array([[v.x, v.y, v.z]], dtype=np.float64))[0]
        return Vector((float(rot[0]), float(rot[1]), float(rot[2]))).normalized()
    return v


def _set_pb_local_quat(pb, q_local):
    mode = pb.rotation_mode
    if mode == "QUATERNION":
        pb.rotation_quaternion = q_local
    elif mode == "AXIS_ANGLE":
        axis, angle = q_local.to_axis_angle()
        pb.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
    else:
        pb.rotation_euler = q_local.to_euler(mode)


def apply_pose_definition_full(armature_obj, bone_roles, pose_id, saved_pose, *, orient=None):
    """Apply a yaw-invariant pose definition; return ``(primary_bone, primary_q, role_quats_dict)``."""
    from mathutils import Quaternion

    restore_pose(armature_obj, None, (saved_pose, None))
    if armature_obj is None or armature_obj.pose is None or pose_id not in POSE_DEFINITIONS:
        return None, None, {}

    _cat, primary_role, rotations = POSE_DEFINITIONS[pose_id]
    mw = armature_obj.matrix_world
    primary_info = (None, None)
    role_quats = {}

    for role, axis_code, degrees in rotations:
        bone_name = bone_roles.get(role)
        if not bone_name:
            continue
        pb = armature_obj.pose.bones.get(bone_name)
        rest_b = armature_obj.data.bones.get(bone_name)
        if pb is None or rest_b is None:
            continue
        rest_dir_w = mw.to_3x3() @ (rest_b.tail_local - rest_b.head_local)
        eff_deg = (
            calibrated_adduct_to_side_degrees(rest_dir_w, degrees, orient=orient, is_left=role.endswith("_l"))
            if axis_code == "ADDUCT_TO_SIDE" else float(degrees)
        )
        w_axis = _world_axis_for_action(role, axis_code, orient=orient, rest_dir_world=rest_dir_w)
        r_world = (mw @ rest_b.matrix_local).to_3x3().normalized()
        try:
            local_axis = (r_world.inverted() @ w_axis).normalized()
        except ValueError:
            local_axis = w_axis
        q_local = Quaternion(local_axis, math.radians(eff_deg))
        _set_pb_local_quat(pb, q_local)
        role_quats[role] = (bone_name, q_local)
        if role == primary_role or primary_info[0] is None:
            primary_info = (bone_name, q_local)
    return primary_info[0], primary_info[1], role_quats


def apply_pose_definition(armature_obj, bone_roles, pose_id, saved_pose, *, orient=None):
    """Backwards-compatible 2-tuple wrapper returning ``(primary_bone, primary_q)``."""
    bname, qloc, _rq = apply_pose_definition_full(armature_obj, bone_roles, pose_id, saved_pose, orient=orient)
    return bname, qloc


def verify_pose_applied(armature_obj, bone_name, rest_matrices, expected_q):
    """Verify evaluated pose bone actually rotated after ``view_layer.update()`` (catches locked/driven rigs)."""
    if armature_obj is None or not bone_name or expected_q is None:
        return True
    exp_ang = abs(float(expected_q.angle))
    if exp_ang < 0.05:
        return True
    pb = armature_obj.pose.bones.get(bone_name)
    r0 = rest_matrices.get(bone_name)
    if pb is None or r0 is None:
        return True
    try:
        actual_ang = abs(float((r0.inverted() @ pb.matrix.to_3x3()).to_quaternion().angle))
    except ValueError:
        return True
    return actual_ang >= min(0.08, exp_ang * 0.25)


def world_push_to_rest_local(garment_obj, armature_obj, push_world, *, rest_world=None, eval_world=None, edges=None):
    """Map posed world-space push vectors into garment rest local space (DQ, LBS, or arbitrary deform stack)."""
    import numpy as np

    n = len(garment_obj.data.vertices)
    if len(push_world) != n:
        return np.zeros((n, 3), dtype=np.float64)

    check_invertible_matrix(garment_obj.matrix_world, garment_obj.name)
    gw_inv3 = np.array(garment_obj.matrix_world.to_3x3().inverted(), dtype=np.float64)
    out = np.zeros((n, 3), dtype=np.float64)
    nz_idx = np.flatnonzero(np.linalg.norm(push_world, axis=1) > 1e-6)
    if len(nz_idx) == 0:
        return out

    # Arbitrary non-Armature deformer stack (LATTICE, SIMPLE_DEFORM, CORRECTIVE_SMOOTH, SURFACE_DEFORM, etc.):
    if (
        rest_world is not None and eval_world is not None and edges is not None
        and len(eval_world) == n and len(rest_world) == n
        and garment_extra_deform_modifiers(garment_obj)
    ):
        return invert_push_via_one_ring_jacobian(rest_world, eval_world, edges, push_world, gw_inv3)

    if armature_obj is None or armature_obj.pose is None:
        out[nz_idx] = push_world[nz_idx] @ gw_inv3.T
        return out

    check_invertible_matrix(armature_obj.matrix_world, armature_obj.name)
    arm_w = armature_obj.matrix_world
    arm_w_inv = arm_w.inverted()
    vg_to_deform = {}
    for vg in garment_obj.vertex_groups:
        pb = armature_obj.pose.bones.get(vg.name)
        rb = armature_obj.data.bones.get(vg.name)
        if pb is not None and rb is not None and rb.use_deform:
            try:
                rb_inv = rb.matrix_local.inverted()
            except ValueError:
                continue
            vg_to_deform[vg.index] = np.array((arm_w @ pb.matrix @ rb_inv @ arm_w_inv).to_3x3(), dtype=np.float64)

    verts = garment_obj.data.vertices
    if garment_uses_dual_quaternion(garment_obj, armature_obj):
        bone_dq_map = {gi: decompose_bone_rot_scale(dm) for gi, dm in vg_to_deform.items()}
        m_inv = invert_dq_skinning_jacobians(
            nz_idx,
            lambda vi: ((g.group, float(g.weight)) for g in verts[vi].groups),
            bone_dq_map,
        )
    else:
        k_n = len(nz_idx)
        mats = np.broadcast_to(np.eye(3, dtype=np.float64), (k_n, 3, 3)).copy()
        for k, vi in enumerate(nz_idx):
            m = np.zeros((3, 3), dtype=np.float64)
            wsum = 0.0
            for g in verts[int(vi)].groups:
                dm = vg_to_deform.get(g.group)
                if dm is not None and g.weight > 1e-6:
                    m += dm * float(g.weight)
                    wsum += float(g.weight)
            if wsum > 1e-6:
                mats[k] = m / wsum
        try:
            u, s, vt = np.linalg.svd(mats)
            s_inv = np.where(s > 0.1, 1.0 / np.maximum(s, 0.1), 0.0)
            m_inv = np.einsum("nij,nj,nkj->nik", np.swapaxes(vt, 1, 2), s_inv, u)
        except np.linalg.LinAlgError:
            m_inv = np.broadcast_to(np.eye(3, dtype=np.float64), (k_n, 3, 3))

    pw_nz = push_world[nz_idx]
    rest_l = np.einsum("nij,nj->ni", m_inv, pw_nz) @ gw_inv3.T
    ref_l = pw_nz @ gw_inv3.T
    r_norm = np.linalg.norm(rest_l, axis=1)
    max_norm = 3.0 * np.linalg.norm(ref_l, axis=1)
    over = (r_norm > max_norm) & (r_norm > 1e-12)
    if np.any(over):
        rest_l[over] *= (max_norm[over] / r_norm[over])[:, None]
    out[nz_idx] = rest_l
    return out


def smooth_rest_delta(delta, edges, cloth_mask, rigid_islands, *, border_verts=None, max_push_m=None):
    """Apply smooth 3-ring Gaussian/Laplacian falloff to push deltas, guarding open borders & rigid islands."""
    import numpy as np

    d = np.asarray(delta, dtype=np.float64).copy()
    n = len(d)
    if max_push_m is not None and max_push_m > 0.0 and n > 0:
        mags = np.linalg.norm(d, axis=1)
        over = mags > float(max_push_m)
        if np.any(over):
            d[over] *= (float(max_push_m) / mags[over])[:, None]

    if len(edges) > 0 and n > 0:
        e = np.asarray(edges, dtype=np.int32).reshape(-1, 2)
        e = e[(e[:, 0] >= 0) & (e[:, 0] < n) & (e[:, 1] >= 0) & (e[:, 1] < n)]
        e = e[cloth_mask[e[:, 0]] & cloth_mask[e[:, 1]]]
        if len(e) > 0:
            orig_mags = np.linalg.norm(d, axis=1)
            pushed = orig_mags > 1e-6
            if np.any(pushed):
                i0, i1 = e[:, 0], e[:, 1]
                deg = np.zeros(n, dtype=np.float64)
                np.add.at(deg, i0, 1.0)
                np.add.at(deg, i1, 1.0)
                has_deg = (deg > 0.0) & cloth_mask
                orig_dir = np.zeros_like(d)
                orig_dir[pushed] = d[pushed] / orig_mags[pushed, None]
                for falloff in (0.65, 0.50, 0.35):
                    acc = np.zeros_like(d)
                    np.add.at(acc, i0, d[i1])
                    np.add.at(acc, i1, d[i0])
                    avg = np.zeros_like(d)
                    avg[has_deg] = acc[has_deg] / deg[has_deg, None]
                    ring = (~pushed) & has_deg
                    if np.any(ring):
                        d[ring] = (1.0 - falloff) * d[ring] + falloff * avg[ring]
                    pm = pushed & has_deg
                    if np.any(pm):
                        sm = 0.65 * d[pm] + 0.35 * avg[pm]
                        proj = np.sum(sm * orig_dir[pm], axis=1)
                        d[pm] = sm + orig_dir[pm] * np.maximum(0.0, orig_mags[pm] - proj)[:, None]
                if border_verts is not None and len(border_verts) > 0:
                    bmask = np.zeros(n, dtype=bool)
                    bmask[border_verts] = True
                    bm_unpushed = bmask & (~pushed) & has_deg
                    if np.any(bm_unpushed):
                        d[bm_unpushed] *= 0.55

    for comp in rigid_islands:
        if not comp:
            continue
        idx = np.asarray(comp, dtype=np.int32)
        mags = np.linalg.norm(d[idx], axis=1)
        if float(np.max(mags)) > 1e-6:
            d[idx] = d[idx[int(np.argmax(mags))]][None, :]
    return d


def _seg_dist_u(pts, head, tail):
    import numpy as np

    h = np.asarray(head, dtype=np.float64)
    ab = np.asarray(tail, dtype=np.float64) - h
    u_raw = ((pts - h) @ ab) / max(float(np.dot(ab, ab)), 1e-10)
    u = np.clip(u_raw, 0.0, 1.0)
    return np.sum((pts - (h[None, :] + u[:, None] * ab[None, :])) ** 2, axis=1), u_raw


def classify_body_vertex_regions(body_verts, body_frame=None, bones=None):
    """Classify rest-pose body vertices into ``BODY_REGIONS`` integer IDs (yaw-invariant)."""
    import numpy as np
    from .cloth_refit_frame import infer_body_frame

    verts = np.asarray(body_verts, dtype=np.float64)
    n = len(verts)
    if n == 0:
        return np.zeros(0, dtype=np.int16)
    frame = body_frame if body_frame is not None else infer_body_frame(verts, bones)
    orient = getattr(frame, "orient", None)
    vc = orient.to_canonical(verts) if (orient is not None and not orient.is_canonical) else verts
    bones_c = orient.bones_to_canonical(bones or []) if (orient is not None and bones) else list(bones or ())
    by_name, roles = {b["name"]: b for b in bones_c}, frame.bone_roles or {}
    h = max(float(frame.height), 1e-4)
    cx, z0 = float(frame.center_x), float(frame.z_min)
    x, y, z = vc[:, 0], vc[:, 1], vc[:, 2]
    _scx, scy, srx, _sry = frame.sample_slice(z)

    rid = np.full(n, REGION_TO_ID["chest"], dtype=np.int16)
    z_pel = 0.5 * (frame.z_hip + frame.z_waist)
    rid[z < z_pel] = REGION_TO_ID["pelvis"]
    rid[(z >= z_pel) & (z < 0.5 * (frame.z_waist + frame.z_chest))] = REGION_TO_ID["abdomen"]
    rid[(z >= z_pel) & (z <= frame.z_neck) & (y > scy + 0.008 * h)] = REGION_TO_ID["back"]
    rid[(z > frame.z_shoulder + 0.015 * h) & (z <= frame.z_neck + 0.03 * h) & (np.abs(x - cx) < frame.shoulder_half_x * 0.72)] = REGION_TO_ID["neck"]
    rid[z > frame.z_neck + 0.03 * h] = REGION_TO_ID["head"]

    leg_m = z < frame.z_crotch
    if np.any(leg_m):
        for side, cond in (("l", leg_m & (x >= cx)), ("r", leg_m & (x < cx))):
            if not np.any(cond):
                continue
            sb = by_name.get(roles.get("shin_" + side))
            zk = float(sb["head"][2]) if sb is not None else (z0 + 0.25 * h)
            za = float(sb["tail"][2]) if sb is not None else (z0 + 0.065 * h)
            rid[cond] = REGION_TO_ID["thigh_" + side]
            rid[cond & (z <= zk)] = REGION_TO_ID["shin_" + side]
            rid[cond & (z <= za)] = REGION_TO_ID["foot_" + side]

    sh_hx = max(float(frame.shoulder_half_x), 0.06 * h)
    for side, sign in (("l", 1.0), ("r", -1.0)):
        lat = (x - cx) * sign
        rid[(z >= frame.z_shoulder - 0.018 * h) & (z <= frame.z_neck + 0.01 * h) & (lat >= sh_hx * 0.65)] = REGION_TO_ID["shoulder_" + side]
        ua_b, fa_b = by_name.get(roles.get("upper_arm_" + side)), by_name.get(roles.get("forearm_" + side))
        pit_hi = (float(ua_b["head"][2]) if ua_b is not None else frame.z_shoulder) - 0.008 * h
        rid[(z >= frame.z_shoulder - 0.11 * h) & (z < pit_hi) & (lat >= np.maximum(srx * 0.72, sh_hx * 0.68)) & (lat <= sh_hx * 1.38)] = REGION_TO_ID["underarm_" + side]
        if ua_b is not None:
            d2_ua, u_ua = _seg_dist_u(vc, ua_b["head"], ua_b["tail"])
            ar2 = max(0.065 * h, 0.08) ** 2
            in_ua = (d2_ua <= ar2) & (lat > sh_hx * 0.75) & (u_ua >= -0.15) & (u_ua <= 1.08)
            if fa_b is not None:
                d2_fa, u_fa = _seg_dist_u(vc, fa_b["head"], fa_b["tail"])
                in_fa = (d2_fa <= ar2) & (lat > sh_hx * 0.75) & (u_fa >= -0.08) & (u_fa <= 1.65)
                rid[in_ua & (d2_ua <= d2_fa)] = REGION_TO_ID["upper_arm_" + side]
                rid[in_ua & (u_ua < 0.34) & (z < pit_hi)] = REGION_TO_ID["underarm_" + side]
                rid[in_ua & (u_ua < 0.24) & (z >= pit_hi)] = REGION_TO_ID["shoulder_" + side]
                rid[in_fa & (d2_fa < d2_ua) & (u_fa <= 0.94)] = REGION_TO_ID["forearm_" + side]
                rid[in_fa & (d2_fa < d2_ua) & (u_fa > 0.94)] = REGION_TO_ID["hand_" + side]
            else:
                rid[in_ua] = REGION_TO_ID["upper_arm_" + side]
                rid[in_ua & (u_ua < 0.34) & (z < pit_hi)] = REGION_TO_ID["underarm_" + side]
        else:
            arm_m = (z <= frame.z_shoulder + 0.05 * h) & (z >= frame.z_crotch - 0.12 * h) & (lat > np.maximum(srx * 1.05, sh_hx * 0.92))
            if np.any(arm_m):
                ang = float(frame.arm_angle_l if side == "l" else frame.arm_angle_r)
                along = np.maximum(lat[arm_m] - sh_hx, 0.0) * math.cos(ang) + np.maximum(frame.z_shoulder - z[arm_m], 0.0) * math.sin(ang)
                frac, idx = along / max(float(np.max(along)), 0.08 * h), np.flatnonzero(arm_m)
                rid[idx] = REGION_TO_ID["upper_arm_" + side]
                rid[idx[(frac < 0.22) & (z[idx] < frame.z_shoulder - 0.01 * h)]] = REGION_TO_ID["underarm_" + side]
                rid[idx[(frac < 0.22) & (z[idx] >= frame.z_shoulder - 0.01 * h)]] = REGION_TO_ID["shoulder_" + side]
                rid[idx[(frac >= 0.48) & (frac < 0.80)]] = REGION_TO_ID["forearm_" + side]
                rid[idx[frac >= 0.80]] = REGION_TO_ID["hand_" + side]
    return rid


def regions_for_hit_tris(hit_tris, body_tris, body_vert_regions, *, fallback_points=None, body_frame=None):
    """Map hit body triangle indices (or fallback 3D points) to a sorted list of region names."""
    import numpy as np

    found = set()
    if hit_tris and body_vert_regions is not None and len(body_tris) > 0:
        n_v, n_t = len(body_vert_regions), len(body_tris)
        for ti in hit_tris:
            if 0 <= ti < n_t:
                for vi in body_tris[ti]:
                    if 0 <= int(vi) < n_v:
                        found.add(BODY_REGIONS[int(body_vert_regions[int(vi)])])
    if not found and fallback_points is not None and len(fallback_points) > 0 and body_frame is not None:
        for r in np.unique(classify_body_vertex_regions(np.asarray(fallback_points, dtype=np.float64), body_frame)):
            found.add(BODY_REGIONS[int(r)])
    return sorted(found)
