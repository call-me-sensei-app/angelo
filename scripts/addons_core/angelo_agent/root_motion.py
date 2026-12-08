# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Root motion from the hips (doc/angelo/rigging.rst, "Root motion").

``extract_root_motion(armature, mode, yaw)``, for every action the armature plays (each with its NLA off):

* ``ROOT``: the hips' travel along the floor moves to the bone above the hips (the root), and with ``yaw`` their turn
  about the vertical too (a turning clip turns the root, as Unreal and Godot read it). The root's other children keep
  their place in the world, so foot effectors hanging from the root stay planted; the body doesn't move.
* ``IN_PLACE``: the travel (and with ``yaw`` the turn) is taken out of the hips; the root, if any, is left alone.

The hips' rest place is the reference, so a clip that starts away from the origin keeps that offset on the root, and
running it again changes nothing. Bones are written in their own rotation modes (``rig_pose_write``).
"""

import math

import bpy
from mathutils import Matrix, Vector

from . import keyed_snapshot, rig_pose_write
from .wrapped_op_cost import frame_check
from .game_rig import role_map
from .rig_edit import RigError, frames, nla_off, scene_time, set_time, top_above, use_action
from .rna_fields import property_declarations


def _yaw(matrix, rest, forward):
    """The turn about world Z of ``matrix`` from ``rest`` (both world 3x3), measured on ``forward``."""
    turned = matrix @ rest.inverted() @ forward
    if Vector((turned.x, turned.y)).length < 1e-6:
        return 0.0
    return math.atan2(turned.y, turned.x) - math.atan2(forward.y, forward.x)


def _destinations(armature):
    """[(action, slot)] the run writes, as each plays: the active action with its slot, then each NLA strip's action
    with the strip's own slot, once per (action, slot): two clips playing two slots of one action are two bakes. A
    clip with no slot assigned plays nothing on the rig, so it is left alone (baking it would pick a slot, perhaps
    another rig's). Read only: nothing is assigned, so a refusal leaves the rig as it was."""
    ad = armature.animation_data
    if ad is None:
        return []
    played = [(ad.action, ad.action_slot)] if ad.action else []
    played += [(strip.action, getattr(strip, "action_slot", None)) for track in ad.nla_tracks
               for strip in track.strips if strip.action is not None]
    out = []
    for action, slot in played:
        if slot is None:
            continue
        if not any(action == done and slot == kept for done, kept in out):
            out.append((action, slot))
    return out


def _check_all(destinations):
    """Every (action, slot) the run writes, checked before its first write (anim_channels.absolute_check: a linked or
    overridden action, or one whose bottom layer is not all that plays). A run that stopped at its second clip had
    already rewritten the first, with no Undo step (anim-layers v6 review)."""
    from .anim_channels import AnimationError, absolute_check
    for action, slot in destinations:
        try:
            absolute_check(action, slot)
        except AnimationError as error:
            code = {"ACTION_LINKED": "action_linked", "CURVE_SAMPLED": "action_sampled"}.get(error.code) or (
                "action_silent" if (error.details or {}).get("bottom") == "silent" else "action_layered")
            raise RigError(code, action.name)


def _axis_angle_value():
    """The integer RNA enum value of PoseBone.rotation_mode == 'AXIS_ANGLE' (queried from RNA, never assumed)."""
    return property_declarations(bpy.types.PoseBone.bl_rna)["rotation_mode"].enum_items["AXIS_ANGLE"].value


def _rotation_mode_bone(armature, data_path):
    """The pose bone name ``data_path`` targets when it animates a pose bone's ``rotation_mode``, else None."""
    if not data_path.endswith(".rotation_mode"):
        return None
    head = data_path[:-len(".rotation_mode")]
    if not head:
        return None
    try:
        owner = armature.path_resolve(head)
    except (ValueError, KeyError, AttributeError, TypeError):
        return None
    return owner.name if isinstance(owner, bpy.types.PoseBone) and owner.id_data == armature else None


def _is_axis_angle(value, target):
    """Whether an F-Curve value coerces to ``target`` as Blender's enum write (``int(value)``) does."""
    return math.isfinite(value) and int(value) == target


def _curve_uses_axis_angle(curve, action_frames, target):
    """Whether an F-Curve on ``rotation_mode`` evaluates to ``AXIS_ANGLE`` on any keyframe or baked frame."""
    for frame in action_frames:
        if _is_axis_angle(curve.evaluate(frame), target):
            return True
    for point in curve.keyframe_points:
        if _is_axis_angle(curve.evaluate(point.co.x), target):
            return True
        if not len(curve.modifiers) and _is_axis_angle(point.co.y, target):
            return True
    return False


def _check_axis_angle(armature, rewritten, destinations):
    """Refuse Turn mode atomically before the first write when any rewritten bone uses ``AXIS_ANGLE`` rotation:
    currently on the pose bone (or its evaluated pose when driven), or keyed/animated in any destination
    ``(action, slot)``. Read-only: mutates no action, slot, pose bone, or scene time (2.3.0 W-10 ruling)."""
    from . import anim_channels
    bad = set()
    for name in rewritten:
        if armature.pose.bones[name].rotation_mode == 'AXIS_ANGLE':
            bad.add(name)
    wanted = set(rewritten)
    ad = armature.animation_data
    driven = {_rotation_mode_bone(armature, drv.data_path) for drv in (ad.drivers if ad else ())
              if not getattr(drv, "mute", False)} & wanted
    if driven - bad:
        try:
            depsgraph = bpy.context.view_layer.depsgraph
            eval_obj = armature.evaluated_get(depsgraph) if depsgraph is not None else None
            if eval_obj is not None and eval_obj.pose is not None:
                for name in driven - bad:
                    pb = eval_obj.pose.bones.get(name)
                    if pb is not None and pb.rotation_mode == 'AXIS_ANGLE':
                        bad.add(name)
        except (AttributeError, RuntimeError):
            pass
    if wanted - bad and destinations:
        target = _axis_angle_value()
        for action, slot in destinations:
            layers = list(getattr(action, "layers", ()))
            if not layers:
                continue
            soloed = anim_channels.solo_set(layers)
            action_frames = None
            for layer in layers:
                if not anim_channels.layer_plays(layer, soloed):
                    continue
                for strip in layer.strips:
                    bag = strip.channelbag(slot)
                    if bag is None:
                        continue
                    for curve in bag.fcurves:
                        if not anim_channels.curve_plays(curve):
                            continue
                        bone = _rotation_mode_bone(armature, curve.data_path)
                        if bone not in wanted or bone in bad:
                            continue
                        if action_frames is None:
                            action_frames = list(frames(action))
                        if _curve_uses_axis_angle(curve, action_frames, target):
                            bad.add(bone)
    if bad:
        ordered = [name for name in rewritten if name in bad]
        raise RigError("axis_angle_turn", *ordered[:8])


_TRANSFORMS = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale")


def extract_root_motion(armature, mode='ROOT', yaw=False):
    """Returns {"actions": [names], "root": root bone or None}."""
    roles, mapping, _ = role_map(armature)
    if "Hips" not in roles:
        raise RigError("no_hips")
    hips = roles["Hips"]
    root = top_above(armature, hips) if mode == 'ROOT' else None
    if mode == 'ROOT' and root is None:
        raise RigError("no_root")
    forward = Vector(mapping.forward) if mapping.forward is not None else Vector((0.0, -1.0, 0.0))
    forward.z = 0.0
    forward = forward.normalized() if forward.length else Vector((0.0, -1.0, 0.0))
    world = armature.matrix_world
    to_arm = world.inverted()
    hips_rest = world @ armature.data.bones[hips].matrix_local
    root_children = [b.name for b in armature.data.bones[root].children] if root else []
    hips_parent = armature.data.bones[hips].parent
    sampled = [hips] + root_children + ([hips_parent.name] if hips_parent and not root else [])
    rewritten = ([root] + root_children) if mode == 'ROOT' else [hips]
    scene = bpy.context.scene
    time = scene_time(scene)
    ad = armature.animation_data
    held = (ad.action, ad.action_slot, ad.last_slot_identifier) if ad else None
    destinations = _destinations(armature)
    _check_all(destinations)
    if yaw:
        _check_axis_angle(armature, rewritten, destinations)
    # Sampling writes every value the clips key back to the armature, and the writer sets every transform of the
    # bones it keys, keyed or not; nothing plays some of them back (a clip in an unassigned slot, a muted strip, the
    # NLA off). Each is read as left (keyed_snapshot) and as playback shows it now, and after the extraction the
    # pose comes back wherever Blender's evaluation of the rewritten clips shows what it showed before.
    touched = []
    for name in sampled + ([root] if root else []):
        bone = 'pose.bones["%s"].' % bpy.utils.escape_identifier(name)
        touched += [bone + prop for prop in ("rotation_mode",) + _TRANSFORMS]
    keyed = keyed_snapshot.take(armature, keyed_snapshot.unique([action for action, _slot in destinations]
                                                                + keyed_snapshot.all_actions(armature)),
                                extra=touched)
    set_time(scene, time)
    played_before = keyed_snapshot.read(armature, keyed)
    keyed_snapshot.restore(armature, keyed)   # The bake samples the pose as left, not that evaluation's.
    done = []
    try:
        with nla_off(armature):
            for action, slot in destinations:
                keyed_snapshot.restore(armature, keyed)   # Each clip samples the pose as left, not the last clip's.
                use_action(armature, action)
                armature.animation_data.action_slot = slot   # The slot checked, never one Blender picks by name.
                samples, locals_at = {}, {}
                for frame in frames(action):
                    frame_check()   # A wrapped call's deadline (wrapped_op_cost); a no-op from the menu.
                    scene.frame_set(frame)
                    samples[frame] = {name: armature.pose.bones[name].matrix.copy()
                                      for name in sampled}
                    # Each sample's own local values: a channel the bake only re-expresses keeps them exactly.
                    locals_at[frame] = {name: {path: tuple(getattr(armature.pose.bones[name], path))
                                               for path in _TRANSFORMS}
                                        for name in sampled + ([root] if root else [])}
                keys = rig_pose_write.Keys(armature, keep_played=True)
                for frame, pose in samples.items():
                    frame_check()
                    hips_world = world @ pose[hips]
                    travel = hips_world.translation - hips_rest.translation
                    angle = _yaw(hips_world.to_3x3(), hips_rest.to_3x3(), forward) if yaw else 0.0
                    pivot = Vector((hips_rest.translation.x, hips_rest.translation.y, 0.0))
                    move = (Matrix.Translation(Vector((travel.x, travel.y, 0.0)) + pivot)
                            @ Matrix.Rotation(angle, 4, 'Z') @ Matrix.Translation(-pivot))
                    move_arm = to_arm @ move @ world
                    if mode == 'ROOT':
                        rest_root = armature.data.bones[root].matrix_local
                        desired = {root: move_arm @ rest_root}
                        desired.update({name: pose[name] for name in root_children})
                        rig_pose_write.write(armature, desired, frame, keys=keys, sampled=locals_at[frame])
                    else:
                        desired = {hips: move_arm.inverted() @ pose[hips]}
                        if hips_parent:   # The parent as it was on this frame, so the hips' local value is right.
                            desired[hips_parent.name] = pose[hips_parent.name]
                        rig_pose_write.write(armature, desired, frame, keyed={hips}, keys=keys,
                                             sampled=locals_at[frame])
                keys.flush()
                done.append(action.name)
    finally:
        if ad:
            ad.action = held[0]
            if held[0] is not None:   # Its slot as it was, an unassigned one too (assigning may pick one).
                ad.action_slot = held[1]
            try:   # The remembered slot name, which assigning the actions above rewrote.
                ad.last_slot_identifier = held[2]
            except (AttributeError, TypeError):
                pass
        keyed_snapshot.restore_after_rewrite(armature, keyed, played_before, lambda: set_time(scene, time))
    return {"actions": done, "root": root}
