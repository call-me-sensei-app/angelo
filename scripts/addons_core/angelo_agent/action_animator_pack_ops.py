# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Staged native kernels for ``anim_space_switch``, ``anim_rig_picker_build``, ``anim_leg_antipop``, ``anim_sliders``, and ``anim_motion_tools``."""

from . import (
    animator_path_timing as pt,
    animator_pivot_xform as px,
    animator_repath_offset as ro,
    animator_selection_sets as ssets,
    animator_sliders as sl,
    animator_trails_ghost as tg,
    kept_values,
)
from .animator_staged_ops import (
    _MAX_RECEIPT_BUTTONS,
    _STAGED_COPY_RE,
    _cleanup_temp_stage_camera,
    _clone_temp_stage_camera,
    _find_skinned_mesh,
    _guard_private_action,
    _guard_private_armature_data,
    _live_object_name,
    _resolve_camera_for_stage,
    apply_anim_leg_antipop,
    apply_anim_rig_picker_build,
    apply_anim_space_switch,
    commit_staged_space_switch_constraints,
)
from .refusal_codes import RefusalError

_ARMATURE_DATA_MUTATING_OPS = frozenset({
    "SELECTION_SET_SAVE",
    "SELECTION_SET_DELETE",
    "SELECTION_SET_SELECT",
    "SELECTION_SET_RESET",
    "SELECTION_SET_AUTO_HUMANOID",
})


def _live_action_name(context, target_handle):
    originals = getattr(context, "originals", None)
    if not isinstance(originals, dict):
        return None
    orig = originals.get(target_handle)
    ad = getattr(orig, "animation_data", None) if orig is not None else None
    act = getattr(ad, "action", None) if ad is not None else None
    return act.name if act is not None else None


def _follow_target_channels(context, target_handle, bone_name, *, loc=False, rot=False, scale=False):
    prefix = pt._bone_path_prefix(bone_name)
    paths = []
    if loc:
        paths.append(prefix + "location")
    if rot:
        paths.extend((prefix + "rotation_euler", prefix + "rotation_quaternion", prefix + "rotation_axis_angle"))
    if scale:
        paths.append(prefix + "scale")
    if paths:
        kept_values.follow_paths(context.extras, target_handle, paths)


def apply_anim_sliders(context, obj, operation):
    """Apply an Animbot/Animo-grade keyframe slider on a staged ARMATURE, OBJECT, or MESH (with shape keys)."""
    params = operation["parameters"]
    _guard_private_armature_data(context, obj)
    _guard_private_action(
        context, obj, operation["target"], include_shape_keys=bool(params.get("include_shape_keys", True)),
    )
    try:
        res = sl.apply_anim_slider(
            context.scene,
            obj,
            mode=params["mode"],
            factor=params["factor"],
            bone_names=params.get("bone_names") or None,
            frame_start=params.get("frame_start"),
            frame_end=params.get("frame_end"),
            include_shape_keys=params["include_shape_keys"],
            layer_name=params.get("layer_name") or "",
            overshoot=params["overshoot"],
            only_selected_bones=False,
            use_selected_keys=False,
            frequency=params["frequency"],
            amplitude=params.get("amplitude"),
            seed=params["seed"],
            max_time_shift=params["max_time_shift"],
            step_frames=params["step_frames"],
            view_layer=context.view_layer,
        )
    except RefusalError:
        raise
    except ValueError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    if obj.animation_data is not None and obj.animation_data.action is not None:
        context.owned_ids.add(obj.animation_data.action)
    if obj.type == "MESH" and getattr(obj.data, "shape_keys", None) is not None:
        sk_ad = obj.data.shape_keys.animation_data
        if sk_ad is not None and sk_ad.action is not None:
            context.owned_ids.add(sk_ad.action)
    res["target_object"] = _live_object_name(context, operation["target"], obj)
    res["target"] = operation["target"]
    return {"kind": "anim_sliders", **res}


def apply_anim_motion_tools(context, obj, operation):
    """Execute Path Inspect, Ease Presets, Even Speed, Face Travel (+ Restore), Knot/Handle Nudge, Speed Ghosts,
    Temp Pivot, World-Space Xform, Global Offset, Repathing, Mirror Animation, or Selection Sets on a staged target."""
    params = operation["parameters"]
    op = str(params["operation"]).upper()
    live_name = _live_object_name(context, operation["target"], obj)
    live_act_name = _live_action_name(context, operation["target"])
    bname = (params.get("bone_name") or "").strip()
    bnames = list(params.get("bone_names") or ()) or None
    fs = params.get("frame_start")
    fe = params.get("frame_end")

    if op == "SELECTION_SET_INSPECT":
        if obj.type != "ARMATURE":
            raise RefusalError("anim_motion_tools SELECTION_SET_INSPECT requires an ARMATURE target", code="VALIDATION")
        sets = ssets.read_selection_sets(obj)
        return {
            "kind": "anim_motion_tools",
            "operation": op,
            "target": operation["target"],
            "target_read_only": True,
            "armature": live_name,
            "set_count": len(sets),
            "sets": sets,
        }

    if op == "PATH_INSPECT":
        try:
            res = pt.inspect_motion_path(
                context.scene,
                obj,
                bone_name=bname,
                frame_start=fs,
                frame_end=fe,
                space=params.get("offset_space") or "WORLD",
                view_layer=context.view_layer,
                live_action_name=live_act_name,
            )
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        res["target_object"] = live_name
        return {"kind": "anim_motion_tools", "operation": op, "target": operation["target"], "target_read_only": True, **res}

    if op == "SPEED_GHOSTS":
        mesh = obj if obj.type == "MESH" else _find_skinned_mesh(context, operation["target"], obj, live_name)
        if mesh is None:
            raise RefusalError(
                "GHOST_MESH_REQUIRED: anim_motion_tools SPEED_GHOSTS requires a MESH target or an ARMATURE with a staged skinned mesh",
                code="VALIDATION",
            )
        ghost_frames = [int(f) for f in (params.get("ghost_frames") or ())]
        ghost_mode = str(params.get("ghost_mode") or "WIREFRAME").upper()
        ghost_step = max(1, int(params.get("ghost_step", 4)))
        use_range = bool(params.get("ghost_use_range", False))
        color_by_speed = bool(params.get("color_by_speed", True))
        install_overlay = bool(params.get("install_overlay", False))
        if not ghost_frames:
            a0, a1 = pt._action_frame_bounds(obj, context.scene)
            r0 = int(a0 if fs is None else fs)
            r1 = int(a1 if fe is None else fe)
            ghost_frames = tg.resolve_ghost_frame_list(context.scene, r0, r1, step=ghost_step, use_range=use_range)
        try:
            g_res = tg.capture_mesh_ghosts(
                context.scene,
                mesh,
                frames=ghost_frames,
                ghost_mode=ghost_mode,
                color_by_speed=color_by_speed,
                view_layer=context.view_layer,
            )
        except ValueError as exc:
            raise RefusalError(str(exc), code="VALIDATION") from exc
        mesh_live_name = _live_object_name(context, operation["target"] if mesh == obj else None, mesh)
        overlay_staged = False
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
                    "mesh": mesh_live_name,
                    "frames": list(g_res["frames"]),
                    "ghost_mode": g_res["ghost_mode"],
                    "color_by_speed": g_res["color_by_speed"],
                },
            })
            overlay_staged = True
        return {
            "kind": "anim_motion_tools",
            "operation": op,
            "target": operation["target"],
            "ghost_mesh": mesh_live_name,
            "frames": g_res["frames"],
            "ghost_count": len(g_res["frames"]),
            "ghost_mode": g_res["ghost_mode"],
            "color_by_speed": g_res["color_by_speed"],
            "edge_counts": {str(k): int(v) for k, v in g_res["edge_counts"].items() if v},
            "tri_counts": {str(k): int(v) for k, v in g_res["tri_counts"].items() if v},
            "point_counts": {str(k): int(v) for k, v in g_res["point_counts"].items() if v},
            "frame_speeds_mps": g_res["frame_speeds_mps"],
            "speed_stats": g_res["speed_stats"],
            "overlay_staged": overlay_staged,
            "overlay_installed": overlay_staged,
        }

    if op in _ARMATURE_DATA_MUTATING_OPS:
        if obj.type != "ARMATURE" or obj.data is None:
            raise RefusalError(f"anim_motion_tools {op} requires an ARMATURE target", code="VALIDATION")
        context.require_private(obj.data)
    else:
        _guard_private_armature_data(context, obj)
        _guard_private_action(context, obj, operation["target"])

    try:
        if op == "TEMP_PIVOT":
            res = px.apply_temp_pivot_transform(
                context.scene,
                obj,
                bone_name=bname,
                pivot_xyz=params.get("pivot_xyz") or (0.0, 0.0, 0.0),
                delta_location=params.get("delta_location") or (0.0, 0.0, 0.0),
                delta_rotation_euler_deg=params.get("delta_rotation_deg") or (0.0, 0.0, 0.0),
                frame_start=context.scene.frame_start if fs is None else fs,
                frame_end=context.scene.frame_end if fe is None else fe,
                frame_step=params["frame_step"],
                falloff_frames=params["falloff_frames"],
                key_location=params["key_location"],
                key_rotation=params["key_rotation"],
                view_layer=context.view_layer,
            )
        elif op == "XFORM_HOLD":
            res = px.xform_hold_world(
                context.scene,
                obj,
                bone_name=bname,
                frame_start=context.scene.frame_start if fs is None else fs,
                frame_end=context.scene.frame_end if fe is None else fe,
                reference_frame=params.get("reference_frame"),
                falloff_frames=params["falloff_frames"],
                key_location=params["key_location"],
                key_rotation=params["key_rotation"],
                view_layer=context.view_layer,
            )
        elif op == "XFORM_TRANSFER":
            src_obj = context.resolve(params["source"])
            if src_obj is None:
                raise RefusalError("anim_motion_tools XFORM_TRANSFER source object not found", code="VALIDATION")
            res = px.xform_transfer_world(
                context.scene,
                src_obj,
                obj,
                source_bone=(params.get("source_bone") or "").strip(),
                target_bone=bname,
                frame_start=context.scene.frame_start if fs is None else fs,
                frame_end=context.scene.frame_end if fe is None else fe,
                maintain_offset=params["maintain_offset"],
                key_location=params["key_location"],
                key_rotation=params["key_rotation"],
                view_layer=context.view_layer,
            )
        elif op == "GLOBAL_OFFSET":
            cam_obj = _resolve_camera_for_stage(context) if str(params["offset_space"]).upper() == "CAMERA" else None
            res = ro.apply_global_offset(
                context.scene,
                obj,
                bone_names=bnames or ([bname] if bname else None),
                delta_location=params.get("delta_location") or (0.0, 0.0, 0.0),
                delta_rotation_euler_deg=params.get("delta_rotation_deg") or (0.0, 0.0, 0.0),
                space=params["offset_space"],
                frame_start=fs,
                frame_end=fe,
                falloff_frames=params["falloff_frames"],
                capture_from_current=False,
                preserve_sparse_keys=params["preserve_sparse_keys"],
                camera_obj=cam_obj,
                view_layer=context.view_layer,
            )
        elif op == "REPATH_EXTRACT":
            res = ro.extract_animation_path(
                context.scene,
                obj,
                bone_name=bname,
                frame_start=fs,
                frame_end=fe,
                knot_count=params["knot_count"],
                view_layer=context.view_layer,
            )
            import bpy
            from .program_names import name_created
            cobj = bpy.data.objects.get(res["curve_object"])
            if cobj is not None:
                if cobj.name in context.scene.collection.objects and context.scene.collection != context.collection:
                    context.scene.collection.objects.unlink(cobj)
                if cobj.name not in context.collection.objects:
                    context.collection.objects.link(cobj)
                context.track_id(cobj)
                if cobj.data is not None:
                    context.track_id(cobj.data)
                wanted_curve = f"Angelo_Repath_{live_name}"
                cobj.name = wanted_curve
                if cobj.data is not None:
                    cobj.data.name = f"{wanted_curve}_Data"
                res["curve_object"] = name_created(context, cobj, wanted_curve, None, bpy.data.objects.get)
        elif op == "REPATH_APPLY":
            curve_obj = context.resolve(params["curve"])
            if curve_obj is None or curve_obj.type != "CURVE":
                raise RefusalError("anim_motion_tools REPATH_APPLY requires a CURVE object", code="VALIDATION")
            res = ro.apply_animation_repath(
                context.scene,
                obj,
                curve_obj,
                bone_name=bname,
                follower_bones=bnames,
                sync_ik_followers=params["sync_ik_followers"],
                frame_start=fs,
                frame_end=fe,
                align_heading=params["align_heading"],
                preserve_speed=params["preserve_speed"],
                bank_strength=params["bank_strength"],
                cleanup_curve=False,
                view_layer=context.view_layer,
            )
        elif op == "MIRROR_ANIMATION":
            res = ro.mirror_animation_range(
                context.scene,
                obj,
                mode=params["mirror_mode"],
                bone_names=bnames,
                frame_start=fs,
                frame_end=fe,
                cycle_half_offset=params["cycle_half_offset"],
                view_layer=context.view_layer,
            )
        elif op == "APPLY_EASE_PRESET":
            per_seg = params.get("per_segment")
            res = pt.apply_ease_preset(
                context.scene,
                obj,
                preset=params["ease_preset"],
                bone_name=bname,
                frame_start=fs,
                frame_end=fe,
                preserve_path_shape=params["preserve_path_shape"],
                per_segment=per_seg,
                custom_bezier=params.get("custom_bezier"),
                channel_scope=params.get("channel_scope", "LOCATION"),
                overshoot_mode=params.get("overshoot_mode", "CLAMP"),
                retime_rotation=bool(params.get("retime_rotation", False)),
                view_layer=context.view_layer,
                live_name=live_name,
            )
            eff_b = res.get("bone_name", "")
            scope_u = str(params.get("channel_scope", "LOCATION")).upper()
            _follow_target_channels(
                context, operation["target"], eff_b,
                loc=True if params["preserve_path_shape"] else (scope_u in ("LOCATION", "TRANSFORMS", "ALL")),
                rot=bool(params.get("retime_rotation", False)) or (not params["preserve_path_shape"] and scope_u in ("ROTATION", "TRANSFORMS", "ALL")),
                scale=(not params["preserve_path_shape"] and scope_u in ("SCALE", "TRANSFORMS", "ALL")),
            )
        elif op == "EVEN_SPEED":
            per_seg = False if params.get("per_segment") is None else bool(params["per_segment"])
            res = pt.apply_even_speed(
                context.scene,
                obj,
                bone_name=bname,
                frame_start=fs,
                frame_end=fe,
                per_segment=per_seg,
                retime_rotation=bool(params.get("retime_rotation", False)),
                view_layer=context.view_layer,
                live_name=live_name,
            )
            _follow_target_channels(
                context, operation["target"], res.get("bone_name", ""),
                loc=True, rot=bool(params.get("retime_rotation", False)),
            )
        elif op == "FACE_TRAVEL":
            res = pt.apply_face_travel_direction(
                context.scene,
                obj,
                bone_name=bname,
                frame_start=fs,
                frame_end=fe,
                forward_axis=params["forward_axis"],
                up_axis=params["up_axis"],
                full_3d=params["full_3d"],
                bank_strength=params["bank_strength"],
                smoothing=params["smoothing"],
                view_layer=context.view_layer,
                live_name=live_name,
                live_action_name=live_act_name,
            )
            _follow_target_channels(context, operation["target"], res.get("bone_name", ""), rot=True)
            context.extras.setdefault("v250_space_switch_constraints", []).append({
                "kind": "face_travel_backup",
                "target_handle": operation["target"],
                "value": obj.get(pt.ptm.FACE_TRAVEL_BACKUP_PROP),
            })
        elif op == "FACE_TRAVEL_RESTORE":
            res = pt.restore_face_travel_direction(
                context.scene,
                obj,
                bone_name=bname,
                view_layer=context.view_layer,
                live_action_name=live_act_name,
            )
            eff_b = res.get("bone_name", "")
            _follow_target_channels(context, operation["target"], eff_b, rot=True)
            static_rot = res.pop("restored_static_rotation", None)
            context.extras.setdefault("v250_space_switch_constraints", []).append({
                "kind": "face_travel_backup",
                "target_handle": operation["target"],
                "value": obj.get(pt.ptm.FACE_TRAVEL_BACKUP_PROP),
            })
            if static_rot is not None:
                context.extras.setdefault("v250_space_switch_constraints", []).append({
                    "kind": "face_travel_static_rotation",
                    "target_handle": operation["target"],
                    "static_rot": static_rot,
                })
        elif op == "KNOT_NUDGE":
            eff_b = pt._resolve_target_bone(obj, bname, allow_armature_object=(bname == "__OBJECT__"))
            res = tg.nudge_motion_trail_keyframe(
                context.scene,
                obj,
                frame=int(params["frame"]),
                delta_world_xyz=params["delta_location"],
                bone_name=eff_b,
                view_layer=context.view_layer,
            )
            res["target_object"] = live_name
            res["bone_name"] = eff_b
            _follow_target_channels(context, operation["target"], eff_b, loc=True)
            if res.get("rotated_parent"):
                _follow_target_channels(context, operation["target"], res["rotated_parent"], rot=True)
        elif op == "HANDLE_NUDGE":
            eff_b = pt._resolve_target_bone(obj, bname, allow_armature_object=(bname == "__OBJECT__"))
            res = tg.nudge_motion_trail_bezier_handle(
                context.scene,
                obj,
                frame=int(params["frame"]),
                side=params.get("handle_side", "RIGHT"),
                delta_world_xyz=params["delta_location"],
                bone_name=eff_b,
                view_layer=context.view_layer,
                aligned=bool(params.get("aligned", False)),
            )
            res["target_object"] = live_name
            res["bone_name"] = eff_b
            _follow_target_channels(context, operation["target"], eff_b, loc=True)
        elif op == "SELECTION_SET_SAVE":
            res = ssets.save_selection_set(obj, params["set_name"], bones=bnames, color=params["set_color"])
        elif op == "SELECTION_SET_DELETE":
            res = ssets.delete_selection_set(obj, params["set_name"])
        elif op == "SELECTION_SET_SELECT":
            res = ssets.select_selection_set(obj, params["set_name"], mode=params["select_mode"])
        elif op == "SELECTION_SET_KEY":
            res = ssets.key_selection_set(context.scene, obj, params["set_name"], frame=fs)
        elif op == "SELECTION_SET_RESET":
            res = ssets.reset_selection_set(obj, params["set_name"], view_layer=context.view_layer)
        elif op == "SELECTION_SET_AUTO_HUMANOID":
            res = ssets.auto_create_humanoid_sets(obj)
        else:
            raise RefusalError(f"Unsupported anim_motion_tools operation: {op!r}", code="VALIDATION")
    except RefusalError:
        raise
    except ValueError as exc:
        raise RefusalError(str(exc), code="VALIDATION") from exc

    created_action = res.pop("created_action", None)
    if created_action is not None:
        context.track_id(created_action)
    if obj.animation_data is not None and obj.animation_data.action is not None:
        context.owned_ids.add(obj.animation_data.action)
    if "target_object" in res:
        res["target_object"] = live_name
    if "armature" in res:
        res["armature"] = live_name
    return {"kind": "anim_motion_tools", "operation": op, "target": operation["target"], **res}
