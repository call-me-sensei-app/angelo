# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Procedural humanoid armatures, a walk and a planted walk for the rigging suites (test_blender_retarget,
test_blender_ik_controls).

A standing humanoid (feet on the floor, facing -Y) with names, height, arm drop (T or A pose), clavicles, a root and
optional non-deforming controls chosen by the caller, so suites pair rigs that differ the way real rigs do.
"""

import math

import bpy
from mathutils import Euler, Matrix, Vector

FRAMES = range(1, 41)


def humanoid(name, names, height, arm_drop_degrees, clavicles, root, arm_scale=1.0, controls=False, full=False):
    """A standing humanoid (feet on the floor, facing -Y) as an armature; ``names`` maps role -> bone name. ``full``
    gives it every role the layout mapper pairs (skeleton_profiles.ROLES: an upper chest, eyes, a jaw, and each hand's
    thumb and four fingers of three joints) instead of three two-joint digits."""
    s = height / 1.8
    arm = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, arm)
    bpy.context.scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    bpy.ops.object.mode_set(mode='EDIT')
    eb = arm.edit_bones

    def bone(role, head, tail, parent=None, deform=True):
        b = eb.new(names.get(role, role))
        b.head, b.tail = Vector(head) * s, Vector(tail) * s
        b.parent = eb[names.get(parent, parent)] if parent else None
        b.use_connect = False
        b.use_deform = deform
        return b
    if root:
        bone("Root", (0, 0, 0), (0, 0.3, 0))
    bone("Hips", (0, 0, 1.0), (0, 0, 1.15), "Root" if root else None)
    bone("Spine", (0, 0, 1.15), (0, 0, 1.3), "Hips")
    if full:
        bone("Chest", (0, 0, 1.3), (0, 0, 1.38), "Spine")
        bone("UpperChest", (0, 0, 1.38), (0, 0, 1.45), "Chest")
    else:
        bone("Chest", (0, 0, 1.3), (0, 0, 1.45), "Spine")
    top_spine = "UpperChest" if full else "Chest"
    bone("Neck", (0, 0, 1.45), (0, 0, 1.55), top_spine)
    bone("Head", (0, 0, 1.55), (0, 0, 1.78), "Neck")
    if full:   # Two mirrored leaf bones ahead of and above the head's base, and a jaw forward and down from it.
        for side, x in (("Left", 1), ("Right", -1)):
            bone(side + "Eye", (x * 0.03, -0.08, 1.68), (x * 0.03, -0.11, 1.68), "Head")
        bone("Jaw", (0, -0.02, 1.6), (0, -0.1, 1.56), "Head")
    drop = math.radians(arm_drop_degrees)
    for side, x in (("Left", 1), ("Right", -1)):
        shoulder = (x * 0.18, 0, 1.42)
        if clavicles:
            bone(side + "Shoulder", (x * 0.03, 0, 1.42), shoulder, top_spine)
        top = side + "Shoulder" if clavicles else top_spine
        reach = 0.28 * arm_scale
        d = Vector((x * math.cos(drop), 0, -math.sin(drop)))
        elbow = Vector(shoulder) + d * reach
        wrist = elbow + d * reach
        hand_end = wrist + d * 0.08
        bone(side + "UpperArm", shoulder, elbow, top)
        bone(side + "LowerArm", elbow, wrist, side + "UpperArm")
        bone(side + "Hand", wrist, hand_end, side + "LowerArm")
        if full:
            _fingers(bone, side, wrist, hand_end, d)
        else:
            for k, offset in enumerate((-0.02, 0.0, 0.02)):   # Three digits, so the hand is found by its digits.
                base = hand_end + Vector((0, offset, 0))
                bone("%sDigit%d1" % (side, k), base, base + d * 0.04, side + "Hand")
                bone("%sDigit%d2" % (side, k), base + d * 0.04, base + d * 0.07, "%sDigit%d1" % (side, k))
        hip = (x * 0.1, 0, 1.0)
        bone(side + "UpperLeg", hip, (x * 0.1, 0, 0.55), "Hips")
        bone(side + "LowerLeg", (x * 0.1, 0, 0.55), (x * 0.1, 0, 0.1), side + "UpperLeg")
        bone(side + "Foot", (x * 0.1, 0, 0.1), (x * 0.1, -0.12, 0.02), side + "LowerLeg")
        bone(side + "Toes", (x * 0.1, -0.12, 0.02), (x * 0.1, -0.2, 0.0), side + "Foot")
        if controls:
            bone(side + "FootIK", (x * 0.1, 0.05, 0.0), (x * 0.1, 0.25, 0.0), "Root" if root else None, deform=False)
    bpy.ops.object.mode_set(mode='OBJECT')
    if controls:
        for side in ("Left", "Right"):
            ik = obj.pose.bones[names.get(side + "LowerLeg", side + "LowerLeg")].constraints.new('IK')
            ik.target, ik.subtarget, ik.chain_count = obj, names.get(side + "FootIK", side + "FootIK"), 2
    return obj


def _fingers(bone, side, wrist, hand_end, along):
    """A thumb and four fingers of three joints on ``side``'s hand (hand_fixtures.hand_bones's layout): the fingers
    side by side across the palm, the index in front (-Y) and the little finger behind, curling toward the palm; the
    thumb low on the palm on the index side, angled forward and away."""
    palm = Vector((0, 0, -1))
    palm = (palm - along * palm.dot(along)).normalized()   # Out of the palm, square to the hand.
    across = along.cross(palm).normalized()
    if across.y < 0:
        across = -across   # Index to little finger: the thumb is in front.
    for k, finger in enumerate(("Index", "Middle", "Ring", "Little")):
        point, direction, parent = hand_end + across * (k - 1) * 0.018, along.copy(), side + "Hand"
        for j, (joint, length) in enumerate((("Proximal", 0.025), ("Intermediate", 0.015), ("Distal", 0.01))):
            direction = (direction + palm * 0.05 * (j + 1)).normalized()
            role = side + finger + joint
            bone(role, point, point + direction * length, parent)
            point, parent = point + direction * length, role
    point, parent = wrist + along * 0.016 - across * 0.0216, side + "Hand"
    direction = (along * 0.55 - across * 0.6 + palm * 0.45).normalized()
    for joint, length in (("Metacarpal", 0.03), ("Proximal", 0.022), ("Distal", 0.018)):
        role = side + "Thumb" + joint
        bone(role, point, point + direction * length, parent)
        point, parent = point + direction * length, role


def walk(obj, names):
    """A procedural walk: hips forward and bobbing, legs and arms swinging, as one action."""
    action = bpy.data.actions.new(obj.name + "Walk")
    obj.animation_data_create().action = action
    pb = obj.pose.bones
    for f in FRAMES:
        t = 2 * math.pi * (f - 1) / 20
        hips = pb[names["Hips"]]
        hips.location = (0, 0.04 * math.sin(2 * t), -0.6 * (f - 1) / 20)   # bone axes: Y up along the bone
        hips.keyframe_insert("location", frame=f)
        for side, sign in (("Left", 1), ("Right", -1)):
            for role, angle in ((side + "UpperLeg", 0.45 * sign * math.sin(t)),
                                (side + "LowerLeg", 0.35 * max(0.0, -sign * math.sin(t))),
                                (side + "UpperArm", 0.4 * -sign * math.sin(t)),
                                (side + "LowerArm", 0.25)):
                bone = pb[names[role]]
                bone.rotation_mode = 'XYZ'
                bone.rotation_euler = Euler((angle, 0, 0))
                bone.keyframe_insert("rotation_euler", frame=f)
    return action


def world_dir(obj, bone_name):
    pb = obj.pose.bones[bone_name]
    head, tail = obj.matrix_world @ pb.head, obj.matrix_world @ pb.tail
    return (tail - head).normalized(), head, tail


def angle(a, b):
    return math.degrees(a.angle(b)) if a.length and b.length else 180.0


def planted_walk(obj, names, height, travel_turn=None):
    """Hips travel at a steady speed; each foot's IK effector stands still on the floor for half a step and swings
    forward, lifted, for the other half: feet that really are planted. Relative to the hips a planted foot runs from
    half a stride ahead to under them, inside the lowered leg's reach. ``travel_turn`` (degrees): the travel is the
    armature object's instead (keyed in Object Mode, turning that far over the walk) and each stance foot is held at
    one place in the world through it."""
    bpy.ops.angelo.add_ik_controls(armature=obj.name)
    action = bpy.data.actions.new(obj.name + "PlantedWalk")
    obj.animation_data_create().action = action
    s, stride = height / 1.8, 0.6 * height / 1.8
    hips = obj.pose.bones[names["Hips"]]
    effectors = {side: next(b.name for b in obj.data.bones if b.get("angelo_ik_kind") == "effector"
                            and b.get("angelo_ik_for") == names[side + "Foot"]) for side in ("Left", "Right")}

    def forward(f):
        return stride * (f - 1) / 20

    def placed(f):   # The object's world transform at ``f`` when it carries the travel.
        u = (f - FRAMES[0]) / max(FRAMES[-1] - FRAMES[0], 1)
        return Matrix.Translation((0.0, -forward(f), 0.0)) @ Matrix.Rotation(math.radians(travel_turn * u), 4, 'Z')
    for f in FRAMES:
        if travel_turn is not None:
            obj.matrix_world = placed(f)
            obj.keyframe_insert("location", frame=f)
            obj.keyframe_insert("rotation_euler", frame=f)
        moved = forward(f) if travel_turn is None else 0.0
        # The hips sit 10% of the height lower than at rest, so a straight leg can reach every planted place.
        hips.location = obj.data.bones[names["Hips"]].matrix_local.inverted().to_3x3() @ Vector(
            (0, -moved, -0.1 * s))
        hips.keyframe_insert("location", frame=f)
        for side, phase in (("Left", 0), ("Right", 10)):
            t = (f - 1 + phase) % 20
            step = (f - 1 + phase) // 20
            bone = obj.data.bones[effectors[side]]
            if t < 10:   # Stance: still on the floor.
                offset, lift = stride * step + stride * 0.5 - (stride * phase / 20), 0.0
            else:        # Swing: forward and lifted.
                u = (t - 10) / 10
                offset, lift = stride * step + stride * (0.5 + u) - (stride * phase / 20), 0.1 * s * math.sin(math.pi * u)
            shift = Vector((0, -offset, lift))
            if travel_turn is not None:   # Relative to the hips, which don't move in the armature here.
                shift = Vector((0, -(offset - forward(f)), lift))
                if t < 10:   # Held in the world where the stance began.
                    start = f - t
                    world = placed(start) @ (bone.head_local + Vector((0, -(offset - forward(start)), 0.0)))
                    shift = (placed(f).inverted() @ world) - bone.head_local
            pb = obj.pose.bones[effectors[side]]
            pb.location = bone.matrix_local.inverted().to_3x3() @ shift
            pb.keyframe_insert("location", frame=f)
    return action
