# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native kernels for ``anim_space_switch``, ``anim_rig_picker_build``, and ``anim_leg_antipop``."""

import re

from . import (
    anim_channels,
    animator_leg_antipop as leg_antipop,
    animator_space_switch as sw,
    animator_staged_commit as staged_commit,
    animator_trails_ghost as tg,
    hand_grab_keys,
)
from .refusal_codes import RefusalError

_STAGED_COPY_RE = re.compile(r"^__angelo_copy_[0-9a-fA-F]+_")
_MAX_RECEIPT_BUTTONS = 32


def _live_object_name(context, handle, staged_obj):
    if staged_obj is None:
        return ""
    originals = getattr(context, "originals", None)
    if isinstance(originals, dict):
        if handle and originals.get(handle) is not None:
            return originals[handle].name
        staged_uid = getattr(staged_obj, "session_uid", None)
        for h, staged in getattr(context, "objects", {}).items():
            if staged is staged_obj or (staged_uid is not None and getattr(staged, "session_uid", None) == staged_uid):
                orig = originals.get(h)
                if orig is not None:
                    return orig.name
    return _STAGED_COPY_RE.sub("", staged_obj.name)


def _find_skinned_mesh(context, arm_handle, staged_arm, live_arm_name):
    originals = getattr(context, "originals", None)
    live_arm = originals.get(arm_handle) if isinstance(originals, dict) else None
    arm_targets = {o for o in (staged_arm, live_arm) if o is not None}
    for o in getattr(getattr(context, "scene", None), "objects", ()):
        if o.type != "MESH":
            continue
        for mod in getattr(o, "modifiers", ()):
            if mod.type == "ARMATURE" and mod.object is not None:
                if mod.object in arm_targets or _STAGED_COPY_RE.sub("", mod.object.name) == live_arm_name:
                    return o
    return None


def _resolve_camera_for_stage(context):
    """Return the staged scene's camera, falling back read-only to the live owning scene's camera."""
    stage_scene = getattr(context, "scene", None)
    cam = getattr(stage_scene, "camera", None)
    if cam is not None:
        return cam
    try:
        import bpy
        win = getattr(getattr(bpy, "context", None), "window", None)
        win_scene = getattr(win, "scene", None) if win is not None else None
        if win_scene is not None and win_scene != stage_scene and getattr(win_scene, "camera", None) is not None:
            return win_scene.camera
        originals = getattr(context, "originals", None)
        if isinstance(originals, dict) and originals:
            orig_objs = [o for o in originals.values() if o is not None]
            for scn in getattr(bpy.data, "scenes", ()):
                if scn == stage_scene or getattr(scn, "camera", None) is None:
                    continue
                if any(o.name in scn.objects and scn.objects[o.name] == o for o in orig_objs):
                    return scn.camera
        live_scene = getattr(getattr(bpy, "context", None), "scene", None)
        if live_scene is not None and live_scene != stage_scene:
            return getattr(live_scene, "camera", None)
    except Exception:
        return None
    return None


def _clone_temp_stage_camera(context, live_cam):
    """Create a stage-tracked Empty mirroring ``live_cam``'s transform/animation (zero link to live Camera data)."""
    import bpy
    tmp_cam = bpy.data.objects.new("__angelo_tmp_cam", None)
    context.track_id(tmp_cam)
    tmp_cam.rotation_mode = live_cam.rotation_mode
    tmp_cam.location = live_cam.location.copy()
    tmp_cam.rotation_euler = live_cam.rotation_euler.copy()
    tmp_cam.rotation_quaternion = live_cam.rotation_quaternion.copy()
    tmp_cam.rotation_axis_angle = tuple(live_cam.rotation_axis_angle)
    tmp_cam.scale = live_cam.scale.copy()
    tmp_action = None
    src_ad = getattr(live_cam, "animation_data", None)
    if src_ad is not None and src_ad.action is not None:
        tmp_action = src_ad.action.copy()
        context.track_id(tmp_action)
        ad = tmp_cam.animation_data_create()
        ad.action = tmp_action
        src_slot = getattr(src_ad, "action_slot", None)
        if src_slot is not None and hasattr(ad, "action_slot"):
            slots = getattr(tmp_action, "slots", None)
            if slots is not None:
                ident = getattr(src_slot, "identifier", None)
                matched = next((s for s in slots if getattr(s, "identifier", None) == ident), None)
                if matched is not None:
                    ad.action_slot = matched
    context.collection.objects.link(tmp_cam)
    return tmp_cam, tmp_action


def _cleanup_temp_stage_camera(context, obj, bone_name, tmp_cam, _tmp_action):
    """Detach and unlink ``tmp_cam`` so commit ignores it and stage cleanup frees it safely."""
    pbone = obj.pose.bones.get(bone_name) if obj is not None and obj.type == "ARMATURE" else None
    if pbone is not None:
        for con in pbone.constraints:
            if sw._is_space_constraint(con) and getattr(con, "target", None) == tmp_cam:
                con.target = None
    if tmp_cam is not None:
        col = getattr(context, "collection", None)
        if col is not None and tmp_cam.name in col.objects:
            col.objects.unlink(tmp_cam)
        scn = getattr(context, "scene", None)
        if scn is not None and tmp_cam.name in scn.collection.objects:
            scn.collection.objects.unlink(tmp_cam)


def _guard_private_armature_data(context, obj):
    """Require private single-user staged armature datablock before mutating armature data or pose."""
    if obj is not None and obj.type == "ARMATURE" and obj.data is not None:
        context.require_private(obj.data)


def _guard_private_action(context, obj, target_handle, *, include_shape_keys=False):
    try:
        anim_channels.guard(context, target_handle, "object")
        anim_channels.require_editable_source(context, obj, target_handle)
        if obj.animation_data is not None and obj.animation_data.action is not None:
            context.require_private(obj.animation_data.action)
        if include_shape_keys and obj.type == "MESH" and getattr(obj.data, "shape_keys", None) is not None:
            sk = obj.data.shape_keys
            if sk.animation_data is not None and sk.animation_data.action is not None:
                context.require_private(sk.animation_data.action)
    except anim_channels.AnimationError as exc:
        raise RefusalError(str(exc), code=exc.refusal_code) from None


def apply_anim_space_switch(context, obj, operation):
    """Execute zero-pop space switch on a staged ARMATURE copy."""
    if obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError("anim_space_switch requires an ARMATURE target", code="VALIDATION")
    _guard_private_armature_data(context, obj)
    params = operation["parameters"]
    target_obj = context.resolve(params["target"]) if params.get("target") else None
    live_target_name = _live_object_name(context, params.get("target"), target_obj) if target_obj is not None else None
    tmp_cam = None
    tmp_action = None
    if params["space_type"] == "CAMERA" and target_obj is None:
        stage_cam = getattr(context.scene, "camera", None)
        if stage_cam is not None:
            live_target_name = _live_object_name(context, None, stage_cam)
        else:
            live_cam = _resolve_camera_for_stage(context)
            if live_cam is not None:
                live_target_name = live_cam.name
                tmp_cam, tmp_action = _clone_temp_stage_camera(context, live_cam)
                target_obj = tmp_cam
    try:
        _guard_private_action(context, obj, operation["target"])
    except RefusalError:
        _cleanup_temp_stage_camera(context, obj, params["bone_name"], tmp_cam, tmp_action)
        raise
    try:
        res = sw.zero_pop_space_switch(
            context.scene,
            obj,
            bone_name=params["bone_name"],
            space_type=params["space_type"],
            parent_bone=params.get("parent_bone"),
            target_obj=target_obj,
            frame_start=params["frame_start"],
            frame_end=params["frame_end"],
            frame_step=params["frame_step"],
            key_location=params["key_location"],
            key_rotation=params["key_rotation"],
            mask_preset=params["mask_preset"],
            view_layer=context.view_layer,
            target_name=live_target_name,
        )
    except RefusalError:
        raise
    except ValueError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc
    finally:
        if tmp_cam is not None:
            _cleanup_temp_stage_camera(context, obj, params["bone_name"], tmp_cam, tmp_action)

    created_action = res.pop("created_action", None)
    if created_action is not None:
        context.track_id(created_action)
    if obj.animation_data is not None and obj.animation_data.action is not None:
        context.owned_ids.add(obj.animation_data.action)
    res["armature"] = _live_object_name(context, operation["target"], obj)
    context.extras.setdefault("v250_space_switch_constraints", []).append({
        "kind": "space_constraint",
        "arm_handle": operation["target"],
        "bone_name": params["bone_name"],
        "space_type": params["space_type"],
        "parent_bone": params.get("parent_bone"),
        "target_handle": params.get("target"),
        "constraint_name": res.get("constraint_name") or "",
    })
    return {"kind": "anim_space_switch", "target": operation["target"], **res}


def commit_staged_space_switch_constraints(stage, undo_journal, live_scene=None):
    """Apply staged space-switch constraints and ghost overlays onto live state with undo rollback."""
    staged_commit.commit_staged_space_switch_constraints(stage, undo_journal, live_scene=live_scene, tg=tg, sw=sw)


def apply_anim_rig_picker_build(context, obj, operation):
    """Build normalized 2D Rig Picker layout and optional 3D mesh ghosts on a staged ARMATURE copy."""
    if obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError("anim_rig_picker_build requires an ARMATURE target", code="VALIDATION")
    _guard_private_armature_data(context, obj)
    params = operation["parameters"]
    live_arm_name = _live_object_name(context, operation["target"], obj)
    res = tg.build_rig_picker_data(
        obj,
        include_deform_only=params["include_deform_only"],
        mask_preset=params["mask_preset"],
    )
    all_buttons = list(res["buttons"])
    ghost_frames = [int(f) for f in (params.get("ghost_frames") or ())]
    ghost_mode = str(params.get("ghost_mode") or "WIREFRAME").upper()
    color_by_speed = bool(params.get("color_by_speed", False))
    install_overlay = bool(params.get("install_overlay", False))

    ghost_count = 0
    ghost_edge_counts = {}
    ghost_tri_counts = {}
    ghost_point_counts = {}
    ghost_frame_speeds = []
    ghost_speed_stats = None
    ghost_mesh_name = ""
    overlay_staged = False
    if ghost_frames:
        skin = _find_skinned_mesh(context, operation["target"], obj, live_arm_name)
        if skin is not None:
            ghost_mesh_name = _live_object_name(context, None, skin)
            g_res = tg.capture_mesh_ghosts(
                context.scene,
                skin,
                frames=ghost_frames,
                ghost_mode=ghost_mode,
                color_by_speed=color_by_speed,
                view_layer=context.view_layer,
            )
            ghost_count = len(g_res["frames"])
            ghost_edge_counts = {str(k): int(v) for k, v in g_res["edge_counts"].items()}
            ghost_tri_counts = {str(k): int(v) for k, v in g_res["tri_counts"].items() if v}
            ghost_point_counts = {str(k): int(v) for k, v in g_res["point_counts"].items() if v}
            ghost_frame_speeds = g_res["frame_speeds_mps"]
            ghost_speed_stats = g_res["speed_stats"]
            if install_overlay:
                context.extras.setdefault("v250_space_switch_constraints", []).append({
                    "kind": "ghost_overlay",
                    "past_lines": g_res["past_lines"],
                    "future_lines": g_res["future_lines"],
                    "ghost_colored_lines": g_res["ghost_colored_lines"],
                    "ghost_line_colors": g_res["ghost_line_colors"],
                    "ghost_tris": g_res["ghost_tris"],
                    "ghost_tri_colors": g_res["ghost_tri_colors"],
                    "ghost_points": g_res["ghost_points"],
                    "ghost_point_colors": g_res["ghost_point_colors"],
                    "ghost_labels": g_res["speed_labels"] if color_by_speed else [],
                    "ghost_cfg": {
                        "mesh": ghost_mesh_name,
                        "frames": list(g_res["frames"]),
                        "ghost_mode": g_res["ghost_mode"],
                        "color_by_speed": g_res["color_by_speed"],
                    },
                })
                overlay_staged = True

    out = {
        "kind": "anim_rig_picker_build",
        "target": operation["target"],
        "armature": live_arm_name,
        "button_count": res["button_count"],
        "buttons": all_buttons[:_MAX_RECEIPT_BUTTONS],
        "buttons_truncated": len(all_buttons) > _MAX_RECEIPT_BUTTONS,
        "ghost_mode": ghost_mode,
        "color_by_speed": color_by_speed,
        "ghost_count": ghost_count,
        "overlay_installed": overlay_staged,
    }
    if ghost_edge_counts:
        out["ghost_edge_counts"] = ghost_edge_counts
    if ghost_tri_counts:
        out["ghost_tri_counts"] = ghost_tri_counts
    if ghost_point_counts:
        out["ghost_point_counts"] = ghost_point_counts
    if ghost_frame_speeds:
        out["frame_speeds_mps"] = ghost_frame_speeds
    if ghost_speed_stats:
        out["speed_stats"] = ghost_speed_stats
    if ghost_mesh_name:
        out["ghost_mesh"] = ghost_mesh_name
    return out


def apply_anim_leg_antipop(context, obj, operation):
    """Inspect, configure live Soft-IK, or apply Soft Limb Anti-Pop on an ARMATURE."""
    if obj.type != "ARMATURE" or obj.data is None:
        raise RefusalError("anim_leg_antipop requires an ARMATURE target", code="VALIDATION")
    params = operation["parameters"]
    op_mode = str(params.get("operation", "APPLY")).upper()
    l_scope = str(params.get("limb_scope", "LEGS")).upper()

    if op_mode == "LIVE_SOFT_IK_INSPECT":
        try:
            res = leg_antipop.manage_live_soft_ik(
                obj, operation=op_mode, legs=params["legs"], limb_scope=l_scope,
            )
        except RefusalError:
            raise
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        res["armature"] = _live_object_name(context, operation["target"], obj)
        return {"kind": "anim_leg_antipop", "target": operation["target"], "target_read_only": True, **res}

    if op_mode in ("LIVE_SOFT_IK_SET", "LIVE_SOFT_IK_REMOVE"):
        _guard_private_armature_data(context, obj)
        orig_arm = getattr(context, "originals", {}).get(operation["target"])
        if orig_arm is not None and getattr(orig_arm, "data", None) is not None and int(orig_arm.data.users) > 1:
            raise RefusalError(
                f"Armature data {orig_arm.data.name!r} is shared by {orig_arm.data.users} objects; "
                "make the Armature single-user before editing Live Soft-IK",
                code="UNSUPPORTED",
            )
        try:
            res = leg_antipop.manage_live_soft_ik(
                obj, operation=op_mode, legs=params["legs"], limb_scope=l_scope,
                strength=params["strength"], soft_ratio=params["soft_ratio"], max_ratio=params["max_ratio"],
            )
        except RefusalError:
            raise
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        resolved_ends = sorted(
            res.get("limbs_updated")
            or res.get("affected_limbs")
            or res.get("restored_limbs")
            or ()
        )
        context.extras.setdefault("v250_space_switch_constraints", []).append({
            "kind": "live_soft_ik",
            "arm_handle": operation["target"],
            "operation": op_mode,
            "ends": resolved_ends,
            "strength": float(params["strength"]),
            "soft_ratio": float(params["soft_ratio"]),
            "max_ratio": float(params["max_ratio"]),
        })
        res["armature"] = _live_object_name(context, operation["target"], obj)
        return {"kind": "anim_leg_antipop", "target": operation["target"], **res}

    if op_mode == "INSPECT":
        try:
            res = leg_antipop.inspect_leg_knee_pop(
                context.scene, obj,
                frame_start=params.get("frame_start"), frame_end=params.get("frame_end"),
                legs=params["legs"], limb_scope=l_scope,
                soft_ratio=params["soft_ratio"], max_ratio=params["max_ratio"],
                pelvis_bone=params.get("pelvis_bone") or "",
                left_foot_bone=params.get("left_foot_bone") or "",
                right_foot_bone=params.get("right_foot_bone") or "",
                view_layer=context.view_layer,
            )
        except RefusalError:
            raise
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        res["armature"] = _live_object_name(context, operation["target"], obj)
        return {"kind": "anim_leg_antipop", "target": operation["target"], **res}

    _guard_private_armature_data(context, obj)
    try:
        res = leg_antipop.soften_leg_knee_pop(
            context.scene, obj,
            frame_start=params.get("frame_start"), frame_end=params.get("frame_end"),
            legs=params["legs"], limb_scope=l_scope,
            soft_ratio=params["soft_ratio"], max_ratio=params["max_ratio"],
            strength=params["strength"], max_pelvis_drop_ratio=params["max_pelvis_drop_ratio"],
            solve_mode=params["solve_mode"], contact_mode=params["contact_mode"],
            output_mode=params.get("output_mode", "BASE"),
            key_mode=params.get("key_mode", "DENSE"),
            layer_name=params.get("layer_name") or "",
            pin_boundaries=params.get("pin_boundaries"),
            jitter_damp=params.get("jitter_damp", 0.0),
            pelvis_bone=params.get("pelvis_bone") or "",
            left_foot_bone=params.get("left_foot_bone") or "",
            right_foot_bone=params.get("right_foot_bone") or "",
            view_layer=context.view_layer, staged_context=context, target_ref=operation["target"],
        )
    except RefusalError:
        raise
    except ValueError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    created_action = res.pop("created_action", None)
    if created_action is not None:
        context.track_id(created_action)
    if res.get("frames_adjusted", 0) > 0 or res.get("layer_cleared"):
        if obj.animation_data is not None and obj.animation_data.action is not None:
            context.owned_ids.add(obj.animation_data.action)
        context.extras[hand_grab_keys.KEYED_TIME_MAP] = True
    if res.get("verdict") == "FAILED":
        raise RefusalError(
            "Soft Leg Anti-Pop verification failed (%s; foot drift %.2f mm, flips %d)"
            % (", ".join(res.get("warnings") or ("CHECK_FAILED",)),
               float(res.get("max_foot_drift_mm", 0.0)),
               int(res.get("flip_frames_after", 0))),
            code="CHECK_FAILED",
            details={
                "warnings": res.get("warnings", []),
                "max_foot_drift_mm": res.get("max_foot_drift_mm"),
                "flip_frames_after": res.get("flip_frames_after"),
            },
        )
    res["armature"] = _live_object_name(context, operation["target"], obj)
    return {"kind": "anim_leg_antipop", "target": operation["target"], **res}
