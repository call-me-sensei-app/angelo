# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Card action handlers for Trails, Ghosts, Picker, Puppet Pose, Sliders, Pivot, Xform, Repath & Selection Sets."""

import bpy

from . import (
    animator_pack_card as card_mod,
    animator_pack_ops as ap_ops,
    animator_path_timing as pt,
    animator_pivot_xform as px,
    animator_repath_offset as ro,
    animator_selection_sets as ssets,
    animator_sliders as sl,
    animator_trails_ghost as tg,
    live_windows,
    puppet_pose_core as pcore,
)
from .ui_text import iface_, plural_


def _resolve_motion_target(vl, arm, mesh):
    """Resolve the active motion target (Armature, Mesh, Camera, Empty, Curve, or Light)."""
    if arm is not None:
        return arm
    active = getattr(vl.objects, "active", None) if vl is not None else None
    if active is not None:
        return active
    return mesh


def apply_tool_action(action, value, opts, window, scene, vl, arm, mesh, invoke_modal):
    """Handle trail, ghost, picker, puppet, slider, pivot, xform, repath, mirror, and selection-set actions."""
    range_mode = opts.get("frame_range", "ACTION_RANGE")
    motion_tgt = _resolve_motion_target(vl, arm, mesh)

    if action == "show_trail":
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        tspace = str(opts.get("trail_space", "WORLD")).upper()
        try:
            res = tg.sample_bone_motion_trail(
                scene, tgt, bone_name=bname, frame_start=fs, frame_end=fe, view_layer=vl, space=tspace,
            )
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        tg.install_ghost_overlay(
            trail_lines=res["trail_lines"],
            trail_colors=res["trail_colors"],
            trail_beads=res["trail_beads"],
            trail_knots=res["trail_knots"],
            trail_handle_lines=res["trail_handle_lines"],
            trail_handle_points=res["trail_handle_points"],
            trail_labels=res["speed_labels"],
            trail_space=tspace,
            trail_cfg={
                "target": tgt.name,
                "bone_name": bname,
                "frame_start": fs,
                "frame_end": fe,
                "space": tspace,
            },
        )
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_TRAIL, count=len(res["knot_frames"])), ""

    if action == "toggle_speed_labels":
        nxt = not tg.speed_labels_enabled()
        tg.set_speed_labels_enabled(nxt)
        msg = ap_ops._MSG_SPEED_LABELS_ON if nxt else ap_ops._MSG_SPEED_LABELS_OFF
        return True, card_mod.INFO_KIND, iface_(msg), ""

    if action == "toggle_live_trail":
        if tg.live_trail_enabled():
            tg.disable_live_trail_refresh()
            return True, card_mod.INFO_KIND, iface_(ap_ops._MSG_LIVE_TRAIL_OFF), ""
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        tspace = str(opts.get("trail_space", "WORLD")).upper()
        try:
            res = tg.sample_bone_motion_trail(
                scene, tgt, bone_name=bname, frame_start=fs, frame_end=fe, view_layer=vl, space=tspace,
            )
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        tg.install_ghost_overlay(
            trail_lines=res["trail_lines"],
            trail_colors=res["trail_colors"],
            trail_beads=res["trail_beads"],
            trail_knots=res["trail_knots"],
            trail_handle_lines=res["trail_handle_lines"],
            trail_handle_points=res["trail_handle_points"],
            trail_labels=res["speed_labels"],
            trail_space=tspace,
            trail_cfg={
                "target": tgt.name,
                "bone_name": bname,
                "frame_start": fs,
                "frame_end": fe,
                "space": tspace,
            },
        )
        tg.enable_live_trail_refresh(tgt.name, bone_name=bname, frame_start=fs, frame_end=fe, space=tspace)
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_LIVE_TRAIL_ON), ""

    if action == "capture_ghosts":
        if mesh is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_MESH), ""
        step = max(1, int(opts.get("ghost_step", 4)))
        gmode = str(opts.get("ghost_mode", "WIREFRAME")).upper()
        use_range = bool(opts.get("ghost_use_range", False))
        speed_col = bool(opts.get("ghost_speed_color", True))
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=motion_tgt or mesh)
        frames = tg.resolve_ghost_frame_list(scene, fs, fe, step=step, use_range=use_range)
        res = tg.capture_mesh_ghosts(
            scene, mesh, frames=frames, ghost_mode=gmode, color_by_speed=speed_col, view_layer=vl,
        )
        tg.install_ghost_overlay(
            past_lines=res["past_lines"],
            future_lines=res["future_lines"],
            ghost_colored_lines=res["ghost_colored_lines"],
            ghost_line_colors=res["ghost_line_colors"],
            ghost_tris=res["ghost_tris"],
            ghost_tri_colors=res["ghost_tri_colors"],
            ghost_points=res["ghost_points"],
            ghost_point_colors=res["ghost_point_colors"],
            ghost_labels=res["speed_labels"] if speed_col else [],
            ghost_cfg={
                "mesh": mesh.name,
                "frames": list(res["frames"]),
                "ghost_mode": res["ghost_mode"],
                "color_by_speed": res["color_by_speed"],
            },
        )
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_GHOST, count=len(res["frames"])), ""

    if action == "apply_ease_preset":
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        preset = str(opts.get("ease_preset", "CUBIC_IN_OUT")).upper()
        lock_shape = bool(opts.get("ease_lock_shape", False))
        per_seg = bool(opts.get("ease_per_segment", preset != "GRAVITY_ARC"))
        try:
            res = pt.apply_ease_preset(
                scene, tgt, preset=preset, bone_name=bname, frame_start=fs, frame_end=fe,
                preserve_path_shape=lock_shape, per_segment=per_seg, view_layer=vl,
            )
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        tg.refresh_active_overlays(scene, vl)
        bpy.ops.ed.undo_push(message="Apply Path Ease Preset")  # i18n: Blender undo step label
        warn_body = ""
        if "OVERSHOOT_CLAMPED" in (res.get("warnings") or ()):
            warn_body = iface_(ap_ops._MSG_OVERSHOOT_CLAMP_HINT)
        elif "DENSE_KEYS_NATIVE_NOOP" in (res.get("warnings") or ()):
            warn_body = iface_(ap_ops._MSG_DENSE_SEG_HINT)
        kind = card_mod.WARN_KIND if warn_body else card_mod.SUCCESS_KIND
        if lock_shape:
            title = iface_(
                pt._MSG_EASE_SHAPE_APPLIED,
                preset=res["preset"],
                target=res["bone_name"] or res["target_object"],
                cv_before=res["speed_cv_before"] * 100.0,
                cv_after=res["speed_cv_after"] * 100.0,
                dev=res["max_path_deviation_mm"],
            )
        else:
            title = iface_(
                pt._MSG_EASE_APPLIED,
                preset=res["preset"],
                target=res["bone_name"] or res["target_object"],
                count=res["segments_modified"],
            )
        return True, kind, title, warn_body

    if action == "apply_even_speed":
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        try:
            res = pt.apply_even_speed(
                scene, tgt, bone_name=bname, frame_start=fs, frame_end=fe, per_segment=False, view_layer=vl,
            )
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        tg.refresh_active_overlays(scene, vl)
        bpy.ops.ed.undo_push(message="Make Motion Even Speed")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(
            pt._MSG_EVEN_SPEED_OK,
            target=res["bone_name"] or res["target_object"],
            cv_before=res["speed_cv_before"] * 100.0,
            cv_after=res["speed_cv_after"] * 100.0,
            avg=res["avg_speed_mps"],
        ), ""

    if action == "apply_face_travel":
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        fwd_ax = str(opts.get("face_forward_axis", "+Y")).upper()
        up_ax = "+Y" if fwd_ax in ("+Z", "-Z") else "+Z"
        full_3d = bool(opts.get("face_full_3d", False))
        bank_s = float(opts.get("face_bank_strength", 0.0))
        try:
            res = pt.apply_face_travel_direction(
                scene, tgt, bone_name=bname, frame_start=fs, frame_end=fe,
                forward_axis=fwd_ax, up_axis=up_ax, full_3d=full_3d, bank_strength=bank_s, view_layer=vl,
            )
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        tg.refresh_active_overlays(scene, vl)
        bpy.ops.ed.undo_push(message="Face Travel Direction")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(
            pt._MSG_FACE_TRAVEL_OK,
            target=res["bone_name"] or res["target_object"],
            count=res["frames_modified"],
        ), ""

    if action == "restore_face_travel":
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        try:
            res = pt.restore_face_travel_direction(scene, tgt, bone_name=bname, view_layer=vl)
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        tg.refresh_active_overlays(scene, vl)
        bpy.ops.ed.undo_push(message="Restore Original Rotation")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(
            pt._MSG_FACE_RESTORE_OK, target=res["bone_name"] or res["target_object"],
        ), ""

    if action == "clear_overlay":
        tg.clear_ghost_overlay()
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_CLEARED), ""

    if action == "build_picker":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        res = tg.build_rig_picker_data(arm, mask_preset=opts.get("mask_preset", "ALL"))
        bpy.ops.ed.undo_push(message="Build 2D Rig Picker")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_PICKER).format(count=res["button_count"]), ""

    if action == "pick_bone":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        if tg.select_picker_bone(arm, value):
            bpy.ops.ed.undo_push(message=f"Pick Bone {value}")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_PICKED, bone=value), ""
        return False, card_mod.ERROR_KIND, str(value), ""

    if action == "edit_trail_knots":
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        tspace = str(opts.get("trail_space", "WORLD")).upper()
        return invoke_modal(
            window, scene, vl, bpy.ops.angelo.anim_motion_trail_edit, iface_(ap_ops._MSG_TRAIL_EDIT),
            target_name=tgt.name, bone_name=bname, frame_start=fs, frame_end=fe, space=tspace,
        )

    if action == "live_puppet":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        return invoke_modal(
            window, scene, vl, bpy.ops.angelo.puppet_pose_modal, iface_(ap_ops._MSG_LIVE_PUPPET),
            armature_name=arm.name,
        )

    if action == "live_hand_feel":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        return invoke_modal(
            window, scene, vl, bpy.ops.angelo.tactile_hand_feel, iface_(ap_ops._MSG_LIVE_HAND),
            armature_name=arm.name,
        )

    if action == "tween_slider":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        return invoke_modal(
            window, scene, vl, bpy.ops.angelo.pose_tween_slider, iface_(ap_ops._MSG_TWEEN_OPEN),
            armature_name=arm.name,
        )

    if action == "plant_feet":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, max_span=239)
        res = pcore.plant_feet_between_keys(scene, vl, arm, fs, fe)
        bpy.ops.ed.undo_push(message="Plant Feet Between Keys")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, plural_(
            int(res["frames_planted"]),
            "Planted grounded feet across {count} frame.",
            "Planted grounded feet across {count} frames.",
        ), ""

    if action == "mirror_pose":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        res = pcore.paste_mirrored_pose(scene, vl, arm)
        bpy.ops.ed.undo_push(message="Paste Mirrored Pose")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_MIRRORED).format(count=res["mirrored_bones"]), ""

    if action == "scrub_slider":
        tgt = arm or mesh
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        mode = str(opts.get("slider_mode") or "TWEEN")
        return invoke_modal(
            window, scene, vl, bpy.ops.angelo.anim_slider_scrub, iface_(ap_ops._MSG_SLIDER_SCRUB),
            mode=mode, target_name=tgt.name,
        )

    if action == "toggle_sliders_bar":
        sl._BAR_STATE["expanded"] = not sl._BAR_STATE["expanded"]
        for area in live_windows.areas(window):
            if area.type in ("GRAPH_EDITOR", "DOPESHEET_EDITOR"):
                area.tag_redraw()
        msg = ap_ops._MSG_SLIDERS_BAR_ON if sl._BAR_STATE["expanded"] else ap_ops._MSG_SLIDERS_BAR_OFF
        return True, card_mod.INFO_KIND, iface_(msg), ""

    if action == "temp_pivot_create":
        tgt = arm or mesh
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and arm.data.bones.active is not None) else ""
        try:
            res = px.create_temp_pivot(scene, tgt, bone_name=bname, pivot_source="CURSOR", view_layer=vl)
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message="Create Temporary Pivot")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(px._MSG_PIVOT_CREATED).format(
            pivot=res["pivot_object"], target=bname or tgt.name,
        ), ""

    if action == "temp_pivot_bake":
        piv = px._find_temp_pivot_in_scene(scene)
        if piv is None:
            return False, card_mod.ERROR_KIND, iface_(px._MSG_PIVOT_NONE), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=arm or mesh)
        try:
            res = px.bake_temp_pivot(scene, piv, frame_start=fs, frame_end=fe, cleanup=True, view_layer=vl)
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message="Bake Temporary Pivot")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(px._MSG_PIVOT_BAKED).format(
            target=res["bone_name"] or res["target_object"], count=res["frames_baked"], err=res["max_err_mm"],
        ), ""

    if action in ("xform_copy", "xform_paste", "xform_hold"):
        tgt = arm or mesh
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and arm.data.bones.active is not None) else ""
        try:
            if action == "xform_copy":
                res = px.xform_copy(scene, tgt, bone_name=bname, view_layer=vl)
                return True, card_mod.SUCCESS_KIND, iface_(px._MSG_XFORM_COPIED).format(
                    target=res["source"], frame=res["frame"],
                ), ""
            if action == "xform_paste":
                res = px.xform_paste(scene, tgt, bone_name=bname, view_layer=vl)
                bpy.ops.ed.undo_push(message="Paste World Xform")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(px._MSG_XFORM_PASTED).format(
                    target=bname or tgt.name, err=res["max_err_mm"],
                ), ""
            fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
            res = px.xform_hold_world(scene, tgt, bone_name=bname, frame_start=fs, frame_end=fe, view_layer=vl)
            bpy.ops.ed.undo_push(message="Pin World Xform")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, iface_(px._MSG_XFORM_HELD).format(
                target=bname or tgt.name, count=res["frames_held"], err=res["max_drift_mm"],
            ), ""
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""

    if action == "global_offset_current":
        tgt = arm or mesh
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        ospace = str(opts.get("offset_space") or "WORLD").upper()
        try:
            res = ro.apply_global_offset(
                scene, tgt, space=ospace, frame_start=fs, frame_end=fe,
                capture_from_current=True, view_layer=vl,
            )
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message="Apply Global Offset")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ro._MSG_OFFSET_OK).format(
            count=res["frames_modified"], bones=max(1, len(res["bones"])),
        ), ""

    if action == "repath_extract":
        tgt = arm or mesh
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        try:
            res = ro.extract_animation_path(scene, tgt, frame_start=fs, frame_end=fe, view_layer=vl)
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message="Extract Repath Curve")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ro._MSG_REPATH_EXTRACTED).format(
            curve=res["curve_object"], knots=res["knot_count"],
        ), ""

    if action == "repath_apply":
        tgt = arm or mesh
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        curve = ro._find_repath_curve(scene, tgt)
        if curve is None:
            return False, card_mod.ERROR_KIND, iface_(ro._MSG_NEED_CURVE), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        try:
            res = ro.apply_animation_repath(scene, tgt, curve, frame_start=fs, frame_end=fe, view_layer=vl)
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message="Apply Animation Repath")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ro._MSG_REPATH_APPLIED).format(
            target=res["bone_name"] or res["target_object"],
            curve=res["curve_object"],
            count=res["frames_repathed"],
            followers=len(res["synced_followers"]),
        ), ""

    if action in ("mirror_anim", "mirror_anim_half"):
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=arm)
        half = (action == "mirror_anim_half")
        try:
            res = ro.mirror_animation_range(
                scene, arm, mode="MIRROR_CLIP", frame_start=fs, frame_end=fe,
                cycle_half_offset=half, view_layer=vl,
            )
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message="Mirror Animation Range")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ro._MSG_MIRROR_OK).format(
            mode=res["mode"], bones=res["bones_mirrored"], count=res["frames_mirrored"],
        ), ""

    if action in ("selset_save", "selset_auto", "selset_select", "selset_key", "selset_reset"):
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        try:
            if action == "selset_auto":
                res = ssets.auto_create_humanoid_sets(arm)
                bpy.ops.ed.undo_push(message="Auto-Create Selection Sets")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(ssets._MSG_SET_AUTO).format(
                    count=len(res["created_sets"]), rig=arm.name,
                ), ""
            if action == "selset_save":
                existing = ssets.read_selection_sets(arm)
                base_name = (arm.data.bones.active.name if arm.data.bones.active else f"Set {len(existing) + 1}")
                res = ssets.save_selection_set(arm, base_name)
                bpy.ops.ed.undo_push(message=f"Save Selection Set {base_name}")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(ssets._MSG_SET_SAVED).format(
                    name=res["set_name"], count=res["bone_count"],
                ), ""
            if action == "selset_select":
                res = ssets.select_selection_set(arm, str(value or ""), mode="REPLACE")
                bpy.ops.ed.undo_push(message=f"Select Set {value}")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(ssets._MSG_SET_SELECTED).format(
                    count=res["selected_count"], name=res["set_name"],
                ), ""
            if action == "selset_key":
                res = ssets.key_selection_set(scene, arm, str(value or ""))
                bpy.ops.ed.undo_push(message=f"Key Set {value}")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(ssets._MSG_SET_KEYED).format(
                    count=res["keyed_count"], name=res["set_name"], frame=res["frame"],
                ), ""
            res = ssets.reset_selection_set(arm, str(value or ""), view_layer=vl)
            bpy.ops.ed.undo_push(message=f"Reset Set {value}")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, iface_(ssets._MSG_SET_RESET).format(
                count=res["reset_count"], name=res["set_name"],
            ), ""
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""

    return None
