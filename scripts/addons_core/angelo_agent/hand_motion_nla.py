# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Dedicated Blender 5.3 NLA hand/wrist layering & single-take Action flattening for Pillar 13.

Keeps hand tracks strictly separate from Pose Connector's ``PoseConnectorClips`` track:
- ``Angelo Hand L`` / ``Angelo Hand R``: ``REPLACE`` blend, ``NOTHING`` extrapolation
- ``Angelo Wrist L`` / ``Angelo Wrist R``: ``COMBINE`` blend, ``NOTHING`` extrapolation

Supports explicit Blender 5.3 Slotted Actions (failing loudly if slot binding fails) and
a ``flatten_armature_action`` baker so ``engine_export.py`` exports body + hands in one clip.
"""

import bpy
from mathutils import Quaternion

from . import anim_nla
from .hand_motion_spec import HAND_MOTION_OWNER_PROP, HAND_TRACK_PREFIX, WRIST_TRACK_PREFIX
from .refusal_codes import RefusalError


def _ensure_action_slot(action, owner_name):
    """Create and return an OBJECT action slot on Blender 5.3 Slotted Actions (fail loudly)."""
    slots = getattr(action, "slots", None)
    if slots is None:
        return None
    if len(slots) > 0:
        for sl in slots:
            if getattr(sl, "target_id_type", "OBJECT") == "OBJECT":
                return sl
    try:
        slot = slots.new(id_type="OBJECT", name=owner_name[:60] or "Armature")
    except TypeError:
        slot = slots.new(owner_name[:60] or "Armature")
    if slot is None:
        raise RefusalError(f"Failed to allocate OBJECT Action slot on {action.name!r}", code="RUNTIME")
    return slot


def _channelbag_for(action, slot):
    """Ensure a keyframe layer/strip/channelbag exists on ``action`` for ``slot``."""
    layers = getattr(action, "layers", None)
    if layers is None:
        return None
    layer = layers[0] if len(layers) else layers.new("Layer")
    strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type="KEYFRAME")
    bag = strip.channelbag(slot, ensure=True)
    if bag is None:
        raise RefusalError(f"Failed to create channelbag on Action {action.name!r}", code="RUNTIME")
    return bag


def ensure_slotted_action(action, id_type="OBJECT", slot_name="Slot", anim_data=None):
    """Ensure a Blender 5.3 Slotted Action has a slot for ``id_type`` and return ``(slot, channelbag)``."""
    slots = getattr(action, "slots", None)
    if slots is None:
        return None, action
    slot = None
    if anim_data is not None and getattr(anim_data, "action", None) == action:
        cur_slot = getattr(anim_data, "action_slot", None)
        if cur_slot is not None and getattr(cur_slot, "target_id_type", id_type) == id_type:
            if any(sl == cur_slot for sl in slots):
                slot = cur_slot
    if slot is None:
        slot = next((sl for sl in slots if getattr(sl, "target_id_type", id_type) == id_type), None)
    if slot is None:
        try:
            slot = slots.new(id_type=id_type, name=str(slot_name or id_type)[:60])
        except TypeError:
            slot = slots.new(str(slot_name or id_type)[:60])
    if slot is None:
        raise RefusalError(f"Failed to allocate {id_type} Action slot on {action.name!r}", code="RUNTIME")
    bag = _channelbag_for(action, slot)
    return slot, (bag if bag is not None else action)


def _write_quat_curves(action, slot, frames, bone_quats_map):
    """Write ``(bone_name -> (N, 4) wxyz)`` quaternion F-curves cleanly into ``action``."""
    bag = _channelbag_for(action, slot)
    fcurves = bag.fcurves if bag is not None else action.fcurves
    n = len(frames)
    for bname, quats in bone_quats_map.items():
        esc = bpy.utils.escape_identifier(bname)
        dp = f'pose.bones["{esc}"].rotation_quaternion'
        for ch in range(4):
            fc = fcurves.find(dp, index=ch) or fcurves.new(dp, index=ch)
            fc.keyframe_points.clear()
            fc.keyframe_points.add(n)
            pts = [0.0] * (n * 2)
            for i in range(n):
                pts[i * 2] = float(frames[i])
                pts[i * 2 + 1] = float(quats[i, ch])
            fc.keyframe_points.foreach_set("co", pts)
            for kp in fc.keyframe_points:
                kp.interpolation = "LINEAR"
            fc.update()
    action.use_frame_range = True
    action.frame_start = float(frames[0])
    action.frame_end = float(frames[-1])
    action[HAND_MOTION_OWNER_PROP] = True


def _write_prop_curves(action, slot, frames, prop_tracks):
    """Write optional custom-property compression tracks on the armature object."""
    if not prop_tracks:
        return
    bag = _channelbag_for(action, slot)
    fcurves = bag.fcurves if bag is not None else action.fcurves
    n = len(frames)
    for prop_name, values in prop_tracks.items():
        esc = bpy.utils.escape_identifier(prop_name)
        dp = f'["{esc}"]'
        fc = fcurves.find(dp) or fcurves.new(dp)
        fc.keyframe_points.clear()
        fc.keyframe_points.add(n)
        pts = [0.0] * (n * 2)
        for i in range(n):
            pts[i * 2] = float(frames[i])
            pts[i * 2 + 1] = float(values[i])
        fc.keyframe_points.foreach_set("co", pts)
        fc.update()


def build_hand_action(action_name, frames, bone_quats_map, *, prop_tracks=None, owner_name="Armature"):
    """Create a fresh Blender 5.3 Slotted Action containing the keyed bone rotations."""
    act = bpy.data.actions.new(name=action_name[:63])
    slot = _ensure_action_slot(act, owner_name)
    _write_quat_curves(act, slot, frames, bone_quats_map)
    if prop_tracks:
        _write_prop_curves(act, slot, frames, prop_tracks)
    return act, slot


def _ensure_owned_track(ad, track_name, *, clear_existing=False):
    existing = [t for t in ad.nla_tracks if t.name == track_name]
    if len(existing) > 1:
        raise RefusalError(f"Ambiguous NLA tracks named {track_name!r}; rename duplicates first", code="VALIDATION")
    if existing:
        track = existing[0]
        if clear_existing:
            for st in list(track.strips):
                if st.action and st.action.get(HAND_MOTION_OWNER_PROP):
                    track.strips.remove(st)
        return track
    track = ad.nla_tracks.new()
    track.name = track_name
    track.select = False
    return track


def _strip_overlaps(track, start_f, end_f):
    for st in track.strips:
        if not (end_f <= st.frame_start or start_f >= st.frame_end):
            return st
    return None


def install_nla_hand_layer(armature, *, side_tag, clip_id, frames, finger_quats_map,
                           wrist_quats_map=None, prop_tracks=None, blend_in=4, blend_out=4,
                           wrist_influence=0.65, clear_existing=False, created_actions_out=None):
    """Install dedicated ``Angelo Hand <L|R>`` (REPLACE) and optional ``Angelo Wrist <L|R>`` (COMBINE)."""
    if armature.animation_data is None:
        armature.animation_data_create()
    ad = armature.animation_data
    try:
        anim_nla.admit(ad)
    except Exception as exc:
        raise RefusalError(f"Cannot layer hand NLA on {armature.name!r}: {exc}", code="UNSUPPORTED") from exc

    # Ensure every target pose bone uses QUATERNION rotation mode so NLA REPLACE/COMBINE matches.
    written_bones = list(finger_quats_map.keys()) + list((wrist_quats_map or {}).keys())
    for bname in written_bones:
        pb = armature.pose.bones.get(bname)
        if pb is not None and pb.rotation_mode != "QUATERNION":
            pb.rotation_mode = "QUATERNION"
    for prop_name in (prop_tracks or ()):
        if prop_name not in armature:
            armature[prop_name] = 0.0

    start_f = int(frames[0])
    end_f = max(start_f + 1, int(frames[-1]))
    created_actions = []
    created_strips = []

    h_track_name = f"{HAND_TRACK_PREFIX} {side_tag}"
    h_track = _ensure_owned_track(ad, h_track_name, clear_existing=clear_existing)
    if _strip_overlaps(h_track, start_f, end_f) is not None:
        # Remove only conflicting Angelo-owned strips in the same span; refuse unknown overlapping strips.
        for st in list(h_track.strips):
            if not (end_f <= st.frame_start or start_f >= st.frame_end):
                if st.action and st.action.get(HAND_MOTION_OWNER_PROP):
                    h_track.strips.remove(st)
                else:
                    raise RefusalError(
                        f"NLA track {h_track_name!r} has an artist strip {st.name!r} overlapping frames {start_f}-{end_f}",
                        code="CONFLICT",
                    )

    h_act_name = f"AngeloHand_{clip_id}_{side_tag}"
    h_act, h_slot = build_hand_action(
        h_act_name, frames, finger_quats_map, prop_tracks=prop_tracks, owner_name=armature.name,
    )
    created_actions.append(h_act)
    if created_actions_out is not None:
        created_actions_out.append(h_act)
    strip = h_track.strips.new(name=f"{clip_id}_{side_tag}"[:63], start=start_f, action=h_act)
    if h_slot is not None and hasattr(strip, "action_slot"):
        strip.action_slot = h_slot
        if strip.action_slot != h_slot:
            raise RefusalError(f"Failed to bind Action slot on NLA strip {strip.name!r}", code="RUNTIME")
    strip.blend_type = "REPLACE"
    strip.extrapolation = "NOTHING"
    strip.use_auto_blend = False
    strip.blend_in = float(min(blend_in, max(0, (end_f - start_f) // 2)))
    strip.blend_out = float(min(blend_out, max(0, (end_f - start_f) // 2)))
    strip.influence = 1.0
    strip.select = False
    created_strips.append({"track": h_track_name, "strip": strip.name, "action": h_act.name, "blend_type": "REPLACE"})

    if wrist_quats_map:
        w_track_name = f"{WRIST_TRACK_PREFIX} {side_tag}"
        w_track = _ensure_owned_track(ad, w_track_name, clear_existing=clear_existing)
        for st in list(w_track.strips):
            if not (end_f <= st.frame_start or start_f >= st.frame_end):
                if st.action and st.action.get(HAND_MOTION_OWNER_PROP):
                    w_track.strips.remove(st)
                else:
                    raise RefusalError(
                        f"NLA track {w_track_name!r} has an artist strip {st.name!r} overlapping frames {start_f}-{end_f}",
                        code="CONFLICT",
                    )
        w_act_name = f"AngeloWrist_{clip_id}_{side_tag}"
        w_act, w_slot = build_hand_action(w_act_name, frames, wrist_quats_map, owner_name=armature.name)
        created_actions.append(w_act)
        if created_actions_out is not None:
            created_actions_out.append(w_act)
        w_strip = w_track.strips.new(name=f"{clip_id}_wrist_{side_tag}"[:63], start=start_f, action=w_act)
        if w_slot is not None and hasattr(w_strip, "action_slot"):
            w_strip.action_slot = w_slot
            if w_strip.action_slot != w_slot:
                raise RefusalError(f"Failed to bind Action slot on wrist NLA strip {w_strip.name!r}", code="RUNTIME")
        w_strip.blend_type = "COMBINE"
        w_strip.extrapolation = "NOTHING"
        w_strip.use_auto_blend = False
        w_strip.blend_in = float(min(blend_in, max(0, (end_f - start_f) // 2)))
        w_strip.blend_out = float(min(blend_out, max(0, (end_f - start_f) // 2)))
        w_strip.influence = float(max(0.0, min(1.0, wrist_influence)))
        w_strip.select = False
        created_strips.append({"track": w_track_name, "strip": w_strip.name, "action": w_act.name, "blend_type": "COMBINE"})

    # Warn if an active Action directly keys any of the same finger channels above the NLA stack.
    masked_channels = []
    if ad.action is not None:
        active_bag = None
        if getattr(ad.action, "layers", None) and getattr(ad, "action_slot", None) is not None:
            for layer in ad.action.layers:
                for st in layer.strips:
                    b = st.channelbag(ad.action_slot)
                    if b is not None:
                        active_bag = b
                        break
        fcs = active_bag.fcurves if active_bag is not None else getattr(ad.action, "fcurves", ())
        finger_dps = {f'pose.bones["{bpy.utils.escape_identifier(b)}"].rotation_quaternion' for b in finger_quats_map}
        for fc in fcs:
            if fc.data_path in finger_dps:
                masked_channels.append(fc.data_path)

    return {
        "actions": created_actions,
        "strips": created_strips,
        "masked_by_active_action": sorted(set(masked_channels)),
    }


def _armature_animation_span(armature, frame_start, frame_end):
    """Return union of ``[frame_start, frame_end]`` with existing active Action & NLA strip spans."""
    f0, f1 = int(frame_start), int(frame_end)
    ad = getattr(armature, "animation_data", None)
    if ad is not None:
        if ad.action is not None:
            fr = getattr(ad.action, "frame_range", None)
            if fr is not None and len(fr) == 2 and fr[1] > fr[0]:
                f0 = min(f0, int(round(fr[0])))
                f1 = max(f1, int(round(fr[1])))
        for tr in ad.nla_tracks:
            if tr.mute:
                continue
            for st in tr.strips:
                if not st.mute and st.frame_end > st.frame_start:
                    f0 = min(f0, int(round(st.frame_start)))
                    f1 = max(f1, int(round(st.frame_end)))
    return f0, max(f0 + 1, f1)


def flatten_armature_nla_to_action(scene, armature, *, frame_start, frame_end, action_name=None,
                                   created_actions_out=None):
    """Bake active Action + NLA tracks (body + layered hands) into one export-ready Slotted Action.

    Bakes the full union of existing animation spans and ``[frame_start, frame_end]`` so longer
    body actions are never truncated. Restores scene frame cleanly.
    """
    f0, f1 = _armature_animation_span(armature, frame_start, frame_end)
    orig_frame = int(scene.frame_current)
    orig_sub = float(scene.frame_subframe)
    n_frames = f1 - f0 + 1
    bone_names = [pb.name for pb in armature.pose.bones]

    locs = {bn: [] for bn in bone_names}
    quats = {bn: [] for bn in bone_names}
    scales = {bn: [] for bn in bone_names}

    try:
        for f in range(f0, f1 + 1):
            scene.frame_set(f)
            for pb in armature.pose.bones:
                locs[pb.name].append(tuple(pb.location))
                if pb.rotation_mode == "QUATERNION":
                    q = tuple(pb.rotation_quaternion)
                elif pb.rotation_mode == "AXIS_ANGLE":
                    aa = pb.rotation_axis_angle
                    q = tuple(Quaternion((aa[1], aa[2], aa[3]), aa[0]))
                else:
                    q = tuple(pb.rotation_euler.to_quaternion())
                quats[pb.name].append(q)
                scales[pb.name].append(tuple(pb.scale))
    finally:
        scene.frame_set(orig_frame, subframe=orig_sub)

    out_name = (action_name or f"{armature.name[:40]}_Combined")[:63]
    act = bpy.data.actions.new(name=out_name)
    if created_actions_out is not None:
        created_actions_out.append(act)
    slot = _ensure_action_slot(act, armature.name)
    bag = _channelbag_for(act, slot)
    fcurves = bag.fcurves if bag is not None else act.fcurves
    frames = list(range(f0, f1 + 1))

    for bn in bone_names:
        pb = armature.pose.bones[bn]
        pb.rotation_mode = "QUATERNION"
        esc = bpy.utils.escape_identifier(bn)
        # Write rotation_quaternion always; write location/scale when non-default.
        q_list = quats[bn]
        # Keep hemisphere continuity across baked frames.
        fixed_q = [q_list[0]]
        for i in range(1, n_frames):
            prev = fixed_q[-1]
            cur = q_list[i]
            dot = prev[0] * cur[0] + prev[1] * cur[1] + prev[2] * cur[2] + prev[3] * cur[3]
            fixed_q.append((-cur[0], -cur[1], -cur[2], -cur[3]) if dot < 0.0 else cur)
        dp_q = f'pose.bones["{esc}"].rotation_quaternion'
        for ch in range(4):
            fc = fcurves.new(dp_q, index=ch)
            fc.keyframe_points.add(n_frames)
            pts = [0.0] * (n_frames * 2)
            for i in range(n_frames):
                pts[i * 2] = float(frames[i])
                pts[i * 2 + 1] = float(fixed_q[i][ch])
            fc.keyframe_points.foreach_set("co", pts)
            fc.update()

        l_list = locs[bn]
        if any(abs(v[0]) > 1e-6 or abs(v[1]) > 1e-6 or abs(v[2]) > 1e-6 for v in l_list):
            dp_l = f'pose.bones["{esc}"].location'
            for ch in range(3):
                fc = fcurves.new(dp_l, index=ch)
                fc.keyframe_points.add(n_frames)
                pts = [0.0] * (n_frames * 2)
                for i in range(n_frames):
                    pts[i * 2] = float(frames[i])
                    pts[i * 2 + 1] = float(l_list[i][ch])
                fc.keyframe_points.foreach_set("co", pts)
                fc.update()

        s_list = scales[bn]
        if any(abs(v[0] - 1.0) > 1e-5 or abs(v[1] - 1.0) > 1e-5 or abs(v[2] - 1.0) > 1e-5 for v in s_list):
            dp_s = f'pose.bones["{esc}"].scale'
            for ch in range(3):
                fc = fcurves.new(dp_s, index=ch)
                fc.keyframe_points.add(n_frames)
                pts = [0.0] * (n_frames * 2)
                for i in range(n_frames):
                    pts[i * 2] = float(frames[i])
                    pts[i * 2 + 1] = float(s_list[i][ch])
                fc.keyframe_points.foreach_set("co", pts)
                fc.update()

    act.use_frame_range = True
    act.frame_start = float(f0)
    act.frame_end = float(f1)
    act[HAND_MOTION_OWNER_PROP] = True

    if armature.animation_data is None:
        armature.animation_data_create()
    armature.animation_data.action = act
    if slot is not None and hasattr(armature.animation_data, "action_slot"):
        armature.animation_data.action_slot = slot
        if armature.animation_data.action_slot != slot:
            raise RefusalError(f"Failed to assign flattened Action slot on {armature.name!r}", code="RUNTIME")
    return act, slot
