# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Low-level Blender F-Curve, slot-binding, and world-space transform helpers for Animator Path Timing."""

from contextlib import contextmanager

import bpy
from mathutils import Matrix, Vector

from . import (
    anim_channels,
    animator_path_timing_math as ptm,
    animator_pivot_xform as px,
    animator_trails_sampling as tr_samp,
)


@contextmanager
def _preserve_frame(scene, view_layer=None):
    orig_frame = int(scene.frame_current)
    orig_subframe = float(getattr(scene, "frame_subframe", 0.0))
    try:
        yield
    finally:
        tr_samp._restore_scene_frame(scene, orig_frame, orig_subframe, view_layer)


def _scene_fps(scene):
    return tr_samp._scene_fps(scene)


def _scene_unit_scale(scene):
    return tr_samp._scene_unit_scale(scene)


def _bone_path_prefix(bone_name):
    if not bone_name:
        return ""
    esc = bpy.utils.escape_identifier(bone_name) if hasattr(bpy.utils, "escape_identifier") else str(bone_name).replace("\\", "\\\\").replace('"', '\\"')
    return f'pose.bones["{esc}"].'  # i18n: Blender RNA data path


def _resolve_target_bone(target_obj, bone_name="", *, allow_armature_object=False):
    bname = str(bone_name or "").strip()
    if target_obj.type != "ARMATURE":
        return ""
    if bname == "__OBJECT__" and allow_armature_object:
        return ""
    if bname:
        if bname not in target_obj.pose.bones:
            raise ValueError(f"Bone {bname!r} not found on armature {target_obj.name!r}")
        return bname
    if target_obj.data.bones.active is not None:
        return target_obj.data.bones.active.name
    if target_obj.data.bones:
        return target_obj.data.bones[0].name
    if allow_armature_object:
        return ""
    raise ValueError(f"Armature {target_obj.name!r} has no pose bones")


def _check_location_writable(target_obj, bone_name):
    if target_obj.type == "ARMATURE" and bone_name:
        pb = target_obj.pose.bones[bone_name]
        if pb.bone.use_connect:
            raise ValueError(
                f"CONNECTED_FK_REQUIRES_SOLVE: Bone {bone_name!r} is connected to its parent so its location cannot be re-timed directly; "
                "target its IK control or root bone, or use native easing (preserve_path_shape=False)."
            )
        if all(bool(v) for v in pb.lock_location):
            raise ValueError(f"NO_EDITABLE_LOCATION: All location axes on bone {bone_name!r} are locked.")
    else:
        if all(bool(v) for v in target_obj.lock_location):
            raise ValueError(f"NO_EDITABLE_LOCATION: All location axes on {target_obj.name!r} are locked.")


def _strict_channelbag(target_obj, *, ensure=False):
    ad = getattr(target_obj, "animation_data", None)
    if ad is None or ad.action is None:
        return None
    bag = anim_channels.channelbag(target_obj, ensure=ensure)
    if bag is not None:
        return bag
    if getattr(ad.action, "layers", None) is not None and len(ad.action.layers) > 0:
        if getattr(ad, "action_slot", None) is not None:
            return None
    return ad.action if hasattr(ad.action, "fcurves") else None


def _active_binding_identity(target_obj, *, live_action_name=None):
    """Return canonical Action / slot / layer identity for ownership checks."""
    ad = getattr(target_obj, "animation_data", None)
    if ad is None or ad.action is None:
        return {"action_name": "", "slot_identifier": "", "layer_name": ""}
    action = ad.action
    act_name = str(live_action_name) if live_action_name else str(action.name)
    slot = getattr(ad, "action_slot", None)
    slot_id = str(getattr(slot, "identifier", "") or getattr(ad, "last_slot_identifier", "") or "")
    layer = anim_channels.active_layer(action) if getattr(action, "layers", None) is not None else None
    layer_name = str(getattr(layer, "name", "") or "")
    return {"action_name": act_name, "slot_identifier": slot_id, "layer_name": layer_name}


def _ensure_safe_action_slot(target_obj, *, live_name=None):
    """Ensure ``target_obj`` has an Action and its own unshared OBJECT slot."""
    from .animator_leg_antipop_io import _ensure_action_and_safe_slot
    return _ensure_action_and_safe_slot(target_obj, live_name or target_obj.name)


def _target_fcurves_for_scope(target_obj, bone_name, channel_scope="LOCATION"):
    scope_u = str(channel_scope or "LOCATION").upper()
    if scope_u not in ptm.EASE_CHANNEL_SCOPES:
        raise ValueError(f"Unsupported channel_scope: {channel_scope!r}")
    prefix = _bone_path_prefix(bone_name)
    loc_dp = prefix + "location"
    rot_dps = {prefix + "rotation_euler", prefix + "rotation_quaternion", prefix + "rotation_axis_angle"}
    scl_dp = prefix + "scale"
    xform_dps = {loc_dp, scl_dp} | rot_dps

    out = []
    for fc in tr_samp._strict_active_slot_fcurves(target_obj):
        if getattr(fc, "lock", False) or getattr(fc, "mute", False):
            continue
        dp = fc.data_path or ""
        if bone_name and not dp.startswith(prefix):
            continue
        if not bone_name and dp.startswith("pose.bones["):
            continue
        if scope_u == "LOCATION" and dp != loc_dp:
            continue
        if scope_u == "ROTATION" and dp not in rot_dps:
            continue
        if scope_u == "SCALE" and dp != scl_dp:
            continue
        if scope_u == "TRANSFORMS" and dp not in xform_dps:
            continue
        out.append(fc)
    return out


def _location_segment_indices(target_obj, bone_name, fs, fe):
    """Find indices inside ``range(fs, fe + 1)`` where existing location keyframes sit."""
    want_dp = _bone_path_prefix(bone_name) + "location"
    idxs = set()
    for fc in tr_samp._strict_active_slot_fcurves(target_obj):
        if (fc.data_path or "") != want_dp:
            continue
        for kp in fc.keyframe_points:
            kf = int(round(float(kp.co.x)))
            if fs <= kf <= fe:
                idxs.add(kf - fs)
    return sorted(idxs)


def _clear_interior_subframe_location_keys(target_obj, bone_name, fs, fe):
    """Remove fractional sub-frame keys strictly inside ``(fs, fe)`` so baked integer keys interpolate cleanly."""
    want_dp = _bone_path_prefix(bone_name) + "location"
    removed = 0
    for fc in tr_samp._strict_active_slot_fcurves(target_obj):
        if (fc.data_path or "") != want_dp:
            continue
        kps = fc.keyframe_points
        to_del = []
        for idx, kp in enumerate(kps):
            x = float(kp.co.x)
            if fs + 1e-4 < x < fe - 1e-4 and abs(x - round(x)) > 1e-4:
                to_del.append(idx)
        for idx in reversed(to_del):
            kps.remove(kps[idx], fast=True)
            removed += 1
        if to_del:
            fc.update()
    return removed


def _set_range_bezier_auto_clamped(target_obj, bone_name, fs, fe, *, data_path_suffix="location"):
    """Ensure retimed dense keys in ``[fs, fe]`` use clean BEZIER AUTO_CLAMPED interpolation (no stale CONSTANT/BOUNCE)."""
    want_dp = _bone_path_prefix(bone_name) + data_path_suffix
    for fc in tr_samp._strict_active_slot_fcurves(target_obj):
        if (fc.data_path or "") != want_dp:
            continue
        touched = False
        for kp in fc.keyframe_points:
            x = float(kp.co.x)
            if fs - 1e-4 <= x <= fe - 1e-4:
                kp.interpolation = "BEZIER"
                if kp.handle_left_type not in ("FREE", "ALIGNED") or (x > fs + 1e-4):
                    kp.handle_left_type = "AUTO_CLAMPED"
                kp.handle_right_type = "AUTO_CLAMPED"
                touched = True
            elif abs(x - fe) <= 1e-4:
                kp.handle_left_type = "AUTO_CLAMPED"
                touched = True
        if touched:
            fc.update()


def _apply_native_ease_to_fcurve(fc, fs, fe, preset_id, custom_bezier=None):
    """Apply an easing preset directly onto native Blender keyframes in ``[fs, fe]`` without baking."""
    kps = list(fc.keyframe_points)
    in_range = [i for i, kp in enumerate(kps) if fs - 1e-4 <= float(kp.co.x) <= fe + 1e-4]
    if len(in_range) < 2:
        return 0
    if custom_bezier is not None:
        bez = ptm.validate_custom_bezier(custom_bezier)
        spec = None
    else:
        spec = ptm.EASE_PRESET_SPECS[preset_id]
        bez = spec["bezier"]

    # Freeze existing handles across affected keys so boundary exterior segments never jolt.
    saved = [
        (
            float(kps[i].handle_left.x), float(kps[i].handle_left.y), str(kps[i].handle_left_type),
            float(kps[i].handle_right.x), float(kps[i].handle_right.y), str(kps[i].handle_right_type),
        )
        for i in in_range
    ]
    modified = 0
    for seg_i in range(len(in_range) - 1):
        i0, i1 = in_range[seg_i], in_range[seg_i + 1]
        kp0, kp1 = kps[i0], kps[i1]
        f0, v0 = float(kp0.co.x), float(kp0.co.y)
        f1, v1 = float(kp1.co.x), float(kp1.co.y)
        dx, dy = f1 - f0, v1 - v0
        if dx <= 1e-6:
            continue

        if custom_bezier is None and preset_id == "LINEAR":
            kp0.interpolation = "LINEAR"
            modified += 1
        elif bez is None:
            # Blender ELASTIC/BOUNCE: skip flat dy==0 segments so default amplitude never injects phantom oscillation!
            if abs(dy) <= 1e-8:
                kp0.interpolation = "LINEAR"
                modified += 1
                continue
            kp0.interpolation = spec["interpolation"]
            if hasattr(kp0, "easing"):
                kp0.easing = spec["easing"]
            if spec["interpolation"] == "ELASTIC":
                # amplitude=0.0 lets Blender scale amplitude strictly to |dy|; deterministic period scales with dx.
                if hasattr(kp0, "amplitude"):
                    kp0.amplitude = 0.0
                if hasattr(kp0, "period"):
                    kp0.period = max(1.0, dx * 0.3)
            modified += 1
        else:
            x1, y1, x2, y2 = bez
            hl0x, hl0y, hlt0, _, _, _ = saved[seg_i]
            _, _, _, hr1x, hr1y, hrt1 = saved[seg_i + 1]
            kp0.interpolation = "BEZIER"
            if seg_i == 0:
                kp0.handle_left_type = "FREE"
                kp0.handle_left.x, kp0.handle_left.y = hl0x, hl0y
                if hlt0 in ("FREE", "VECTOR"):
                    kp0.handle_left_type = hlt0
            kp0.handle_right_type = "FREE"
            kp1.handle_left_type = "FREE"
            if seg_i == len(in_range) - 2:
                kp1.handle_right_type = "FREE"
                kp1.handle_right.x, kp1.handle_right.y = hr1x, hr1y
                if hrt1 in ("FREE", "VECTOR"):
                    kp1.handle_right_type = hrt1
            kp0.handle_right.x = f0 + x1 * dx
            kp0.handle_right.y = v0 + y1 * dy
            kp1.handle_left.x = f0 + x2 * dx
            kp1.handle_left.y = v0 + y2 * dy
            modified += 1
    fc.update()
    return modified


def _sample_world_matrices_subsampled(scene, target_obj, bone_name, fs, fe, vl, sub_steps=1):
    """Sample world matrices at integer frames (and optional ``sub_steps`` subdivisions per frame)."""
    sub = max(1, int(sub_steps))
    mats = []
    frame_mats = []
    n_frames = fe - fs + 1
    for i in range(n_frames):
        f = fs + i
        k_max = sub if i < n_frames - 1 else 1
        for k in range(k_max):
            sub_f = float(k) / float(sub)
            try:
                scene.frame_set(f, subframe=sub_f)
            except TypeError:
                scene.frame_set(f)
            vl.update()
            m = px._read_world_matrix(target_obj, bone_name=bone_name)
            mats.append(m)
            if k == 0:
                frame_mats.append(m)
    return frame_mats, mats


def _write_location_only_world(target_obj, want_world_pos, frame, *, bone_name="", view_layer=None):
    """Write ONLY location to hit ``want_world_pos`` without touching rotation or scale channels."""
    if target_obj.type == "ARMATURE" and bone_name:
        pb = target_obj.pose.bones[bone_name]
        cur_w = (target_obj.matrix_world @ pb.matrix).copy()
        delta_w = Vector(want_world_pos) - cur_w.translation
        m3 = tr_samp._location_basis_to_world_3x3(target_obj, bone_name=bone_name)
        dloc = ptm.world_delta_to_local_3d((float(delta_w.x), float(delta_w.y), float(delta_w.z)), m3)
        pb.location = pb.location + Vector(dloc)
        if view_layer is not None:
            view_layer.update()
        ok = pb.keyframe_insert(data_path="location", frame=int(frame))
    else:
        cur_w = target_obj.matrix_world.copy()
        delta_w = Vector(want_world_pos) - cur_w.translation
        m3 = tr_samp._location_basis_to_world_3x3(target_obj)
        dloc = ptm.world_delta_to_local_3d((float(delta_w.x), float(delta_w.y), float(delta_w.z)), m3)
        target_obj.location = target_obj.location + Vector(dloc)
        if view_layer is not None:
            view_layer.update()
        ok = target_obj.keyframe_insert(data_path="location", frame=int(frame))
    if not ok:
        raise ValueError(f"Failed to insert location keyframe at frame {int(frame)} on {bone_name or target_obj.name!r}")


def _write_continuous_rotation_world(
    target_obj, rot_mat3_tuple, frame, *, bone_name="", prev_euler=None, prev_quat=None, view_layer=None,
):
    """Write ONLY rotation to hit world 3x3 ``rot_mat3_tuple`` with range-local continuity (no exterior rewrite)."""
    rot4 = Matrix((
        (rot_mat3_tuple[0][0], rot_mat3_tuple[0][1], rot_mat3_tuple[0][2], 0.0),
        (rot_mat3_tuple[1][0], rot_mat3_tuple[1][1], rot_mat3_tuple[1][2], 0.0),
        (rot_mat3_tuple[2][0], rot_mat3_tuple[2][1], rot_mat3_tuple[2][2], 0.0),
        (0.0, 0.0, 0.0, 1.0),
    ))
    is_bone = target_obj.type == "ARMATURE" and bool(bone_name)
    ent = target_obj.pose.bones[bone_name] if is_bone else target_obj
    if is_bone:
        cur_w = (target_obj.matrix_world @ ent.matrix).copy()
        basis_now = ent.matrix_basis.copy()
        # Local basis rotation satisfying (parent_w @ local_rot) = world_rot:
        # cur_w = parent_w @ basis_now  =>  parent_w_rot = cur_w.to_3x3() @ basis_now.to_3x3().inv
        p_rot = cur_w.to_3x3() @ basis_now.to_3x3().inverted_safe()
        local_rot3 = p_rot.inverted_safe() @ rot4.to_3x3()
    else:
        cur_w = target_obj.matrix_world.copy()
        basis_now = target_obj.matrix_basis.copy()
        p_rot = cur_w.to_3x3() @ basis_now.to_3x3().inverted_safe()
        local_rot3 = p_rot.inverted_safe() @ rot4.to_3x3()

    # Orthonormalize local_rot3 cleanly (handles any non-uniform parent scale without negative-scale flip).
    q_local = local_rot3.normalized().to_quaternion().normalized()
    mode = str(ent.rotation_mode)
    new_euler = prev_euler
    new_quat = prev_quat

    if mode == "QUATERNION":
        if prev_quat is not None and q_local.dot(prev_quat) < 0.0:
            q_local = -q_local
        ent.rotation_quaternion = q_local
        new_quat = q_local.copy()
        rprop = "rotation_quaternion"
    elif mode == "AXIS_ANGLE":
        if prev_quat is not None and q_local.dot(prev_quat) < 0.0:
            q_local = -q_local
        ax, ang = q_local.to_axis_angle()
        ent.rotation_axis_angle = (float(ang), float(ax.x), float(ax.y), float(ax.z))
        new_quat = q_local.copy()
        rprop = "rotation_axis_angle"
    else:
        eul = q_local.to_euler(mode, prev_euler) if prev_euler is not None else q_local.to_euler(mode)
        ent.rotation_euler = eul
        new_euler = eul.copy()
        rprop = "rotation_euler"

    if view_layer is not None:
        view_layer.update()
    ok = ent.keyframe_insert(data_path=rprop, frame=int(frame))
    if not ok:
        raise ValueError(f"Failed to insert rotation keyframe at frame {int(frame)} on {bone_name or target_obj.name!r}")
    return new_euler, new_quat
