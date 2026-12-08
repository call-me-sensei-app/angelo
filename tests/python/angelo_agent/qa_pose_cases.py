# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Pose Body cases the reviews raised, built the same way on any Angelo build (test_blender_body_pose_r1).

Each case builds its own rig in the current scene, poses it through the operator (the Euler case through the module,
which keys), and returns what a person sees: every listed bone's evaluated world matrix and its own channels. Only the
public operator and ``body_pose.pose_body``/``apply`` are used, so release R1's add-on runs the same cases.
"""

import math

import bpy
from mathutils import Matrix, Vector

from qa_humanoid import humanoid

HEIGHT = 1.8
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]


def head(rig, bone):
    bpy.context.view_layer.update()
    return rig.matrix_world @ rig.pose.bones[bone].head


BEFORE = {}   # bone -> its evaluated world matrix right before the last pose (``pose``), for ``seen``.
BEFORE_HEAD = [0.0, 0.0, 0.0]   # The Hips target of the last pose (``pose``), when it named one.


def _world(rig, pb):
    return [round(v, 5) for row in (rig.matrix_world @ pb.matrix)[:3] for v in row]


def seen(rig, bones):
    """What a person sees of ``bones``: the evaluated world matrix (and the one before the pose) and the bone's own
    channels."""
    bpy.context.view_layer.update()
    out = {}
    for name in bones:
        pb = rig.pose.bones[name]
        out[name] = {"world": _world(rig, pb), "world_before": BEFORE.get(name),
                     "location": [round(v, 5) for v in pb.location], "scale": [round(v, 5) for v in pb.scale],
                     "rotation_mode": pb.rotation_mode,
                     "rotation": [round(v, 5) for v in (pb.rotation_quaternion if pb.rotation_mode == 'QUATERNION'
                                                        else pb.rotation_axis_angle if pb.rotation_mode == 'AXIS_ANGLE'
                                                        else pb.rotation_euler)]}
    return out


def rig_named(label, root=False):
    names = {r: label + "_" + r for r in ROLES}
    return humanoid(label, names, HEIGHT, 0, clavicles=True, root=root), names


def bone_like(rig, name, like, parent=None, turn_x=0.0):
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    edit = rig.data.edit_bones
    source = edit[like]
    bone = edit.new(name)
    bone.head, bone.tail, bone.roll = source.head.copy(), source.tail.copy(), source.roll
    if turn_x:
        bone.matrix = source.matrix.copy() @ Matrix.Rotation(math.radians(turn_x), 4, 'X')
    bone.parent, bone.use_deform = (edit[parent] if parent else None), False
    bpy.ops.object.mode_set(mode='OBJECT')


def copy_from(rig, owner, control, owner_space='WORLD', target_space='WORLD', remove_shear=False):
    copy = rig.pose.bones[owner].constraints.new('COPY_TRANSFORMS')
    copy.target, copy.subtarget = rig, control
    copy.owner_space, copy.target_space, copy.remove_target_shear = owner_space, target_space, remove_shear


def pose(rig, targets, pin=False, limits=False, balance=False):
    keys = {"Hips": "hips", "Head": "head", "LeftHand": "left_hand", "RightHand": "right_hand",
            "LeftFoot": "left_foot", "RightFoot": "right_foot"}
    upper = {"Hips": 'HIPS', "Head": 'HEAD', "LeftHand": 'LEFT_HAND', "RightHand": 'RIGHT_HAND',
             "LeftFoot": 'LEFT_FOOT', "RightFoot": 'RIGHT_FOOT'}
    bpy.context.view_layer.update()
    BEFORE.clear()
    BEFORE.update({pb.name: _world(rig, pb) for pb in rig.pose.bones})
    BEFORE_HEAD[:] = list(targets.get("Hips", (0.0, 0.0, 0.0)))
    return bpy.ops.angelo.pose_body(armature=rig.name, targets={upper[r] for r in targets}, pin_feet=pin,
                                    limits=limits, balance=balance,
                                    **{keys[r]: tuple(v) for r, v in targets.items()})


def lift(rig, names):
    return {"Hips": head(rig, names["Hips"]) + Vector((0.0, 0.0, 0.01))}


def ik_limb(rig, end):
    from angelo_agent import ik_controls
    return next(limb for limb in ik_controls.limbs(rig) if limb["end"] == end)


def case_shear_uniform(label):   # Codex r9/r10: a hips-only move under a Root scaled (2, 1, 1), armature (1.25, 1, 1).
    rig, names = rig_named(label, root=True)
    rig.scale = (1.25, 1.0, 1.0)
    rig.pose.bones[names["Root"]].scale = (2.0, 1.0, 1.0)
    hips = rig.pose.bones[names["Hips"]]
    hips.rotation_mode, hips.rotation_euler = 'XYZ', (0.0, 0.0, math.radians(45.0))
    pose(rig, {"Hips": head(rig, names["Hips"])})
    return seen(rig, [names["Hips"], names["Spine"]])


def case_shear_turn(label):   # Codex r11: a 1 cm foot lift turns hips yawed 45 degrees about Y under that shear.
    rig, names = rig_named(label, root=True)
    rig.scale = (1.25, 1.0, 1.0)
    rig.pose.bones[names["Root"]].scale = (2.0, 1.0, 1.0)
    hips = rig.pose.bones[names["Hips"]]
    hips.rotation_mode, hips.rotation_euler = 'XYZ', (0.0, math.radians(45.0), 0.0)
    pose(rig, {"Hips": head(rig, names["Hips"]),
               "LeftFoot": head(rig, names["LeftFoot"]) + Vector((0.0, 0.0, 0.01))})
    return seen(rig, [names["Hips"], names["LeftFoot"]])


def case_control_scaled_parent(label):   # Codex r12: a pelvis control under a parent scaled (2, 1, 1), yawed 45.
    rig, names = rig_named(label)
    bone_like(rig, label + "_P", names["Hips"])
    bone_like(rig, label + "_C", names["Hips"], parent=label + "_P")
    copy_from(rig, names["Hips"], label + "_C")
    rig.pose.bones[label + "_P"].scale = (2.0, 1.0, 1.0)
    control = rig.pose.bones[label + "_C"]
    control.rotation_mode, control.rotation_euler = 'XYZ', (0.0, math.radians(45.0), 0.0)
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], label + "_C", label + "_P"])


def case_local_copy(label):   # Codex r14: a Local-space copy whose control's rest is turned 90 degrees about X.
    rig, names = rig_named(label)
    bone_like(rig, label + "_L", names["Hips"], turn_x=90.0)
    copy_from(rig, names["Hips"], label + "_L", 'LOCAL', 'LOCAL')
    rig.pose.bones[label + "_L"].location = (0.0, 0.01, 0.0)
    pose(rig, {"Hips": rig.matrix_world @ rig.data.bones[names["Hips"]].head_local})
    return seen(rig, [names["Hips"], label + "_L"])


def case_copy_scale_root(label):   # Codex r14: a Root a Copy Scale scales (2, 1, 1), a driven wrist, a lift.
    rig, names = rig_named(label, root=True)
    bone_like(rig, label + "_S", names["Root"])
    bone_like(rig, label + "_W", names["RightHand"])
    rig.pose.bones[label + "_S"].scale = (2.0, 1.0, 1.0)
    scale = rig.pose.bones[names["Root"]].constraints.new('COPY_SCALE')
    scale.target, scale.subtarget = rig, label + "_S"
    copy_from(rig, names["RightHand"], label + "_W")
    hips = rig.pose.bones[names["Hips"]]
    hips.rotation_mode, hips.rotation_euler = 'XYZ', (0.0, math.radians(45.0), 0.0)
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"]])


def case_remove_shear_and_mirror(label):   # Codex r15: Remove Target Shear under (1.04, 1, 1); a mirrored wrist.
    rig, names = rig_named(label)
    bone_like(rig, label + "_P", names["Hips"])
    bone_like(rig, label + "_C", names["Hips"], parent=label + "_P")
    bone_like(rig, label + "_W", names["RightHand"], parent=names["RightLowerArm"])
    copy_from(rig, names["Hips"], label + "_C", remove_shear=True)
    copy_from(rig, names["RightHand"], label + "_W")
    rig.pose.bones[label + "_P"].scale = (1.04, 1.0, 1.0)
    control = rig.pose.bones[label + "_C"]
    control.rotation_mode = 'QUATERNION'
    control.rotation_quaternion = Matrix.Rotation(math.radians(45.0), 3, 'Y').to_quaternion()
    rig.pose.bones[label + "_W"].scale = (-1.0, 1.0, 1.0)
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], names["RightHand"], label + "_W"])


def _chest_control(rig, names, control):
    bone_like(rig, control, names["Chest"], parent=names["Spine"])
    copy_from(rig, names["Chest"], control)


def _fk_scaled(rig, bone, value=1.2):
    from angelo_agent import ik_controls
    ik_controls.set_ik_fk(rig, 'FK')
    rig.pose.bones[bone].scale = (value, value, value)
    ik_controls.set_ik_fk(rig, 'IK', snap=False)   # Keep Pose off: the effectors stay where they were.


def case_planted_shin(label):   # Codex r15: a mixed rig, a 1.2 FK shin under IK, a plant.
    from angelo_agent import ik_controls
    rig, names = rig_named(label)
    _chest_control(rig, names, label + "_CH")
    ik_controls.add_ik_controls(rig)
    _fk_scaled(rig, names["LeftLowerLeg"])
    pose(rig, {"Hips": head(rig, names["Hips"])}, pin=True)
    return seen(rig, [ik_limb(rig, names["LeftFoot"])["effector"], names["LeftFoot"]])


def case_range_shoulder(label):   # Codex r16: a hand asked to its own shoulder with Range of Motion.
    from angelo_agent import ik_controls
    rig, names = rig_named(label)
    ik_controls.add_ik_controls(rig)
    pose(rig, {"RightHand": head(rig, names["RightUpperArm"])}, pin=True, limits=True, balance=True)
    return seen(rig, [ik_limb(rig, names["RightHand"])["effector"], names["RightHand"], names["RightLowerArm"]])


def case_untargeted_hand(label):   # Codex r16: a mixed rig, a 1.2 FK forearm under IK, a hips-only pose.
    from angelo_agent import ik_controls
    rig, names = rig_named(label)
    _chest_control(rig, names, label + "_CH")
    ik_controls.add_ik_controls(rig)
    _fk_scaled(rig, names["RightLowerArm"])
    pose(rig, {"Hips": head(rig, names["Hips"])})
    return seen(rig, [ik_limb(rig, names["RightHand"])["effector"], names["RightHand"]])


def case_euler_winding(label):   # Codex r16: an effector keyed at +181 degrees, a later keyed pose.
    from angelo_agent import body_pose, ik_controls
    rig, names = rig_named(label)
    ik_controls.add_ik_controls(rig)
    effector = ik_limb(rig, names["RightHand"])["effector"]
    pb = rig.pose.bones[effector]
    pb.rotation_mode, pb.rotation_euler = 'XYZ', (0.0, 0.0, math.radians(181.0))
    pb.keyframe_insert("rotation_euler", frame=1)
    bpy.context.scene.frame_set(1)
    BEFORE.clear()
    BEFORE.update({p.name: _world(rig, p) for p in rig.pose.bones})
    solved = body_pose.pose_body(rig, {"RightHand": tuple(head(rig, names["RightHand"]))}, False, limits=False,
                                 balance=False)
    body_pose.apply(rig, solved, frame=10)
    action = rig.animation_data.action
    curves = [c for layer in getattr(action, "layers", ()) for strip in layer.strips
              for bag in strip.channelbags for c in bag.fcurves] or list(getattr(action, "fcurves", ()))
    curve = next(c for c in curves if c.data_path == 'pose.bones["%s"].rotation_euler' % effector
                 and c.array_index == 2)
    out = seen(rig, [effector])
    out["keyed_z_degrees"] = round(math.degrees(curve.evaluate(10)), 3)
    return out


def case_inactive_fk(label):   # Codex r16: a Rigify-style switch at IK, the inactive FK forearm stretched 1.2.
    rig, names = rig_named(label)
    arm = [names[r] for r in ("RightUpperArm", "RightLowerArm", "RightHand")]
    bpy.context.view_layer.objects.active = rig
    fk, ik = [], []
    for prefix, out in ((label + "_FK_", fk), (label + "_IK_", ik)):
        parent = rig.data.bones[arm[0]].parent.name
        for name in arm:
            bone_like(rig, prefix + name, name, parent=parent)
            parent = prefix + name
            out.append(prefix + name)
    bpy.ops.object.mode_set(mode='EDIT')
    props = rig.data.edit_bones.new(label + "_PROPS")
    props.head, props.tail, props.use_deform = (0.0, 0.0, -3.0 * HEIGHT), (0.0, 0.1, -3.0 * HEIGHT), False
    bpy.ops.object.mode_set(mode='OBJECT')
    holder = rig.pose.bones[label + "_PROPS"]
    holder["IK_FK"] = 0.0
    holder.id_properties_ui("IK_FK").update(min=0.0, max=1.0)
    for deformed, mch, control in zip(arm, ik, fk):
        for subtarget, expression in ((mch, "1 - v"), (control, "v")):
            copy = rig.pose.bones[deformed].constraints.new('COPY_TRANSFORMS')
            copy.target, copy.subtarget = rig, subtarget
            driver = copy.driver_add("influence").driver
            driver.type, driver.expression = 'SCRIPTED', expression
            variable = driver.variables.new()
            variable.name, variable.type = "v", 'SINGLE_PROP'
            variable.targets[0].id = rig
            variable.targets[0].data_path = 'pose.bones["%s"]["IK_FK"]' % (label + "_PROPS")
    rig.pose.bones[fk[1]].scale = (1.2, 1.2, 1.2)
    bpy.context.view_layer.update()
    pose(rig, {"RightHand": head(rig, names["RightHand"])})
    return seen(rig, [names["RightHand"]] + fk)


def case_inherit_none(label):   # Codex r16: Inherit Scale None hips under a Root scaled (1.04, 1, 1), a lift.
    rig, names = rig_named(label, root=True)
    rig.data.bones[names["Hips"]].inherit_scale = 'NONE'
    rig.pose.bones[names["Root"]].scale = (1.04, 1.0, 1.0)
    hips = rig.pose.bones[names["Hips"]]
    hips.rotation_mode = 'QUATERNION'
    hips.rotation_quaternion = Matrix.Rotation(math.radians(45.0), 3, 'Y').to_quaternion()
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"]])


def case_local_parent_frames(label):   # Codex r16 SHOULD: a Local copy whose control's parent is scaled 2.
    rig, names = rig_named(label)
    bone_like(rig, label + "_P", names["Hips"])
    bone_like(rig, label + "_C", names["Hips"], parent=label + "_P")
    copy_from(rig, names["Hips"], label + "_C", 'LOCAL', 'LOCAL')
    rig.pose.bones[label + "_P"].scale = (2.0, 2.0, 2.0)
    aim = lift(rig, names)
    pose(rig, aim)
    out = seen(rig, [names["Hips"], label + "_C"])
    out["reach"] = round((head(rig, names["Hips"]) - aim["Hips"]).length, 6)
    return out


def _beside(rig, bones, prefix):
    """Non-deforming copies of ``bones`` (a chain, parents first) named ``prefix`` + bone, parented as a chain."""
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    edit = rig.data.edit_bones
    parent = edit[bones[0]].parent
    for name in bones:
        bone = edit.new(prefix + name)
        bone.head, bone.tail, bone.roll = edit[name].head.copy(), edit[name].tail.copy(), edit[name].roll
        bone.parent, bone.use_deform = parent, False
        parent = bone
    bpy.ops.object.mode_set(mode='OBJECT')
    return [prefix + name for name in bones]


def _switch(rig, constraint, expression):
    driver = constraint.driver_add("influence").driver
    driver.type, driver.expression = 'SCRIPTED', expression
    variable = driver.variables.new()
    variable.name, variable.type = "v", 'SINGLE_PROP'
    variable.targets[0].id, variable.targets[0].data_path = rig, 'pose.bones["PROPS"]["IK_FK"]'


def case_dormant_width(label):   # Codex r17 MUST: an inactive FK forearm's width (1.2, 1, 1), switched to FK.
    rig, names = rig_named(label)
    arm = [names[r] for r in ("RightUpperArm", "RightLowerArm", "RightHand")]
    fk, ik = _beside(rig, arm, label + "F_"), _beside(rig, arm, label + "M_")
    bpy.ops.object.mode_set(mode='EDIT')
    props = rig.data.edit_bones.new("PROPS")
    props.head, props.tail, props.use_deform = (0.0, 0.0, -3.0 * HEIGHT), (0.0, 0.1, -3.0 * HEIGHT), False
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones["PROPS"]["IK_FK"] = 0.0
    rig.pose.bones["PROPS"].id_properties_ui("IK_FK").update(min=0.0, max=1.0)
    anchor = bpy.data.objects.new(label + "_anchor", None)   # Its Child Of keeps each IK copy out of discovery.
    bpy.context.scene.collection.objects.link(anchor)
    for name in ik:
        rig.pose.bones[name].constraints.new('CHILD_OF').target = anchor
    for deformed, mch, control in zip(arm, ik, fk):
        for subtarget, expression in ((mch, "1 - v"), (control, "v")):
            follow = rig.pose.bones[deformed].constraints.new('COPY_TRANSFORMS')
            follow.target, follow.subtarget = rig, subtarget
            _switch(rig, follow, expression)
    rig.pose.bones[fk[1]].scale = (1.2, 1.0, 1.0)
    pose(rig, {"RightHand": head(rig, names["RightHand"])})
    out = seen(rig, arm)
    out["switch"] = rig.pose.bones["PROPS"]["IK_FK"]
    return out


def case_blocked_hips_lift(label):   # Codex r17 MUST: hips held by a world Copy Location; an untargeted IK hand.
    from angelo_agent import ik_controls
    rig, names = rig_named(label)
    ik_controls.add_ik_controls(rig)
    effector = ik_limb(rig, names["RightHand"])["effector"]
    rig.pose.bones[effector].location += Vector((0.0, -0.05, 0.1)) * HEIGHT   # The elbow bent: room to move.
    bpy.context.view_layer.update()
    hold = bpy.data.objects.new(label + "_hold", None)
    bpy.context.scene.collection.objects.link(hold)
    hold.location = head(rig, names["Hips"])
    rig.pose.bones[names["Hips"]].constraints.new('COPY_LOCATION').target = hold
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], names["RightHand"], effector])


def case_copy_scale_root_roll(label):   # Codex r17 MUST: a Root a Copy Scale sizes (1.04, 1, 1); hips rolled 45.
    rig, names = rig_named(label, root=True)
    bone_like(rig, label + "_S", names["Root"])
    rig.pose.bones[label + "_S"].scale = (1.04, 1.0, 1.0)
    copy = rig.pose.bones[names["Root"]].constraints.new('COPY_SCALE')
    copy.target, copy.subtarget = rig, label + "_S"
    hips = rig.pose.bones[names["Hips"]]
    hips.rotation_mode = 'QUATERNION'
    hips.rotation_quaternion = Matrix.Rotation(math.radians(45.0), 3, 'Y').to_quaternion()
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], names["Root"]])


def case_unpinned_feet_follow(label):   # Codex r20 MUST: hips lowered 5 cm on an IK rig, feet neither planted nor asked.
    from angelo_agent import ik_controls
    rig, names = rig_named(label, root=True)
    ik_controls.add_ik_controls(rig)
    pose(rig, {"Hips": head(rig, names["Hips"]) - Vector((0.0, 0.0, 0.05))})
    feet = [names["LeftFoot"], names["RightFoot"]]
    return seen(rig, feet + [ik_limb(rig, foot)["effector"] for foot in feet])


def case_copy_scale_spine_chest(label):   # Codex r20 MUST: a Copy Scale (1.04, 1, 1) on the Spine; Chest rolled 45.
    rig, names = rig_named(label)
    size = bpy.data.objects.new(label + "_size", None)
    bpy.context.scene.collection.objects.link(size)
    size.scale = (1.04, 1.0, 1.0)
    rig.pose.bones[names["Spine"]].constraints.new('COPY_SCALE').target = size
    chest = rig.pose.bones[names["Chest"]]
    chest.rotation_mode = 'QUATERNION'
    chest.rotation_quaternion = Matrix.Rotation(math.radians(45.0), 3, 'Y').to_quaternion()
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], names["Spine"], names["Chest"]])


def case_torso_above_pelvis(label):   # Codex r20 MUST: a pelvis offset control under a torso control at the Spine.
    rig, names = rig_named(label)
    bone_like(rig, label + "_T", names["Spine"])
    bone_like(rig, label + "_O", names["Hips"], parent=label + "_T")
    copy_from(rig, names["Hips"], label + "_O")
    copy_from(rig, names["Spine"], label + "_T")
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], names["Spine"], label + "_T", label + "_O"])


def case_copy_scale_spine_bone(label):   # Codex r21 MUST: the Spine's Copy Scale from a helper bone of this rig.
    rig, names = rig_named(label)
    bone_like(rig, label + "_S", names["Spine"])
    rig.pose.bones[label + "_S"].scale = (1.04, 1.0, 1.0)
    copy = rig.pose.bones[names["Spine"]].constraints.new('COPY_SCALE')
    copy.target, copy.subtarget = rig, label + "_S"
    chest = rig.pose.bones[names["Chest"]]
    chest.rotation_mode = 'QUATERNION'
    chest.rotation_quaternion = Matrix.Rotation(math.radians(45.0), 3, 'Y').to_quaternion()
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], names["Spine"], names["Chest"]])


def case_root_world_rotation(label):   # Codex r21 MUST: a Root held to a world orientation yawed 30 degrees.
    rig, names = rig_named(label, root=True)
    hold = bpy.data.objects.new(label + "_yaw", None)
    bpy.context.scene.collection.objects.link(hold)
    hold.rotation_euler = (0.0, 0.0, math.radians(30.0))
    rig.pose.bones[names["Root"]].constraints.new('COPY_ROTATION').target = hold
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], names["Spine"], names["Chest"]])


def case_super_copy_torso(label):   # Codex r21 MUST: a deform Spine under an ORG (between it and the pelvis) that
    rig, names = rig_named(label)   # copies a torso control above a pelvis offset control; a chest control too.
    bone_like(rig, label + "_T", names["Spine"])
    bone_like(rig, label + "_O", names["Hips"], parent=label + "_T")
    bone_like(rig, label + "_G", names["Spine"], parent=names["Hips"])
    bone_like(rig, label + "_K", names["Chest"], parent=label + "_T")
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    rig.data.edit_bones[names["Spine"]].parent = rig.data.edit_bones[label + "_G"]
    bpy.ops.object.mode_set(mode='OBJECT')
    copy_from(rig, names["Hips"], label + "_O")
    copy_from(rig, label + "_G", label + "_T")
    copy_from(rig, names["Chest"], label + "_K")
    pose(rig, {"Head": head(rig, names["Head"]) + Vector((0.0, -0.08, -0.04)) * HEIGHT})
    return seen(rig, [names["Spine"], names["Chest"], label + "_T", label + "_K"])


def case_head_inherit_none(label):   # Codex r22 MUST: Hips scaled 1.25, the Head set to Inherit Scale None.
    rig, names = rig_named(label)
    rig.data.bones[names["Head"]].inherit_scale = 'NONE'
    rig.pose.bones[names["Hips"]].scale = (1.25, 1.25, 1.25)
    pose(rig, lift(rig, names))
    return seen(rig, [names["Hips"], names["Neck"], names["Head"]])


def case_ik_hand_on_prop(label):   # Codex r22 MUST: a head control (the driven writer) and an IK hand on a prop.
    from angelo_agent import ik_controls
    rig, names = rig_named(label)
    bone_like(rig, label + "_HC", names["Head"], parent=names["Neck"])
    copy_from(rig, names["Head"], label + "_HC")
    ik_controls.add_ik_controls(rig)
    effector = ik_limb(rig, names["RightHand"])["effector"]
    rig.pose.bones[effector].location += Vector((0.0, -0.05, 0.1)) * HEIGHT   # The bent arm's hand on a prop.
    pose(rig, lift(rig, names))
    return seen(rig, [names["RightHand"], effector])


def case_local_copy_torso_turn(label):   # Codex r22 MUST: a Local-to-Local pelvis offset under a torso that turns.
    rig, names = rig_named(label)
    bone_like(rig, label + "_T", names["Spine"])
    bone_like(rig, label + "_O", names["Hips"], parent=label + "_T")
    copy_from(rig, names["Spine"], label + "_T")
    copy_from(rig, names["Hips"], label + "_O", 'LOCAL', 'LOCAL')
    start = head(rig, names["Head"])
    aim = start + Vector((0.0, -0.08, -0.04)) * HEIGHT
    torso = rig.pose.bones[label + "_T"].matrix.to_quaternion()
    pose(rig, {"Hips": head(rig, names["Hips"]), "Head": aim})
    out = seen(rig, [names["Hips"], names["Spine"], label + "_T", label + "_O"])
    out["hips_off"] = round((head(rig, names["Hips"]) - Vector(BEFORE_HEAD)).length, 6)
    out["head_closer"] = round((start - aim).length - (head(rig, names["Head"]) - aim).length, 6)
    out["torso_degrees"] = round(math.degrees(torso.rotation_difference(
        rig.pose.bones[label + "_T"].matrix.to_quaternion()).angle), 4)
    return out


def case_aligned_forearm(label):   # Codex r24 MUST: an upper arm widened (1.25, 1, 1), its forearm Inherit Scale Aligned.
    rig, names = rig_named(label)
    rig.data.bones[names["RightLowerArm"]].inherit_scale = 'ALIGNED'
    rig.pose.bones[names["RightUpperArm"]].scale = (1.25, 1.0, 1.0)
    pose(rig, {"RightHand": head(rig, names["RightHand"]) + Vector((0.0, -0.1, 0.1)) * HEIGHT})
    return seen(rig, [names["RightUpperArm"], names["RightLowerArm"], names["RightHand"]])


def case_head_control_fix_shear(label):   # Codex r25 MUST: separate head control + Fix Shear forearm under widened arm.
    rig, names = rig_named(label)
    bone_like(rig, label + "_HC", names["Head"], parent=names["Neck"])
    copy_from(rig, names["Head"], label + "_HC")
    rig.data.bones[names["RightLowerArm"]].inherit_scale = 'FIX_SHEAR'
    rig.pose.bones[names["RightUpperArm"]].scale = (1.25, 1.0, 1.0)
    pose(rig, {"RightHand": head(rig, names["RightHand"]) + Vector((0.0, -0.1, 0.1)) * HEIGHT})
    return seen(rig, [names["RightUpperArm"], names["RightLowerArm"], names["RightHand"], names["Head"],
                      label + "_HC"])


def case_unrelated_head_inherit_none(label):   # Codex r25 MUST: unrelated Head Inherit Scale None under unit Neck;
    rig, names = rig_named(label)              # stretched right upper arm holds the already-on-target wrist.
    rig.data.bones[names["Head"]].inherit_scale = 'NONE'
    rig.pose.bones[names["RightUpperArm"]].scale = (1.0, 1.25, 1.0)
    aim = head(rig, names["RightHand"])
    pose(rig, {"RightHand": aim})
    out = seen(rig, [names["Head"], names["RightUpperArm"], names["RightLowerArm"], names["RightHand"]])
    out["reach"] = round((head(rig, names["RightHand"]) - aim).length, 6)
    return out


def case_elbow_helper_no_inherit_rot(label):   # Codex r25 NIT: unmapped elbow helper with Inherit Rotation off whose
    rig, names = rig_named(label)              # parent turns during the wrist reach.
    bone_like(rig, label + "_EH", names["RightLowerArm"], parent=names["RightUpperArm"])
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    forearm = rig.data.edit_bones[names["RightLowerArm"]]
    forearm.use_connect = False
    forearm.parent = rig.data.edit_bones[label + "_EH"]
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.data.bones[label + "_EH"].use_inherit_rotation = False
    rig.pose.bones[names["RightUpperArm"]].scale = (1.25, 1.0, 1.0)
    pose(rig, {"RightHand": head(rig, names["RightHand"]) + Vector((0.0, -0.1, 0.1)) * HEIGHT})
    return seen(rig, [names["RightUpperArm"], label + "_EH", names["RightLowerArm"], names["RightHand"]])


def case_unrelated_scaled_neck(label):   # Codex r26 MUST 1: unrelated Neck scaled (1.25, 1, 1) with Head Inherit
    rig, names = rig_named(label)        # Scale None; stretched right upper arm still holds the wrist on target.
    rig.data.bones[names["Head"]].inherit_scale = 'NONE'
    rig.pose.bones[names["Neck"]].scale = (1.25, 1.0, 1.0)
    rig.pose.bones[names["RightUpperArm"]].scale = (1.0, 1.25, 1.0)
    aim = head(rig, names["RightHand"])
    done = pose(rig, {"RightHand": aim})
    out = seen(rig, [names["Neck"], names["Head"], names["RightUpperArm"], names["RightLowerArm"], names["RightHand"]])
    out["done"] = sorted(done)
    out["reach"] = round((head(rig, names["RightHand"]) - aim).length, 6)
    return out


def case_unrelated_scaled_neck_reach(label):   # Codex r26 MUST 1 + NIT 1: nonzero reach on a stretched arm while an
    rig, names = rig_named(label)              # independent Neck (1.25, 1, 1) / Head (Inherit None, yawed 30 deg)
    rig.data.bones[names["Head"]].inherit_scale = 'NONE'   # keeps its own local channels intact.
    rig.pose.bones[names["Neck"]].scale = (1.25, 1.0, 1.0)
    head_pb = rig.pose.bones[names["Head"]]
    head_pb.rotation_mode = 'QUATERNION'
    head_pb.rotation_quaternion = Matrix.Rotation(math.radians(30.0), 3, 'Y').to_quaternion()
    rig.pose.bones[names["RightUpperArm"]].scale = (1.25, 1.25, 1.25)
    start = head(rig, names["RightHand"])
    aim = start + Vector((0.0, -0.1, 0.1)) * HEIGHT
    done = pose(rig, {"RightHand": aim})
    out = seen(rig, [names["Neck"], names["Head"], names["RightUpperArm"], names["RightLowerArm"], names["RightHand"]])
    out["done"] = sorted(done)
    out["moved"] = round((head(rig, names["RightHand"]) - start).length, 6)
    out["reach"] = round((head(rig, names["RightHand"]) - aim).length, 6)
    return out


def case_head_control_fix_shear_small(label):   # Codex r26 MUST 2: upper-arm width 1.04 misses by ~1.5 mm (< solve
    rig, names = rig_named(label)               # tolerance) while R1 reaches; per-goal R1 floor catches it.
    bone_like(rig, label + "_HC", names["Head"], parent=names["Neck"])
    copy_from(rig, names["Head"], label + "_HC")
    rig.data.bones[names["RightLowerArm"]].inherit_scale = 'FIX_SHEAR'
    rig.pose.bones[names["RightUpperArm"]].scale = (1.04, 1.0, 1.0)
    aim = head(rig, names["RightHand"]) + Vector((0.0, -0.1, 0.1)) * HEIGHT
    pose(rig, {"RightHand": aim})
    out = seen(rig, [names["RightUpperArm"], names["RightLowerArm"], names["RightHand"], names["Head"], label + "_HC"])
    out["reach"] = round((head(rig, names["RightHand"]) - aim).length, 6)
    return out


def case_fix_shear_multigoal_floor(label):   # Codex r26 MUST 2: larger miss on an anchored LeftHand cannot hide a
    rig, names = rig_named(label)            # RightHand regression under worst-miss comparison.
    bone_like(rig, label + "_HC", names["Head"], parent=names["Neck"])
    copy_from(rig, names["Head"], label + "_HC")
    rig.data.bones[names["RightLowerArm"]].inherit_scale = 'FIX_SHEAR'
    rig.pose.bones[names["RightUpperArm"]].scale = (1.25, 1.0, 1.0)
    hold = bpy.data.objects.new(label + "_hold", None)
    bpy.context.scene.collection.objects.link(hold)
    left_start = head(rig, names["LeftHand"])
    hold.location = left_start
    rig.pose.bones[names["LeftHand"]].constraints.new('COPY_LOCATION').target = hold
    aim_r = head(rig, names["RightHand"]) + Vector((0.0, -0.1, 0.1)) * HEIGHT
    aim_l = left_start + Vector((0.0, -0.1, 0.0)) * HEIGHT
    pose(rig, {"RightHand": aim_r, "LeftHand": aim_l})
    out = seen(rig, [names["RightUpperArm"], names["RightLowerArm"], names["RightHand"], names["LeftHand"]])
    out["right_reach"] = round((head(rig, names["RightHand"]) - aim_r).length, 6)
    return out


def case_fix_shear_stretched_other_arm(label):   # Codex r26 MUST 3: winning R1 on RightHand preserves stretch on the
    rig, names = rig_named(label)                # untargeted left arm (14 cm span kept).
    bone_like(rig, label + "_HC", names["Head"], parent=names["Neck"])
    copy_from(rig, names["Head"], label + "_HC")
    rig.data.bones[names["RightLowerArm"]].inherit_scale = 'FIX_SHEAR'
    rig.pose.bones[names["RightUpperArm"]].scale = (1.25, 1.0, 1.0)
    rig.data.bones[names["LeftLowerArm"]].inherit_scale = 'FULL'
    rig.pose.bones[names["LeftUpperArm"]].scale = (1.0, 1.25, 1.0)
    bpy.context.view_layer.update()
    span_before = (head(rig, names["LeftHand"]) - head(rig, names["LeftUpperArm"])).length
    aim = head(rig, names["RightHand"]) + Vector((0.0, -0.1, 0.1)) * HEIGHT
    done = pose(rig, {"RightHand": aim})
    out = seen(rig, [names["RightUpperArm"], names["RightLowerArm"], names["RightHand"],
                     names["LeftUpperArm"], names["LeftLowerArm"], names["LeftHand"], names["Head"], label + "_HC"])
    out["done"] = sorted(done)
    out["right_reach"] = round((head(rig, names["RightHand"]) - aim).length, 6)
    out["left_span_before"] = round(span_before, 6)
    out["left_span_after"] = round((head(rig, names["LeftHand"]) - head(rig, names["LeftUpperArm"])).length, 6)
    return out


def case_untargeted_ik_leg_fk_wrist(label):   # Codex r27 MUST 1: untargeted bent IK leg must not trigger R1 on FK
    from angelo_agent import ik_controls      # right wrist stretched (1, 1.25, 1) with Plant Feet off.
    rig, names = rig_named(label)
    ik_controls.add_ik_controls(rig)
    ik_controls.set_ik_fk(rig, 'FK', ends=[names["LeftHand"], names["RightHand"]], snap=True)
    leg = ik_limb(rig, names["LeftFoot"])
    rig.pose.bones[leg["effector"]].location += Vector((0.0, -0.1, 0.15)) * HEIGHT
    rig.pose.bones[names["RightUpperArm"]].scale = (1.0, 1.25, 1.0)
    bpy.context.view_layer.update()
    aim = head(rig, names["RightHand"])
    leg_before = head(rig, names["LeftFoot"])
    done = pose(rig, {"RightHand": aim}, pin=False)
    out = seen(rig, [names["RightUpperArm"], names["RightLowerArm"], names["RightHand"],
                     names["LeftUpperLeg"], names["LeftLowerLeg"], names["LeftFoot"], leg["effector"]])
    out["done"] = sorted(done)
    out["reach"] = round((head(rig, names["RightHand"]) - aim).length, 6)
    out["leg_drift"] = round((head(rig, names["LeftFoot"]) - leg_before).length, 6)
    return out


def case_untargeted_ik_leg_fk_wrist_reach(label):   # Codex r27 MUST 1: nonzero reach on stretched FK wrist with
    from angelo_agent import ik_controls            # pinned bent IK legs (per-chain fallback).
    rig, names = rig_named(label)
    ik_controls.add_ik_controls(rig)
    ik_controls.set_ik_fk(rig, 'FK', ends=[names["LeftHand"], names["RightHand"]], snap=True)
    leg = ik_limb(rig, names["LeftFoot"])
    rig.pose.bones[leg["effector"]].location += Vector((0.0, -0.1, 0.15)) * HEIGHT
    rig.pose.bones[names["RightUpperArm"]].scale = (1.25, 1.25, 1.25)
    bpy.context.view_layer.update()
    start = head(rig, names["RightHand"])
    aim = start + Vector((0.0, -0.1, 0.1)) * HEIGHT
    leg_before = head(rig, names["LeftFoot"])
    done = pose(rig, {"RightHand": aim}, pin=True)
    out = seen(rig, [names["RightUpperArm"], names["RightLowerArm"], names["RightHand"],
                     names["LeftFoot"], leg["effector"]])
    out["done"] = sorted(done)
    out["moved"] = round((head(rig, names["RightHand"]) - start).length, 6)
    out["reach"] = round((head(rig, names["RightHand"]) - aim).length, 6)
    out["leg_drift"] = round((head(rig, names["LeftFoot"]) - leg_before).length, 6)
    return out


def case_fix_shear_small_euler_winding(label):   # Codex r27 MUST 2: winning sub-tolerance R1 retry preserves +2*pi
    from angelo_agent import body_pose           # XYZ Euler winding across frames while keeping R1's exact reach.
    rig, names = rig_named(label)
    bone_like(rig, label + "_HC", names["Head"], parent=names["Neck"])
    copy_from(rig, names["Head"], label + "_HC")
    rig.data.bones[names["RightLowerArm"]].inherit_scale = 'FIX_SHEAR'
    ua = rig.pose.bones[names["RightUpperArm"]]
    ua.scale = (1.04, 1.0, 1.0)
    ua.rotation_mode, ua.rotation_euler = 'XYZ', (math.tau, 0.0, 0.0)
    ua.keyframe_insert("rotation_euler", frame=1)
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    BEFORE.clear()
    BEFORE.update({p.name: _world(rig, p) for p in rig.pose.bones})
    aim = head(rig, names["RightHand"]) + Vector((0.0, -0.1, 0.1)) * HEIGHT
    solved = body_pose.pose_body(rig, {"RightHand": tuple(aim)}, False, limits=False, balance=False)
    body_pose.apply(rig, solved, frame=10)
    action = rig.animation_data.action
    curves = [c for layer in getattr(action, "layers", ()) for strip in layer.strips
              for bag in strip.channelbags for c in bag.fcurves] or list(getattr(action, "fcurves", ()))
    path = 'pose.bones["%s"].rotation_euler' % names["RightUpperArm"]
    cx = next(c for c in curves if c.data_path == path and c.array_index == 0)
    bpy.context.scene.frame_set(10)
    out = seen(rig, [names["RightUpperArm"], names["RightLowerArm"], names["RightHand"]])
    out["reach"] = round((head(rig, names["RightHand"]) - aim).length, 6)
    out["keyed_f1_x_deg"] = round(math.degrees(cx.evaluate(1)), 3)
    out["keyed_f5_x_deg"] = round(math.degrees(cx.evaluate(5)), 3)
    out["keyed_f10_x_deg"] = round(math.degrees(cx.evaluate(10)), 3)
    bpy.context.scene.frame_set(1)
    return out


def case_conflicting_shared_ancestor(label):   # Codex r27 SHOULD 1: two reaches conflicting over a scaled shared Chest
    rig, names = rig_named(label)              # (live misses RightHand; R1 regresses LeftHand); live pose is kept.
    bone_like(rig, label + "_HC", names["Head"], parent=names["Neck"])
    copy_from(rig, names["Head"], label + "_HC")
    rig.pose.bones[names["Chest"]].scale = (1.0, 1.0, 1.08)
    for role in ("RightUpperArm", "RightLowerArm"):
        rig.data.bones[names[role]].inherit_scale = 'FIX_SHEAR'
    lu = rig.pose.bones[names["LeftUpperArm"]]
    lu.rotation_mode, lu.rotation_euler = 'XYZ', (0.0, 0.0, math.radians(90.0))
    bpy.context.view_layer.update()
    ru_head, rh_head = head(rig, names["RightUpperArm"]), head(rig, names["RightHand"])
    aim_r = ru_head + (Matrix.Rotation(math.radians(-35.0), 3, 'Z') @ (rh_head - ru_head))
    aim_l = head(rig, names["LeftHand"])
    done = pose(rig, {"RightHand": aim_r, "LeftHand": aim_l})
    out = seen(rig, [names["Chest"], names["RightUpperArm"], names["RightHand"], names["LeftHand"]])
    out["done"] = sorted(done)
    out["right_reach"] = round((head(rig, names["RightHand"]) - aim_r).length, 6)
    out["left_reach"] = round((head(rig, names["LeftHand"]) - aim_l).length, 6)
    return out


CASES = {name[5:]: function for name, function in sorted(globals().items()) if name.startswith("case_")}
