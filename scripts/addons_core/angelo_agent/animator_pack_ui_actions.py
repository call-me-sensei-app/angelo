# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Card action handlers for Space Switch, Layer Masks, IK/FK Bake, and Knee Anti-Pop."""

import bpy

from . import (
    animator_leg_antipop as leg_antipop,
    animator_leg_antipop_math as leg_math,
    animator_limb_hud as limb_hud,
    animator_pack_card as card_mod,
    animator_pack_ops as ap_ops,
    animator_space_switch as sw,
    animator_trails_ghost as tg,
    ik_controls,
    ik_soft,
)
from .refusal_codes import RefusalError
from .rig_edit import RigError, explain
from .ui_text import iface_, plural_


def apply_rig_and_space_action(source, action, _value, opts, scene, vl, arm, target_obj):
    """Handle space switch, layer mask, IK/FK, and knee anti-pop actions; return ``None`` if unhandled."""
    range_mode = opts.get("frame_range", "AROUND_CURRENT")

    if action == "space_switch":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        ab = arm.data.bones.active or (arm.data.bones[0] if arm.data.bones else None)
        if ab is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_BONE), ""
        space = opts.get("space_type", "WORLD")
        parent_bone = ap_ops._resolve_parent_bone(arm, ab) if space == "BONE" else None
        if space == "BONE" and not parent_bone:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_PARENT), ""
        if space == "OBJECT" and target_obj is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_TARGET), ""
        if space == "CAMERA" and target_obj is None and getattr(scene, "camera", None) is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_CAMERA), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24)
        try:
            res = sw.zero_pop_space_switch(
                scene, arm, ab.name, space_type=space,
                parent_bone=parent_bone,
                target_obj=target_obj if space in ("OBJECT", "CAMERA") else None,
                frame_start=fs, frame_end=fe, view_layer=vl,
            )
        except (ValueError, RefusalError) as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message=f"Space Switch {ab.name}")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_SWITCHED).format(
            bone=ab.name, space=ap_ops._space_label(space), pop=res["max_pop_mm"],
        ), ""

    if action == "apply_mask":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        preset = opts.get("mask_preset", "UPPER_BODY")
        try:
            res = sw.apply_layer_bone_mask(
                arm, preset=preset,
                layer_name=str(opts.get("mask_layer") or ""),
                collection_name=str(opts.get("mask_collection") or ""),
            )
        except ValueError as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message=f"Bone Mask {preset}")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_MASKED).format(
            preset=ap_ops._mask_label(preset), unmuted=res["unmuted_fcurves"], muted=res["muted_fcurves"],
        ), ""

    if action in ("add_ik", "add_arm_ik"):
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        limb_scope = "ARMS" if action == "add_arm_ik" else str(opts.get("ik_limb") or "AUTO").upper()
        try:
            count = ik_controls.add_ik_controls(arm, limb=limb_scope)
        except RigError as exc:
            return False, card_mod.ERROR_KIND, explain(exc), ""
        if tg.read_rig_picker_data(arm):
            tg.build_rig_picker_data(arm, mask_preset=tg.read_rig_picker_mask(arm))
        bpy.ops.ed.undo_push(message=f"Add IK Controls ({limb_scope})")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, plural_(
            count,
            "Added IK controls on {count} limb.",
            "Added IK controls on {count} limbs.",
        ), ""

    if action == "toggle_ik_vis":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        states = ik_controls.limb_states(arm)
        if not states:
            return False, card_mod.ERROR_KIND, explain(RigError("no_ik")), ""
        show_next = not any(s["visible"] for s in states)
        ik_controls.set_ik_control_visibility(arm, visible=show_next)
        if tg.read_rig_picker_data(arm):
            tg.build_rig_picker_data(arm, mask_preset=tg.read_rig_picker_mask(arm), hide_inactive_ik=not show_next)
        bpy.ops.ed.undo_push(message="Toggle IK Control Visibility")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, iface_(ap_ops._MSG_IK_SHOWN if show_next else ap_ops._MSG_IK_HIDDEN), ""

    if action in ("snap_ik", "snap_fk"):
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        target_mode = "IK" if action == "snap_ik" else "FK"
        hide_inactive = bool(opts.get("hide_inactive_ik", True))
        try:
            ends = ap_ops._limb_ends(arm, opts.get("ik_limb", "AUTO"))
            switched = ik_controls.set_ik_fk(
                arm, target_mode, ends=ends, snap=True, frame=None, hide_inactive=hide_inactive,
            )
        except RigError as exc:
            return False, card_mod.ERROR_KIND, explain(exc), ""
        if tg.read_rig_picker_data(arm):
            tg.build_rig_picker_data(arm, mask_preset=tg.read_rig_picker_mask(arm), hide_inactive_ik=hide_inactive)
        bpy.ops.ed.undo_push(message=f"Snap IK/FK ({target_mode})")  # i18n: Blender undo step label
        return True, card_mod.SUCCESS_KIND, plural_(
            len(switched),
            "Snapped {count} limb to {mode}.",
            "Snapped {count} limbs to {mode}.",
            mode=target_mode,
        ), ""

    if action in ("bake_ik", "bake_fk"):
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        target_mode = "IK" if action == "bake_ik" else "FK"
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=arm)
        step = max(1, int(opts.get("ik_step", 1)))
        hide_inactive = bool(opts.get("hide_inactive_ik", True))
        try:
            ends = ap_ops._limb_ends(arm, opts.get("ik_limb", "AUTO"))
            res = ik_controls.bake_ik_fk_range(
                arm, target_mode, fs, fe, ends=ends, scene=scene, step=step, hide_inactive=hide_inactive,
            )
        except RigError as exc:
            return False, card_mod.ERROR_KIND, explain(exc), ""
        if tg.read_rig_picker_data(arm):
            tg.build_rig_picker_data(arm, mask_preset=tg.read_rig_picker_mask(arm), hide_inactive_ik=hide_inactive)
        bpy.ops.ed.undo_push(message=f"Bake IK/FK Range ({target_mode})")  # i18n: Blender undo step label
        n_limbs = len(res["limbs"])
        return True, card_mod.SUCCESS_KIND, plural_(
            res["frames_baked"],
            "Baked {limbs} to {mode} across {count} frame.",
            "Baked {limbs} to {mode} across {count} frames.",
            limbs=plural_(n_limbs, "{count} limb", "{count} limbs"),
            mode=target_mode,
        ), ""

    if action in ("live_soft_ik_toggle", "live_soft_ik_strength", "live_soft_ik_remove"):
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        soft_ratio = float(opts.get("antipop_threshold", leg_math.DEFAULT_SOFT_RATIO))
        max_ratio = min(leg_math.MAX_MAX_RATIO, max(leg_math.DEFAULT_MAX_RATIO, soft_ratio + 0.01))
        legs_scope = str(opts.get("antipop_legs", "BOTH")).upper()
        l_scope = str(opts.get("antipop_limb_scope", "LEGS")).upper()
        source._soft_ik_cache = None
        try:
            if action == "live_soft_ik_remove":
                res = leg_antipop.manage_live_soft_ik(
                    arm, operation="LIVE_SOFT_IK_REMOVE", legs=legs_scope, limb_scope=l_scope,
                )
                bpy.ops.ed.undo_push(message="Remove Live Soft-IK Helpers")  # i18n: Blender undo step label
                n_rm = int(res.get("removed_bones", 0))
                n_lm = len(res.get("affected_limbs") or res.get("restored_limbs") or ())
                return True, card_mod.INFO_KIND, iface_(
                    "{bones} ({limbs}).",
                    bones=plural_(n_rm, "Removed {n} Live Soft-IK helper bone", "Removed {n} Live Soft-IK helper bones", n=n_rm),
                    limbs=plural_(n_lm, "{limbs} limb restored", "{limbs} limbs restored", limbs=n_lm),
                ), ""
            if action == "live_soft_ik_strength":
                target_str = max(0.0, min(1.0, float(value or 1.0)))
                res = leg_antipop.manage_live_soft_ik(
                    arm, operation="LIVE_SOFT_IK_SET", legs=legs_scope, limb_scope=l_scope,
                    strength=target_str, soft_ratio=soft_ratio, max_ratio=max_ratio,
                )
                bpy.ops.ed.undo_push(message="Set Live Soft-IK Strength")  # i18n: Blender undo step label
                n_upd = len(res.get("limbs_updated") or ())
                return True, card_mod.SUCCESS_KIND, plural_(
                    n_upd,
                    "Live Soft-IK set to {pct}% on {n} limb.",
                    "Live Soft-IK set to {pct}% on {n} limbs.",
                    pct=int(round(target_str * 100)), n=n_upd,
                ), ""
            ins = leg_antipop.manage_live_soft_ik(
                arm, operation="LIVE_SOFT_IK_INSPECT", legs=legs_scope, limb_scope=l_scope,
            )
            scoped = ins.get("limbs") or ()
            all_on = bool(scoped) and all(st["installed"] and float(st["strength"]) > 1e-4 for st in scoped)
            res = leg_antipop.manage_live_soft_ik(
                arm,
                operation="LIVE_SOFT_IK_SET",
                legs=legs_scope,
                limb_scope=l_scope,
                strength=0.0 if all_on else 1.0,
                soft_ratio=soft_ratio,
                max_ratio=max_ratio,
            )
        except (ValueError, RefusalError) as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        bpy.ops.ed.undo_push(message="Toggle Live Soft-IK")  # i18n: Blender undo step label
        state_lbl = iface_("disabled") if all_on else iface_("enabled")
        n_upd = len(res.get("limbs_updated") or ())
        return True, card_mod.SUCCESS_KIND, plural_(
            n_upd,
            "Live Soft-IK {state} on {n} limb.",
            "Live Soft-IK {state} on {n} limbs.",
            state=state_lbl, n=n_upd,
        ), ""

    if action == "limb_hud_toggle":
        if limb_hud.is_hud_enabled():
            limb_hud.disable_hud()
            return True, card_mod.INFO_KIND, iface_("Disabled Limb Extension HUD."), ""
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        soft_ratio = float(opts.get("antipop_threshold", leg_math.DEFAULT_SOFT_RATIO))
        max_ratio = min(leg_math.MAX_MAX_RATIO, max(leg_math.DEFAULT_MAX_RATIO, soft_ratio + 0.01))
        l_scope = str(opts.get("antipop_limb_scope", "LEGS")).upper()
        limb_hud.enable_hud(arm.name, soft_ratio=soft_ratio, max_ratio=max_ratio, limb_scope=l_scope)
        return True, card_mod.SUCCESS_KIND, iface_("Enabled Limb Extension HUD on {rig}.", rig=arm.name), ""

    if action == "check_knee_pop":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=arm)
        soft_ratio = float(opts.get("antipop_threshold", leg_math.DEFAULT_SOFT_RATIO))
        max_ratio = min(leg_math.MAX_MAX_RATIO, max(leg_math.DEFAULT_MAX_RATIO, soft_ratio + 0.01))
        legs_scope = str(opts.get("antipop_legs", "BOTH")).upper()
        l_scope = str(opts.get("antipop_limb_scope", "LEGS")).upper()
        try:
            res = leg_antipop.inspect_leg_knee_pop(
                scene, arm,
                frame_start=fs, frame_end=fe,
                legs=legs_scope,
                limb_scope=l_scope,
                soft_ratio=soft_ratio,
                max_ratio=max_ratio,
                view_layer=vl,
            )
        except (ValueError, RefusalError) as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        incidents = sorted(set(res["pop_frame_numbers"]) | set(res["hyperextended_frame_numbers"]))
        worst_ext_f = res["worst_extension_frame"]
        worst_snap_f = res["worst_snap_frame"]
        worst_f = worst_snap_f if (res["pop_frames"] > 0 and worst_snap_f is not None) else worst_ext_f
        if res["verdict"] == "CLEAN":
            summary = iface_(
                ap_ops._MSG_ANTIPOP_CHECK_CLEAN,
                f0=res["frame_start"], f1=res["frame_end"],
                ext=res["max_extension_ratio"] * 100.0,
                snap=res["max_knee_snap_deg"],
            )
            kind = card_mod.INFO_KIND
        else:
            ext_f_lbl = worst_ext_f if worst_ext_f is not None else res["frame_start"]
            snap_f_lbl = worst_snap_f if worst_snap_f is not None else ext_f_lbl
            summary = iface_(
                "Peak reach {ext:.1f}% @ f{ef} · worst snap {snap:.1f}° @ f{sf} ({hyper} hyper, {pops} pops).",
                ext=res["max_extension_ratio"] * 100.0,
                ef=ext_f_lbl,
                snap=res["max_knee_snap_deg"],
                sf=snap_f_lbl,
                hyper=res["hyperextended_frames"],
                pops=res["pop_frames"],
            )
            kind = card_mod.WARN_KIND
        if source.card is not None:
            source.card.set_antipop_diag(arm.name, worst_f, incidents, kind, summary)
        return True, kind, summary, ""

    if action in ("antipop_jump_worst", "antipop_jump_prev", "antipop_jump_next"):
        diag = source.card.antipop_diag if source.card is not None else None
        if diag is None:
            return True, card_mod.INFO_KIND, iface_(ap_ops._MSG_ANTIPOP_NO_ISSUES), ""
        _ckey, worst_f, incidents, _dkind, _dtext = diag
        cur = int(scene.frame_current)
        target_f = None
        if action == "antipop_jump_worst":
            target_f = worst_f if worst_f is not None else (incidents[0] if incidents else None)
        elif action == "antipop_jump_prev" and incidents:
            earlier = [f for f in incidents if f < cur]
            target_f = earlier[-1] if earlier else incidents[-1]
        elif action == "antipop_jump_next" and incidents:
            later = [f for f in incidents if f > cur]
            target_f = later[0] if later else incidents[0]
        if target_f is None:
            return True, card_mod.INFO_KIND, iface_(ap_ops._MSG_ANTIPOP_NO_ISSUES), ""
        scene.frame_set(int(target_f))
        return True, card_mod.INFO_KIND, iface_(ap_ops._MSG_ANTIPOP_JUMPED, frame=int(target_f)), ""

    if action == "soften_knee_pop":
        if arm is None:
            return False, card_mod.ERROR_KIND, iface_(ap_ops._MSG_NEED_RIG), ""
        fs, fe = ap_ops._resolve_frame_range(scene, range_mode, half_span=24, obj=arm)
        soft_ratio = float(opts.get("antipop_threshold", leg_math.DEFAULT_SOFT_RATIO))
        max_ratio = min(leg_math.MAX_MAX_RATIO, max(leg_math.DEFAULT_MAX_RATIO, soft_ratio + 0.01))
        legs_scope = str(opts.get("antipop_legs", "BOTH")).upper()
        l_scope = str(opts.get("antipop_limb_scope", "LEGS")).upper()
        jitter_damp = float(opts.get("antipop_jitter", 0.0))
        solve_mode = str(opts.get("antipop_mode", "AUTO")).upper()
        contact_mode = str(opts.get("antipop_contact", "AUTO")).upper()
        pin_choice = str(opts.get("antipop_pin", "AUTO")).upper()
        pin_arg = None if pin_choice == "AUTO" else (pin_choice == "PIN")
        output_mode = str(opts.get("antipop_output", "BASE")).upper()
        key_mode = str(opts.get("antipop_key_mode", "DENSE")).upper()
        try:
            res = leg_antipop.soften_leg_knee_pop(
                scene, arm,
                frame_start=fs, frame_end=fe,
                legs=legs_scope,
                limb_scope=l_scope,
                soft_ratio=soft_ratio,
                max_ratio=max_ratio,
                solve_mode=solve_mode,
                contact_mode=contact_mode,
                output_mode=output_mode,
                key_mode=key_mode,
                pin_boundaries=pin_arg,
                jitter_damp=jitter_damp,
                view_layer=vl,
            )
        except (ValueError, RefusalError) as exc:
            return False, card_mod.ERROR_KIND, str(exc), ""
        warns = set(res.get("warnings") or ())
        sugg = list(res.get("suggested_key_frames") or ())[:5]
        if "NO_KEYS_IN_POP_SPANS" in warns:
            hint_txt = iface_(
                "No existing keys inside popping spans. Switch to Dense or add keys near f{frames}.",
                frames=", ".join(str(f) for f in sugg) or str(fs),
            )
        elif "SPARSE_RESIDUAL_POPS" in warns:
            hint_txt = iface_(
                "Some in-between frames still pop between sparse keys. Switch to Dense or add keys near f{frames}.",
                frames=", ".join(str(f) for f in sugg) or str(fs),
            )
        elif "ONE_FRAME_SPIKE" in warns:
            hint_txt = iface_("Single-frame knee spike detected; try Dense mode across the full range to ease neighbors.")
        else:
            hint_txt = iface_(ap_ops._MSG_ANTIPOP_PARTIAL_HINT)

        verdict = str(res.get("verdict", "SOLVED")).upper()
        if verdict == "FAILED":
            return True, card_mod.ERROR_KIND, iface_(
                ap_ops._MSG_ANTIPOP_FAILED,
                drift=res["max_foot_drift_mm"],
                flips=res["flip_frames_after"],
            ), ""
        if verdict == "CLEAN":
            if source.card is not None:
                source.card.clear_antipop_diag()
            return True, card_mod.INFO_KIND, iface_(
                ap_ops._MSG_ANTIPOP_CLEAN, ext_after=res["max_extension_after"] * 100.0,
            ), ""
        if verdict == "UNCHANGED" or res["frames_adjusted"] <= 0:
            if source.card is not None:
                source.card.clear_antipop_diag()
            return True, card_mod.WARN_KIND, iface_(
                "No frames adjusted (peak reach {ext:.1f}%).", ext=res["max_extension_after"] * 100.0,
            ), hint_txt
        bpy.ops.ed.undo_push(message="Soften Limb Pop")  # i18n: Blender undo step label
        if source.card is not None:
            rem = sorted(set(res["pop_frame_numbers_after"]) | set(res["hyperextended_frame_numbers_after"]))
            if rem:
                source.card.set_antipop_diag(
                    arm.name,
                    res["worst_extension_frame_after"],
                    rem,
                    card_mod.WARN_KIND,
                    hint_txt,
                )
            else:
                source.card.clear_antipop_diag()
        kind = card_mod.WARN_KIND if verdict == "PARTIAL" else card_mod.SUCCESS_KIND
        body = hint_txt if verdict == "PARTIAL" else ""
        layer_tag = f" [{res['layer_name']}]" if (res.get("output_mode") == "OFFSET_LAYER" and res.get("layer_name")) else ""
        used_shift = res.get("solve_mode") == "SOFT_IK_EFFECTOR" or (
            l_scope in ("ARMS", "ALL") and float(res.get("max_effector_shift_mm", 0.0)) > 0.05 and float(res.get("max_pelvis_drop_mm", 0.0)) <= 0.05
        )
        if used_shift:
            title = plural_(
                res["frames_adjusted"],
                "Softened limb pop across {count} frame (ext {ext_before:.1f}% → {ext_after:.1f}%, snap {snap_before:.1f}° → {snap_after:.1f}°, shift {shift:.1f} mm){layer}.",
                "Softened limb pop across {count} frames (ext {ext_before:.1f}% → {ext_after:.1f}%, snap {snap_before:.1f}° → {snap_after:.1f}°, shift {shift:.1f} mm){layer}.",
                ext_before=res["max_extension_before"] * 100.0,
                ext_after=res["max_extension_after"] * 100.0,
                snap_before=res["max_knee_snap_deg_before"],
                snap_after=res["max_knee_snap_deg_after"],
                shift=res.get("max_effector_shift_mm", 0.0),
                layer=layer_tag,
            )
        else:
            title = plural_(
                res["frames_adjusted"],
                "Softened limb pop across {count} frame (ext {ext_before:.1f}% → {ext_after:.1f}%, snap {snap_before:.1f}° → {snap_after:.1f}°, drop {drop:.1f} mm){layer}.",
                "Softened limb pop across {count} frames (ext {ext_before:.1f}% → {ext_after:.1f}%, snap {snap_before:.1f}° → {snap_after:.1f}°, drop {drop:.1f} mm){layer}.",
                ext_before=res["max_extension_before"] * 100.0,
                ext_after=res["max_extension_after"] * 100.0,
                snap_before=res["max_knee_snap_deg_before"],
                snap_after=res["max_knee_snap_deg_after"],
                drop=res["max_pelvis_drop_mm"],
                layer=layer_tag,
            )
        return True, kind, title, body

    return None
