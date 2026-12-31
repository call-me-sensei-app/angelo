# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Frame bounds, preflight safety guards, Action slot ownership, and transactional F-Curve I/O for Soft Leg Anti-Pop."""

import bpy

from . import (
    anim_actions,
    anim_channels,
    anim_offset_layer as aol,
    animator_leg_antipop_math as leg_math,
    animator_pivot_session as psess,
    ik_controls,
    motion_seam,
    rig_pose_write,
)
from .animator_leg_antipop_rig import _fk_chain_bones, _location_blocker_reason
from .motion_layers import nla_suppresses_action
from .refusal_codes import RefusalError

MAX_ANTIPOP_FRAMES = leg_math.MAX_ANTIPOP_FRAMES


def _resolve_frame_bounds(scene, armature, frame_start, frame_end, *, exclude_layers=()):
    """Resolve nullable frame bounds to Action keyframe range (excluding owned anti-pop layers) -> Scene range."""
    if exclude_layers:
        a0, a1 = aol.action_bounds_excluding_layers(armature, exclude_names=exclude_layers)
    else:
        a0, a1 = ik_controls._action_bounds(armature)
    s0, s1 = int(scene.frame_start), int(scene.frame_end)
    if s1 < s0:
        s0, s1 = s1, s0
    if frame_start is None and frame_end is None:
        f0, f1 = (int(round(a0)), int(round(a1))) if (a0 is not None and a1 is not None) else (s0, s1)
    elif frame_start is None:
        f1 = int(frame_end)
        f0 = int(round(a0)) if a0 is not None else min(s0, f1)
    elif frame_end is None:
        f0 = int(frame_start)
        f1 = int(round(a1)) if a1 is not None else max(s1, f0)
    else:
        f0, f1 = int(frame_start), int(frame_end)
    if f1 < f0:
        raise ValueError("frame_end must be >= frame_start")
    if (f1 - f0 + 1) > MAX_ANTIPOP_FRAMES:
        raise RefusalError(
            f"Frame range ({f1 - f0 + 1} frames) exceeds limit ({MAX_ANTIPOP_FRAMES} frames)",
            code="LIMIT_EXCEEDED",
        )
    return f0, f1


def _live_name(armature, staged_context=None, target_ref=None):
    if staged_context is not None and target_ref is not None:
        live = staged_context.extras.get("live_names", {}).get(target_ref)
        if live:
            return live
        orig = getattr(staged_context, "originals", {}).get(target_ref)
        if orig is not None:
            return orig.name
    return armature.name


def _safe_target_slot(armature, live_name, *, staged_context=None):
    """Find ``armature``'s own Action slot without ever adopting another live object's slot."""
    anim = getattr(armature, "animation_data", None)
    if anim is None or anim.action is None:
        return None
    cur = getattr(anim, "action_slot", None)
    if cur is not None:
        return cur
    cand = anim_actions.auto_slot(anim.action, live_name, getattr(anim, "last_slot_identifier", ""))
    if cand is None:
        return None
    if staged_context is None:
        for other in bpy.data.objects:
            if other == armature:
                continue
            o_anim = getattr(other, "animation_data", None)
            if o_anim is not None and o_anim.action == anim.action and getattr(o_anim, "action_slot", None) == cand:
                return None
    return cand


def _ensure_action_and_safe_slot(armature, live_name, *, staged_context=None):
    """Lazily ensure ``armature`` has an Action and its own unshared OBJECT slot."""
    anim = armature.animation_data or armature.animation_data_create()
    created_action = None
    if anim.action is None:
        act = bpy.data.actions.new(name=f"{live_name}_Action")
        anim.action = act
        created_action = act
    action = anim.action
    slot = getattr(anim, "action_slot", None)
    if slot is None:
        cand = _safe_target_slot(armature, live_name, staged_context=staged_context)
        if cand is not None:
            slot = cand
        elif hasattr(action, "slots"):
            slot = action.slots.new(id_type="OBJECT", name=live_name)
        if slot is not None:
            anim.action_slot = slot
    return action, created_action


def _writable_paths_for_solve(armature, rig_info, mode):
    """Return all RNA data_paths that the planned solve may modify (legs, arms, IK/FK, switchable)."""
    paths = set()
    has_sel_leg = any(lb.get("kind", "LEG") == "LEG" for lb in rig_info["selected_legs"])
    if mode != "SOFT_IK_EFFECTOR" and has_sel_leg and rig_info["pelvis_ctrl"]:
        paths.add(armature.pose.bones[rig_info["pelvis_ctrl"]].path_from_id("location"))

    for leg in rig_info["legs"]:
        is_arm = leg.get("kind", "LEG") == "ARM"
        is_switchable = leg.get("angelo_limb") is not None or leg.get("ik_con_name") is not None
        uses_eff = (mode == "SOFT_IK_EFFECTOR" or is_arm) and leg["selected"]
        if uses_eff and leg.get("effector") and leg["effector"] in armature.pose.bones:
            paths.add(armature.pose.bones[leg["effector"]].path_from_id("location"))
        if (leg["mode"] == "FK" or is_switchable) and (leg["selected"] or (not is_arm and mode != "SOFT_IK_EFFECTOR")):
            fk_u, fk_l, fk_e = _fk_chain_bones(leg)
            fk_bones = (fk_u, fk_l) if leg.get("end_is_lower_tail") else (fk_u, fk_l, fk_e)
            for bn in fk_bones:
                if bn in armature.pose.bones:
                    pb = armature.pose.bones[bn]
                    rpath = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
                    paths.add(pb.path_from_id(rpath))
                    if not pb.bone.use_connect:
                        paths.add(pb.path_from_id("location"))
    return paths


def _all_antipop_writable_paths(armature, rig_info, *, selected_only=False, include_pelvis=True):
    """Return RNA data_paths Soft Leg Anti-Pop can write on this rig (scoped to selected limbs when requested)."""
    paths = set()
    pctrl = rig_info.get("pelvis_ctrl")
    if include_pelvis and pctrl and pctrl in armature.pose.bones:
        paths.add(armature.pose.bones[pctrl].path_from_id("location"))
    leg_list = (rig_info.get("selected_legs") if selected_only else rig_info.get("legs")) or ()
    for leg in leg_list:
        eff = leg.get("effector")
        if eff and eff in armature.pose.bones:
            paths.add(armature.pose.bones[eff].path_from_id("location"))
        fk_u, fk_l, fk_e = _fk_chain_bones(leg)
        for bn in (fk_u, fk_l, fk_e):
            if bn and bn in armature.pose.bones:
                pb = armature.pose.bones[bn]
                rpath = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
                paths.add(pb.path_from_id(rpath))
                if not pb.bone.use_connect:
                    paths.add(pb.path_from_id("location"))
    return paths


def _preflight_actual_writes(
    armature,
    rig_info,
    *,
    write_pelvis=False,
    effectors_to_write=None,
    fk_legs_active=None,
    staged_context=None,
    target_ref=None,
    output_mode="BASE",
    layer_name="",
    owner_tag=leg_math.ANTIPOP_OWNER_TAG,
):
    """Post-sample writability guard checking the exact bones/paths that will be written before creating an Action."""
    own_ik = set(ik_controls.own_constraints(armature, tips=True))
    actual_paths = set()

    if write_pelvis and rig_info.get("pelvis_ctrl"):
        pctrl = rig_info["pelvis_ctrl"]
        blocker = _location_blocker_reason(armature, pctrl, ignore_constraints=own_ik)
        if blocker:
            raise RefusalError(f"Pelvis bone cannot be written: {blocker}", code="VALIDATION")
        actual_paths.add(armature.pose.bones[pctrl].path_from_id("location"))

    for side, (eff_name, _locs, _mask) in (effectors_to_write or {}).items():
        if not eff_name or eff_name not in armature.pose.bones:
            raise RefusalError(f"{side} IK limb has no writable effector ({eff_name!r})", code="VALIDATION")
        blocker = _location_blocker_reason(armature, eff_name)
        if blocker:
            raise RefusalError(f"{side} effector cannot be moved: {blocker}", code="VALIDATION")
        actual_paths.add(armature.pose.bones[eff_name].path_from_id("location"))

    for leg in (fk_legs_active or ()):
        if leg.get("fk_constrained"):
            fk_u, fk_l, _ = _fk_chain_bones(leg)
            raise RefusalError(
                f"{leg['side']} FK limb bones ({fk_u}/{fk_l}) are constrained or rotation-locked; "
                "cannot write FK anti-pop spans on this limb",
                code="UNSUPPORTED",
            )
        fk_u, fk_l, fk_e = _fk_chain_bones(leg)
        fk_bones = (fk_u, fk_l) if leg.get("end_is_lower_tail") else (fk_u, fk_l, fk_e)
        for bn in fk_bones:
            if bn not in armature.pose.bones:
                raise RefusalError(f"{leg['side']} FK control bone {bn!r} not found", code="VALIDATION")
            pb = armature.pose.bones[bn]
            if any(pb.lock_rotation):
                raise RefusalError(f"{leg['side']} FK bone {bn!r} has locked rotation channels", code="VALIDATION")
            rpath = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
            actual_paths.add(pb.path_from_id(rpath))
            if not pb.bone.use_connect:
                if any(pb.lock_location):
                    raise RefusalError(f"{leg['side']} FK bone {bn!r} has locked location channels", code="VALIDATION")
                actual_paths.add(pb.path_from_id("location"))

    anim = getattr(armature, "animation_data", None)
    if anim is None or not actual_paths:
        return actual_paths

    driven = sorted(d.data_path for d in getattr(anim, "drivers", ()) if d.data_path in actual_paths)
    if driven:
        raise RefusalError(
            f"Channel {driven[0][:80]} is driven by a Driver, which would override Anti-Pop keyframes",
            code="UNSUPPORTED",
        )
    if anim.action is None:
        return actual_paths

    live_name = _live_name(armature, staged_context, target_ref)
    cand_slot = _safe_target_slot(armature, live_name, staged_context=staged_context)
    omode = str(output_mode or "BASE").upper()
    if omode == "OFFSET_LAYER":
        target_layer = str(layer_name or "").strip() or leg_math.DEFAULT_ANTIPOP_LAYER
        aol.preflight_offset_layer(anim.action, cand_slot, armature, target_layer, owner_tag, actual_paths)
        return actual_paths

    layers = list(getattr(anim.action, "layers", ()))
    for lyr in layers[1:]:
        if not anim_channels.layer_plays(lyr, False):
            continue
        lbag = anim_channels.layer_bag(lyr, cand_slot) if cand_slot is not None else None
        if lbag is not None:
            for c in lbag.fcurves:
                if c.data_path in actual_paths and anim_channels.curve_plays(c, armature):
                    raise RefusalError(
                        f"Playing Action Layer {lyr.name!r} above Base animates {c.data_path!r}; "
                        "use output_mode='OFFSET_LAYER' or mute upper layers first",
                        code="VALIDATION",
                    )
    bag = anim_channels.absolute_channelbag(armature, ensure=False, slot=cand_slot)
    if bag is not None:
        for curve in bag.fcurves:
            if curve.data_path not in actual_paths:
                continue
            if curve.lock:
                raise RefusalError(f"F-Curve {curve.data_path[:80]}[{curve.array_index}] is locked; unlock it first", code="VALIDATION")
            if curve.mute:
                raise RefusalError(f"F-Curve {curve.data_path[:80]}[{curve.array_index}] is muted; unmute it first", code="VALIDATION")
            if any(not m.mute for m in curve.modifiers):
                raise RefusalError(
                    f"F-Curve {curve.data_path[:80]}[{curve.array_index}] has an active F-Curve modifier; "
                    "disable or bake the modifier before running Soft Leg Anti-Pop",
                    code="UNSUPPORTED",
                )
            if len(curve.sampled_points):
                raise RefusalError(
                    f"F-Curve {curve.data_path[:80]}[{curve.array_index}] is baked to samples; "
                    "convert Samples to Keys first",
                    code="UNSUPPORTED",
                )
    return actual_paths


def _preflight_write(
    scene, armature, rig_info, mode, *,
    staged_context=None, target_ref=None, output_mode="BASE", layer_name="", owner_tag=leg_math.ANTIPOP_OWNER_TAG,
):
    """Refuse unsafe animation stacks, linked/shared Actions, drivers, and modifiers BEFORE sampling."""
    if armature.mode == "EDIT":
        raise RefusalError("Exit Edit Mode before running Soft Leg Anti-Pop", code="VALIDATION")
    psess.assert_no_active_pivot_session(scene, target_obj=armature)
    if armature.library is not None or (armature.data is not None and armature.data.library is not None):
        raise RefusalError(f"Armature {armature.name!r} is linked from a library and cannot be edited", code="UNSUPPORTED")
    render = scene.render
    if render.frame_map_old != render.frame_map_new:
        raise RefusalError(
            f"Scene Time Stretching is active ({render.frame_map_old} -> {render.frame_map_new}); "
            "reset Time Stretching before writing Anti-Pop keyframes",
            code="UNSUPPORTED",
        )

    for leg in rig_info["legs"]:
        if leg["mode"] == "FK" and leg.get("fk_constrained") and (leg["selected"] or mode != "SOFT_IK_EFFECTOR"):
            raise RefusalError(
                f"{leg['side']} FK leg bones ({leg['upper']}/{leg['lower']}) are driven by active constraints "
                "or locked rotations; switch to IK or key through the control rig's FK controls",
                code="UNSUPPORTED",
            )
    for leg in rig_info["selected_legs"]:
        is_arm = leg.get("kind", "LEG") == "ARM"
        if (mode == "SOFT_IK_EFFECTOR" or is_arm) and leg["mode"] in ("ANGELO_IK", "EXTERNAL_IK"):
            eff = leg.get("effector")
            if not eff or eff not in armature.pose.bones:
                raise RefusalError(
                    f"{leg['side']} IK limb has no writable effector for effector softening",
                    code="VALIDATION",
                )
            blocker = _location_blocker_reason(armature, eff)
            if blocker:
                raise RefusalError(
                    f"{leg['side']} effector cannot be moved in SOFT_IK_EFFECTOR mode: {blocker}",
                    code="VALIDATION",
                )

    anim = armature.animation_data
    if anim is None:
        return []
    if anim.use_tweak_mode:
        raise RefusalError("Exit NLA tweak mode before running Soft Leg Anti-Pop", code="VALIDATION")
    if nla_suppresses_action(anim) or (
        getattr(anim, "use_nla", True)
        and any(not getattr(t, "mute", False) and len(getattr(t, "strips", ())) for t in getattr(anim, "nla_tracks", ()))
    ):
        raise RefusalError(
            "Active NLA tracks play with or suppress the Action (including MoCap Studio NLA Offset Tracks); "
            "bake/flatten NLA tracks via MoCap Studio 'Bake Offset' or mute NLA tracks before running Soft Leg Anti-Pop",
            code="UNSUPPORTED",
        )

    wanted_paths = _writable_paths_for_solve(armature, rig_info, mode)
    driven = sorted(d.data_path for d in getattr(anim, "drivers", ()) if d.data_path in wanted_paths)
    if driven:
        raise RefusalError(
            f"Channel {driven[0][:80]} is driven by a Driver, which would override Anti-Pop keyframes",
            code="UNSUPPORTED",
        )

    if anim.action is None:
        return []

    live_name = _live_name(armature, staged_context, target_ref)
    cand_slot = _safe_target_slot(armature, live_name, staged_context=staged_context)
    if staged_context is not None:
        try:
            anim_channels.guard(staged_context, target_ref, "object")
            anim_channels.require_editable_source(staged_context, armature, target_ref)
        except anim_channels.AnimationError as err:
            raise RefusalError(str(err), code=err.refusal_code) from None
        staged_context.require_private(anim.action)
    else:
        if not anim_channels.action_editable(anim.action):
            raise RefusalError(
                f"Action {anim.action.name!r} is linked or overridden and cannot be edited; make it local first",
                code="UNSUPPORTED",
            )
        eff_slot = getattr(anim, "action_slot", None) or cand_slot
        for other in bpy.data.objects:
            if other == armature:
                continue
            o_anim = getattr(other, "animation_data", None)
            if o_anim is not None and o_anim.action == anim.action:
                o_slot = getattr(o_anim, "action_slot", None)
                if eff_slot is not None and o_slot == eff_slot:
                    raise RefusalError(
                        f"Armature Action slot is shared with {other.name!r}; make the Action single-user first",
                        code="VALIDATION",
                    )

    omode = str(output_mode or "BASE").upper()
    if omode == "OFFSET_LAYER":
        target_layer = str(layer_name or "").strip() or leg_math.DEFAULT_ANTIPOP_LAYER
        check_paths = wanted_paths | _all_antipop_writable_paths(armature, rig_info, selected_only=True)
        return aol.preflight_offset_layer(anim.action, cand_slot, armature, target_layer, owner_tag, check_paths)

    layers = list(getattr(anim.action, "layers", ()))
    if anim_channels.solo_set(layers):
        raise RefusalError(
            "An Animation Layer is soloed on this Action; un-solo layers before writing Anti-Pop onto Base",
            code="VALIDATION",
        )
    for lyr in layers[1:]:
        if not anim_channels.layer_plays(lyr, False):
            continue
        lbag = anim_channels.layer_bag(lyr, cand_slot) if cand_slot is not None else None
        if lbag is not None:
            for c in lbag.fcurves:
                if c.data_path in wanted_paths and anim_channels.curve_plays(c, armature):
                    raise RefusalError(
                        f"Playing Action Layer {lyr.name!r} above Base animates {c.data_path!r}; "
                        "use output_mode='OFFSET_LAYER' or mute upper layers first",
                        code="VALIDATION",
                    )

    try:
        bag = anim_channels.absolute_channelbag(armature, ensure=False, slot=cand_slot)
    except anim_channels.AnimationError as err:
        raise RefusalError(str(err), code=err.refusal_code) from None

    if bag is None:
        return []
    for curve in bag.fcurves:
        if curve.data_path not in wanted_paths:
            continue
        if curve.lock:
            raise RefusalError(f"F-Curve {curve.data_path[:80]}[{curve.array_index}] is locked; unlock it first", code="VALIDATION")
        if curve.mute:
            raise RefusalError(f"F-Curve {curve.data_path[:80]}[{curve.array_index}] is muted; unmute it first", code="VALIDATION")
        if any(not m.mute for m in curve.modifiers):
            raise RefusalError(
                f"F-Curve {curve.data_path[:80]}[{curve.array_index}] has an active F-Curve modifier; "
                "disable or bake the modifier before running Soft Leg Anti-Pop",
                code="UNSUPPORTED",
            )
        if len(curve.sampled_points):
            raise RefusalError(
                f"F-Curve {curve.data_path[:80]}[{curve.array_index}] is baked to samples; "
                "convert Samples to Keys first",
                code="UNSUPPORTED",
            )
    return []


def _detect_exterior_pins(armature, wanted_paths, f0, f1, scene, live_name, staged_context=None, *, exclude_layers=()):
    """Detect whether exterior animation exists before ``f0`` or after ``f1`` across all playing layers."""
    anim = getattr(armature, "animation_data", None)
    pin_start = pin_end = any_slot_keys = False
    excluded = {str(n) for n in (exclude_layers or ()) if n}
    if anim is not None and anim.action is not None:
        slot = _safe_target_slot(armature, live_name, staged_context=staged_context)
        soloed = anim_channels.solo_set(anim.action.layers)
        for layer in anim.action.layers:
            if layer.name in excluded or not anim_channels.layer_plays(layer, soloed):
                continue
            bag = anim_channels.layer_bag(layer, slot) if slot is not None else None
            if bag is None:
                continue
            for curve in bag.fcurves:
                if not len(curve.keyframe_points):
                    continue
                any_slot_keys = True
                _, xs, _ = motion_seam._curve_times(curve)
                if len(xs):
                    if float(xs[0]) < float(f0) - 1e-4:
                        pin_start = True
                    if float(xs[-1]) > float(f1) + 1e-4:
                        pin_end = True
    if not any_slot_keys:
        s0, s1 = int(scene.frame_start), int(scene.frame_end)
        if s0 < s1:
            if f0 > s0:
                pin_start = True
            if f1 < s1:
                pin_end = True
    return pin_start, pin_end


def _active_spans(mask, pad=1):
    """Return merged inclusive index spans ``[(s, e), ...]`` covering True entries padded by ``pad``."""
    n = len(mask)
    spans = []
    i = 0
    while i < n:
        if not mask[i]:
            i += 1
            continue
        s = max(0, i - pad)
        j = i
        while j < n and mask[j]:
            j += 1
        e = min(n - 1, j - 1 + pad)
        if spans and s <= spans[-1][1] + 1:
            spans[-1] = (spans[-1][0], max(spans[-1][1], e))
        else:
            spans.append((s, e))
        i = j
    return spans


def _snapshot_curve(curve):
    """Capture full keyframe state of ``curve`` for transactional rollback."""
    saved = [
        (
            float(kp.co.x), float(kp.co.y),
            (float(kp.handle_left.x), float(kp.handle_left.y)),
            (float(kp.handle_right.x), float(kp.handle_right.y)),
            kp.handle_left_type, kp.handle_right_type, kp.interpolation,
            kp.type, kp.easing, float(kp.back), float(kp.amplitude), float(kp.period),
        )
        for kp in curve.keyframe_points
    ]
    return {"extrapolation": curve.extrapolation, "keys": saved}


def _restore_curve(curve, snap):
    pts = curve.keyframe_points
    pts.clear()
    curve.extrapolation = snap["extrapolation"]
    for fx, fy, hl, hr, hlt, hrt, interp, ktype, easing, back, amp, per in snap["keys"]:
        kp = pts.insert(fx, fy, options={"FAST"})
        kp.interpolation = interp
        kp.type = ktype
        kp.easing = easing
        kp.back = back
        kp.amplitude = amp
        kp.period = per
        kp.handle_left_type = hlt
        kp.handle_right_type = hrt
        kp.handle_left = hl
        kp.handle_right = hr
    curve.update()


def _write_channel_spans(
    bag, group_name, data_path, axis, span_series_list, static_val, *,
    preserve_exterior_constant=False, journal=None, interpolation="BEZIER",
):
    """Write ``[(frames_slice, values_slice), ...]`` onto one F-Curve with full exterior protection."""
    curve = bag.fcurves.find(data_path, index=axis)
    created_new = False
    if curve is None:
        curve = bag.fcurves.new(data_path, index=axis)
        created_new = True
        if hasattr(bag, "groups"):
            curve.group = bag.groups.get(group_name) or bag.groups.new(group_name)
        if preserve_exterior_constant:
            curve.extrapolation = "CONSTANT"
        if journal is not None:
            journal.append(("remove_curve", bag, curve))
    else:
        if journal is not None:
            journal.append(("restore_curve", curve, _snapshot_curve(curve)))
        motion_seam.refuse_modifiers(curve)
        if getattr(curve, "is_empty", False) and preserve_exterior_constant:
            curve.extrapolation = "CONSTANT"

    use_linear = str(interpolation or "BEZIER").upper() == "LINEAR"
    for fr_slice, val_slice in span_series_list:
        if not fr_slice:
            continue
        frs = [float(f) for f in fr_slice]
        vals = [float(v) for v in val_slice]
        sf0, sf1 = frs[0], frs[-1]
        exterior = None
        if created_new and preserve_exterior_constant:
            if abs(vals[0] - float(static_val)) > 1e-6:
                frs.insert(0, sf0 - 1.0)
                vals.insert(0, float(static_val))
            if abs(vals[-1] - float(static_val)) > 1e-6:
                frs.append(sf1 + 1.0)
                vals.append(float(static_val))
            sf0, sf1 = frs[0], frs[-1]
        elif not created_new and len(curve.keyframe_points):
            _, xs_cur, _ = motion_seam._curve_times(curve)
            has_before = bool(len(xs_cur) and float(xs_cur[0]) < sf0 - 1e-4)
            has_after = bool(len(xs_cur) and float(xs_cur[-1]) > sf1 + 1e-4)
            if (has_before or preserve_exterior_constant) and abs(vals[0] - float(curve.evaluate(sf0))) > 1e-5:
                guard_f = sf0 - 1.0
                frs.insert(0, guard_f)
                vals.insert(0, float(curve.evaluate(guard_f)))
                sf0 = guard_f
            if (has_after or preserve_exterior_constant) and abs(vals[-1] - float(curve.evaluate(sf1))) > 1e-5:
                guard_f = sf1 + 1.0
                frs.append(guard_f)
                vals.append(float(curve.evaluate(guard_f)))
                sf1 = guard_f
            if has_before or has_after:
                exterior = motion_seam.Exterior(curve, sf0, sf1)
                if not preserve_exterior_constant:
                    if not has_before:
                        exterior.tails = [t for t in exterior.tails if t[1] != -1]
                        exterior.samples = [s for s in exterior.samples if s[2] != -1]
                    if not has_after:
                        exterior.tails = [t for t in exterior.tails if t[1] != 1]
                        exterior.samples = [s for s in exterior.samples if s[2] != 1]
            pts, xs, order = motion_seam._curve_times(curve)
            lo_i = int(next((i for i, x in enumerate(xs) if float(x) > sf0 + 1e-4), len(xs)))
            hi_i = int(next((i for i, x in enumerate(xs) if float(x) >= sf1 - 1e-4), len(xs)))
            if hi_i > lo_i:
                rm_indices = sorted((int(order[i]) if order is not None else i for i in range(lo_i, hi_i)), reverse=True)
                for idx in rm_indices:
                    curve.keyframe_points.remove(pts[idx], fast=True)

        kps = curve.keyframe_points
        if not len(kps):
            kps.add(len(frs))
            kps.foreach_set("co", [item for fr, val in zip(frs, vals) for item in (fr, val)])
            for kp in kps:
                if use_linear:
                    kp.interpolation = "LINEAR"
                else:
                    kp.interpolation = "BEZIER"
                    kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        else:
            for fr, val in zip(frs, vals):
                kp = kps.insert(fr, val, options={"FAST"})
                if use_linear:
                    kp.interpolation = "LINEAR"
                else:
                    kp.interpolation = "BEZIER"
                    kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        curve.update()
        if exterior is not None:
            exterior.restore()
            exterior.check()
