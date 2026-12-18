# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Pose Connector. Capture the rig's own channels and create a sparse grouped Action on the work copy.

Use local inputs to the rig. Never clear a constraint, bake its evaluated matrix into a controller, switch
rotation modes or write driver outputs. An isolated reader can capture existing action frames for the agent.
"""

from dataclasses import dataclass
import hashlib
import json
import math

import bpy

from . import anim_channels, motion_combo_nla as combo_nla, motion_combo_spec as spec, motion_workspace
from .motion_combo_spec import generate_all_missing_gaps, revise_single_gap  # noqa: F401

_INTERPOLATION = {"FLOW": "BEZIER", "EASE": "SINE", "LINEAR": "LINEAR", "STEP": "CONSTANT"}


@dataclass(frozen=True)
class Snapshot:
    layout: tuple
    channels: dict
    lines: tuple
    space: tuple


def parent_space(rig):
    """Local positions are only comparable while the armature has the same parent and attachment."""
    if rig.parent is None:
        return ()
    return (rig.parent.session_uid, rig.parent_type, rig.parent_bone, tuple(rig.parent_vertices),
            tuple(tuple(row) for row in rig.matrix_parent_inverse))


def layout(rig):
    bones = tuple((b.name, b.parent.name if b.parent else "", b.rotation_mode) for b in rig.pose.bones)
    data = rig.animation_data
    drivers = frozenset((d.data_path, d.array_index) for d in data.drivers) if data else frozenset()
    return bones, drivers


def _channels(bone):
    rotation = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(
        bone.rotation_mode, "rotation_euler")
    for prop in ("location", rotation, "scale"):
        yield bone.path_from_id(prop), tuple(getattr(bone, prop)), False
    for key, value in bone.items():
        if type(value) in (float, int, bool) and not key.startswith("_"):
            path = bone.path_from_id() + '["%s"]' % bpy.utils.escape_identifier(key)
            yield path, (float(value),), type(value) is not float
    for constraint in bone.constraints:
        yield constraint.path_from_id("influence"), (float(constraint.influence),), False


def capture(rig, picture=True, *, source=None):
    """A value copy, valid even after Undo invalidates the RNA instances. Preserve scale and authored Euler turns."""
    from .ik_controls import MECHANISM
    bones, drivers = layout(rig)
    driven_paths = {path for path, _ in drivers}
    # Object Mode travel is a separate input from the root bone. Keep the parent's local coordinates.
    location = tuple(None if ("location", i) in drivers else v for i, v in enumerate(rig.location))
    if not all(v is None or math.isfinite(v) for v in location):
        raise ValueError("Invalid armature location")
    channels = {"location": ("Object Transforms", location, False)}
    lines, controls = [], []
    for bone in rig.pose.bones:
        if bone.bone.get(MECHANISM):
            continue   # Angelo IK's internal chain carries a permanent bend seed, not a posing input.
        if picture:
            segment = (tuple(bone.head), tuple(bone.tail))
            (lines if bone.bone.use_deform else controls).append(segment)
        for path, values, discrete in _channels(bone):
            if path in driven_paths:
                # A driver can own just one axis. Keep the other components usable, preserving RNA indices.
                values = tuple(None if (path, i) in drivers else v for i, v in enumerate(values))
                if all(v is None for v in values):
                    continue
            if not all(v is None or math.isfinite(v) for v in values):
                raise ValueError("Invalid channel on " + bone.name)
            channels[path] = (bone.name, values, discrete)
    return Snapshot((bones, drivers), channels, tuple(lines or controls), parent_space(source or rig))


def read_action(rig, frames):
    """Load poses without moving the person's playhead or overwriting any unkeyed changes."""
    work = motion_workspace.Workspace(bpy.context.scene)
    try:
        with work.override():
            reader = work.copy_reader_rig(rig)
            result = []
            for frame in frames:
                work.scene.frame_set(frame)
                result.append(capture(reader, source=rig))
            return result
    finally:
        work.close()


def recall(rig, snapshot):
    """Restore only local control values as a new pose, with no auto-keying or assignment of an action."""
    current = capture(rig, False)
    if (current.layout != snapshot.layout or current.space != snapshot.space or
            current.channels.keys() != snapshot.channels.keys()):
        raise ValueError("The rig's controls changed")
    values = {(path, i): value for path, (_, channel, _) in snapshot.channels.items()
              if channel != current.channels[path][1] for i, value in enumerate(channel) if value is not None}
    motion_workspace.apply_values(rig, values)
    rig.update_tag(refresh={'OBJECT'})


def _curve(bag, group, path, index, keys, values, discrete):
    curve = bag.fcurves.new(data_path=path, index=index)
    curve.group = group
    points = curve.keyframe_points
    points.add(len(keys))
    points.foreach_set("co", [v for frame, j, _ in keys for v in (frame, values[j][index])])
    for p, (_, _, style) in zip(points, keys):
        p.interpolation = "CONSTANT" if discrete else _INTERPOLATION[style]
        if style == "EASE" and not discrete:
            p.easing = "EASE_IN_OUT"
        if p.interpolation == "BEZIER":
            p.handle_left_type = p.handle_right_type = 'AUTO_CLAMPED'
    curve.update()
    return curve


def write(rig, combo, snapshots, previous, name):
    """Yield often on large rigs. Keep curves only for controls used by the take or the previous action."""
    poses, start = combo["poses"], combo["start"]
    first = snapshots[0]
    if len(snapshots) != len(poses) or first.layout != layout(rig) or any(
            p.layout != first.layout or p.channels.keys() != first.channels.keys() for p in snapshots):
        raise ValueError("The rig's controls changed while capturing poses")
    keys = list(spec.keys(poses, start))
    current = capture(rig, False)
    if current.channels.keys() != first.channels.keys():
        raise ValueError("The rig's controls changed before connecting poses")
    action = bpy.data.actions.new("Poses · " + name)
    ad = rig.animation_data_create()
    ad.action = action
    ad.action_slot = action.slots.new(id_type="OBJECT", name=name)
    bag = anim_channels.channelbag(rig, ensure=True)
    count = 0
    for path, (bone, initial, discrete) in first.channels.items():
        values = [s.channels[path][1] for s in snapshots]
        if path.endswith(".rotation_quaternion") and None not in initial:
            values = spec.continuous(values)
        moving = any(v != values[0] for v in values[1:])
        indices = [i for i, value in enumerate(initial) if value is not None]
        if path == "location":
            # The work copy is unparented. Compare local samples to each other, never to its world location.
            # Leave untouched axes unkeyed so a stationary take can still be placed anywhere.
            indices = [i for i in indices if (path, i) in previous or any(v[i] != initial[i] for v in values[1:])]
            if not indices:
                continue
        elif None in initial:
            # Mixed channels include fixed axes of an angle driven by a constraint rig. Key only edited axes.
            indices = [i for i in indices if (path, i) in previous or current.channels[path][1][i] != initial[i]
                       or any(v[i] != initial[i] for v in values[1:])]
            if not indices:
                continue
        elif not moving and current.channels[path][1] == initial and not any((path, i) in previous for i in indices):
            prop = path.rsplit(".", 1)[-1]
            neutral = {"location": (0, 0, 0), "rotation_euler": (0, 0, 0), "scale": (1, 1, 1),
                       "rotation_quaternion": (1, 0, 0, 0), "rotation_axis_angle": (0, 0, 1, 0)}
            if prop not in neutral or initial == neutral[prop]:
                continue
        group = bag.groups.get(bone) or bag.groups.new(bone)
        for index in indices:
            curve = _curve(bag, group, path, index, keys, values, discrete)
            if discrete:
                curve.update_autoflags(rig)
            count += 1
        yield
    if not count:
        raise ValueError("Capture a change to a pose control before connecting poses")
    rig.update_tag(refresh={'OBJECT'})
    return action, count


def _action_frame_range(action):
    raw = getattr(action, "frame_range", None)
    if raw is not None and len(raw) == 2:
        lo, hi = int(round(raw[0])), int(round(raw[1]))
        if hi >= lo:
            return lo, hi
    return 1, 24


def _action_digest(action):
    """Content SHA-256 over an action's name, frame range, and F-Curve keyframe coordinates."""
    import numpy as np

    rows = [str(action.name), list(_action_frame_range(action))]
    layers = getattr(action, "layers", None)
    fcurves = []
    if layers:
        for layer in layers:
            for strip in getattr(layer, "strips", ()):
                for bag in getattr(strip, "channelbags", ()):
                    fcurves.extend(bag.fcurves)
    elif hasattr(action, "fcurves"):
        fcurves.extend(action.fcurves)
    for fc in sorted(fcurves, key=lambda c: (c.data_path, c.array_index)):
        n_kp = len(fc.keyframe_points)
        if n_kp:
            buf = np.empty(n_kp * 2, dtype=np.float64)
            fc.keyframe_points.foreach_get("co", buf)
            pts = [[round(float(buf[2 * i]), 5), round(float(buf[2 * i + 1]), 6)] for i in range(n_kp)]
        else:
            pts = []
        rows.append([fc.data_path, int(fc.array_index), pts])
    return hashlib.sha256(json.dumps(rows, separators=(",", ":"), allow_nan=False).encode("utf-8")).hexdigest()


def save_timeline_on_rig(rig, timeline):
    """Persist Pose Connector clip/pose timeline on ``rig`` under ``TIMELINE_PROPERTY``."""
    if rig is None:
        raise ValueError("Saving a timeline requires a rig")
    raw = spec.serialize_timeline(timeline)
    rig[spec.TIMELINE_PROPERTY] = raw
    return raw


def load_timeline_from_rig(rig):
    """Restore a previously saved Pose Connector timeline from ``rig`` (or ``None``)."""
    if rig is None:
        return None
    return spec.deserialize_timeline(rig.get(spec.TIMELINE_PROPERTY))


def sync_nla_clips(rig, items, *, track_name=spec.NLA_TRACK_NAME):
    """Synchronize ``rig``'s Pose Connector NLA track strips with ``items`` frame ranges."""
    return combo_nla.sync_nla_clips_on_rig(rig, items, track_name=track_name)


def capture_action_clip_slot(rig, action, start_frame, *, clip_id=None, track_name=spec.NLA_TRACK_NAME,
                             max_root_samples=16, support=None, prop_occupancy=None,
                             cloth_hair_state=None, face_track=None, transition_mode="AUDITION_CUT"):
    """Sample start/end pose snapshots, 3D ghost skeletons, provenance, and root trajectory from ``action``."""
    if rig is None or action is None:
        raise ValueError("Dropping a clip requires both a rig and an action")
    src_start, src_end = _action_frame_range(action)
    duration = max(1, src_end - src_start + 1)
    scene_render = bpy.context.scene.render
    fps = float(scene_render.fps) / max(float(scene_render.fps_base), 1e-6)
    work = motion_workspace.Workspace(bpy.context.scene)
    try:
        with work.override():
            reader = work.copy_reader_rig(rig)
            ad = reader.animation_data_create()
            ad.action = action
            if action.slots:
                obj_slot = next(
                    (s for s in action.slots if getattr(s, "target_id_type", "OBJECT") == "OBJECT"),
                    action.slots[0],
                )
                ad.action_slot = obj_slot
            work.scene.frame_set(src_start)
            start_snap = capture(reader, picture=True, source=rig)
            start_mw = reader.matrix_world.copy()
            work.scene.frame_set(src_end)
            end_snap = capture(reader, picture=True, source=rig)
            end_mw = reader.matrix_world.copy()
            step = max(1, (duration - 1) // max(1, max_root_samples - 1)) if duration > 1 else 1
            sample_frames = sorted(set(list(range(src_start, src_end + 1, step)) + [src_end]))
            root_samples = []
            for sf in sample_frames:
                work.scene.frame_set(sf)
                pos = reader.matrix_world.translation
                mapped_frame = int(start_frame) + (sf - src_start)
                root_samples.append((mapped_frame, (float(pos.x), float(pos.y), float(pos.z))))
    finally:
        work.close()

    in_vel = out_vel = None
    if len(root_samples) >= 2:
        (f0, p0), (f1, p1) = root_samples[0], root_samples[1]
        dt0 = max(1.0, float(f1 - f0))
        in_vel = tuple((p1[k] - p0[k]) / dt0 for k in range(3))
        (fa, pa), (fb, pb) = root_samples[-2], root_samples[-1]
        dt1 = max(1.0, float(fb - fa))
        out_vel = tuple((pb[k] - pa[k]) / dt1 for k in range(3))

    def _world_lines(lines, mw):
        from mathutils import Vector
        return tuple((tuple(mw @ Vector(a)), tuple(mw @ Vector(b))) for a, b in lines)

    return spec.clip_slot(
        action.name,
        int(start_frame),
        duration,
        clip_id=clip_id,
        name=action.name,
        nla_track=track_name,
        start_pose={k: v[1] for k, v in start_snap.channels.items()},
        end_pose={k: v[1] for k, v in end_snap.channels.items()},
        start_skeleton=_world_lines(start_snap.lines, start_mw),
        end_skeleton=_world_lines(end_snap.lines, end_mw),
        root_samples=root_samples,
        in_velocity=in_vel,
        out_velocity=out_vel,
        fps=fps,
        source_frame_start=src_start,
        source_frame_end=src_end,
        source_digest=_action_digest(action),
        support=support,
        prop_occupancy=prop_occupancy,
        cloth_hair_state=cloth_hair_state,
        face_track=face_track,
        transition_mode=transition_mode,
    )


def check_timeline_on_rig(rig, timeline, *, roles=None, contacts=None, collider_objects=(),
                          body_object=None, clearance_mm=4.0):
    """Run Pose Connector join validation, foot checks, and optional body-to-garment clearance screening."""
    from . import motion_checks, motion_contact_clearance as mcc
    items = timeline.get("items", ()) if isinstance(timeline, dict) else list(timeline or ())
    transitions = timeline.get("transitions", {}) if isinstance(timeline, dict) else {}
    joins = mcc.validate_slot_joins(items, transitions=transitions)
    report = {"joins": joins, "motion_checks": None, "garment_clearance": None}
    if items and roles:
        f0 = min(int(it["start"]) for it in items)
        f1 = max(int(it["end"]) for it in items)
        frames = list(range(f0, f1 + 1))
        hips, feet = motion_checks.sample(rig, roles, frames)
        floor, height = motion_checks.rest_floor_and_height(rig)
        clearance = motion_checks.rest_clearance(rig, roles, floor)
        fps = bpy.context.scene.render.fps / max(bpy.context.scene.render.fps_base, 1e-6)
        report["motion_checks"] = motion_checks.measure(
            feet, contacts or {}, hips, height, floor, fps, clearance=clearance,
        )
    if body_object is not None and collider_objects and items:
        from .motion_combo_checks_ui import evaluate_rig_clearance_frames
        f0 = min(int(it["start"]) for it in items)
        f1 = max(int(it["end"]) for it in items)
        report["garment_clearance"] = evaluate_rig_clearance_frames(
            bpy.context.scene, body_object, collider_objects, f0, f1, clearance_mm=clearance_mm,
        )
    report["ok"] = (
        joins["ok"]
        and (report["motion_checks"] is None or (
            report["motion_checks"]["foot_slide"]["ok"] and report["motion_checks"]["ground"]["ok"]))
        and (report["garment_clearance"] is None or all(v["ok"] for v in report["garment_clearance"].values()))
    )
    return report


def drop_action_clip_onto_rig(rig, action, start_frame, items, *, track_name=spec.NLA_TRACK_NAME):
    """Drop ``action`` as a locked clip onto ``rig``'s timeline and synchronize NLA strips."""
    slot = capture_action_clip_slot(rig, action, start_frame, track_name=track_name)
    updated, inserted_idx = spec.drop_clip_into_timeline(items, slot, target_frame=int(start_frame))
    synced = sync_nla_clips(rig, updated, track_name=track_name)
    return {"items": updated, "inserted_index": inserted_idx, "clip": updated[inserted_idx], "nla": synced}


def apply_cpu_gaps_to_action(rig, timeline, *, gap_indices=None, clear_windows=()):
    """Write strictly interior CPU transition frames into ``rig``'s active action without mutating clips or key poses."""
    if rig is None:
        raise ValueError("Applying transitions requires an armature rig")
    ad = rig.animation_data_create()
    if ad.action is None:
        action = bpy.data.actions.new("Poses · " + rig.name)
        ad.action = action
        ad.action_slot = action.slots.new(id_type="OBJECT", name=rig.name)
    else:
        action = ad.action
    bag = anim_channels.channelbag(rig, ensure=True)
    curves = {(c.data_path, c.array_index): c for c in bag.fcurves}
    norm_clears = combo_nla.normalize_clear_windows(action, clear_windows)
    for win_lo, win_hi, owned_ch in norm_clears:
        for ch_key in owned_ch:
            curve = curves.get(ch_key)
            if curve is None:
                continue
            stale = [kp for kp in list(curve.keyframe_points) if win_lo < kp.co[0] < win_hi]
            for kp in reversed(stale):
                curve.keyframe_points.remove(kp, fast=True)
            if stale:
                curve.update()
    transitions = timeline.get("transitions", {})
    wanted = sorted(transitions) if gap_indices is None else [int(i) for i in gap_indices if int(i) in transitions]
    keys_written = 0
    for idx in wanted:
        trans = transitions[idx]
        first, last = int(trans["start_frame"]), int(trans["end_frame"])
        frames = trans.get("frames") or {}
        per_channel = {}
        for frame_k, ch_map in sorted(frames.items()):
            f = int(frame_k)
            if not (first < f < last):
                continue   # Strictly interior: clips and user key poses at <= first and >= last stay untouched.
            for path, vals in ch_map.items():
                for axis, val in enumerate(vals):
                    if val is not None and math.isfinite(float(val)):
                        per_channel.setdefault((path, axis), []).append((f, float(val)))
        for (path, axis), samples in per_channel.items():
            curve = curves.get((path, axis))
            if curve is None:
                group_name = "Object Transforms" if path == "location" else path.split('"', 2)[1] if '"' in path else "Pose"
                group = bag.groups.get(group_name) or bag.groups.new(group_name)
                curve = bag.fcurves.new(data_path=path, index=axis)
                curve.group = group
                curves[(path, axis)] = curve
            # Remove only strictly interior keys inside (first, last) before writing the revised transition.
            to_remove = [kp for kp in list(curve.keyframe_points) if first < kp.co[0] < last]
            for kp in reversed(to_remove):
                curve.keyframe_points.remove(kp, fast=True)
            for f, val in samples:
                kp = curve.keyframe_points.insert(f, val, options={'FAST'})
                kp.interpolation = _INTERPOLATION.get(trans.get("style", "FLOW"), "BEZIER")
                if kp.interpolation == "BEZIER":
                    kp.handle_left_type = kp.handle_right_type = 'AUTO_CLAMPED'
                keys_written += 1
            curve.update()
        action[spec.gap_seed_key(first, last)] = int(trans.get("seed", 0))
        removed_win = (norm_clears[0][0], norm_clears[0][1]) if len(norm_clears) == 1 else None
        combo_nla.record_gap_owned_channels(action, trans, per_channel.keys(), remove_window=removed_win)
    rig.update_tag(refresh={'OBJECT'})
    return {"action": action.name, "gaps_applied": wanted, "keys_written": keys_written}


def generate_all_missing_gaps_on_rig(rig, timeline, *, default_style="FLOW", seed=0, overwrite_existing=False):
    """Run CPU multi-gap transition generation on ``timeline`` and write newly generated gaps onto ``rig``."""
    result = spec.generate_all_missing_gaps(
        timeline, default_style=default_style, seed=seed, overwrite_existing=overwrite_existing,
    )
    applied = apply_cpu_gaps_to_action(rig, result["timeline"], gap_indices=result["generated_gaps"])
    sync_nla_clips(rig, result["timeline"]["items"])
    result["applied"] = applied
    return result


def revise_single_gap_on_rig(rig, timeline, gap_index, *, style=None, seed=None, timing_bias=None, delta_frames=None):
    """Revise ONLY ``gap_index`` on CPU and write ONLY that gap's interior frames onto ``rig``."""
    old_trans = (timeline.get("transitions") or {}).get(int(gap_index))
    cur_action = rig.animation_data.action if (rig is not None and getattr(rig, "animation_data", None)) else None
    old_win = ()
    if isinstance(old_trans, dict) and "start_frame" in old_trans and "end_frame" in old_trans:
        o_lo, o_hi = int(old_trans["start_frame"]), int(old_trans["end_frame"])
        old_owned = combo_nla.resolve_gap_owned_channels(cur_action, old_trans, (o_lo, o_hi))
        if old_owned:
            old_win = ((o_lo, o_hi, old_owned),)
    result = spec.revise_single_gap(
        timeline, gap_index, style=style, seed=seed, timing_bias=timing_bias, delta_frames=delta_frames,
    )
    applied = apply_cpu_gaps_to_action(
        rig, result["timeline"], gap_indices=[result["gap_index"]], clear_windows=old_win,
    )
    sync_nla_clips(rig, result["timeline"]["items"])
    save_timeline_on_rig(rig, result["timeline"])
    result["applied"] = applied
    return result
