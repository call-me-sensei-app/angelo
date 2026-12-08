# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A hand-built control rig that is not Rigify, for held-out motion suites (test_blender_motion_between_live).

A humanoid (qa_humanoid) whose deforming bones each copy a control bone of their own (Copy Transforms, as a game
studio's control rig is often built), the controls in the body's own hierarchy under a root control; each leg's
lower control solved by a two-bone IK to a foot control (no pole: the knees carry a little rest bend, which sets the
plane, and a knee-plane control at the hip, carrying the leg's chain, turns it: Blender's IK ignores turns of its own
chain bones), the foot following that control's turn; an IK/FK switch, a custom
property ``ik_fk`` on a properties bone (0 IK, 1 FK), drives both constraints' influences, as Rigify's does. Every
control is drawn as a shape (one shared widget), as an animator-facing rig's controls are.
Nothing here is Rigify's: other names, other mechanism, other switch bone.
"""

import bpy
from mathutils import Vector

from qa_humanoid import humanoid

ROLES = ("Hips", "Spine", "Chest", "Neck", "Head") + tuple(
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes"))
SWITCH = 'pose.bones["props"]["ik_fk"]'


def _drive(owner, prop, rig, expression):
    driver = owner.driver_add(prop).driver
    variable = driver.variables.new()
    variable.name, variable.type, variable.targets[0].id = "v", 'SINGLE_PROP', rig
    variable.targets[0].data_path = SWITCH
    driver.type, driver.expression = 'SCRIPTED', expression


def custom_ik_rig(prefix, height=1.75):
    """The rig (an armature object in the current scene), standing at the origin, its switch set to IK."""
    names = {role: "%s_%s" % (prefix, role) for role in ROLES + ("Root",)}
    rig = humanoid(prefix, names, height, 40, clavicles=True, root=True)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    eb = rig.data.edit_bones
    for side in ("Left", "Right"):   # A little rest bend at each knee (forward), so a pole-less IK has a plane.
        knee = eb[names[side + "LowerLeg"]]
        knee.head += Vector((0.0, -0.02, 0.0))
        eb[names[side + "UpperLeg"]].tail = knee.head
    root = eb.new("ctl_root")
    root.head, root.tail, root.use_deform = (0, 0, 0), (0, 0.4, 0), False
    for role in ("Hips", "Spine", "Chest", "Neck", "Head") + tuple(
            side + part for side in ("Left", "Right")
            for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")):
        source = eb[names[role]]
        ctl = eb.new("ctl_" + role)
        ctl.head, ctl.tail, ctl.roll, ctl.use_deform = source.head, source.tail, source.roll, False
    for role in ROLES:
        parent = eb[names[role]].parent
        name = next((r for r in ROLES if names[r] == (parent.name if parent else None)), None)
        eb["ctl_" + role].parent = eb["ctl_" + name] if name else root
    for side in ("Left", "Right"):   # The knee's plane: a control at the hip carrying the leg's chain, pointing down
        hip, knee = eb["ctl_" + side + "UpperLeg"].head.copy(), eb["ctl_" + side + "LowerLeg"].head.copy()
        plane = eb.new("ctl_knee_plane_" + side)   # the leg (IK ignores turns of its own chain bones).
        plane.head, plane.tail, plane.use_deform = hip, hip + (knee - hip).normalized() * 0.15, False
        plane.parent = eb["ctl_Hips"]
        eb["ctl_" + side + "UpperLeg"].parent = plane
    for side in ("Left", "Right"):
        ankle = eb[names[side + "Foot"]].head.copy()
        ik = eb.new("ctl_foot_ik_" + side)
        ik.head, ik.tail, ik.use_deform, ik.parent = ankle, ankle + Vector((0, -0.15, 0)), False, root
    props = eb.new("props")
    props.head, props.tail, props.use_deform, props.parent = (0, 0.5, 0), (0, 0.6, 0), False, root
    bpy.ops.object.mode_set(mode='OBJECT')
    shape = bpy.data.meshes.new("ctl_widget")   # A control is drawn as a shape, as every animator-facing rig's is.
    shape.from_pydata([(-0.05, 0.0, 0.0), (0.05, 0.0, 0.0), (0.0, 0.0, 0.05)], [], [(0, 1, 2)])
    widget = bpy.data.objects.new("ctl_widget", shape)
    for pb in rig.pose.bones:
        if pb.name.startswith("ctl_") or pb.name == "props":
            pb.custom_shape = widget
    rig.pose.bones["props"]["ik_fk"] = 0.0
    for role in ROLES:
        follow = rig.pose.bones[names[role]].constraints.new('COPY_TRANSFORMS')
        follow.target, follow.subtarget = rig, "ctl_" + role
    follow = rig.pose.bones[names["Root"]].constraints.new('COPY_TRANSFORMS')   # The deforming root too: it travels
    follow.target, follow.subtarget = rig, "ctl_root"                         # with the root control.
    for side in ("Left", "Right"):
        solve = rig.pose.bones["ctl_" + side + "LowerLeg"].constraints.new('IK')
        solve.target, solve.subtarget, solve.chain_count = rig, "ctl_foot_ik_" + side, 2
        _drive(solve, "influence", rig, "1 - v")
        turn = rig.pose.bones["ctl_" + side + "Foot"].constraints.new('COPY_ROTATION')
        turn.target, turn.subtarget = rig, "ctl_foot_ik_" + side
        _drive(turn, "influence", rig, "1 - v")
    return rig
