# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Blender 5.3 F-curve, Slotted Action & eye-gaze constraint helpers for Live Eye Motion."""

import math

import bpy
import numpy as np

from .hand_motion_nla import ensure_slotted_action

EYE_FCURVE_GROUP = "Angelo Eye Motion"


def source_handle(context, obj):
    """Return canonical document handle/alias for ``obj`` in a staged context, never a disposable copy name."""
    if obj is None:
        return None
    for h, o in (getattr(context, "objects", None) or {}).items():
        if o == obj:
            return h
    for h, o in (getattr(context, "aliases", None) or {}).items():
        if o == obj:
            return h
    return obj.name


def sample_existing_sk_curve(sk, key_name, frames):
    """Sample existing shape-key animation values at ``frames`` (zeros if unkeyed)."""
    out = np.zeros(len(frames), dtype=np.float64)
    if sk is None:
        return out
    ad = sk.animation_data
    kb = sk.key_blocks.get(key_name)
    base_val = float(kb.value) if kb is not None else 0.0
    if ad is None or ad.action is None:
        return np.full(len(frames), base_val, dtype=np.float64)
    dp = f'key_blocks["{key_name}"].value'
    bag = None
    act = ad.action
    if hasattr(act, "layers") and act.layers:
        slot = getattr(ad, "action_slot", None)
        if slot is not None:
            for layer in act.layers:
                for strip in layer.strips:
                    cb = strip.channelbag(slot, ensure=False)
                    if cb is not None:
                        bag = cb
                        break
    fcs = bag.fcurves if bag is not None else getattr(act, "fcurves", ())
    fc = next((c for c in fcs if c.data_path == dp), None)
    if fc is None:
        return np.full(len(frames), base_val, dtype=np.float64)
    for i, fr in enumerate(frames):
        out[i] = float(fc.evaluate(float(fr)))
    return out


def write_fcurve_samples(channelbag, data_path, index, frames, values):
    """Replace ONLY keyframes inside ``[frames[0], frames[-1]]`` preserving unrelated keys outside the range."""
    fc = channelbag.fcurves.find(data_path, index=index)
    if fc is None:
        fc = channelbag.fcurves.new(data_path=data_path, index=index)
    f0 = float(frames[0]) - 1e-4
    f1 = float(frames[-1]) + 1e-4
    keep_pts = []
    if len(fc.keyframe_points) > 0:
        old = np.empty(len(fc.keyframe_points) * 2, dtype=np.float64)
        fc.keyframe_points.foreach_get("co", old)
        xs, ys = old[0::2], old[1::2]
        for x, y in zip(xs.tolist(), ys.tolist()):
            if x < f0 or x > f1:
                keep_pts.append((x, y))
    new_pts = list(zip(frames.tolist(), values.tolist()))
    merged = sorted(keep_pts + new_pts, key=lambda kv: kv[0])
    fc.keyframe_points.clear()
    fc.keyframe_points.add(len(merged))
    coords = np.empty(len(merged) * 2, dtype=np.float64)
    for idx_m, (x, y) in enumerate(merged):
        coords[idx_m * 2] = x
        coords[idx_m * 2 + 1] = y
    fc.keyframe_points.foreach_set("co", coords)
    if hasattr(channelbag, "groups"):
        grp = channelbag.groups.get(EYE_FCURVE_GROUP) or channelbag.groups.new(EYE_FCURVE_GROUP)
        if fc.group != grp:
            fc.group = grp
    fc.update()


def clear_owned_eye_fcurves(owner):
    """Remove only F-curves tagged with ``EYE_FCURVE_GROUP`` on ``owner``'s active action."""
    if owner is None or owner.animation_data is None or owner.animation_data.action is None:
        return 0
    ad = owner.animation_data
    act = ad.action
    bags = []
    if getattr(act, "layers", None) and getattr(ad, "action_slot", None) is not None:
        for layer in act.layers:
            for strip in layer.strips:
                cb = strip.channelbag(ad.action_slot, ensure=False)
                if cb is not None:
                    bags.append(cb)
    else:
        bags.append(act)
    removed = 0
    for bag in bags:
        fcs = getattr(bag, "fcurves", None)
        if fcs is None:
            continue
        for fc in [c for c in fcs if getattr(getattr(c, "group", None), "name", "") == EYE_FCURVE_GROUP]:
            fcs.remove(fc)
            removed += 1
    return removed


def install_eye_constraints(arm, eye_bones, target_obj, max_yaw_deg, max_up_deg, max_dn_deg):
    """Install named ``Angelo_EyeGaze`` Damped Track + Limit Rotation constraints on eye bones."""
    installed = []
    for bname in eye_bones:
        pb = arm.pose.bones.get(bname)
        if pb is None:
            continue
        for old in [c for c in pb.constraints if c.name.startswith("Angelo_EyeGaze")]:
            pb.constraints.remove(old)
        dt = pb.constraints.new("DAMPED_TRACK")
        dt.name = "Angelo_EyeGaze_Track"
        dt.target = target_obj
        dt.track_axis = "TRACK_Y"
        lr = pb.constraints.new("LIMIT_ROTATION")
        lr.name = "Angelo_EyeGaze_Limit"
        lr.owner_space = "LOCAL"
        lr.use_limit_x = True
        lr.min_x = -math.radians(float(max_dn_deg))
        lr.max_x = math.radians(float(max_up_deg))
        lr.use_limit_z = True
        lr.min_z = -math.radians(float(max_yaw_deg))
        lr.max_z = math.radians(float(max_yaw_deg))
        lr.use_transform_limit = True
        installed.append(bname)
    return installed


def clear_eye_constraints(arm, eye_bones):
    removed = 0
    if arm is None:
        return 0
    for bname in eye_bones:
        pb = arm.pose.bones.get(bname)
        if pb is None:
            continue
        for old in [c for c in pb.constraints if c.name.startswith("Angelo_EyeGaze")]:
            pb.constraints.remove(old)
            removed += 1
    return removed


def prepare_owner_action(owner, default_name, id_type, slot_name, *,
                         copy_existing=False, created_actions_out=None):
    """Acquire an editable Slotted Action for ``owner`` without mutating shared/rollback-protected Actions."""
    ad = owner.animation_data or owner.animation_data_create()
    prev_slot_handle = getattr(getattr(ad, "action_slot", None), "handle", None)
    if ad.action is None:
        act = bpy.data.actions.new(default_name)
        if created_actions_out is not None:
            created_actions_out.append(act)
        ad.action = act
    elif copy_existing or ad.action.users > 1:
        act = ad.action.copy()
        if created_actions_out is not None:
            created_actions_out.append(act)
        ad.action = act
        if prev_slot_handle is not None and hasattr(ad, "action_slot") and getattr(act, "slots", None):
            match = next((sl for sl in act.slots if getattr(sl, "handle", None) == prev_slot_handle), None)
            if match is not None:
                ad.action_slot = match
    else:
        act = ad.action
    slot, bag = ensure_slotted_action(act, id_type, slot_name=slot_name, anim_data=ad)
    if hasattr(ad, "action_slot") and slot is not None:
        ad.action_slot = slot
    return act, bag
