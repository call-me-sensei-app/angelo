# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Frame bounds, preflight safety guards, Action slot ownership, and transactional F-Curve I/O for Soft Leg Anti-Pop."""

import bpy

from . import anim_actions, anim_channels, animator_leg_antipop_math as leg_math, ik_controls, motion_seam, rig_pose_write
from .animator_leg_antipop_rig import _location_blocker_reason
from .motion_layers import nla_suppresses_action
from .refusal_codes import RefusalError

MAX_ANTIPOP_FRAMES = leg_math.MAX_ANTIPOP_FRAMES


def _resolve_frame_bounds(scene, armature, frame_start, frame_end):
    """Resolve nullable frame bounds to Action keyframe range -> Scene range."""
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
    """Return all RNA data_paths that the planned solve may modify."""
    paths = set()
    if mode == "SOFT_IK_EFFECTOR":
        for leg in rig_info["selected_legs"]:
            if leg["mode"] in ("ANGELO_IK", "EXTERNAL_IK") and leg.get("effector"):
                paths.add(armature.pose.bones[leg["effector"]].path_from_id("location"))
            else:
                for bn in (leg["upper"], leg["lower"], leg["end"]):
                    if bn in armature.pose.bones:
                        pb = armature.pose.bones[bn]
                        rpath = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
                        paths.add(pb.path_from_id(rpath))
                        if not pb.bone.use_connect:
                            paths.add(pb.path_from_id("location"))
    else:
        if rig_info["pelvis_ctrl"]:
            paths.add(armature.pose.bones[rig_info["pelvis_ctrl"]].path_from_id("location"))
        for leg in rig_info["legs"]:
            if leg["mode"] == "FK":
                for bn in (leg["upper"], leg["lower"], leg["end"]):
                    if bn in armature.pose.bones:
                        pb = armature.pose.bones[bn]
                        rpath = rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
                        paths.add(pb.path_from_id(rpath))
                        if not pb.bone.use_connect:
                            paths.add(pb.path_from_id("location"))
    return paths


def _preflight_write(scene, armature, rig_info, mode, *, staged_context=None, target_ref=None):
    """Refuse unsafe animation stacks, linked/shared Actions, drivers, and modifiers BEFORE sampling."""
    if armature.mode == "EDIT":
        raise RefusalError("Exit Edit Mode before running Soft Leg Anti-Pop", code="VALIDATION")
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
    if mode == "SOFT_IK_EFFECTOR":
        for leg in rig_info["selected_legs"]:
            if leg["mode"] in ("ANGELO_IK", "EXTERNAL_IK"):
                eff = leg.get("effector")
                if not eff or eff not in armature.pose.bones:
                    raise RefusalError(
                        f"{leg['side']} IK leg has no writable foot effector for SOFT_IK_EFFECTOR mode",
                        code="VALIDATION",
                    )
                blocker = _location_blocker_reason(armature, eff)
                if blocker:
                    raise RefusalError(
                        f"{leg['side']} foot effector cannot be moved in SOFT_IK_EFFECTOR mode: {blocker}",
                        code="VALIDATION",
                    )

    anim = armature.animation_data
    if anim is None:
        return
    if anim.use_tweak_mode:
        raise RefusalError("Exit NLA tweak mode before running Soft Leg Anti-Pop", code="VALIDATION")
    if nla_suppresses_action(anim) or (
        getattr(anim, "use_nla", True)
        and any(not getattr(t, "mute", False) and len(getattr(t, "strips", ())) for t in getattr(anim, "nla_tracks", ()))
    ):
        raise RefusalError(
            "Active NLA tracks play with or suppress the Action; mute NLA tracks or bake to a plain Action first",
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
        return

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
        cur_slot = getattr(anim, "action_slot", None)
        for other in bpy.data.objects:
            if other == armature:
                continue
            o_anim = getattr(other, "animation_data", None)
            if o_anim is not None and o_anim.action == anim.action:
                o_slot = getattr(o_anim, "action_slot", None)
                if cur_slot is not None and o_slot == cur_slot:
                    raise RefusalError(
                        f"Armature Action slot is shared with {other.name!r}; make the Action single-user first",
                        code="VALIDATION",
                    )

    try:
        bag = anim_channels.absolute_channelbag(armature, ensure=False, slot=cand_slot)
    except anim_channels.AnimationError as err:
        raise RefusalError(str(err), code=err.refusal_code) from None

    if bag is None:
        return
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


def _detect_exterior_pins(armature, wanted_paths, f0, f1, scene, live_name, staged_context=None):
    """Detect whether exterior animation exists before ``f0`` or after ``f1``."""
    anim = getattr(armature, "animation_data", None)
    pin_start = pin_end = any_slot_keys = False
    if anim is not None and anim.action is not None:
        slot = _safe_target_slot(armature, live_name, staged_context=staged_context)
        bag = anim_channels.bottom_channelbag(armature, ensure=False, slot=slot)
        if bag is not None:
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
        )
        for kp in curve.keyframe_points
    ]
    return {"extrapolation": curve.extrapolation, "keys": saved}


def _restore_curve(curve, snap):
    pts = curve.keyframe_points
    pts.clear()
    curve.extrapolation = snap["extrapolation"]
    for fx, fy, hl, hr, hlt, hrt, interp in snap["keys"]:
        kp = pts.insert(fx, fy, options={"FAST"})
        kp.interpolation = interp
        kp.handle_left_type = hlt
        kp.handle_right_type = hrt
        kp.handle_left = hl
        kp.handle_right = hr
    curve.update()


def _write_channel_spans(
    bag, group_name, data_path, axis, span_series_list, static_val, *, preserve_exterior_constant=False, journal=None,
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
            if has_before and abs(vals[0] - float(curve.evaluate(sf0))) > 1e-5:
                guard_f = sf0 - 1.0
                frs.insert(0, guard_f)
                vals.insert(0, float(curve.evaluate(guard_f)))
                sf0 = guard_f
            if has_after and abs(vals[-1] - float(curve.evaluate(sf1))) > 1e-5:
                guard_f = sf1 + 1.0
                frs.append(guard_f)
                vals.append(float(curve.evaluate(guard_f)))
                sf1 = guard_f
            if has_before or has_after:
                exterior = motion_seam.Exterior(curve, sf0, sf1)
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
                kp.interpolation = "BEZIER"
                kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        else:
            for fr, val in zip(frs, vals):
                kp = kps.insert(fr, val, options={"FAST"})
                kp.interpolation = "BEZIER"
                kp.handle_left_type = kp.handle_right_type = "AUTO_CLAMPED"
        curve.update()
        if exterior is not None:
            exterior.restore()
            exterior.check()
