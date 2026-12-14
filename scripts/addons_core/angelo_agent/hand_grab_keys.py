# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation preflight, continuous rotation writing, keyframe flushing and rollback for ``hand_grab_ops``.

Separated from ``hand_grab_read`` (mesh reading) so every module stays well under 500 lines:
- Enforces frame-handler preflight (``render_extensions.FRAME_BAKE``) before multi-frame ``frame_set``.
- Shares NLA tweak-mode, driver, Action-ownership and curve-lock/mute/modifier preflight across
  both staged programs and ``ANGELO_OT_hand_grab_prop``.
- Preserves quaternion hemisphere, Euler branch and axis-angle sign continuity across baked frames.
- Enforces ``anim_channels.MAX_KEYS`` (8,000) and ``MAX_CHANNELS`` before mutating any Action,
  reusing matching existing slots via ``anim_actions.auto_slot``.
- Captures and restores exact fractional/negative frames, scene camera, unrelated unkeyed
  animated edits, and live armature pose/Action state on exception.
"""

import math

import bpy
from mathutils import Euler, Matrix

from .refusal_codes import RefusalError
from .rig_pose_write import ROTATION_PATH


def check_frame_safety(scene):
    """Refuse multi-frame ``scene.frame_set`` if non-shipped frame handlers or scripted drivers would run."""
    from . import render_extensions
    report = render_extensions.inspect(scene, render_extensions.FRAME_BAKE)
    frame_handlers = [label for name, label in report.handlers if name not in render_extensions.DEPSGRAPH]
    if report.drivers or frame_handlers:
        raise RefusalError(
            "Multi-frame hand grab refused because frame changes run Python from add-ons or scripts (%s)"
            % report.summary()[:200],
            code="UNSUPPORTED",
        )


def _live_name(armature, staged_context=None, target_ref=None):
    live = (staged_context.extras.get("live_names", {}).get(target_ref)
            if staged_context is not None and target_ref is not None else None)
    return live or armature.name


def _target_slot(armature, live_name):
    """Resolve the Action slot hand-grab preflight and flush target (assigned slot or ``auto_slot`` match)."""
    from . import anim_actions
    anim = getattr(armature, "animation_data", None)
    if anim is None or anim.action is None:
        return None
    slot = getattr(anim, "action_slot", None)
    if slot is None:
        slot = anim_actions.auto_slot(anim.action, live_name, getattr(anim, "last_slot_identifier", ""))
    return slot


def _slot_bags(action, slot):
    """Every channelbag for ``slot`` across all retained layers of ``action`` (including muted/zero-influence layers)."""
    if action is None or slot is None:
        return []
    out = []
    for layer in getattr(action, "layers", ()):
        for strip in getattr(layer, "strips", ()):
            bag = strip.channelbag(slot)
            if bag is not None:
                out.append(bag)
                break
    return out


KEYED_TIME_MAP = "keys_need_time_map"


def check_time_map(scene):
    """Refuse keying in a time-stretched scene (Time Stretching's old and new frame maps differ): a key written at a
    scene frame would play at another one."""
    render = scene.render
    if render.frame_map_old != render.frame_map_new:
        raise RefusalError(
            "The scene stretches time (frame map %d to %d), so hand grab keys would play, and a staged grab would "  # i18n: model-facing tool result
            "measure its props, at other frames; set Time Stretching back to equal values (a grab without keys can "
            "also run from its card)" % (render.frame_map_old, render.frame_map_new),
            code="UNSUPPORTED",
        )


def check_commit_time_map(scene, extras, stage_scene=None):
    """Refuse commit when a staged keyed grab's destination (or stage) scene stretches time (preview vs commit)."""
    if not extras.get(KEYED_TIME_MAP):
        return
    from .program_jobs import ProgramError
    if scene is None:
        raise ProgramError(
            "The staged program has no scene to check its frames in; it was discarded, not applied",
            code="STALE_SETTING",
        )
    for sc in (scene, stage_scene):
        if sc is None:
            continue
        render = sc.render
        if render.frame_map_old != render.frame_map_new:
            raise ProgramError(
                "The scene's Time Stretching changed (frame map %d to %d) after the program was staged; "
                "its keys would play at other frames. The staged program was discarded, not applied"
                % (render.frame_map_old, render.frame_map_new),
                code="STALE_SETTING",
            )


def _keys_play(armature):
    """Refuse a destination whose keys Blender would not play as written (action_layers.cc:419, anim_sys.cc:3758):
    NLA tweak mode, enabled NLA suppressing or playing strips alongside the Action (saved Action blend/influence
    settings are ignored by Blender when NLA is off or inactive), or a bottom layer that does not play (Blender
    takes the lowest playing layer as-is regardless of its influence or mix mode)."""
    from .motion_layers import has_solo, layer_plays, nla_suppresses_action
    anim = getattr(armature, "animation_data", None)
    if anim is None:
        return
    why = None
    if getattr(anim, "use_tweak_mode", False) or nla_suppresses_action(anim):
        why = "NLA suppresses the active Action"
    elif getattr(anim, "use_nla", True) and any(
            not getattr(t, "mute", False) and len(getattr(t, "strips", ()))
            for t in getattr(anim, "nla_tracks", ())):
        why = "NLA tracks play with the Action"
    elif anim.action is not None and len(getattr(anim.action, "layers", ())):
        layers = list(anim.action.layers)
        if not layer_plays(layers[0], has_solo(layers)):
            why = "its bottom animation layer does not play"
    if why:
        raise RefusalError(
            "Hand grab keys would not play as written: %s; key the hand without them or bake to a plain Action" % why,
            code="UNSUPPORTED",
        )


def check_keying_preflight(armature, bone_names=None, staged_context=None, target_ref=None):
    """Shared animation/Action preflight across both staged and live operator paths."""
    from . import anim_channels
    anim = armature.animation_data
    if anim is None:
        return
    if anim.use_tweak_mode:
        raise RefusalError("Exit NLA tweak mode before keying hand grab", code="VALIDATION")
    _keys_play(armature)
    if bone_names is not None:
        # A driver on a channel the grab keys would override the keys, Action or not; drivers elsewhere (a control
        # rig's own, e.g. Rigify IK/FK switches) don't.
        wanted = {'pose.bones["%s"].%s' % (bpy.utils.escape_identifier(n), ROTATION_PATH.get(
            armature.pose.bones[n].rotation_mode, "rotation_euler")) for n in bone_names if n in armature.pose.bones}
        driven = sorted(d.data_path for d in anim.drivers if d.data_path in wanted)
        if driven:
            raise RefusalError("Rotation %s has a driver, which would override hand grab keys" % driven[0][:80],
                               code="UNSUPPORTED")
    if anim.action is None:
        return
    live_name = _live_name(armature, staged_context, target_ref)
    cand_slot = _target_slot(armature, live_name)
    if staged_context is not None:
        anim_channels.guard(staged_context, target_ref, "object")
        try:   # The live Action the staged copy stands for: a linked one would lose its library link at commit.
            anim_channels.require_editable_source(staged_context, armature, target_ref)
        except anim_channels.AnimationError as error:
            raise RefusalError(str(error), code=error.refusal_code) from None
        staged_context.require_private(anim.action)
    else:
        if anim.action.library is not None or getattr(anim.action, "override_library", None) is not None:
            raise RefusalError("Armature Action is linked or overridden and cannot be edited", code="UNSUPPORTED")
        cur_slot = getattr(anim, "action_slot", None)
        for other in bpy.data.objects:
            if other == armature:
                continue
            o_anim = getattr(other, "animation_data", None)
            if o_anim is not None and o_anim.action == anim.action:
                if cur_slot is None or getattr(o_anim, "action_slot", None) == cur_slot:
                    raise RefusalError(
                        "Armature Action slot is shared with %r; make the Action single-user first"
                        % other.name[:64], code="VALIDATION",
                    )
    try:   # Posed rotations are absolute values: check the bottom-layer destination bag (refuses multi-layer play).
        bag = anim_channels.absolute_channelbag(armature, ensure=False, slot=cand_slot)
    except anim_channels.AnimationError as error:
        raise RefusalError(str(error), code=error.refusal_code) from None
    if bone_names is None or bag is None:
        return
    wanted_paths = set()
    for bname in bone_names:
        pb = armature.pose.bones.get(bname)
        if pb is not None:
            rpath = ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
            wanted_paths.add('pose.bones["%s"].%s' % (bpy.utils.escape_identifier(bname), rpath))
    for curve in bag.fcurves:
        if curve.data_path not in wanted_paths:
            continue
        if curve.lock:
            raise RefusalError("Rotation curve %s is locked; unlock it before keying" % curve.data_path[:80],
                               code="VALIDATION")
        if curve.mute:
            raise RefusalError("Rotation curve %s is muted; unmute it before keying" % curve.data_path[:80],
                               code="VALIDATION")
        if any(not m.mute for m in curve.modifiers):
            raise RefusalError("Rotation curve %s has an active F-curve modifier; disable it before keying"
                               % curve.data_path[:80], code="UNSUPPORTED")
        if len(curve.sampled_points):
            raise RefusalError("Rotation curve %s is baked to samples; convert it to keyframes before keying"
                               % curve.data_path[:80], code="UNSUPPORTED")


def apply_pose_rotations(armature, skel, posed, bone_indices, prev_rot=None):
    """Write ``posed.bases`` rotations with quaternion, Euler and axis-angle continuity across frames."""
    written = {}
    for j in bone_indices:
        name = skel.names[j]
        pb = armature.pose.bones.get(name)
        if pb is None:
            continue
        q = Matrix(posed.bases[j].tolist()).to_quaternion()
        mode = pb.rotation_mode
        if mode == "QUATERNION":
            ref = prev_rot.get(name) if prev_rot is not None else None
            ref_q = ref if ref is not None else pb.rotation_quaternion
            if ref_q.dot(q) < 0.0:
                q.negate()
            pb.rotation_quaternion = q
            if prev_rot is not None:
                prev_rot[name] = q.copy()
        elif mode == "AXIS_ANGLE":
            axis, angle = q.to_axis_angle()
            ref = prev_rot.get(name) if prev_rot is not None else None
            if ref is not None:
                _pa, px, py, pz = ref
                if abs(angle) < 1e-6:
                    val = (0.0, px, py, pz)
                elif axis.x * px + axis.y * py + axis.z * pz < 0.0:
                    val = (-angle, -axis.x, -axis.y, -axis.z)
                else:
                    val = (angle, axis.x, axis.y, axis.z)
            else:
                val = (angle, axis.x, axis.y, axis.z)
            pb.rotation_axis_angle = val
            if prev_rot is not None:
                prev_rot[name] = val
        else:
            ref = prev_rot.get(name) if prev_rot is not None else None
            ref_e = ref if isinstance(ref, Euler) and ref.order == mode else pb.rotation_euler
            eul = q.to_euler(mode, ref_e)
            pb.rotation_euler = eul
            if prev_rot is not None:
                prev_rot[name] = eul.copy()
        written[name] = ROTATION_PATH.get(mode, "rotation_euler")
    return written


def record_rotation_keys(armature, written_channels, frame, buffer):
    """Record current rotation channels for batch curve flush."""
    for bone_name, path in written_channels.items():
        pb = armature.pose.bones[bone_name]
        data_path = 'pose.bones["%s"].%s' % (bpy.utils.escape_identifier(bone_name), path)
        for index, value in enumerate(getattr(pb, path)):
            buffer.setdefault((data_path, index, bone_name), []).append((float(frame), float(value)))


def flush_rotation_keys(armature, buffer, staged_context=None, target_ref=None):
    """Validate ``MAX_KEYS`` / locks, reuse matching Action slot, and flush recorded keys into Blender 5 channelbags."""
    if not buffer:
        return None
    from . import anim_actions, anim_channels
    _keys_play(armature)
    live_name = _live_name(armature, staged_context, target_ref)
    slot_name = live_name[:62]

    # Pre-check destination admission, curve locks/mutes/modifiers, and slot-wide budgets BEFORE mutating any Action.
    existing_anim = armature.animation_data
    existing_bag, slot_bags = None, []
    if existing_anim is not None and existing_anim.action is not None:
        cand_slot = _target_slot(armature, live_name)
        if cand_slot is not None:
            # Check the absolute destination bag and count slot-wide stored keys/channels across all layers.
            existing_bag = anim_channels.absolute_channelbag(armature, ensure=False, slot=cand_slot)
            slot_bags = _slot_bags(existing_anim.action, cand_slot)
    existing_keys = sum(len(c.keyframe_points) for sbag in slot_bags for c in sbag.fcurves)
    existing_ch = sum(len(sbag.fcurves) for sbag in slot_bags)
    new_keys, new_ch = 0, 0
    for (data_path, index, _group), points in buffer.items():
        curve = existing_bag.fcurves.find(data_path, index=index) if existing_bag is not None else None
        if curve is not None:
            if curve.lock:
                raise RefusalError("Rotation curve %s[%d] is locked" % (data_path[:80], index), code="VALIDATION")
            # The slot this flush writes, found as it finds it (an unassigned one too): every admission check.
            if len(curve.sampled_points):
                raise RefusalError("Rotation curve %s[%d] is baked to samples; convert it to keyframes before keying"
                                   % (data_path[:80], index), code="UNSUPPORTED")
            if curve.mute:
                raise RefusalError("Rotation curve %s[%d] is muted; unmute it before keying" % (data_path[:80], index),
                                   code="VALIDATION")
            if any(not m.mute for m in curve.modifiers):
                raise RefusalError("Rotation curve %s[%d] has an active F-curve modifier; disable it before keying"
                                   % (data_path[:80], index), code="UNSUPPORTED")
            existing_frames = [kp.co.x for kp in curve.keyframe_points]
            new_keys += sum(
                1 for fr, _ in points
                if not any(abs(ef - fr) < anim_channels.FRAME_EPSILON for ef in existing_frames)
            )
        else:
            new_ch += 1
            new_keys += len(points)
    if existing_ch + new_ch > anim_channels.MAX_CHANNELS:
        raise RefusalError(
            "TOO_MANY_CHANNELS: Action would hold %d channels (limit %d)"
            % (existing_ch + new_ch, anim_channels.MAX_CHANNELS), code="LIMIT_EXCEEDED",
        )
    if existing_keys + new_keys > anim_channels.MAX_KEYS:
        raise RefusalError(
            "TOO_MANY_KEYS: Hand grab bake would reach %d keys (limit %d); widen frame_step or shorten the frame range"
            % (existing_keys + new_keys, anim_channels.MAX_KEYS), code="LIMIT_EXCEEDED",
        )

    anim = armature.animation_data or armature.animation_data_create()
    if anim.action is None:
        act = bpy.data.actions.new(live_name + "Action")
        if staged_context is not None:
            staged_context.track_id(act)
        anim.action = act
    if getattr(anim, "action_slot", None) is None:
        matched = anim_actions.auto_slot(anim.action, live_name, anim.last_slot_identifier)
        anim.action_slot = matched or anim.action.slots.new(id_type="OBJECT", name=slot_name)
    bag = anim_channels.absolute_channelbag(armature, ensure=True)   # Checked before anything was posed.
    if bag is None:
        raise RefusalError("Failed to obtain Action channelbag for hand keyframes", code="INTERNAL_ERROR")
    for (data_path, index, group), points in buffer.items():
        curve = bag.fcurves.find(data_path, index=index)
        if curve is None:
            curve = bag.fcurves.new(data_path, index=index)
            found = bag.groups.get(group) if hasattr(bag.groups, "get") else None
            curve.group = found or bag.groups.new(group)
        keys = curve.keyframe_points
        if not len(keys):
            keys.add(len(points))
            keys.foreach_set("co", [val for pt in points for val in pt])
        else:
            # Pass 1: update existing keys in place BEFORE any keys.insert() reallocates the array.
            matched = set()
            for kp in keys:
                kx = kp.co.x
                for idx_p, (frame, value) in enumerate(points):
                    if abs(kx - frame) < anim_channels.FRAME_EPSILON:
                        kp.co.y = value
                        matched.add(idx_p)
                        break
            # Pass 2: insert only genuinely new frames.
            for idx_p, (frame, value) in enumerate(points):
                if idx_p not in matched:
                    keys.insert(frame, value, options={'FAST'})
        keys.sort()
        keys.deduplicate()
        keys.handles_recalc()
        curve.update()
    return anim.action


def capture_frame_guard(scene, view_layer):
    """Snapshot fractional time, scene camera and unkeyed animated values before stepping frames."""
    from . import animated_values, live_target
    from .motion_guards import graphs
    owners = [owner for graph in graphs(scene) if graph is not None for owner in animated_values.animated_ids(graph)]
    return {
        "scene": live_target.scene_ref(scene),
        "view_layer": live_target.view_layer_ref(view_layer),
        "channels": animated_values.Channels(owners),
        "orig_total": float(scene.frame_current) + float(scene.frame_subframe),
        "orig_camera": live_target.object_ref(scene.camera),
    }


def restore_frame_guard(guard, skip_owner=None, skip_paths=()):
    """Restore exact fractional/negative frame, scene camera and unrelated unkeyed animated edits."""
    from . import animated_values
    from .id_session import original_uid

    skip_uid = original_uid(skip_owner) if skip_owner is not None else None
    scene = guard["scene"]()
    if scene is None:
        return
    orig_total = guard["orig_total"]
    base = math.floor(orig_total)
    sub = max(0.0, min(0.999999, orig_total - base))
    scene.frame_set(int(base), subframe=float(sub))
    scene, view_layer = guard["scene"](), guard["view_layer"]()
    if scene is None or view_layer is None:
        return
    channels = guard["channels"]
    if channels.values is not None:
        after = channels.read()
        skip_set = set(skip_paths)
        for (owner, path), before, now in zip(channels.entries, channels.values, after):
            if before is None or now is None or not animated_values._differs(before, now):
                continue
            if skip_uid is not None and path in skip_set and original_uid(owner) == skip_uid:
                continue
            try:
                animated_values._write(owner, path, before)
            except (ValueError, TypeError, AttributeError, KeyError, IndexError, SyntaxError, ReferenceError):
                continue
    camera = guard["orig_camera"]()
    if scene.camera != camera:
        scene.camera = camera
    view_layer.update()


def snapshot_live_armature(armature):
    """Snapshot live pose bone transforms and Action/slot assignment for exception rollback."""
    anim = armature.animation_data
    return {
        "bones": {
            pb.name: (
                pb.rotation_mode,
                tuple(pb.rotation_quaternion),
                tuple(pb.rotation_euler),
                tuple(pb.rotation_axis_angle),
                tuple(pb.location),
                tuple(pb.scale),
            )
            for pb in armature.pose.bones
        },
        "had_anim": anim is not None,
        "action": anim.action if anim is not None else None,
        "slot": getattr(anim, "action_slot", None) if anim is not None else None,
    }


def restore_live_armature(armature, snap):
    """Roll back live armature pose bones and Action/slot assignment after a failed operator call."""
    for bname, (mode, quat, eul, aa, loc, scale) in snap["bones"].items():
        pb = armature.pose.bones.get(bname)
        if pb is None:
            continue
        pb.rotation_mode = mode
        pb.rotation_quaternion = quat
        pb.rotation_euler = eul
        pb.rotation_axis_angle = aa
        pb.location = loc
        pb.scale = scale
    anim = armature.animation_data
    if anim is not None:
        created_act = anim.action if (anim.action is not None and anim.action != snap["action"]) else None
        if not snap["had_anim"]:
            armature.animation_data_clear()
        else:
            anim.action = snap["action"]
            if snap["action"] is not None:
                anim.action_slot = snap["slot"]
        if created_act is not None and created_act.users == 0:
            bpy.data.actions.remove(created_act)


def register_followed_keys(staged_context, target_ref, key_buffer):
    """Register ONLY the exact keyed pose-bone rotation paths in ``kept_values.FOLLOW``."""
    from . import kept_values
    rule = staged_context.extras.get(kept_values.FOLLOW)
    if rule == kept_values.ALL:
        return
    if not isinstance(rule, dict):
        rule = {}
        staged_context.extras[kept_values.FOLLOW] = rule
    if rule.get(target_ref) == kept_values.ALL:
        return
    existing = rule.setdefault(target_ref, [])
    for data_path, _idx, _grp in key_buffer:
        if data_path not in existing:
            existing.append(data_path)
    staged_context.extras.pop(kept_values._CACHE, None)
