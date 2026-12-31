# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Card action handlers for Trails, Ghosts, Picker, Puppet Pose, Sliders, Pivot, Xform, Repath & Selection Sets."""

import bpy

from . import (
    animator_pack_card as card_mod,
    animator_pack_ops as ap_ops,
    animator_path_timing as pt,
    animator_pivot_bank as pbank,
    animator_pivot_ops as pops_piv,
    animator_pivot_session as psess,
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
    """Resolve the active motion target (matches snapshot: honors active Object-Mode target before armature)."""
    active = getattr(vl.objects, "active", None) if vl is not None else None
    if active is not None and active != arm and getattr(active, "mode", "OBJECT") == "OBJECT":
        return active
    if arm is not None:
        return arm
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

    if action in {"smooth_3d_arc", "even_3d_arc"}:
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        from types import SimpleNamespace
        from .studios.motion_paths.ops import apply_motion_path_ops
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
        op_nm = "SMOOTH_ARC" if action == "smooth_3d_arc" else "EVEN_SPACING"
        live_ctx = SimpleNamespace(scene=scene, view_layer=vl, active_object=tgt, is_live_card=True)
        rec = apply_motion_path_ops(live_ctx, {
            "kind": "motion_path_ops", "target": None,
            "parameters": {"operation": op_nm, "target": tgt.name, "bone": bname or None, "frame_start": fs, "frame_end": fe},
        })
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
        tg.refresh_active_overlays(scene, vl)
        bpy.ops.ed.undo_push(message=f"3D Motion Path {op_nm}")  # i18n: Blender undo step label
        msg_ok = (
            iface_("Smoothed 3D motion arc on {name}.", name=tgt.name)
            if action == "smooth_3d_arc"
            else iface_("Equalized 3D arc spacing on {name}.", name=tgt.name)
        )
        return True, card_mod.SUCCESS_KIND, msg_ok, ""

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

    if action in ("pivot_bank_modal", "pivot_bank_presets", "pivot_bank_add", "pivot_bank_select"):
        tgt = motion_tgt
        if tgt is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
        if action == "pivot_bank_modal":
            return invoke_modal(
                window, scene, vl, bpy.ops.angelo.anim_pivot_bank_modal,
                iface_("Pose Multi-Pivot active — click/1..9/Tab to switch, R to rotate, P+Click to pick surface, Esc to exit."),
                target_name=tgt.name, bone_name=bname,
            )
        try:
            if action == "pivot_bank_presets":
                res = pbank.auto_populate_contact_presets(scene, tgt, bone_name=bname, view_layer=vl)
                bpy.ops.ed.undo_push(message="Auto Contact Pivot Presets")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(
                    "Added {n} contact pivots ({prov}) on {tgt}.",
                    n=res["pivots_added"], prov=res["provenance"], tgt=bname or tgt.name,
                ), ""
            if action == "pivot_bank_add":
                piv_src = str(opts.get("pivot_source", "CURSOR")).upper()
                src_for_pt = "CURSOR" if piv_src == "BANK" else piv_src
                at_w = psess._resolve_pivot_world_location(scene, tgt, bname, pivot_source=src_for_pt)
                _, _bpivs = pbank.read_target_bank(tgt, bone_name=bname)
                nm = pbank.next_unique_pivot_name(_bpivs, "pivot")
                res = pbank.upsert_bank_pivot(
                    scene, tgt, bone_name=bname, name=nm, at_world=tuple(at_w), activate=True, view_layer=vl,
                )
                bpy.ops.ed.undo_push(message=f"Add Persistent Pivot {nm}")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(
                    "Saved pivot '{nm}' on {tgt}.", nm=res["active_pivot"], tgt=bname or tgt.name,
                ), ""
            res = pbank.set_active_bank_pivot(tgt, bone_name=bname, name=str(value or ""))
            bpy.ops.ed.undo_push(message="Select Persistent Pivot")  # i18n: Blender undo step label
            return True, card_mod.INFO_KIND, iface_(
                "Active pivot: {nm} on {tgt}.", nm=res["active_pivot"], tgt=bname or tgt.name,
            ), ""
        except Exception as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""

    if action in (
        "pivot_session_start", "pivot_session_add", "pivot_session_relocate",
        "pivot_session_bake", "pivot_session_cancel",
    ):
        try:
            piv_src = str(opts.get("pivot_source", "CURSOR")).upper()
            piv_base = str(opts.get("pivot_base_motion", "HOLD")).upper()
            piv_out = str(opts.get("pivot_output", "BASE")).upper()
            piv_kmode = str(opts.get("pivot_key_mode", "DENSE")).upper()
            if action == "pivot_session_start":
                tgt = motion_tgt
                if tgt is None:
                    return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
                bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
                fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt)
                bank_at = None
                src_use = piv_src
                if piv_src == "BANK":
                    act_nm, _ = pbank.read_target_bank(tgt, bone_name=bname)
                    pv_b = pbank.find_bank_pivot(tgt, act_nm, bone_name=bname) if act_nm else None
                    if pv_b is not None:
                        from . import animator_pivot_core as pcore
                        bank_at = pbank.local_to_world_pivot(pcore._read_world_rigid(tgt, bone_name=bname), pv_b["at_local"])
                        src_use = "EXPLICIT"
                    else:
                        src_use = "CURSOR"
                res = psess.create_pivot_session(
                    scene, tgt, bone_name=bname, pivot_source=src_use, pivot_xyz=bank_at,
                    base_motion=piv_base, frame_start=fs, frame_end=fe, view_layer=vl,
                )
                bpy.ops.ed.undo_push(message="Start Live Multi-Pivot Session")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(pops_piv._MSG_SESSION_START).format(
                    target=bname or tgt.name, pivot=res["pivot_object"],
                ), ""
            sess = psess.find_active_pivot_session(scene, active_obj=getattr(vl.objects, "active", None))
            if sess is None:
                if action == "pivot_session_cancel":
                    tgt = motion_tgt
                    bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
                    if tgt is not None and psess.cleanup_orphaned_pivot_constraints(tgt, bone_name=bname, scene=scene) > 0:
                        bpy.ops.ed.undo_push(message="Clean Orphaned Multi-Pivot Constraints")  # i18n: Blender undo step label
                        return True, card_mod.INFO_KIND, iface_(pops_piv._MSG_SESSION_CANCEL), ""
                return False, card_mod.ERROR_KIND, iface_(pops_piv._MSG_NO_SESSION), ""
            if action == "pivot_session_add":
                bank_at = None
                src_use = piv_src
                if piv_src == "BANK":
                    tgt = motion_tgt
                    bname = arm.data.bones.active.name if (arm is not None and tgt == arm and arm.data.bones.active is not None) else ""
                    if tgt is not None:
                        act_nm, _ = pbank.read_target_bank(tgt, bone_name=bname)
                        pv_b = pbank.find_bank_pivot(tgt, act_nm, bone_name=bname) if act_nm else None
                        if pv_b is not None:
                            from . import animator_pivot_core as pcore
                            bank_at = pbank.local_to_world_pivot(pcore._read_world_rigid(tgt, bone_name=bname), pv_b["at_local"])
                            src_use = "EXPLICIT"
                        else:
                            src_use = "CURSOR"
                    else:
                        src_use = "CURSOR"
                res = psess.add_pivot_to_session(scene, sess, pivot_source=src_use, pivot_xyz=bank_at, view_layer=vl)
                bpy.ops.ed.undo_push(message="Add Live Multi-Pivot")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(pops_piv._MSG_PIVOT_ADDED).format(
                    count=res["pivot_count"], pivot=res["pivot_object"],
                ), ""
            if action == "pivot_session_relocate":
                act_obj = getattr(vl.objects, "active", None)
                pivs = psess._session_pivots(sess)
                piv_obj = act_obj if (act_obj in pivs) else (pivs[-1] if pivs else None)
                if piv_obj is None:
                    return False, card_mod.ERROR_KIND, iface_(pops_piv._MSG_NO_SESSION), ""
                res = psess.relocate_pivot(scene, piv_obj, pivot_source=("CURSOR" if piv_src == "BANK" else piv_src), view_layer=vl)
                bpy.ops.ed.undo_push(message="Relocate Live Multi-Pivot")  # i18n: Blender undo step label
                return True, card_mod.SUCCESS_KIND, iface_(pops_piv._MSG_PIVOT_MOVED).format(
                    pivot=res["pivot_object"],
                ), ""
            if action == "pivot_session_cancel":
                psess.cancel_pivot_session(scene, sess, view_layer=vl)
                bpy.ops.ed.undo_push(message="Cancel Live Multi-Pivot Session")  # i18n: Blender undo step label
                return True, card_mod.INFO_KIND, iface_(pops_piv._MSG_SESSION_CANCEL), ""
            res = psess.bake_pivot_session(scene, sess, output_mode=piv_out, key_mode=piv_kmode, cleanup=True, view_layer=vl)
            verdict = str(res.get("verdict", "SOLVED")).upper()
            if verdict == "FAILED":
                return False, card_mod.ERROR_KIND, iface_(
                    "Multi-Pivot bake failed verification (err {err:.2f} mm) and was rolled back; helpers kept.",
                    err=res["max_err_mm"],
                ), ""
            bpy.ops.ed.undo_push(message="Bake Live Multi-Pivot Session")  # i18n: Blender undo step label
            k_written = int(res.get("keys_written", res["frames_baked"]))
            k_used = res.get("key_mode_used", res.get("key_mode", "DENSE"))
            layer_s = f" [{res['layer_name']}]" if (res.get("output_mode") == "OFFSET_LAYER" and res.get("layer_name")) else ""
            title = iface_(
                "Baked {count} pivots ({keys}/{frames} keys, {mode}, err {err:.2f} mm){layer}.",
                count=res["pivot_count"], keys=k_written, frames=res["frames_baked"],
                mode=k_used, err=res["max_err_mm"], layer=layer_s,
            )
            warns = list(res.get("warnings") or ())
            if not res.get("cleaned_up"):
                warns.append(iface_("helpers kept"))
            warn_body = ", ".join(warns) if warns else ""
            kind = card_mod.WARN_KIND if (verdict != "SOLVED" or warns) else card_mod.SUCCESS_KIND
            return True, kind, title, warn_body
        except Exception as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""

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

    if action.startswith("mocap_"):
        from types import SimpleNamespace
        from .studios.mocap_studio.blender.ops import apply_mocap_studio_ops
        from .studios.mocap_studio.capture.gate import default_gate
        from .studios.mocap_studio.blender.stage import PROTOCOL_DEFAULTS

        if action in ("mocap_grant_approve", "mocap_grant_dismiss"):
            req_id = str(value or "").strip()
            try:
                grant = default_gate().resolve_pending_request(req_id, approve=(action == "mocap_grant_approve"))
            except Exception as exc:
                return False, card_mod.ERROR_KIND, str(exc), ""
            if action == "mocap_grant_approve" and grant is not None:
                return True, card_mod.SUCCESS_KIND, iface_("Approved MoCap {gc} grant.", gc=grant.grant_class), ""
            return True, card_mod.INFO_KIND, iface_("Dismissed MoCap grant request."), ""

        if action == "mocap_vid_download":
            if not opts.get("mocap_vid_accept_licence"):
                return False, card_mod.ERROR_KIND, iface_("Accept the Apache-2.0 licence before downloading."), ""
            from . import motion_install, motion_setup
            grant = None
            try:
                grant = default_gate().mint_user_grant("model_download", ttl_s=60.0)
                base = motion_install.root()
                if base is None:
                    return False, card_mod.ERROR_KIND, iface_("Angelo user folder is unavailable."), ""
                motion_setup.begin(base, "video_capture", "video_capture", {"apache-2.0": True})
            except Exception as exc:
                return False, card_mod.ERROR_KIND, str(exc), ""
            finally:
                if grant is not None:
                    default_gate().revoke(grant.grant_id)
            return True, card_mod.INFO_KIND, iface_("Started Video Capture pack download…"), ""

        if action == "mocap_vid_capture":
            return invoke_modal(
                window, scene, vl, bpy.ops.angelo.mocap_video_pick, iface_("Choose a video or keypoints file…"),
                armature_name=arm.name if arm is not None else "",
                include_hands=bool(opts.get("mocap_vid_hands", True)),
                include_face=bool(opts.get("mocap_vid_face", True)),
                face_smoothing=str(opts.get("mocap_vid_face_smooth", "ADAPTIVE")).upper(),
                gnm_preview=bool(opts.get("mocap_vid_preview", True)),
                bake_springs=bool(opts.get("mocap_vid_springs", True)),
            )

        if action == "mocap_vid_cancel":
            live_ctx = SimpleNamespace(scene=scene, view_layer=vl, active_object=arm, is_live_card=True)
            rec = apply_mocap_studio_ops(live_ctx, {
                "kind": "mocap_studio_ops", "target": None,
                "parameters": {"operation": "JOB", "target": None, "args": {"action": "CANCEL", "job_id": str(value or "")}},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
            return True, card_mod.INFO_KIND, iface_("Cancelled Video MoCap job."), ""

        if action in ("mocap_clean_face", "mocap_face_toggle_raw", "mocap_face_revert", "mocap_check"):
            from .studios.mocap_studio.blender.apply import find_animated_face_mesh, toggle_face_raw_preview
            act_obj = getattr(getattr(vl, "objects", None), "active", None)
            is_face_act = act_obj is not None and act_obj.type != "ARMATURE" and (
                (act_obj.type == "MESH" and getattr(act_obj.data, "shape_keys", None))
                or act_obj.get("angelo_face_controls") is not None
            )
            tgt_obj = act_obj if is_face_act else arm

            if action == "mocap_face_toggle_raw":
                f_tgt = tgt_obj if is_face_act else find_animated_face_mesh(scene, arm)
                if f_tgt is None:
                    return False, card_mod.ERROR_KIND, iface_("Select a face mesh or rigged character with facial animation."), ""
                t_res = toggle_face_raw_preview(f_tgt, arm_obj=arm)
                if not t_res.get("ok"):
                    return False, card_mod.ERROR_KIND, str(t_res.get("error") or action), ""
                if t_res.get("mode") == "RAW":
                    return True, card_mod.INFO_KIND, iface_("Previewing raw face take."), str(t_res.get("active_action") or "")
                return True, card_mod.INFO_KIND, iface_("Previewing stabilized face take."), str(t_res.get("active_action") or "")

            if tgt_obj is None:
                return False, card_mod.ERROR_KIND, iface_("Select a face mesh or rigged character with facial animation."), ""

            range_args: dict = {}
            if range_mode != "ACTION_RANGE":
                fs_r, fe_r = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=tgt_obj)
                range_args["frame_start"] = int(fs_r)
                range_args["frame_end"] = int(fe_r)

            live_ctx = SimpleNamespace(scene=scene, view_layer=vl, active_object=tgt_obj, is_live_card=True)
            if action == "mocap_check":
                rec = apply_mocap_studio_ops(live_ctx, {
                    "kind": "mocap_studio_ops",
                    "target": tgt_obj.name,
                    "parameters": {"operation": "CLEAN", "target": tgt_obj.name, "args": {"mode": "CHECK", **range_args}},
                })
                if not rec.get("ok"):
                    return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
                data = rec.get("data") or {}
                fm = data.get("face_metrics") or {}
                has_pops = "pops_found" in data
                if has_pops and fm:
                    detail = iface_(
                        "Body: {pops} pops · Face jitter {j:.4f} ({blinks} blinks)",
                        pops=int(data.get("pops_found", 0)),
                        j=float(fm.get("jitter_rms", 0.0)),
                        blinks=int(fm.get("blink_peaks_total", 0)),
                    )
                elif fm:
                    detail = iface_(
                        "Face jitter {j:.4f} · {blinks} blinks ({ch} channels)",
                        j=float(fm.get("jitter_rms", 0.0)),
                        blinks=int(fm.get("blink_peaks_total", 0)),
                        ch=int(fm.get("channels", 0)),
                    )
                else:
                    detail = iface_("Body: {pops} pops found", pops=int(data.get("pops_found", 0)))
                return True, card_mod.INFO_KIND, iface_("MoCap Take Check complete."), detail

            if action == "mocap_face_revert":
                rec = apply_mocap_studio_ops(live_ctx, {
                    "kind": "mocap_studio_ops",
                    "target": tgt_obj.name,
                    "parameters": {"operation": "CLEAN", "target": tgt_obj.name, "args": {"mode": "REVERT_FACE"}},
                })
                if not rec.get("ok"):
                    return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
                bpy.ops.ed.undo_push(message="MoCap Studio Revert Face")  # i18n: Blender undo step label
                data = rec.get("data") or {}
                return True, card_mod.INFO_KIND, iface_("Reverted facial animation to raw."), str(data.get("action") or "")

            f_preset = str(opts.get("mocap_face_preset", "ADAPTIVE")).upper()
            f_strength = float(opts.get("mocap_face_strength", 1.0))
            rec = apply_mocap_studio_ops(live_ctx, {
                "kind": "mocap_studio_ops",
                "target": tgt_obj.name,
                "parameters": {
                    "operation": "CLEAN",
                    "target": tgt_obj.name,
                    "args": {
                        "mode": "FACE_ADAPTIVE",
                        "face_preset": f_preset,
                        "face_strength": f_strength,
                        "source": "AUTO",
                        **range_args,
                    },
                },
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
            fm = (rec.get("data") or {}).get("face_metrics") or {}
            if fm.get("already_smoothed"):
                return True, card_mod.INFO_KIND, iface_("Face animation already stabilized with current settings."), str(fm.get("action") or "")
            bpy.ops.ed.undo_push(message="MoCap Studio Stabilize Face")  # i18n: Blender undo step label
            pct = float(fm.get("jitter_reduction_pct", 0.0))
            b_kept = int(fm.get("blink_peaks_preserved", 0))
            b_tot = int(fm.get("blink_peaks_total", 0))
            ch_n = int(fm.get("channels_smoothed", 0))
            if pct >= 0.0:
                detail = (
                    iface_("-{pct:.1f}% jitter · {kept}/{total} blinks · {ch} ch", pct=pct, kept=b_kept, total=b_tot, ch=ch_n)
                    if b_tot > 0
                    else iface_("-{pct:.1f}% jitter · {ch} channels", pct=pct, ch=ch_n)
                )
            else:
                detail = (
                    iface_("Jitter +{pct:.1f}% · {kept}/{total} blinks · {ch} ch", pct=abs(pct), kept=b_kept, total=b_tot, ch=ch_n)
                    if b_tot > 0
                    else iface_("Jitter +{pct:.1f}% · {ch} channels", pct=abs(pct), ch=ch_n)
                )
            return True, card_mod.SUCCESS_KIND, iface_("Stabilized facial animation."), detail

        if arm is None and action != "mocap_live_stop":
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        live_ctx = SimpleNamespace(scene=scene, view_layer=vl, active_object=arm, is_live_card=True)
        proto = str(opts.get("mocap_protocol") or "VMC").upper()
        op_map = {
            "mocap_calibrate": ("CALIBRATE", {"pose_type": "T_POSE"}),
            "mocap_live_stop": ("LIVE", {"action": "STOP"}),
            "mocap_rec_start": ("LIVE", {"action": "RECORD_START", "preroll_s": 3.0}),
            "mocap_rec_stop": ("LIVE", {"action": "RECORD_STOP"}),
            "mocap_check": ("CLEAN", {"mode": "CHECK"}),
            "mocap_clean_fix": ("CLEAN", {"mode": "FIX"}),
            "mocap_pin_contacts": ("CONTACTS", {"mode": "PIN"}),
            "mocap_balance": ("BALANCE", {"strength": 0.5}),
            "mocap_make_loop": ("LOOP", {"straighten_heading": True}),
            "mocap_mirror_take": ("MIRROR", {"axis": "X"}),
            "mocap_offset_layer": ("LAYER", {"mode": "CREATE_OFFSET"}),
            "mocap_bake_offset": ("LAYER", {"mode": "BAKE_OFFSET"}),
        }
        if action == "mocap_live_start":
            # Direct user click in Angelo card mints the required session-bound grant safely.
            from . import face_rig_stream
            port = PROTOCOL_DEFAULTS.get(proto, 39539)
            lan_ips = None
            if proto == "COMPANION_WEB":
                ips = face_rig_stream.addresses() or ["127.0.0.1"]
                bind_host = "0.0.0.0" if ips[0] != "127.0.0.1" else "127.0.0.1"
                gclass = "camera" if bind_host == "127.0.0.1" else "lan_server"
                lan_ips = ips
            else:
                # Hardware suits/phones/OptiTrack send UDP over LAN or localhost -> bind 0.0.0.0
                bind_host = "0.0.0.0"
                gclass = "udp_listen"
            try:
                default_gate().mint_user_grant(gclass, interface=bind_host, port=port)
            except Exception as exc:
                return False, card_mod.ERROR_KIND, str(exc), ""
            selected_arms = [
                obj.name for obj in (getattr(vl, "objects", None) or ())
                if getattr(obj, "type", "") == "ARMATURE" and obj.select_get()
            ]
            if arm is not None and arm.name not in selected_arms:
                selected_arms.insert(0, arm.name)
            op_name, extra = "LIVE", {
                "action": "START",
                "protocol": proto,
                "host": bind_host,
                "port": port,
                "targets": selected_arms,
                **({"lan_ips": lan_ips} if lan_ips else {}),
            }
        elif action in op_map:
            op_name, extra = op_map[action]
        else:
            return None
        rec = apply_mocap_studio_ops(live_ctx, {
            "kind": "mocap_studio_ops",
            "target": arm.name if arm is not None else None,
            "parameters": {"operation": op_name, "target": arm.name if arm is not None else None, "args": extra},
        })
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
        if action not in ("mocap_check", "mocap_live_start", "mocap_live_stop", "mocap_rec_start"):
            bpy.ops.ed.undo_push(message=f"MoCap Studio {op_name}")  # i18n: Blender undo step label
        data = rec.get("data") or {}
        comp_url = str((data.get("companion") or {}).get("url") or "")
        detail = comp_url or str(data.get("hint") or data.get("action") or "")
        return True, card_mod.SUCCESS_KIND, iface_("MoCap Studio: {op} complete.", op=op_name), detail

    if action in ("mech_detect", "mech_rig_vehicle", "mech_gear_train", "mech_piston", "mech_cable"):
        from types import SimpleNamespace
        from .studios.vehicle_mech_rig.ops import apply_vehicle_mech_rig_ops

        sel_objs = [o for o in (getattr(vl, "objects", None) or ()) if o.select_get()]
        act_obj = getattr(vl, "objects", None).active if getattr(vl, "objects", None) else None
        if act_obj is not None and act_obj not in sel_objs:
            sel_objs.append(act_obj)
        live_ctx = SimpleNamespace(scene=scene, view_layer=vl, active_object=act_obj, selected_objects=sel_objs, is_live_card=True)
        if action in ("mech_gear_train", "mech_piston"):
            if len(sel_objs) < 2:
                return False, card_mod.WARN_KIND, iface_("Select 2 objects first (source, then driven)."), ""
            src_obj = next((o for o in sel_objs if o != act_obj), sel_objs[0])
            drv_obj = act_obj if (act_obj is not None and act_obj != src_obj) else sel_objs[1]
            if action == "mech_gear_train":
                req = {"operation": "ADD_MECHANISM", "mechanism_type": "GEAR", "source_object": src_obj.name, "driven_object": drv_obj.name, "teeth_source": 16, "teeth_driven": 32}
            else:
                req = {"operation": "ADD_MECHANISM", "mechanism_type": "PISTON", "source_object": src_obj.name, "driven_object": drv_obj.name}
        elif action == "mech_cable":
            req = {"operation": "ADD_MECHANISM", "mechanism_type": "CABLE"}
            if len(sel_objs) >= 2:
                src_obj = next((o for o in sel_objs if o != act_obj), sel_objs[0])
                drv_obj = act_obj if (act_obj is not None and act_obj != src_obj) else sel_objs[1]
                req["source_object"] = src_obj.name
                req["driven_object"] = drv_obj.name
        elif action == "mech_detect":
            req = {"operation": "INSPECT", **({"part_objects": [o.name for o in sel_objs]} if sel_objs else {})}
        else:
            req = {"operation": "AUTO_RIG", **({"part_objects": [o.name for o in sel_objs]} if sel_objs else {})}
        rec = apply_vehicle_mech_rig_ops(live_ctx, {"kind": "vehicle_mech_rig_ops", "target": None, "parameters": req})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, str(rec.get("message") or rec.get("error") or action), ""
        if rec.get("scene_changed"):
            bpy.ops.ed.undo_push(message=f"Vehicle Mech {req['operation']}")  # i18n: Blender undo step label
        m = rec.get("measured") or {}
        warns = rec.get("warnings") or []
        warn_body = str(warns[0].get("message") or warns[0].get("code") or "") if (warns and isinstance(warns[0], dict)) else (str(warns[0]) if warns else "")
        kind = card_mod.WARN_KIND if warn_body else card_mod.SUCCESS_KIND
        if action in ("mech_detect", "mech_rig_vehicle"):
            title = iface_("Vehicle Rig: {op} ({w} wheels, chassis '{ch}').", op=req["operation"], w=int(m.get("wheel_count", 0)), ch=str(m.get("chassis") or "none"))
        elif action == "mech_gear_train":
            title = iface_("Wired gear driver ({src} -> {drv}, ratio {r:.2f}).", src=req["source_object"], drv=req["driven_object"], r=float(m.get("gear_ratio", 0.5)))
        elif action == "mech_piston":
            title = iface_("Wired tracked piston ({src} <-> {drv}).", src=req["source_object"], drv=req["driven_object"])
        else:
            title = iface_("Created catenary cable '{name}'.", name=str(m.get("cable_object") or "Angelo_Mech_Cable"))
        return True, kind, title, warn_body

    if action in (
        "ref_deck_toggle", "ref_deck_add", "ref_deck_sheet", "ref_deck_grid",
        "ref_deck_board_select", "ref_deck_board_add", "ref_deck_opacity",
        "ref_deck_sync_here", "ref_deck_speed_toggle", "ref_deck_flip_v",
        "ref_deck_grayscale", "ref_deck_guide_cycle", "ref_deck_clear_draw", "ref_deck_remove",
    ):
        from types import SimpleNamespace
        from .studios.motion_ref_deck import deck_doc as mref_dd, ops as mref_ops, overlay as mref_ov

        if action == "ref_deck_add":
            try:
                areas = live_windows.areas(window if window is not None else getattr(bpy.context, "window", None))
                v3d = next((a for a in areas if a.type == "VIEW_3D"), None)
                override = {"scene": scene, "view_layer": vl}
                if window is not None:
                    override["window"] = window
                if v3d is not None:
                    override["area"] = v3d
                with bpy.context.temp_override(**override):
                    bpy.ops.angelo.motion_ref_deck_add_file("INVOKE_DEFAULT")
                return True, card_mod.INFO_KIND, iface_("Choose a reference video or image to add."), ""
            except Exception as exc:
                return False, card_mod.ERROR_KIND, str(exc), ""
        live_ctx = SimpleNamespace(scene=scene, view_layer=vl, is_live_card=True)
        if action == "ref_deck_toggle":
            rec = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
                "kind": "motion_ref_deck_ops",
                "parameters": {"operation": "PLAYBACK_SET", "overlay_action": "TOGGLE"},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
            state_lbl = iface_("opened") if mref_ov.is_open() else iface_("closed")
            return True, card_mod.INFO_KIND, iface_("Motion Reference Deck {state}.", state=state_lbl), ""
        if action == "ref_deck_board_select":
            rec = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
                "kind": "motion_ref_deck_ops",
                "parameters": {"operation": "BOARD_EDIT", "board_action": "SELECT", "board_id": str(value or "")},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
            bpy.ops.ed.undo_push(message="Ref Deck Switch Board")  # i18n: Blender undo step label
            return True, card_mod.INFO_KIND, str(rec.get("message") or ""), ""
        if action == "ref_deck_board_add":
            doc = mref_dd.load_deck_doc(scene.get(mref_dd.SCENE_PROP))
            used_bn = {str(b.get("name") or "").strip().lower() for b in doc["boards"]}
            bi = len(doc["boards"]) + 1
            while f"board {bi}" in used_bn:
                bi += 1
            bname = f"Board {bi}"
            rec = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
                "kind": "motion_ref_deck_ops",
                "parameters": {"operation": "BOARD_EDIT", "board_action": "CREATE", "board_name": bname},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
            bpy.ops.ed.undo_push(message=f"Ref Deck Create {bname}")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, str(rec.get("message") or ""), ""
        if action == "ref_deck_grid":
            grid = str(value or opts.get("ref_deck_grid") or "2X2").upper()
            rec = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
                "kind": "motion_ref_deck_ops",
                "parameters": {"operation": "BOARD_EDIT", "board_action": "SET_LAYOUT", "grid_mode": grid},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
            bpy.ops.ed.undo_push(message=f"Ref Deck Grid {grid}")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, iface_("Ref Deck grid set to {grid}.", grid=grid), ""
        if action == "ref_deck_opacity":
            op_val = float(value or 0.92)
            rec = mref_ops.apply_motion_ref_deck_ops(live_ctx, {
                "kind": "motion_ref_deck_ops",
                "parameters": {"operation": "BOARD_EDIT", "board_action": "SET_LAYOUT", "opacity": op_val},
            })
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
            bpy.ops.ed.undo_push(message="Ref Deck Opacity")  # i18n: Blender undo step label
            return True, card_mod.INFO_KIND, iface_("Ref Deck opacity set to {pct}%.", pct=int(round(op_val * 100))), ""

        doc = mref_dd.load_deck_doc(scene.get(mref_dd.SCENE_PROP))
        brd = mref_dd.get_board(doc)
        vis_clips = mref_dd.filter_clips_by_tag(brd)
        sel_idx = int(mref_ov._STATE.selected_cell)
        # Never redirect destructive clip buttons to the last clip when an empty grid cell is selected!
        sel_clip = vis_clips[sel_idx] if (0 <= sel_idx < len(vis_clips)) else None
        if action in (
            "ref_deck_sync_here", "ref_deck_speed_toggle", "ref_deck_flip_h", "ref_deck_flip_v",
            "ref_deck_grayscale", "ref_deck_guide_cycle", "ref_deck_reset_ab",
            "ref_deck_clear_frame", "ref_deck_clear_draw", "ref_deck_remove",
        ):
            if sel_clip is None:
                return False, card_mod.WARN_KIND, iface_("Select a populated reference cell first."), ""
            cid = sel_clip["id"]
            if action == "ref_deck_sync_here":
                req = {"operation": "CLIP_SET", "clip_id": cid, "sync_frame": int(scene.frame_current), "sync_mode": "TIMELINE"}
            elif action == "ref_deck_speed_toggle":
                _spds = (0.25, 0.5, 1.0, 2.0)
                cur_s = float(sel_clip.get("speed", 1.0))
                idx_s = min(range(len(_spds)), key=lambda i: abs(_spds[i] - cur_s))
                nxt_spd = _spds[(idx_s + 1) % len(_spds)]
                req = {"operation": "CLIP_SET", "clip_id": cid, "speed": nxt_spd}
            elif action == "ref_deck_flip_h":
                req = {"operation": "CLIP_SET", "clip_id": cid, "flip_h": not bool(sel_clip.get("flip_h", False))}
            elif action == "ref_deck_flip_v":
                req = {"operation": "CLIP_SET", "clip_id": cid, "flip_v": not bool(sel_clip.get("flip_v", False))}
            elif action == "ref_deck_grayscale":
                req = {"operation": "CLIP_SET", "clip_id": cid, "grayscale": not bool(sel_clip.get("grayscale", False))}
            elif action == "ref_deck_guide_cycle":
                _gmodes = ("NONE", "THIRDS", "CENTER_CROSS", "DYNAMIC_SYMMETRY", "PLUMB_LINE")
                cur_g = str(sel_clip.get("guide_mode", "NONE")).upper()
                nxt_g = _gmodes[(_gmodes.index(cur_g) + 1) % len(_gmodes)] if cur_g in _gmodes else "THIRDS"
                req = {"operation": "CLIP_SET", "clip_id": cid, "guide_mode": nxt_g}
            elif action == "ref_deck_reset_ab":
                tot = max(1, int(sel_clip.get("frame_count", 1) or 1))
                req = {"operation": "CLIP_SET", "clip_id": cid, "in_frame": 0, "out_frame": tot - 1}
            elif action == "ref_deck_clear_frame":
                req = {"operation": "ANNOTATE", "clip_id": cid, "annot_action": "CLEAR_FRAME"}
            elif action == "ref_deck_clear_draw":
                req = {"operation": "ANNOTATE", "clip_id": cid, "annot_action": "CLEAR_CLIP"}
            else:
                req = {"operation": "CLIP_REMOVE", "clip_id": cid}
            rec = mref_ops.apply_motion_ref_deck_ops(live_ctx, {"kind": "motion_ref_deck_ops", "parameters": req})
            if not rec.get("ok"):
                return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
            bpy.ops.ed.undo_push(message=f"Ref Deck {req['operation']}")  # i18n: Blender undo step label
            return True, card_mod.SUCCESS_KIND, str(rec.get("message") or ""), ""

        sheet_params = {"operation": "CONTACT_SHEET"}
        if sel_clip is not None:
            sheet_params["clip_id"] = sel_clip["id"]
        rec = mref_ops.apply_motion_ref_deck_ops(live_ctx, {"kind": "motion_ref_deck_ops", "parameters": sheet_params})
        if not rec.get("ok"):
            return False, card_mod.ERROR_KIND, str(rec.get("message") or action), ""
        m = rec.get("measured") or {}
        img_ref = str(m.get("angelo_view_image") or f"IMAGE:{m.get('image_name') or 'Angelo_RefDeck_Sheet'}")
        return True, card_mod.SUCCESS_KIND, iface_("Built contact sheet '{name}'.", name=img_ref), ""

    if action in ("jiggle_setup", "jiggle_update", "jiggle_test_bounce", "jiggle_adjust_regions", "jiggle_remove", "jiggle_export"):
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        from .studios.body_jiggle import ops as bj_ops
        if action == "jiggle_adjust_regions":
            return invoke_modal(
                window, scene, vl, bpy.ops.angelo.body_jiggle_regions_modal,
                iface_("Adjusting Body Jiggle regions — drag to move/resize, E to toggle, Enter to apply."),
                armature_name=arm.name,
            )
        if action == "jiggle_test_bounce":
            ok, msg = bj_ops.start_test_bounce_preview(scene, arm)
            return ok, (card_mod.INFO_KIND if ok else card_mod.WARN_KIND), msg, ""
        if action == "jiggle_remove":
            try:
                res = bj_ops.remove_body_jiggle(scene, {"armature": arm.name})
                if not res.get("removed"):
                    return True, card_mod.INFO_KIND, iface_("Nothing to remove — Body Jiggle is not set up on this rig."), ""
                bpy.ops.ed.undo_push(message="Remove Body Jiggle")  # i18n: Blender undo step label
                warns = res.get("warnings") or []
                return True, (card_mod.WARN_KIND if warns else card_mod.SUCCESS_KIND), iface_("Removed Body Jiggle ({n} vertices restored).", n=int(res.get("restored_vertices", 0))), (warns[0] if warns else "")
            except Exception as exc:
                return False, card_mod.ERROR_KIND, str(exc), ""
        if action == "jiggle_export":
            target = str(value or "VRM").upper()
            try:
                from pathlib import Path
                from .studio_command_palette import resolve_project_output_dir
                from .studios.body_jiggle import export as bj_export
                from .v300_path_guard import safe_filename
                base_dir = Path(resolve_project_output_dir("Exports/BodyJiggle"))
                char_slug = safe_filename(arm.name) or "Character"
                out_dir = base_dir / char_slug
                # Non-destructive versioned export folder if files already exist so prior exports aren't silently clobbered
                if out_dir.exists() and any(out_dir.iterdir()):
                    ver = 2
                    while (base_dir / f"{char_slug}_v{ver}").exists():
                        ver += 1
                    out_dir = base_dir / f"{char_slug}_v{ver}"
                res = bj_export.export_body_jiggle_physics(
                    scene, arm, export_target=target, export_mode="RUNTIME", output_dir=str(out_dir), overwrite=False,
                )
                if res.get("scene_changed"):
                    bpy.ops.ed.undo_push(message=f"Body Jiggle Export {target}")  # i18n: Blender undo step label
                warns = res.get("warnings") or []
                return True, (card_mod.WARN_KIND if warns else card_mod.SUCCESS_KIND), iface_("Exported {t} jiggle physics ({n} chains).", t=target, n=int(res.get("chains", 0))), (warns[0] if warns else str(out_dir))
            except Exception as exc:
                return False, card_mod.ERROR_KIND, str(exc), ""
        # SETUP or UPDATE
        f0, f1 = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=arm)
        is_upd = (action == "jiggle_update")
        params = {
            "armature": arm.name,
            "target_object": None,  # Resolve saved body / choose_body_mesh so selecting a shirt never replaces body
            "mode": str(opts.get("jiggle_mode") or "MESH").upper(),
            "preset": str(opts.get("jiggle_preset") or "NATURAL").upper(),
            "support": str(opts.get("jiggle_support") or "NONE").upper(),
            "amount": float(opts.get("jiggle_amount", 1.0)),
            "loop": bool(opts.get("jiggle_loop", False)),
            "asymmetry": bool(opts.get("jiggle_asym", True)),
            "cloth_fabric": str(opts.get("jiggle_cloth_fabric") or "SILK_CHIFFON").upper(),
            "fabric_zone_mode": str(opts.get("jiggle_fabric_zone_mode") or "UNIFORM").upper(),
            "frame_start": f0,
            "frame_end": f1,
        }
        # Only override per-region enabled flags on SETUP or when artist explicitly toggled them on the card
        if not is_upd or bool(opts.get("jiggle_regions_dirty", False)):
            params["enable_breast"] = bool(opts.get("jiggle_breast", True))
            params["enable_glute"] = bool(opts.get("jiggle_glute", True))
        try:
            res = bj_ops.setup_or_update_body_jiggle(scene, params, is_update=is_upd)
            bpy.ops.ed.undo_push(message="Body Jiggle Setup" if not is_upd else "Body Jiggle Update")  # i18n: Blender undo step label
            warns = res.get("warnings") or []
            en_list = ", ".join(res.get("enabled_regions") or ()) or iface_(card_mod.JIGGLE_NONE_LABEL)
            return True, (card_mod.WARN_KIND if warns else card_mod.SUCCESS_KIND), iface_("Body Jiggle ({m}): {regs}", m=res["mode"], regs=en_list), (warns[0] if warns else "")
        except Exception as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""

    return None
