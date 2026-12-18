# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Face Travel Direction (+ Action-bound Rotation Backup/Restore) and read-only Motion Path Inspection."""

import json

from mathutils import Quaternion, Vector

from . import (
    animator_path_timing_math as ptm,
    animator_pivot_xform as px,
    animator_trails_sampling as tr_samp,
)
from .animator_path_timing_core import (
    _active_binding_identity,
    _bone_path_prefix,
    _ensure_safe_action_slot,
    _preserve_frame,
    _resolve_target_bone,
    _sample_world_matrices_subsampled,
    _scene_fps,
    _scene_unit_scale,
    _strict_channelbag,
    _write_continuous_rotation_world,
)
from .animator_repath_core import _action_frame_bounds


def _backup_key(bone_name):
    return str(bone_name) if bone_name else "__OBJECT__"


def _read_face_travel_backups(target_obj):
    if target_obj is None:
        return {}
    for prop in (ptm.FACE_TRAVEL_BACKUP_PROP, ptm.LEGACY_FACE_TRAVEL_BACKUP_PROP):
        if prop in target_obj:
            try:
                raw = json.loads(str(target_obj[prop]))
                if isinstance(raw, dict):
                    return raw
            except (TypeError, ValueError):
                return {}
    return {}


def _write_face_travel_backups(target_obj, backups):
    if ptm.LEGACY_FACE_TRAVEL_BACKUP_PROP in target_obj:
        del target_obj[ptm.LEGACY_FACE_TRAVEL_BACKUP_PROP]
    if backups:
        target_obj[ptm.FACE_TRAVEL_BACKUP_PROP] = json.dumps(backups, separators=(",", ":"))
    elif ptm.FACE_TRAVEL_BACKUP_PROP in target_obj:
        del target_obj[ptm.FACE_TRAVEL_BACKUP_PROP]


def has_face_travel_backup(target_obj, bone_name="", *, check_action_match=False, live_action_name=None):
    """Return True if ``target_obj`` / ``bone_name`` has a saved pre-Face-Travel rotation backup."""
    if target_obj is None:
        return False
    # Fast existence check before JSON parsing (called on card redraw!).
    if ptm.FACE_TRAVEL_BACKUP_PROP not in target_obj and ptm.LEGACY_FACE_TRAVEL_BACKUP_PROP not in target_obj:
        return False
    backups = _read_face_travel_backups(target_obj)
    key = _backup_key(bone_name)
    entry = backups.get(key)
    if entry is None and target_obj.type == "ARMATURE" and not bone_name and target_obj.data.bones.active is not None:
        entry = backups.get(_backup_key(target_obj.data.bones.active.name))
    if not isinstance(entry, dict):
        return False
    if not check_action_match:
        return True
    return _backup_matches_current_binding(target_obj, entry, live_action_name=live_action_name)


def _backup_matches_current_binding(target_obj, entry, *, live_action_name=None):
    """Verify the active Action & Slot match the backup's owning Action/Slot before touching curves."""
    if int(entry.get("version", 1)) < 2:
        return True
    cur = _active_binding_identity(target_obj, live_action_name=live_action_name)
    saved_act = str(entry.get("action_name") or "")
    saved_slot = str(entry.get("slot_identifier") or "")
    # If the object originally had no Action, Face Travel created one whose name was stored in created_action_name.
    owner_act = saved_act or str(entry.get("owner_action_name") or "")
    if owner_act and cur["action_name"] and cur["action_name"] != owner_act:
        return False
    if saved_slot and cur["slot_identifier"] and cur["slot_identifier"] != saved_slot:
        return False
    return True


def _rotation_fcurves_for_target(target_obj, bone_name):
    prefix = _bone_path_prefix(bone_name)
    rot_paths = {prefix + "rotation_euler", prefix + "rotation_quaternion", prefix + "rotation_axis_angle"}
    return [fc for fc in tr_samp._strict_active_slot_fcurves(target_obj) if (fc.data_path or "") in rot_paths]


def _serialize_rotation_backup(target_obj, bone_name, *, fs, fe, live_action_name=None):
    ent = target_obj.pose.bones[bone_name] if bone_name else target_obj
    ad = getattr(target_obj, "animation_data", None)
    bind = _active_binding_identity(target_obj, live_action_name=live_action_name)
    curves = []
    for fc in _rotation_fcurves_for_target(target_obj, bone_name):
        pts = [
            {
                "x": float(kp.co.x),
                "y": float(kp.co.y),
                "hlx": float(kp.handle_left.x),
                "hly": float(kp.handle_left.y),
                "hrx": float(kp.handle_right.x),
                "hry": float(kp.handle_right.y),
                "hlt": str(kp.handle_left_type),
                "hrt": str(kp.handle_right_type),
                "interp": str(kp.interpolation),
                "easing": str(getattr(kp, "easing", "AUTO")),
                "type": str(getattr(kp, "type", "KEYFRAME")),
                "back": float(getattr(kp, "back", 0.0)),
                "amplitude": float(getattr(kp, "amplitude", 0.0)),
                "period": float(getattr(kp, "period", 0.0)),
            }
            for kp in fc.keyframe_points
        ]
        curves.append({"data_path": fc.data_path, "array_index": int(fc.array_index), "keys": pts})
    return {
        "version": 2,
        "action_name": bind["action_name"],
        "owner_action_name": bind["action_name"],
        "slot_identifier": bind["slot_identifier"],
        "layer_name": bind["layer_name"],
        "had_anim_data": ad is not None,
        "had_action": bool(ad is not None and ad.action is not None),
        "frame_start": int(fs),
        "frame_end": int(fe),
        "rotation_mode": str(ent.rotation_mode),
        "euler": [float(v) for v in ent.rotation_euler],
        "quat": [float(v) for v in ent.rotation_quaternion],
        "axis_angle": [float(v) for v in ent.rotation_axis_angle],
        "curves": curves,
    }


def apply_face_travel_direction(
    scene,
    target_obj,
    *,
    bone_name="",
    frame_start=None,
    frame_end=None,
    forward_axis="+Y",
    up_axis="+Z",
    full_3d=False,
    bank_strength=0.0,
    smoothing=1,
    view_layer=None,
    live_name=None,
    live_action_name=None,
):
    """Automatically orient ``target_obj`` (or ``bone_name``) to face its travel direction with Action-bound restore."""
    if target_obj is None:
        raise ValueError("Face Travel Direction requires a target object")
    px._check_not_linked(target_obj)
    fwd_k, up_k = ptm.validate_axis_pair(forward_axis, up_axis)
    vl = view_layer or scene.view_layers[0]
    bname = _resolve_target_bone(target_obj, bone_name, allow_armature_object=(bone_name == "__OBJECT__"))
    a0, a1 = _action_frame_bounds(target_obj, scene)
    fs = int(a0 if frame_start is None else frame_start)
    fe = int(a1 if frame_end is None else frame_end)
    if fe <= fs:
        raise ValueError("Face Travel Direction requires frame_end > frame_start")

    frames = list(range(fs, fe + 1))
    fps = _scene_fps(scene)
    unit_scale = _scene_unit_scale(scene)
    created_action = None

    with _preserve_frame(scene, vl):
        # Sample positions and solve orientations BEFORE mutating action/backup so stationary paths fail cleanly.
        orig_mats, _ = _sample_world_matrices_subsampled(scene, target_obj, bname, fs, fe, vl, sub_steps=1)
        pts = [(float(m.translation.x), float(m.translation.y), float(m.translation.z)) for m in orig_mats]
        orient = ptm.compute_travel_orientations_detailed(
            pts,
            forward_axis=fwd_k,
            up_axis=up_k,
            full_3d=full_3d,
            bank_strength=bank_strength,
            smoothing=smoothing,
            fps=fps,
            unit_scale=unit_scale,
        )
        rot_mats = orient["mats"]

        # Capture Action/slot-bound backup on first application for this target+Action+Slot.
        backups = _read_face_travel_backups(target_obj)
        bkey = _backup_key(bname)
        existing_entry = backups.get(bkey)
        need_new_backup = (
            not isinstance(existing_entry, dict)
            or not _backup_matches_current_binding(target_obj, existing_entry, live_action_name=live_action_name)
        )
        if need_new_backup:
            backups[bkey] = _serialize_rotation_backup(
                target_obj, bname, fs=fs, fe=fe, live_action_name=live_action_name,
            )

        action, created_action = _ensure_safe_action_slot(target_obj, live_name=live_name)
        if need_new_backup:
            # Record owner Action/slot name after action creation so restore verifies ownership even if originally unkeyed.
            bind_after = _active_binding_identity(target_obj, live_action_name=live_action_name or (action.name if action else None))
            if not backups[bkey]["owner_action_name"]:
                backups[bkey]["owner_action_name"] = bind_after["action_name"]
            if not backups[bkey]["slot_identifier"]:
                backups[bkey]["slot_identifier"] = bind_after["slot_identifier"]
            _write_face_travel_backups(target_obj, backups)

        # Anchor Euler/Quaternion continuity against frame fs-1 if it precedes the edited range.
        ent = target_obj.pose.bones[bname] if bname else target_obj
        prev_eul = None
        prev_q = None
        if fs > int(scene.frame_start):
            scene.frame_set(fs - 1)
            vl.update()
            if ent.rotation_mode == "QUATERNION":
                prev_q = ent.rotation_quaternion.copy().normalized()
            elif ent.rotation_mode == "AXIS_ANGLE":
                aa = ent.rotation_axis_angle
                prev_q = Quaternion(Vector((aa[1], aa[2], aa[3])), float(aa[0])).normalized()
            else:
                prev_eul = ent.rotation_euler.copy()

        for idx, f in enumerate(frames):
            scene.frame_set(f)
            vl.update()
            prev_eul, prev_q = _write_continuous_rotation_world(
                target_obj, rot_mats[idx], f, bone_name=bname, prev_euler=prev_eul, prev_quat=prev_q, view_layer=vl,
            )

    warnings = []
    if orient["stationary_frames"] > 0:
        warnings.append("STATIONARY_FRAMES")
    if orient["heading_reversals"] > 0:
        warnings.append("HEADING_REVERSAL")
    if not need_new_backup:
        warnings.append("BACKUP_REUSED")

    return {
        "target_object": target_obj.name,
        "bone_name": bname,
        "frame_start": fs,
        "frame_end": fe,
        "frames_modified": len(frames),
        "forward_axis": fwd_k,
        "up_axis": up_k,
        "full_3d": bool(full_3d),
        "bank_strength": round(float(bank_strength), 4),
        "max_bank_deg": orient["max_bank_deg"],
        "stationary_frames": orient["stationary_frames"],
        "heading_reversals": orient["heading_reversals"],
        "backup_saved": bool(need_new_backup),
        "backup_status": "CREATED" if need_new_backup else "REUSED_ORIGINAL",
        "warnings": warnings,
        "verified": True,
        "created_action": created_action,
    }


def restore_face_travel_direction(scene, target_obj, *, bone_name="", view_layer=None, live_action_name=None):
    """Restore original rotation keyframes and static rotation captured before ``apply_face_travel_direction``."""
    if target_obj is None:
        raise ValueError("Restore rotation requires a target object")
    px._check_not_linked(target_obj)
    vl = view_layer or scene.view_layers[0]
    bname = _resolve_target_bone(target_obj, bone_name, allow_armature_object=(bone_name == "__OBJECT__"))
    backups = _read_face_travel_backups(target_obj)
    bkey = _backup_key(bname)
    entry = backups.get(bkey)
    if not isinstance(entry, dict):
        raise ValueError(f"No saved pre-Face-Travel rotation backup for {bname or target_obj.name!r}")

    if not _backup_matches_current_binding(target_obj, entry, live_action_name=live_action_name):
        owner = entry.get("owner_action_name") or entry.get("action_name") or "?"
        cur_bind = _active_binding_identity(target_obj, live_action_name=live_action_name)
        raise ValueError(
            f"BACKUP_ACTION_MISMATCH: Rotation backup belongs to Action {owner!r} (slot {entry.get('slot_identifier')!r}), "
            f"not active Action {cur_bind['action_name']!r} (slot {cur_bind['slot_identifier']!r}). "
            "Switch back to the original Action before restoring."
        )

    ent = target_obj.pose.bones[bname] if bname else target_obj
    bag = _strict_channelbag(target_obj, ensure=False)
    existing_rot_fcs = _rotation_fcurves_for_target(target_obj, bname)
    saved_map = {(c["data_path"], int(c["array_index"])): c["keys"] for c in (entry.get("curves") or ())}

    removed_curves = 0
    for fc in list(existing_rot_fcs):
        key = (fc.data_path, int(fc.array_index))
        if key not in saved_map:
            if bag is not None and hasattr(bag, "fcurves"):
                bag.fcurves.remove(fc)
                removed_curves += 1
            else:
                while len(fc.keyframe_points) > 0:
                    fc.keyframe_points.remove(fc.keyframe_points[-1], fast=True)
                fc.update()

    restored_keys = 0
    for (dp, idx), keys in saved_map.items():
        fc = next(
            (c for c in _rotation_fcurves_for_target(target_obj, bname) if c.data_path == dp and int(c.array_index) == idx),
            None,
        )
        if fc is None and bag is not None and hasattr(bag, "fcurves"):
            fc = bag.fcurves.new(data_path=dp, index=idx)
        if fc is None:
            continue
        kps = fc.keyframe_points
        while len(kps) > 0:
            kps.remove(kps[-1], fast=True)
        for k in keys:
            kp = kps.insert(float(k["x"]), float(k["y"]), options={"FAST"})
            kp.interpolation = str(k.get("interp", "BEZIER"))
            kp.handle_left_type = "FREE"
            kp.handle_right_type = "FREE"
            kp.handle_left.x, kp.handle_left.y = float(k["hlx"]), float(k["hly"])
            kp.handle_right.x, kp.handle_right.y = float(k["hrx"]), float(k["hry"])
            kp.handle_left_type = str(k.get("hlt", "AUTO_CLAMPED"))
            kp.handle_right_type = str(k.get("hrt", "AUTO_CLAMPED"))
            if hasattr(kp, "easing"):
                kp.easing = str(k.get("easing", "AUTO"))
            if hasattr(kp, "type") and "type" in k:
                kp.type = str(k["type"])
            for attr in ("back", "amplitude", "period"):
                if hasattr(kp, attr) and attr in k:
                    setattr(kp, attr, float(k[attr]))
            restored_keys += 1
        fc.update()

    static_rot = {
        "bone_name": bname,
        "rotation_mode": str(entry.get("rotation_mode", ent.rotation_mode)),
        "euler": [float(v) for v in entry.get("euler", ent.rotation_euler)],
        "quat": [float(v) for v in entry.get("quat", ent.rotation_quaternion)],
        "axis_angle": [float(v) for v in entry.get("axis_angle", ent.rotation_axis_angle)],
    }
    ent.rotation_mode = static_rot["rotation_mode"]
    ent.rotation_euler = tuple(static_rot["euler"])
    ent.rotation_quaternion = tuple(static_rot["quat"])
    ent.rotation_axis_angle = tuple(static_rot["axis_angle"])

    backups.pop(bkey, None)
    _write_face_travel_backups(target_obj, backups)

    with _preserve_frame(scene, vl):
        pass
    return {
        "target_object": target_obj.name,
        "bone_name": bname,
        "restored_keys": restored_keys,
        "removed_generated_curves": removed_curves,
        "restored_static_rotation": static_rot,
        "verified": True,
        "created_action": None,
    }


def inspect_motion_path(
    scene,
    target_obj,
    *,
    bone_name="",
    frame_start=None,
    frame_end=None,
    space="WORLD",
    view_layer=None,
    live_action_name=None,
):
    """Read-only motion path telemetry for coding agents and diagnostics (zero scene mutation)."""
    if target_obj is None:
        raise ValueError("Motion path inspection requires a target object")
    vl = view_layer or scene.view_layers[0]
    bname = _resolve_target_bone(target_obj, bone_name, allow_armature_object=(bone_name == "__OBJECT__"))
    a0, a1 = _action_frame_bounds(target_obj, scene)
    fs = int(a0 if frame_start is None else frame_start)
    fe = int(a1 if frame_end is None else frame_end)
    if fe <= fs:
        raise ValueError("Path inspection requires frame_end > frame_start")

    connected_bone = False
    writable_loc = True
    if target_obj.type == "ARMATURE" and bname:
        pb = target_obj.pose.bones[bname]
        connected_bone = bool(pb.bone.use_connect)
        writable_loc = (not connected_bone) and not all(bool(v) for v in pb.lock_location)
    else:
        writable_loc = not all(bool(v) for v in target_obj.lock_location)

    trail = tr_samp.sample_bone_motion_trail(
        scene, target_obj, bone_name=bname, frame_start=fs, frame_end=fe, view_layer=vl, space=space,
    )
    w_pts = [p for _f, p in trail["world_samples"]]
    cv = ptm.speed_uniformity_cv(w_pts)
    stats = trail["speed_stats"]
    orient = ptm.compute_travel_orientations_detailed(
        w_pts, fps=stats["fps"], unit_scale=stats["unit_scale"], allow_stationary=True,
    )
    speeds = trail["speeds_mps"]
    # Downsample speed_profile_mps cleanly to <= 64 entries for compact agent payloads.
    if len(speeds) > 64:
        profile = [speeds[int(round(i * (len(speeds) - 1) / 63.0))] for i in range(64)]
    else:
        profile = list(speeds)

    bind = _active_binding_identity(target_obj, live_action_name=live_action_name)
    has_backup = has_face_travel_backup(target_obj, bone_name=bname, check_action_match=False)
    backup_match = has_face_travel_backup(
        target_obj, bone_name=bname, check_action_match=True, live_action_name=live_action_name,
    )
    return {
        "target_object": target_obj.name,
        "bone_name": bname,
        "connected_bone": connected_bone,
        "writable_location": writable_loc,
        "action_name": bind["action_name"],
        "slot_identifier": bind["slot_identifier"],
        "layer_name": bind["layer_name"],
        "frame_start": fs,
        "frame_end": fe,
        "space": trail["space"],
        "fps": stats["fps"],
        "unit_scale": stats["unit_scale"],
        "path_length_m": stats["total_distance_m"],
        "min_mps": stats["min_mps"],
        "max_mps": stats["max_mps"],
        "avg_mps": stats["avg_mps"],
        "peak_frame": stats["peak_frame"],
        "speed_cv": round(float(cv), 5),
        "knot_frames": trail["knot_frames"][:64],
        "knot_count": len(trail["knot_frames"]),
        "editable_handles_count": len(trail["trail_handles"]),
        "stationary_frames": orient["stationary_frames"],
        "heading_reversals": orient["heading_reversals"],
        "has_face_travel_backup": has_backup,
        "backup_matches_action": backup_match,
        "speed_profile_mps": [{"frame": int(f), "mps": float(s)} for f, s in profile],
    }
