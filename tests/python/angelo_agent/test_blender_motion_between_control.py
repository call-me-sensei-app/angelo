# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The In-between's control-rig checks through the rig's own solve (motion_between_control), and the takeover and
condition guards around them (2.2.0 ai-motion reviews r14 SHOULD, r1b MUST 1, 2, 3, 4), in a real background Blender.

A small control rig: a deforming bone ``DEF`` copies a control ``CTRL`` (Copy Transforms, as a Rigify deform bone
follows its control); ``CTRL`` hangs from a second control ``OTHER`` the fill never keys, and ``DEF2`` stands alone
(an IK limb's middle joint in the plan: judged by its place). The merged action keys ``CTRL`` through a 20-frame gap;
the planted motion is what the rig shows playing it.

* **Bone by bone within its own ends**: ``OTHER`` still: 0 off, passes. ``OTHER`` keyed to move 30 cm only inside
  the gap (the person's own animation of a control the motion doesn't drive, never measured): refused. ``OTHER``
  moving 30 cm from one end to the other (a heel roll the person keyed at both poses): the fill strays no further than
  at its farther end, passes; swung back to -25 cm in the middle (past where both ends have it): refused. A planted
  motion 5 cm off only in the middle: refused; 5 cm off at every frame, ends
  included: passes. One bone 5 cm off at its ends cannot buy tolerance for another 3 cm off only inside: refused. A
  limb's middle joint 3 cm off only inside (an elbow flipped to the other side of its limb) is refused by its place
  while its turn is not judged. Ends 6 cm off on two axes and the middle at the box's corner (8.5 cm) is refused by
  the distance bound; a 7/-7 mm offset in a sheared world is measured signed (13 mm); a bent limb moved whole by 2 mm
  inside the gap doesn't bend (each limb's plane in its own frame), its plane turned 2 degrees (8 mm, within the
  position bounds) is refused by its bend.
* **Switches** (coordinator ruling 12-04): a rig property a driver reads must hold one value through the gap, proven
  from its keys, when that driver sets something the body bones depend on in the mode held at the gap's start: a
  constant step at 11.25, equal Bezier keys whose free handles dip, Elastic keys, an FK-to-IK ramp and an object switch
  stepping at 5.5 are found; one held still is not. Held out: IK Stretch changing on a limb held in FK (its mechanism
  reached only through a blend at 0) changes freely; the same on a limb held in IK is found. Every animated input of
  a switch counts: an IK influence keyed directly stepping inside the gap and a slider bone's transform a driver reads
  moving are found; the same on a mechanism reached only through a blend at 0, or reading a control the fill writes,
  is free. A driver reading the scene and one running a Python expression are named.
* **Layers** (r4 MUST 1): a muted upper layer never seeds the bake or the switch scan; an empty active layer above
  hides nothing from the world bound.
* **Guards**: an NLA strip that is muted on a soloed track and keys a constraint's influence in its bound slot is a
  takeover; bound to a slot without that curve (the curve still in the action) it isn't. A linked duplicate keying
  ``data.pose_position`` to Rest inside the gap refuses Rest-Position playback; a live 30/1 to 60/2 change (one rate,
  another pair) is refused when the job's pair is recorded.
* **Linked data**: a linked action a job replaces is never written (no fake user), and the job's own action holds it,
  across a save and reopen still linked; a local one gets its fake user; a library override of it is copied as plain
  local data (``own_copy``). A keyed Child Of on the armature object itself is a takeover, named.

Run: blender --background --factory-startup --python test_blender_motion_between_control.py (ANGELO_QA_DIR).
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path
from types import SimpleNamespace

import bpy

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT / "scripts/addons_core"))
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-between-control-qa"))
OUT.mkdir(parents=True, exist_ok=True)
state = {"success": False, "checks": {}, "details": {}}
FIRST, LAST = 1, 21
CTRL = 'pose.bones["CTRL"].location'
OTHER = 'pose.bones["OTHER"].location'


def check(name, value, detail=None):
    state["checks"][name] = bool(value)
    if detail is not None:
        state["details"][name] = detail


class Plan:
    """What the checks read of a control rig's plan: ``DEF`` handled; a limb OTHER -> DEF2 -> CTRL, DEF2 its middle."""

    def __init__(self, rig):
        self.rig, self.world, self.height = rig, None, 2.0
        self.handles = {"Hips": "DEF"}
        self.roles = {"Hips": "DEF", "Upper": "OTHER", "Middle": "DEF2", "End": "CTRL"}
        self.swing_only, self.chains = set(), (("Upper", "Middle", "End"),)


def control_rig(name):
    data = bpy.data.armatures.new(name)
    rig = bpy.data.objects.new(name, data)
    bpy.context.scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    bones = {}
    for bone_name, head in (("OTHER", (0.0, 0.0, 0.5)), ("CTRL", (0.0, 0.0, 1.0)), ("DEF", (0.0, 0.0, 1.0)),
                            ("DEF2", (0.5, 0.0, 1.0))):
        bone = data.edit_bones.new(bone_name)
        bone.head, bone.tail = head, (head[0], head[1], head[2] + 0.2)
        bones[bone_name] = bone
    bones["CTRL"].parent = bones["OTHER"]
    bpy.ops.object.mode_set(mode='OBJECT')
    follow = rig.pose.bones["DEF"].constraints.new('COPY_TRANSFORMS')
    follow.target, follow.subtarget = rig, "CTRL"
    return rig


def key(rig, path, frame, value):
    owner = rig.path_resolve(path.rsplit(".", 1)[0])
    owner.location = value
    rig.keyframe_insert(path, frame=frame)


def merged_action(rig, other_middle, other_last=(0.0, 0.0, 0.0)):
    """The person's action as the merge leaves it: CTRL keyed 0 -> 1 m along X through the gap (the fill), OTHER keyed
    at both ends (and, with ``other_middle``, inside)."""
    rig.animation_data_clear()
    for frame in range(FIRST, LAST + 1):
        key(rig, CTRL, frame, ((frame - FIRST) / (LAST - FIRST), 0.0, 0.0))
    key(rig, OTHER, FIRST, (0.0, 0.0, 0.0))
    if other_middle is not None:
        key(rig, OTHER, (FIRST + LAST) // 2, other_middle)
    key(rig, OTHER, LAST, other_last)
    for point in rig.animation_data.action.layers[0].strips[0].channelbag(rig.animation_data.action_slot).fcurves:
        for k in point.keyframe_points:
            k.interpolation = 'LINEAR'
    return rig.animation_data.action


def played(rig, plan):
    """{frame: {bone: matrix}} the rig shows playing its own action (the planted motion of these cases)."""
    scene, out = bpy.context.scene, {}
    for frame in range(FIRST, LAST + 1):
        scene.frame_set(frame)
        bones = rig.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones
        out[frame] = {n: bones[n].matrix.copy() for n in ("DEF", "DEF2", "OTHER", "CTRL")}
    return out


def run(rig, plan, desired):
    from angelo_agent import motion_between_control
    work = SimpleNamespace(scene=bpy.context.scene)
    steps = motion_between_control.verify_steps(plan, rig, desired, FIRST, LAST, work)
    try:
        while True:
            next(steps)
    except StopIteration as done:
        return done.value


def moved(desired, offsets):
    """``desired`` with each bone moved by ``offsets[bone](frame)``: metres up, or an (x, y, z) offset."""
    from mathutils import Matrix

    def by(name, frame):
        v = offsets.get(name, lambda _f: 0.0)(frame)
        return Matrix.Translation(v if isinstance(v, tuple) else (0.0, 0.0, v))
    return {f: {n: by(n, f) @ m for n, m in bones.items()} for f, bones in desired.items()}


def merge_cases():
    rig = control_rig("Merge")
    plan = Plan(rig)
    merged_action(rig, None)
    desired = played(rig, plan)
    result = run(rig, plan, desired)
    check("still_other_control_passes", result["ok"] and max(result["inside"]) < 1e-6, result)
    merged_action(rig, (0.0, 0.3, 0.0))   # The person's own control moves inside the gap only: never baked.
    result = run(rig, plan, desired)
    check("other_control_moving_inside_only_is_refused", not result["ok"] and result["inside"][2] > 0.29, result)
    merged_action(rig, None, other_last=(0.0, 0.3, 0.0))   # Keyed differently at its two poses (a heel roll).
    result = run(rig, plan, desired)
    check("other_control_moving_end_to_end_passes", result["ok"] and abs(result["ends"][2] - 0.3) < 1e-3, result)
    merged_action(rig, (0.0, -0.25, 0.0), other_last=(0.0, 0.3, 0.0))   # Back past where both ends have it (r2 MUST 2).
    result = run(rig, plan, desired)
    check("swinging_back_past_both_ends_is_refused", not result["ok"] and result["worst"][2][3] > 1.0, result)
    merged_action(rig, None)
    middle = (FIRST + LAST) // 2
    result = run(rig, plan, moved(desired, {"DEF": lambda f: 0.05 if f == middle else 0.0}))
    check("off_only_inside_is_refused", not result["ok"] and result["worst"][0] == "DEF", result)
    result = run(rig, plan, moved(desired, {"DEF": lambda f: 0.05}))
    check("off_equally_at_every_frame_passes", result["ok"], result)
    result = run(rig, plan, moved(desired, {"DEF": lambda f: 0.05, "CTRL": lambda f: 0.03 if f == middle else 0.0}))
    check("one_bones_ends_buy_nothing_for_another", not result["ok"] and result["worst"][0] == "CTRL", result)
    result = run(rig, plan, moved(desired, {"DEF2": lambda f: 0.03 if f == middle else 0.0}))
    check("limb_middle_joint_judged_by_its_place", not result["ok"] and result["worst"][0] == "DEF2"
          and result["inside"][0] < 1e-6, result)
    # The limb bent (never at ``middle``, where CTRL's head reaches DEF2's and the limb is straight: no plane), its
    # middle joint 22 cm off its root-to-tip line: moved whole by 2 mm it doesn't bend; its planted plane turned 2
    # degrees about that line (8 mm at the joint, within both position bounds) is refused by the bend (r4 MUST 5).
    from mathutils import Matrix
    bent = FIRST + 5
    root, tip, joint = (desired[bent][n].translation for n in ("OTHER", "CTRL", "DEF2"))
    axis = (tip - root).normalized()
    turned = root + Matrix.Rotation(math.radians(2.0), 3, axis) @ (joint - root)
    whole = {n: (lambda f: (0.0, 0.002, 0.0) if f == bent else 0.0) for n in ("OTHER", "DEF2", "CTRL", "DEF")}
    result = run(rig, plan, moved(desired, whole))
    check("limb_moved_whole_doesnt_bend", result["ok"] and (joint - root).cross(axis).length > 0.2, result)
    result = run(rig, plan, moved(desired, {"DEF2": lambda f: tuple(turned - joint) if f == bent else 0.0}))
    check("limb_plane_turned_inside_is_refused_by_its_bend", not result["ok"] and result["worst"][0] == "DEF2"
          and result["worst"][2][-1] > 1.0 and max(result["worst"][2][1:5]) < 1.0, result)
    corner = {FIRST: (0.06, 0.0, 0.0), LAST: (0.0, 0.06, 0.0)}   # Ends 6 cm apart on two axes (r3 MUST 1).
    result = run(rig, plan, moved(desired, {"DEF": lambda f: corner.get(f, (0.06, 0.06, 0.0) if f == middle else
                                                                     (0.03, 0.03, 0.0))}))
    check("box_corner_beyond_the_end_distance_is_refused", not result["ok"] and result["worst"][2][1] > 1.0, result)
    from angelo_agent import motion_world
    from mathutils import Matrix
    sheared = Plan(rig)
    sheared.world = motion_world.static(Matrix(((1.0, -0.8, 0.0, 0.0), (0.0, 0.6, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0),
                                                (0.0, 0.0, 0.0, 1.0))), 1.0)
    result = run(rig, sheared, moved(desired, {"DEF": lambda f: (0.007, -0.007, 0.0) if f == middle else 0.0}))
    check("signed_residual_measured_in_a_sheared_world", not result["ok"] and result["worst"][2][4] > 1.0, result)


def keyed_switch(rig, path, keys, interpolation):
    """``path`` (a property of ``rig``) keyed at ``keys`` [(frame, value)] with ``interpolation``; its curve."""
    from angelo_agent import anim_channels
    bag = anim_channels.channelbag(rig, ensure=True)
    old = bag.fcurves.find(path)
    if old is not None:
        bag.fcurves.remove(old)
    curve = bag.fcurves.new(path)
    for frame, value in keys:
        point = curve.keyframe_points.insert(frame, value)
        point.interpolation = interpolation
    curve.update()
    return curve


def add_bone(rig, name, head):
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    bone = rig.data.edit_bones.new(name)
    bone.head, bone.tail = head, (head[0], head[1], head[2] + 0.2)
    bpy.ops.object.mode_set(mode='OBJECT')


def drive(owner, prop, rig, source, expression):
    """``owner.prop`` driven by the rig property ``source`` (a SINGLE_PROP variable ``v``)."""
    driver = owner.driver_add(prop).driver
    variable = driver.variables.new()
    variable.name, variable.type, variable.targets[0].id = "v", 'SINGLE_PROP', rig
    variable.targets[0].data_path = source
    driver.type, driver.expression = 'SCRIPTED', expression


def switch_cases():
    """Which switches must hold (coordinator ruling 12-04): any one a driver reads where it sets something the body
    bones depend on, in the mode held at the gap's start, proven held from its keys; others change freely."""
    from angelo_agent import motion_between_control as control
    from angelo_agent.motion_control_rig import _evaluate
    rig = control_rig("Switch")
    add_bone(rig, "MCH", (1.0, 0.0, 1.0))   # An IK mechanism: DEF follows it only through a blend.
    ad = rig.animation_data_create()   # An action and slot first: the switches are keyed into it.
    ad.action = bpy.data.actions.new("Switches")
    ad.action_slot = ad.action.slots.new('OBJECT', rig.name)
    ctrl = rig.pose.bones["CTRL"]
    ctrl["IK_FK"], ctrl["IK_Stretch"], rig["mode"] = 1.0, 1.0, 1.0   # FK, as Rigify's 1; a switch on the object.
    def_bone = rig.pose.bones["DEF"]
    drive(def_bone.constraints[0], "mute", rig, 'pose.bones["CTRL"]["IK_FK"]', "v < 0.5")
    drive(def_bone.constraints[0], "influence", rig, '["mode"]', "v")
    blend = def_bone.constraints.new('COPY_LOCATION')   # The IK branch, at 0 while the limb is FK.
    blend.target, blend.subtarget = rig, "MCH"
    drive(blend, "influence", rig, 'pose.bones["CTRL"]["IK_FK"]', "1 - v")
    stretch = rig.pose.bones["MCH"].constraints.new('LIMIT_SCALE')
    drive(stretch, "influence", rig, 'pose.bones["CTRL"]["IK_Stretch"]', "v")
    body = {"DEF", "DEF2", "OTHER", "CTRL"}
    ik_fk, ik_stretch = 'pose.bones["CTRL"]["IK_FK"]', 'pose.bones["CTRL"]["IK_Stretch"]'

    def change():
        return control.switch_change(rig, _evaluate(rig), body, FIRST, LAST)
    keyed_switch(rig, ik_fk, [(FIRST, 1.0), (LAST, 1.0)], 'CONSTANT')
    still = change()
    keyed_switch(rig, ik_fk, [(FIRST, 1.0), (11.25, 0.0), (11.75, 1.0), (LAST, 1.0)], 'CONSTANT')
    step = change()
    curve = keyed_switch(rig, ik_fk, [(FIRST, 1.0), (11.01, 1.0), (11.04, 1.0), (LAST, 1.0)], 'BEZIER')
    for point in curve.keyframe_points:   # Equal keys whose free handles dip between 11.01 and 11.04.
        point.handle_left_type = point.handle_right_type = 'FREE'
    curve.keyframe_points[1].handle_right = (11.02, 0.0)
    curve.keyframe_points[2].handle_left = (11.03, 0.0)
    curve.update()
    dip = change()
    curve = keyed_switch(rig, ik_fk, [(FIRST, 1.0), (11, 1.0), (12, 1.0), (LAST, 1.0)], 'CONSTANT')
    curve.keyframe_points[1].interpolation = 'ELASTIC'   # Equal keys that bounce: unproven.
    elastic = change()
    keyed_switch(rig, ik_fk, [(FIRST, 1.0), (LAST, 0.0)], 'LINEAR')   # FK to IK across the gap.
    ramp = change()
    keyed_switch(rig, ik_fk, [(FIRST, 1.0), (LAST, 1.0)], 'CONSTANT')
    keyed_switch(rig, ik_stretch, [(FIRST, 1.0), (LAST, 0.0)], 'LINEAR')   # IK Stretch changing on an FK limb.
    stretch_fk = change()
    keyed_switch(rig, ik_fk, [(FIRST, 0.0), (LAST, 0.0)], 'CONSTANT')   # The same change on a limb held in IK.
    stretch_ik = change()
    keyed_switch(rig, ik_fk, [(FIRST, 1.0), (LAST, 1.0)], 'CONSTANT')
    keyed_switch(rig, ik_stretch, [(FIRST, 1.0), (LAST, 1.0)], 'CONSTANT')
    keyed_switch(rig, '["mode"]', [(FIRST, 1.0), (5.5, 0.0), (6.0, 1.0), (LAST, 1.0)], 'CONSTANT')
    on_object = change()
    outcome = {"still": still, "step": step, "dip": dip, "elastic": elastic, "ramp": ramp, "stretch_fk": stretch_fk,
               "stretch_ik": stretch_ik, "object": on_object}
    check("switches_that_change_the_written_bones_must_hold", still is None and step == (ik_fk, 11.25)
          and dip == (ik_fk, 11.01) and elastic == (ik_fk, 11) and ramp == (ik_fk, FIRST)
          and on_object == ('["mode"]', 5.5), outcome)
    check("ik_stretch_on_an_fk_limb_changes_freely_held_out", stretch_fk is None and stretch_ik == (ik_stretch, FIRST),
          outcome)
    bpy.context.scene["look"] = 1.0
    scene_driver = rig.pose.bones["DEF2"].driver_add("location", 0).driver
    v = scene_driver.variables.new()
    v.type = 'SINGLE_PROP'
    v.targets[0].id_type, v.targets[0].id = 'SCENE', bpy.context.scene
    v.targets[0].data_path = '["look"]'
    python = rig.pose.bones["DEF2"].driver_add("scale", 0).driver
    python.type, python.expression = 'SCRIPTED', "1.0 if bpy.context.scene.frame_current > 3 else 0.0"
    found = control.scene_inputs(rig)
    check("drivers_the_work_scene_cant_reproduce_are_named",
          found == ['pose.bones["DEF2"].location', 'pose.bones["DEF2"].scale'], found)


def switch_input_cases():
    """Every animated input of a switch counts, not only a custom property a driver reads (held out of r4, from the
    rule's own class): an IK constraint's influence keyed directly (a custom rig's IK/FK, no driver) on a bone the body
    depends on stepping at 11.25 is found, the same on a mechanism the body reaches only through a blend at 0 is free;
    a switch driven by a slider bone's transform (Transform Channel, a slider the fill never writes) moving inside the
    gap is found, held still it is not; the same driver reading a control the fill writes (``written``) is free, since
    that input plays the merged fill and is verified frame by frame."""
    from angelo_agent import motion_between_control as control
    from angelo_agent.motion_control_rig import _evaluate
    rig = control_rig("SwitchInputs")
    add_bone(rig, "MCH", (1.0, 0.0, 1.0))
    add_bone(rig, "SLIDER", (2.0, 0.0, 1.0))
    ad = rig.animation_data_create()
    ad.action = bpy.data.actions.new("SwitchInputs")
    ad.action_slot = ad.action.slots.new('OBJECT', rig.name)
    def_bone = rig.pose.bones["DEF"]
    ik = def_bone.constraints.new('COPY_LOCATION')   # The IK branch, keyed directly: on at 1.
    ik.target, ik.subtarget, ik.influence = rig, "MCH", 1.0
    ik_path = 'pose.bones["DEF"].constraints["%s"].influence' % ik.name
    off = rig.pose.bones["MCH"].constraints.new('LIMIT_SCALE')   # On a bone DEF follows only through a blend at 0.
    off_path = 'pose.bones["MCH"].constraints["%s"].influence' % off.name
    body, written = {"DEF", "DEF2", "OTHER", "CTRL"}, {"CTRL"}

    def change():
        bpy.context.scene.frame_set(FIRST)   # The work copy is evaluated at the gap's first frame.
        return control.switch_change(rig, _evaluate(rig), body, FIRST, LAST, written)
    keyed_switch(rig, ik_path, [(FIRST, 1.0), (11.25, 0.0), (LAST, 0.0)], 'CONSTANT')
    keyed = change()
    keyed_switch(rig, ik_path, [(FIRST, 0.0), (LAST, 0.0)], 'CONSTANT')   # Held at 0: MCH no longer reached.
    keyed_switch(rig, off_path, [(FIRST, 1.0), (LAST, 0.0)], 'LINEAR')
    unreached = change()
    variable_owner = def_bone.constraints[0].driver_add("mute").driver
    slider = variable_owner.variables.new()
    slider.name, slider.type = "s", 'TRANSFORMS'
    slider.targets[0].id, slider.targets[0].bone_target = rig, "SLIDER"
    slider.targets[0].transform_type, slider.targets[0].transform_space = 'LOC_X', 'LOCAL_SPACE'
    variable_owner.type, variable_owner.expression = 'SCRIPTED', "s > 0.5"
    slide = 'pose.bones["SLIDER"].location'
    keyed_switch(rig, slide, [(FIRST, 0.0), (11, 1.0), (LAST, 1.0)], 'LINEAR')
    slid = change()
    keyed_switch(rig, slide, [(FIRST, 0.0), (LAST, 0.0)], 'BEZIER')
    slider_still = change()
    slider.targets[0].bone_target = "CTRL"   # Reading a control the fill writes.
    keyed_switch(rig, CTRL, [(FIRST, 0.0), (LAST, 1.0)], 'LINEAR')
    reads_fill = change()
    outcome = {"keyed": keyed, "unreached": unreached, "slid": slid, "slider_still": slider_still,
               "reads_fill": reads_fill}
    check("switch_inputs_keyed_or_read_by_transform_must_hold_held_out", keyed == (ik_path, 11.25)
          and unreached is None and slid == (slide, FIRST) and slider_still is None and reads_fill is None, outcome)


def layer_case():
    """What the job reads plays (r4 MUST 1), in real layers: a muted upper layer keying CTRL elsewhere (an FK take
    the person muted) never seeds the work copy (``motion_workspace.values_at``), the switch scan or the world bound;
    an empty layer made active above the one that plays (Add Layer) hides none of its keys from them (a keyed
    object scale stays in the world bound's curves)."""
    from angelo_agent import motion_between_control as control, motion_workspace, motion_world
    rig = control_rig("Layers")
    ad = rig.animation_data_create()
    ad.action = bpy.data.actions.new("Layers")
    slot = ad.action_slot = ad.action.slots.new('OBJECT', rig.name)
    base = ad.action.layers.new("Base").strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
    for path, index, keys in ((CTRL, 0, ((FIRST, 0.1), (LAST, 0.1))), ("scale", 0, ((FIRST, 1.0), (LAST, 2.0))),
                              ('pose.bones["CTRL"]["IK_FK"]', 0, ((FIRST, 1.0), (LAST, 1.0)))):
        curve = base.fcurves.new(path, index=index)
        for frame, value in keys:
            curve.keyframe_points.insert(frame, value)
    rig.pose.bones["CTRL"]["IK_FK"] = 1.0
    muted = ad.action.layers.new("FK take")
    muted.mute = True
    take = muted.strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
    for path, value in ((CTRL, 0.9), ("scale", 5.0), ('pose.bones["CTRL"]["IK_FK"]', 0.0)):
        curve = take.fcurves.new(path, index=0)
        curve.keyframe_points.insert(FIRST, value)
        curve.keyframe_points.insert(LAST, value)
    seeded = motion_workspace.values_at(rig, FIRST)
    switches = control._switch_curves(rig)
    muted_ok = (abs(seeded[(CTRL, 0)] - 0.1) < 1e-6 and abs(seeded[("scale", 0)] - 1.0) < 1e-6
                and abs(seeded[('pose.bones["CTRL"]["IK_FK"]', 0)] - 1.0) < 1e-6
                and switches[('pose.bones["CTRL"]["IK_FK"]', 0)].evaluate(FIRST) == 1.0)
    empty = ad.action.layers.new("Empty")   # Add Layer: a new, empty layer above, made active.
    empty.strips.new(type='KEYFRAME')
    ad.action.layers.active = empty
    world = [(c.data_path, c.array_index) for c in motion_world._curves(rig)]
    bound = motion_world.of(rig, (FIRST, LAST), 1.0)
    stretches = (bound.stretch(FIRST), bound.stretch(LAST))
    empty_ok = (world.count(("scale", 0)) == 1 and (CTRL, 0) in world
                and abs(stretches[0] - 1.0) < 1e-6 and abs(stretches[1] - 2.0) < 1e-6
                and abs(motion_workspace.values_at(rig, LAST)[("scale", 0)] - 2.0) < 1e-6)
    check("layers_that_play_seed_the_bake_and_bound_the_world", muted_ok and empty_ok,
          {"seeded": {repr(k): v for k, v in seeded.items()}, "world": world, "stretches": stretches})


def seam_cases():
    """The seam that meets a control rig's planted motion to the person's end poses before the bake
    (motion_between_seam), on poses built by hand: a hip H, a knee K hanging 0.45 m below it, a foot F 0.45 m below
    that (each the next one's parent). The person's ends: the whole body 3 cm back and 2 cm up, the knee bent 20
    degrees more, the hip stretched to 0.97 (Rigify's limbs carry such a scale). Both ends come out exactly the
    person's; inside,
    the knee stays 0.45 m from the hip (one skeleton) whatever the hip's scale; a foot standing still in the planted
    motion keeps one correction while it stands (``planted_ends``), and one moving takes it by how far it has moved."""
    import math
    from mathutils import Matrix, Vector
    from angelo_agent.motion_between_seam import planted_ends, seamed
    first, last = 1, 11
    parents = {"H": None, "K": "H", "F": "K"}

    def pose(shift, bend, stretch, foot_y):
        down = Matrix.Rotation(math.pi, 3, 'X').to_quaternion()   # Pointing down the leg.
        hip = Matrix.LocRotScale(Vector((0.0, shift[0], 1.0 + shift[1])), down, Vector((stretch, stretch, stretch)))
        knee = Matrix.Translation((0.0, shift[0], 0.55 + shift[1])) @ Matrix.Rotation(math.pi + bend, 4, 'X')
        foot = Matrix.Translation((0.0, foot_y + shift[0], 0.1 + shift[1]))
        return {"H": hip, "K": knee, "F": foot}
    planted = {f: pose((0.0, 0.0), 0.0, 1.0, 0.3 if f >= 6 else 0.0) for f in range(first, last + 1)}
    bent = math.radians(20)
    own = {first: pose((-0.03, 0.02), bent, 0.97, 0.0), last: pose((-0.03, 0.02), bent, 0.97, 0.3)}
    out = seamed(planted, first, last, own, parents)
    ends_exact = all(max(abs(a - b) for ra, rb in zip(out[f][n], own[f][n]) for a, b in zip(ra, rb)) < 1e-5
                     for f in (first, last) for n in "HKF")
    reach = [round((out[f]["K"].translation - out[f]["H"].translation).length, 5) for f in range(first, last + 1)]
    check("seam_meets_the_person_at_both_ends_as_one_skeleton", ends_exact and max(reach) - min(reach) < 1e-4,
          {"reach": reach})
    feet = planted_ends(out, planted, own, first, last, ["F"], parents)
    standing = [tuple(round(v, 5) for v in feet[f]["F"].translation) for f in range(first, 6)]
    moving = [round(feet[f]["F"].translation.y, 5) for f in range(6, last + 1)]
    arrived = abs(feet[last]["F"].translation.y - own[last]["F"].translation.y) < 1e-6
    check("a_standing_foot_keeps_one_correction_while_it_stands", len(set(standing)) == 1 and arrived,
          {"standing": standing, "moving": moving})
    # A difference of twist stays a twist (the class a seam correcting turns in the parent's frame broke: it swung a
    # hand-built rig's thigh 30 degrees mid-gap where both ends pointed it as planted): the knee bone, pointing two
    # different ways at the two ends, differs from the person's only by a turn about its own length; inside, the
    # seamed knee points exactly where the planted one does.
    swung = {f: dict(bones) for f, bones in planted.items()}
    for f in swung:   # The knee bone pointing 40 degrees further back by the last frame than at the first.
        swung[f]["K"] = swung[f]["K"] @ Matrix.Rotation(math.radians(-40 * (f - first) / (last - first)), 4, 'X')
    twisted = {f: dict(swung[f]) for f in (first, last)}
    for f, degrees in ((first, 50), (last, -30)):   # The person's: the same, turned about its own length (Y).
        twisted[f]["K"] = swung[f]["K"] @ Matrix.Rotation(math.radians(degrees), 4, 'Y')
    kept = seamed(swung, first, last, twisted, parents)
    pointing = max((kept[f]["K"].to_3x3() @ Vector((0, 1, 0)) - swung[f]["K"].to_3x3() @ Vector((0, 1, 0))).length
                   for f in range(first, last + 1))
    check("a_twist_difference_stays_a_twist_inside_the_gap", pointing < 1e-5, {"pointing": pointing})
    # SHOULD-2: parent-relative slerp invariant, travel-weighted armature-space slerp invariant, and sheared authored
    # endpoint matrices pinned directly at first and last without losing shear.
    from angelo_agent.motion_between_seam import _local, _chain
    nearest, _ = _chain(parents, set(swung[first]))
    p0, p1 = (_local(swung[f], "K", nearest).decompose()[1] for f in (first, last))
    m0, m1 = (_local(twisted[f], "K", nearest).decompose()[1] for f in (first, last))
    t0, t1 = p0.inverted() @ m0, p1.inverted() @ m1
    if t0.dot(t1) < 0.0:
        t1.negate()
    slerp_err = 0.0
    for f in range(first, last + 1):
        w = (f - first) / float(last - first)
        got_c = _local(swung[f], "K", nearest).decompose()[1].inverted() @ _local(kept[f], "K", nearest).decompose()[1]
        want_c = t0.slerp(t1, w)
        slerp_err = max(slerp_err, math.degrees(got_c.rotation_difference(want_c).angle))
    # Travel-weighted armature-space slerp on planted_ends over an uneven multi-frame swing (exercises intermediate
    # weights 0 < w < 1 distinct from time-weighted linear fade).
    swing_y = {1: 0.0, 2: 0.0, 3: 0.0, 4: 0.0, 5: 0.03, 6: 0.09, 7: 0.21, 8: 0.27, 9: 0.30, 10: 0.30, 11: 0.30}
    planted_swing = {f: pose((0.0, 0.0), 0.0, 1.0, swing_y[f]) for f in range(first, last + 1)}
    rot_own = {first: dict(own[first]), last: dict(own[last])}
    rot_own[first]["F"] = own[first]["F"] @ Matrix.Rotation(math.radians(15), 4, 'Z')
    rot_own[last]["F"] = own[last]["F"] @ Matrix.Rotation(math.radians(-45), 4, 'Z')
    out_r = seamed(planted_swing, first, last, rot_own, parents)
    feet_r = planted_ends(out_r, planted_swing, rot_own, first, last, ["F"], parents)
    ft0 = planted_swing[first]["F"].decompose()[1].inverted() @ rot_own[first]["F"].decompose()[1]
    ft1 = planted_swing[last]["F"].decompose()[1].inverted() @ rot_own[last]["F"].decompose()[1]
    if ft0.dot(ft1) < 0.0:
        ft1.negate()
    foot_slerp_err = 0.0
    for f in range(first, last + 1):
        w_travel = swing_y[f] / 0.30
        got_f = planted_swing[f]["F"].decompose()[1].inverted() @ feet_r[f]["F"].decompose()[1]
        want_f = ft0.slerp(ft1, w_travel)
        foot_slerp_err = max(foot_slerp_err, math.degrees(got_f.rotation_difference(want_f).angle))
    # Frame 7 has travel weight 0.70 vs time weight 0.60 -> must strictly follow travel, not time.
    got_f7 = planted_swing[7]["F"].decompose()[1].inverted() @ feet_r[7]["F"].decompose()[1]
    time_f7 = ft0.slerp(ft1, (7 - first) / float(last - first))
    travel_vs_time_deg = math.degrees(got_f7.rotation_difference(time_f7).angle)
    # Sheared authored endpoint matrix pinned directly at both ends.
    shear = Matrix(((1.0, 0.25, 0.0, 0.0), (0.0, 1.0, 0.0, 0.0), (0.0, 0.0, 1.0, 0.0), (0.0, 0.0, 0.0, 1.0)))
    sheared_own = {f: {n: m @ shear for n, m in bones.items()} for f, bones in own.items()}
    sheared_out = planted_ends(seamed(planted, first, last, sheared_own, parents), planted, sheared_own,
                               first, last, ["F"], parents)
    shear_err = max(abs(a - b) for f in (first, last) for n in "HKF"
                    for ra, rb in zip(sheared_out[f][n], sheared_own[f][n]) for a, b in zip(ra, rb))
    check("seam_slerp_invariants_and_sheared_endpoints_preserved",
          slerp_err < 1e-4 and foot_slerp_err < 1e-4 and travel_vs_time_deg > 5.0 and shear_err < 1e-6,
          {"parent_slerp_deg": round(slerp_err, 6), "foot_slerp_deg": round(foot_slerp_err, 6),
           "travel_vs_time_deg": round(travel_vs_time_deg, 4), "shear_err": round(shear_err, 8)})


def guard_cases():
    from angelo_agent import anim_channels, motion_conditions
    from angelo_agent.motion_world import takes_over
    rig = control_rig("Guards")
    c = rig.pose.bones["DEF"].constraints[0]
    path = 'pose.bones["DEF"].constraints["%s"].influence' % c.name
    action = bpy.data.actions.new("Influence")
    with_curve = action.slots.new('OBJECT', "With")
    without = action.slots.new('OBJECT', "Without")
    ad = rig.animation_data_create()
    ad.action, ad.action_slot = action, with_curve
    anim_channels.channelbag(rig, ensure=True).fcurves.new(path).keyframe_points.insert(1, 1.0)
    ad.action_slot = without
    anim_channels.channelbag(rig, ensure=True).fcurves.new('pose.bones["CTRL"].location', index=0)
    ad.action = None
    track = ad.nla_tracks.new()
    strip = track.strips.new("Influence", 1, action)
    strip.action_slot = with_curve
    strip.mute, track.is_solo = True, True   # A soloed track plays whatever its strip's mute says.
    bound = takes_over(rig)
    strip.action_slot = without
    other_slot = takes_over(rig)
    check("nla_takeover_read_from_the_bound_slot_only", bound and not other_slot, {"bound": bound,
                                                                                  "other": other_slot})
    rig.animation_data_clear()
    twin = bpy.data.objects.new("Twin", rig.data)   # A linked duplicate: same armature data.
    bpy.context.scene.collection.objects.link(twin)
    twin.keyframe_insert("location", frame=1)
    pose_curve = anim_channels.channelbag(twin).fcurves.new("data.pose_position")
    for frame, value in ((1, 0.0), (11, 1.0), (21, 0.0)):   # Rest inside the gap (r2 SHOULD: real keys).
        pose_curve.keyframe_points.insert(frame, value)
    try:
        motion_conditions.refuse_rest_position(rig, rig.name)
        twin_refused = False
    except Exception as error:   # noqa: BLE001 - the refusal is the expected outcome.
        twin_refused = getattr(error, "template", None) == motion_conditions.POSE_POSITION_ANIMATED
    check("linked_duplicate_keying_pose_position_is_refused", twin_refused)
    bpy.data.objects.remove(twin)
    scene = bpy.context.scene
    scene.render.fps, scene.render.fps_base = 30, 1.0
    runner = SimpleNamespace(scene=scene, target=rig, work=SimpleNamespace(
        fps=motion_conditions.fps(scene), rate=(30, 1.0), rate_disturbed=None))
    scene.render.fps, scene.render.fps_base = 60, 2.0   # The same 30 fps, another pair: a driver reads it apart.
    try:
        motion_conditions.hold(runner)
        pair_refused = False
    except Exception as error:   # noqa: BLE001 - the refusal is the expected outcome.
        pair_refused = getattr(error, "template", None) == motion_conditions.FRAME_RATE_CHANGED
    scene.render.fps, scene.render.fps_base = 30, 1.0
    check("live_rate_pair_change_is_refused", pair_refused)


def playback_case():
    """What plays beyond the action's keys is bound to the job (motion_revision.playback_print): turning NLA on, the
    action's blend type, a driver added on the armature, and an action group's mute (action_print) each change it, so
    a job waiting for its hand-over refuses (hardening r2-r4). NLA strips: ``nla_case``."""
    from angelo_agent import motion_revision
    rig = control_rig("Playback")
    ad = rig.animation_data_create()
    ad.action = bpy.data.actions.new("Walk")
    ad.action_slot = ad.action.slots.new('OBJECT', rig.name)
    rig.keyframe_insert('pose.bones["DEF2"].location', frame=1, group="Body")
    seen = [motion_revision.playback_print(rig)]
    ad.use_nla = not ad.use_nla
    seen.append(motion_revision.playback_print(rig))
    ad.action_blend_type = 'ADD'
    seen.append(motion_revision.playback_print(rig))
    rig.data.driver_add('bones["DEF2"].use_inherit_rotation')
    seen.append(motion_revision.playback_print(rig))
    before = motion_revision.action_print(rig)
    ad.action.layers[0].strips[0].channelbag(ad.action_slot).groups["Body"].mute = True
    grouped = motion_revision.action_print(rig) != before
    check("playback_changes_change_the_record", len({repr(r) for r in seen}) == 4 and grouped, {"group": grouped})


def _nla_refusal(rig):
    from angelo_agent import job_motion_between
    try:
        job_motion_between._refuse_nla(rig, rig.name)
    except Exception as error:   # noqa: BLE001 - the refusal is the expected outcome.
        return getattr(error, "template", repr(error))
    return None


def nla_case():
    """An In-between fills the active action only, so no NLA strip may play beside it, on the rig or on its armature:
    a strip on an unmuted track, a soloed track (an empty one too: Blender then skips the active action) and tweak
    mode are refused; a muted, unsoloed track plays nothing, so a stashed action (Blender's Action editor stashes the
    old one when New makes another) is admitted (hardening r5 MUST 1, 2: Solo on an empty track, strips on the
    Armature datablock). Each case on a fresh rig, checked as admission and the hand-over check it."""
    from angelo_agent import job_motion_between as jmb
    seen = {}

    def fresh(name):
        rig = control_rig(name)
        ad = rig.animation_data_create()
        ad.action = bpy.data.actions.new(name + " Walk")
        ad.action_slot = ad.action.slots.new('OBJECT', rig.name)
        rig.keyframe_insert('pose.bones["DEF2"].location', frame=1)
        return rig, ad

    def stash(owner, name, mute=True):
        track = owner.animation_data_create().nla_tracks.new()
        track.name = "[Action Stash]"
        track.strips.new(name, 1, bpy.data.actions.new(name))
        track.mute = mute
        return track

    rig, ad = fresh("Stashed")   # The Action editor's stash: muted, never soloed.
    stash(rig, "Old Walk")
    stash(rig.data, "Old Bend")
    seen["muted_stashes"] = _nla_refusal(rig)
    rig, ad = fresh("Playing")
    stash(rig, "Correction", mute=False)
    seen["object_strip"] = _nla_refusal(rig)
    rig, ad = fresh("Muted Strip")   # A strip's own mute doesn't hold: it can be unmuted on a playing track.
    stash(rig, "Correction", mute=False).strips[0].mute = True
    seen["strip_muted_on_playing_track"] = _nla_refusal(rig)
    rig, ad = fresh("Armature Strip")   # r5 MUST 2: Inherit Rotation keys in a strip on the armature.
    rig.data.bones["DEF2"].use_inherit_rotation = False
    rig.data.keyframe_insert('bones["DEF2"].use_inherit_rotation', frame=5)
    bend = rig.data.animation_data.action
    slot = rig.data.animation_data.action_slot
    rig.data.animation_data.action = None
    track = rig.data.animation_data.nla_tracks.new()
    track.strips.new("Bend", 5, bend).action_slot = slot
    seen["armature_strip"] = _nla_refusal(rig)
    track.mute = True
    seen["armature_strip_muted"] = _nla_refusal(rig)
    rig, ad = fresh("Solo")   # r5 MUST 1: the last strip deleted leaves the track and its Solo toggle.
    track = stash(rig, "Gone", mute=False)
    track.strips.remove(track.strips[0])
    seen["empty_track"] = _nla_refusal(rig)
    track.is_solo = True
    seen["empty_track_soloed"] = _nla_refusal(rig)
    rig, ad = fresh("Armature Solo")
    rig.data.animation_data_create().nla_tracks.new().is_solo = True
    seen["armature_empty_track_soloed"] = _nla_refusal(rig)
    rig, ad = fresh("Tweak")
    track = stash(rig, "Tweaked", mute=True)
    ad.nla_tracks.active = track
    track.strips[0].select = True
    ad.use_tweak_mode = True
    seen["tweak_mode_entered"] = ad.use_tweak_mode
    seen["tweak_mode"] = _nla_refusal(rig)
    ad.use_tweak_mode = False
    # r6 MUST 2: a muted track's mute keyed (the armature's action keys its own track; held out: the object's action
    # keys the armature's track through "data.") opens it inside the gap.
    rig, ad = fresh("Keyed Mute")
    track = stash(rig.data, "Fix")
    rig.data.animation_data.action = bpy.data.actions.new("Switches")
    rig.data.animation_data.action_slot = rig.data.animation_data.action.slots.new('ARMATURE', rig.data.name)
    rig.data.animation_data.action.fcurve_ensure_for_datablock(rig.data, 'animation_data.nla_tracks["%s"].mute'
                                                               % track.name)
    seen["armature_track_mute_keyed"] = _nla_refusal(rig)
    rig, ad = fresh("Object Keys Mute")
    track = stash(rig.data, "Fix")
    ad.action.fcurve_ensure_for_datablock(rig, 'data.animation_data.nla_tracks["%s"].mute' % track.name)
    seen["object_keys_armature_track_mute"] = _nla_refusal(rig)
    # r6 MUST 3: a driver reads a muted strip's scale (held out: one reads an action), so the muted track still plays in.
    rig, ad = fresh("Reads Strip")
    track = stash(rig.data, "Fix")
    driver = rig.data.driver_add('bones["DEF2"].use_inherit_rotation').driver
    variable = driver.variables.new()
    variable.targets[0].id_type = 'ARMATURE'
    variable.targets[0].id = rig.data
    variable.targets[0].data_path = 'animation_data.nla_tracks["%s"].strips[0].scale' % track.name
    driver.expression = variable.name + " > 1"
    seen["driver_reads_muted_strip"] = _nla_refusal(rig)
    rig, ad = fresh("Reads Action")
    driver = rig.driver_add('pose.bones["DEF2"].scale', 0).driver
    variable = driver.variables.new()
    variable.targets[0].id_type = 'ACTION'
    variable.targets[0].id = ad.action
    variable.targets[0].data_path = "frame_end"
    seen["driver_reads_an_action"] = _nla_refusal(rig)
    # r6 MUST 1 (fork fix in rna_NlaTrack_remove): removing a soloed track through Python takes the AnimData's solo
    # state with it, so the active action plays again beside a remaining muted stash.
    rig, ad = fresh("Removed Solo")
    pose = rig.pose.bones["DEF2"]
    pose.location = (0.3, 0.0, 0.0)
    rig.keyframe_insert('pose.bones["DEF2"].location', frame=1)
    stash(rig, "Old Walk")
    soloed = ad.nla_tracks.new()
    soloed.is_solo = True
    ad.nla_tracks.remove(soloed)
    pose.location = (0.0, 0.0, 0.0)
    bpy.context.scene.frame_set(2)
    bpy.context.scene.frame_set(1)
    seen["removed_solo_action_plays"] = round(pose.location[0], 4)
    seen["removed_solo"] = _nla_refusal(rig)
    # r7 MUST 1: joining two armatures that each solo a track leaves two soloed tracks; removing one keeps the other
    # in force (the action stays hidden) and the In-between refuses it.
    joined, ad = fresh("Joined")
    other, _ = fresh("Joined Other")
    pose = joined.pose.bones["DEF2"]
    pose.location = (0.3, 0.0, 0.0)
    joined.keyframe_insert('pose.bones["DEF2"].location', frame=1)
    for each in (joined, other):
        each.animation_data.nla_tracks.new().is_solo = True
    bpy.ops.object.select_all(action='DESELECT')
    joined.select_set(True)
    other.select_set(True)
    bpy.context.view_layer.objects.active = joined
    bpy.ops.object.join()
    ad = joined.animation_data
    seen["joined_soloed_tracks"] = sum(1 for t in ad.nla_tracks if t.is_solo)
    ad.nla_tracks.remove(next(t for t in ad.nla_tracks if t.is_solo))
    pose.location = (0.0, 0.0, 0.0)
    bpy.context.scene.frame_set(2)
    bpy.context.scene.frame_set(1)
    seen["joined_solo_survives_removal"] = round(pose.location[0], 4)
    seen["joined_solo"] = _nla_refusal(joined)
    expected = {"muted_stashes": None, "object_strip": jmb.NLA_STRIPS, "strip_muted_on_playing_track": jmb.NLA_STRIPS,
                "armature_strip": jmb.NLA_STRIPS, "armature_strip_muted": None, "empty_track": None,
                "empty_track_soloed": jmb.NLA_SOLO, "armature_empty_track_soloed": jmb.NLA_SOLO,
                "tweak_mode_entered": True, "tweak_mode": jmb.NLA_TWEAK,
                "armature_track_mute_keyed": jmb.TAKEOVER, "object_keys_armature_track_mute": jmb.TAKEOVER,
                "driver_reads_muted_strip": jmb.TAKEOVER, "driver_reads_an_action": jmb.TAKEOVER,
                "removed_solo_action_plays": 0.3, "removed_solo": None, "joined_soloed_tracks": 2,
                "joined_solo_survives_removal": 0.0, "joined_solo": jmb.NLA_SOLO}
    check("nla_strips_that_can_play_are_refused", seen == expected,
          {k: (seen.get(k), v) for k, v in expected.items() if seen.get(k) != v})


def object_constraint_case():
    """A keyed Child Of on the armature object itself is a takeover, named (hardening r1 MUST 4)."""
    from angelo_agent.motion_world import takes_over
    rig = control_rig("Platform")
    platform = bpy.data.objects.new("Platform", None)
    bpy.context.scene.collection.objects.link(platform)
    before = takes_over(rig)
    child = rig.constraints.new('CHILD_OF')
    child.target = platform
    for frame, value in ((1, 0.0), (11, 1.0)):
        child.influence = value
        rig.keyframe_insert('constraints["%s"].influence' % child.name, frame=frame)
    found = takes_over(rig)
    check("keyed_object_constraint_is_a_named_takeover", before is None and found and child.name in found, found)


def linked_case():
    """A linked action (from a library file) a job replaces is never written: no fake user set on it, by keep or a
    rollback's set_fake; the job's own action holds it, so it stays linked; a local one gets its fake user
    (anim-layers finding 12-04). Exercises real In-between hand-over and reload on a rig bound to a populated linked
    Action slot."""
    from angelo_agent import anim_channels, motion_job_safety as S
    from qa_control_rig import custom_ik_rig
    path = OUT / "linked-walk.blend"
    rig = custom_ik_rig("LinkedHero")
    source, src_slot = _walk_on_custom(rig, 45)
    source.name = "LinkedWalk"
    slot_id = src_slot.identifier
    bpy.data.libraries.write(str(path), {source})
    rig.animation_data.action = None
    bpy.data.actions.remove(source)
    with bpy.data.libraries.load(str(path), link=True) as (_src, dst):
        dst.actions = ["LinkedWalk"]
    linked = dst.actions[0]
    linked_slot = linked.slots.get(slot_id) or linked.slots[0]
    rig.animation_data.action = linked
    rig.animation_data.action_slot = linked_slot
    linked_curve_count = len(anim_channels.channelbag(rig).fcurves)
    S.set_fake(linked, True)   # Never written on linked data.
    own, mine = bpy.data.actions.new("Own"), bpy.data.actions.new("Mine")
    S.keep(own, mine)
    override = linked.override_create()   # A library override of it: the job's copy is plain local data.
    mine_copy = S.own_copy(override)
    check("override_copied_as_local_data", override is not None and override.override_library is not None
          and mine_copy.override_library is None and mine_copy.library is None,
          {"override": bool(override), "copy_override": bool(mine_copy.override_library)})
    bpy.data.actions.remove(mine_copy)
    bpy.data.actions.remove(override)
    rec, err, _, _ = _between_run(rig, _clip_slice(11, 21), (12, 32))
    made = rig.animation_data.action
    made_slot = rig.animation_data.action_slot
    note_ok = bool(rec and any("LinkedWalk" in n and "linked" in n for n in rec.get("notes", ())))
    check("linked_action_never_written_and_held", err is None and rec is not None and linked.library is not None
          and not linked.use_fake_user and made is not None and made != linked and made.get(S.KEPT) == linked
          and made_slot is not None and linked.users >= 1 and note_ok and own.use_fake_user and linked_curve_count > 10,
          {"err": repr(err), "fake": linked.use_fake_user, "users": linked.users, "made": made and made.name,
           "slot": made_slot and made_slot.identifier, "curves": linked_curve_count, "note_ok": note_ok})
    made_name = made.name
    saved = OUT / "linked-kept.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(saved), copy=True)
    bpy.ops.wm.open_mainfile(filepath=str(saved))   # Last in main(): the file is replaced from here.
    rig_back = bpy.data.objects.get("LinkedHero")
    back, made_back = bpy.data.actions.get("LinkedWalk"), bpy.data.actions.get(made_name)
    reloaded_bag = anim_channels.channelbag(rig_back) if rig_back is not None else None
    check("linked_action_survives_save_and_reopen_still_linked",
          back is not None and back.library is not None and not back.use_fake_user and len(back.slots) >= 1
          and made_back is not None and made_back.get(S.KEPT) == back
          and rig_back is not None and rig_back.animation_data is not None
          and rig_back.animation_data.action == made_back and rig_back.animation_data.action_slot is not None
          and reloaded_bag is not None and len(reloaded_bag.fcurves) == linked_curve_count,
          {"back": bool(back), "made": bool(made_back),
           "rig_slot": bool(rig_back and rig_back.animation_data and rig_back.animation_data.action_slot),
           "reloaded_curves": len(reloaded_bag.fcurves) if reloaded_bag else 0, "expected": linked_curve_count})


def r5_regression_cases():
    """Coverage for r5 MUST 1-6, SHOULD 3 (functional dense Action), and NIT 1 (failing tolerance reported)."""
    from mathutils import Euler, Matrix, Quaternion, Vector
    from angelo_agent import (
        anim_channels, job_motion_apply, job_motion_between as jmb, motion_between_control as mbc,
        motion_between_seam as mbs, motion_control_bake as bake, motion_control_rig as mcr,
        motion_workspace, motion_world,
    )
    import motion_job_harness as harness
    from qa_control_rig import custom_ik_rig

    # MUST-1: ill-conditioned 16 mm vs -16 mm knee below STRAIGHT, limb root check, same-side rig stretch preserved,
    # and verify_steps reference check catching a wrong knee even when merged agrees with the bake.
    rig1 = control_rig("IllKnee")
    bpy.context.view_layer.objects.active = rig1
    bpy.ops.object.mode_set(mode='EDIT')
    eb = rig1.data.edit_bones
    eb["OTHER"].head, eb["OTHER"].tail = (0.0, 0.0, 0.9), (0.0, 0.0, 0.45)
    eb["DEF2"].head, eb["DEF2"].tail = (0.0, 0.0, 0.45), (0.0, 0.0, 0.0)
    eb["CTRL"].head, eb["CTRL"].tail = (0.0, 0.0, 0.0), (0.0, -0.15, 0.0)
    eb["DEF"].head, eb["DEF"].tail = (0.0, 0.0, 0.0), (0.0, -0.15, 0.0)
    bpy.ops.object.mode_set(mode='OBJECT')
    rig1.pose.bones["DEF2"].matrix = Matrix.Translation((0.0, 0.016, 0.0)) @ rig1.data.bones["DEF2"].matrix_local
    bpy.context.view_layer.update()
    ev1 = rig1.evaluated_get(bpy.context.evaluated_depsgraph_get())
    plan1 = Plan(rig1)
    plan1.height = 1.7
    plan1.world = motion_world.static(rig1.matrix_world, 1.0)
    want_opp = {n: ev1.pose.bones[n].matrix.copy() for n in ("OTHER", "DEF2", "CTRL", "DEF")}
    want_opp["DEF2"] = Matrix.Translation((0.0, -0.032, 0.0)) @ want_opp["DEF2"]   # -16 mm (32 mm across line).
    err_opp = bake.frame_errors(plan1, ev1, want_opp, 1)
    want_root = {n: ev1.pose.bones[n].matrix.copy() for n in ("OTHER", "DEF2", "CTRL", "DEF")}
    want_root["OTHER"] = Matrix.Translation((0.03, 0.0, 0.0)) @ want_root["OTHER"]   # 30 mm root drift.
    err_root = bake.frame_errors(plan1, ev1, want_root, 1)
    want_stretch = {n: ev1.pose.bones[n].matrix.copy() for n in ("OTHER", "DEF2", "CTRL", "DEF")}
    want_stretch["DEF2"] = Matrix.Translation((0.0, 0.020, 0.0)) @ want_stretch["DEF2"]   # +36 mm same side: stretch.
    err_stretch = bake.frame_errors(plan1, ev1, want_stretch, 1)
    # verify_steps with seamed reference catches 32 mm wrong knee even when desired == evaluated (bake == merged).
    merged_action(rig1, None)
    rig1.pose.bones["DEF2"].matrix = Matrix.Translation((0.0, 0.016, 0.0)) @ rig1.data.bones["DEF2"].matrix_local
    rig1.keyframe_insert('pose.bones["DEF2"].location', frame=FIRST)
    rig1.keyframe_insert('pose.bones["DEF2"].location', frame=LAST)
    desired1 = played(rig1, plan1)
    ref1 = {f: dict(bones) for f, bones in desired1.items()}
    mid1 = (FIRST + LAST) // 2
    ref1[mid1] = dict(ref1[mid1], DEF2=Matrix.Translation((0.0, -0.032, 0.0)) @ ref1[mid1]["DEF2"])
    work1 = SimpleNamespace(scene=bpy.context.scene)
    steps1 = mbc.verify_steps(plan1, rig1, desired1, FIRST, LAST, work1, reference=ref1)
    try:
        while True:
            next(steps1)
    except StopIteration as done:
        res_ref = done.value
    check("ill_conditioned_ik_limb_root_and_reference_checked",
          not bake.within(*err_opp) and err_opp[2] >= 0.031 and not bake.within(*err_root)
          and bake.within(*err_stretch) and not res_ref["ok"] and res_ref["worst"][0] == "DEF2",
          {"opp": err_opp, "root": err_root, "stretch": err_stretch, "ref": res_ref})

    # MUST-2: Euler 0 -> 2*pi and opposite quaternion signs keep rotation continuity at both joins without changing
    # exterior playback; fractional excursion is caught by verify_steps; world distance at fractional scale is exact
    # when evaluated and conservatively bounded when unlisted.
    rig2 = control_rig("SeamRot")
    pb_e = rig2.pose.bones["CTRL"]
    pb_q = rig2.pose.bones["OTHER"]
    pb_e.rotation_mode, pb_q.rotation_mode = 'XYZ', 'QUATERNION'
    ad2 = rig2.animation_data_create()
    ad2.action = bpy.data.actions.new("SeamRotOrig")
    ad2.action_slot = ad2.action.slots.new('OBJECT', rig2.name)
    for f, ang, qv in ((1, 0.0, (1, 0, 0, 0)), (10, 0.0, (1, 0, 0, 0)),
                       (20, 2.0 * math.pi, (-1, 0, 0, 0)), (25, 2.0 * math.pi + 0.3, (-0.98, 0.2, 0, 0))):
        pb_e.rotation_euler = (ang, 0.0, 0.0)
        pb_q.rotation_quaternion = qv
        rig2.keyframe_insert('pose.bones["CTRL"].rotation_euler', frame=f)
        rig2.keyframe_insert('pose.bones["OTHER"].rotation_quaternion', frame=f)
    ext_times = (1.0, 5.5, 10.0, 20.0, 22.5, 25.0)
    ext_before = {}
    for t in ext_times:
        bpy.context.scene.frame_set(int(math.floor(t)), subframe=t - math.floor(t))
        ev = rig2.evaluated_get(bpy.context.evaluated_depsgraph_get())
        ext_before[t] = (ev.pose.bones["CTRL"].matrix.to_quaternion().copy(),
                         ev.pose.bones["OTHER"].matrix.to_quaternion().copy())
    inside2 = {}
    for i in range(3):
        inside2[('pose.bones["CTRL"].rotation_euler', i)] = ("CTRL", [(f, 0.0) for f in range(11, 20)], 0.0, 0.0)
    for i, val in enumerate((1.0, 0.0, 0.0, 0.0)):
        inside2[('pose.bones["OTHER"].rotation_quaternion', i)] = (
            "OTHER", [(f, val) for f in range(11, 20)], val, val)
    jmb._replace_inside(rig2, inside2, 10, 20, {}, fade=False)
    bpy.context.scene.frame_set(19, subframe=0.5)
    ev_mid = rig2.evaluated_get(bpy.context.evaluated_depsgraph_get())
    mid_e_deg = math.degrees(ev_mid.pose.bones["CTRL"].matrix_basis.to_quaternion().rotation_difference(
        Quaternion()).angle)
    mid_q_deg = math.degrees(ev_mid.pose.bones["OTHER"].matrix_basis.to_quaternion().rotation_difference(
        Quaternion()).angle)
    ext_err = 0.0
    for t in ext_times:
        bpy.context.scene.frame_set(int(math.floor(t)), subframe=t - math.floor(t))
        ev = rig2.evaluated_get(bpy.context.evaluated_depsgraph_get())
        for got, want in zip((ev.pose.bones["CTRL"].matrix.to_quaternion(),
                              ev.pose.bones["OTHER"].matrix.to_quaternion()), ext_before[t]):
            d = got.rotation_difference(want).angle
            ext_err = max(ext_err, math.degrees(min(d, 2.0 * math.pi - d)))
    # Inject a half-turn excursion ONLY at fractional time 19.5 (whole frames identical!) -> verify_steps catches it.
    times2 = mbc.sample_times(10, 20)
    work2 = SimpleNamespace(scene=bpy.context.scene)
    baked2 = {}
    psteps = mbs.played_steps(rig2, times2, work2)
    try:
        while True:
            next(psteps)
    except StopIteration as done:
        baked2 = done.value
    bag2 = anim_channels.channelbag(rig2)
    c_x = bag2.fcurves.find('pose.bones["CTRL"].rotation_euler', index=0)
    kp_20 = next(k for k in c_x.keyframe_points if abs(k.co.x - 20.0) < 1e-4)
    kp_20.co.y = 2.0 * math.pi   # Re-introduce 2*pi seam jump!
    c_x.update()
    vsteps = mbc.verify_steps(Plan(rig2), rig2, baked2, 10, 20, work2)
    try:
        while True:
            next(vsteps)
    except StopIteration as done:
        res_frac = done.value
    # World distance at fractional scale overshoot: exact when evaluated, conservatively bounded when unlisted.
    rig_ws = control_rig("FracScale")
    for f, s in ((10, 1.0), (10.5, 5.0), (11, 1.0)):
        rig_ws.scale = (s, s, s)
        rig_ws.keyframe_insert("scale", frame=f)
    w_exact = motion_world.of(rig_ws, [10.0, 10.5, 11.0], 1.0)
    w_bound = motion_world.of(rig_ws, [10, 11], 1.0)
    m_exact = mbc._metres(w_exact, Vector((0.005, 0.0, 0.0)), 10.5)
    m_bound = mbc._metres(w_bound, Vector((0.005, 0.0, 0.0)), 10.5)
    check("rotation_continuity_at_both_joins_and_fractional_verification",
          mid_e_deg < 0.5 and mid_q_deg < 0.5 and ext_err < 1e-3 and not res_frac["ok"]
          and abs(res_frac["worst"][1] - 19.5) < 0.3 and abs(m_exact - 0.025) < 1e-4 and m_bound >= 0.025 - 1e-4,
          {"mid_e_deg": round(mid_e_deg, 4), "mid_q_deg": round(mid_q_deg, 4), "ext_err": round(ext_err, 5),
           "res_frac": res_frac, "m_exact": round(m_exact, 5), "m_bound": round(m_bound, 5)})

    # MUST-3: muted, unsoloed Action Editor stash admitted through all three control-rig stages (probe/refuse_scaling,
    # apply/motion_world.of, hand-over/_check_ready), while Solo/tweak/unmuted/animated-NLA remain refused.
    stash_rig = custom_ik_rig("StashIK")
    stash_rig.animation_data_create().action = bpy.data.actions.new("StashWalk")
    stash_rig.animation_data.action_slot = stash_rig.animation_data.action.slots.new('OBJECT', stash_rig.name)
    stash_rig.keyframe_insert('pose.bones["ctl_root"].location', frame=1)
    for owner, label in ((stash_rig, "OldWalk"), (stash_rig.data, "OldData")):
        tr = owner.animation_data_create().nla_tracks.new()
        tr.name = "[Action Stash]"
        tr.strips.new(label, 1, bpy.data.actions.new(label))
        tr.mute = True
    jmb._refuse_nla(stash_rig, stash_rig.name)
    r_stash = harness.rig_stage(stash_rig)   # Probe + refuse_scaling!
    r_stash.plan.world = motion_world.of(stash_rig, [1.0, 1.5, 2.0], r_stash.scene,
                                         bones=motion_world.plan_bones(stash_rig, r_stash.plan))
    r_stash.ready = {"action": stash_rig.animation_data.action, "slot": None, "frames": [1.0, 1.5, 2.0],
                     "replacing": False}
    job_motion_apply._check_ready(r_stash)   # Hand-over world check!
    r_stash.work.close()
    # Solo / tweak / unmuted / animated-NLA still refused by motion_world.unbounded.
    tr0 = stash_rig.animation_data.nla_tracks[0]
    tr0.is_solo = True
    solo_unb = motion_world.unbounded(stash_rig)
    tr0.is_solo, tr0.mute = False, False
    unmuted_unb = motion_world.unbounded(stash_rig)
    tr0.mute = True
    stash_rig.animation_data.nla_tracks.active = tr0
    tr0.strips[0].select = True
    stash_rig.animation_data.use_tweak_mode = True
    tweak_unb = motion_world.unbounded(stash_rig)
    stash_rig.animation_data.use_tweak_mode = False
    stash_rig.animation_data.action.fcurve_ensure_for_datablock(
        stash_rig, 'animation_data.nla_tracks["%s"].mute' % tr0.name)
    anim_unb = motion_world.unbounded(stash_rig)
    check("muted_stash_admitted_through_control_rig_stages_and_guards_retained",
          r_stash.plan is not None and bool(solo_unb) and bool(unmuted_unb) and bool(tweak_unb) and bool(anim_unb),
          {"solo": solo_unb, "unmuted": unmuted_unb, "tweak": tweak_unb, "anim": anim_unb})

    # MUST-4: temporary underlay reproduces active Action when use_nla=False (animated scale 1->2 on leaf control),
    # shared Action with distinct slot ranges, and manual Action range; scale mismatch is also caught by judge.
    rig4 = control_rig("Underlay")
    ad4 = rig4.animation_data_create()
    shared = bpy.data.actions.new("SharedSlots")
    slot_a = shared.slots.new('OBJECT', "OtherRig")
    slot_b = shared.slots.new('OBJECT', rig4.name)
    ad4.action, ad4.action_slot = shared, slot_a
    for f, x in ((1, 0.0), (10, 5.0)):
        rig4.pose.bones["OTHER"].location.x = x
        rig4.keyframe_insert('pose.bones["OTHER"].location', index=0, frame=f)
    ad4.action_slot = slot_b
    for f, sc in ((101, 1.0), (121, 2.0)):
        rig4.pose.bones["CTRL"].scale = (sc, sc, sc)
        rig4.keyframe_insert('pose.bones["CTRL"].scale', frame=f)
    for curve in anim_channels.channelbag(rig4).fcurves:
        for kp in curve.keyframe_points:
            kp.interpolation = 'LINEAR'
    ad4.use_nla = False
    work4 = motion_workspace.Workspace(bpy.context.scene)
    with work4.override():
        copy4 = work4.copy_rig(rig4, motion_workspace.values_at(rig4, 101))
        mbs.person_under(copy4, shared, slot_b, 101, 121)
        work4.scene.frame_set(111)
        mid_scale = copy4.pose.bones["CTRL"].scale[0]
        work4.scene.frame_set(121)
        end_scale = copy4.pose.bones["CTRL"].scale[0]
    work4.close()
    # Manual Action range [10, 15] while keys and gap span [1, 21].
    rig4m = control_rig("ManualRange")
    ad4m = rig4m.animation_data_create()
    act_m = bpy.data.actions.new("ManualAct")
    slot_m = act_m.slots.new('OBJECT', rig4m.name)
    ad4m.action, ad4m.action_slot = act_m, slot_m
    for f, sc in ((1, 1.0), (21, 2.0)):
        rig4m.pose.bones["CTRL"].scale = (sc, sc, sc)
        rig4m.keyframe_insert('pose.bones["CTRL"].scale', frame=f)
    for curve in anim_channels.channelbag(rig4m).fcurves:
        for kp in curve.keyframe_points:
            kp.interpolation = 'LINEAR'
    act_m.use_frame_range = True
    act_m.frame_start, act_m.frame_end = 10.0, 15.0
    work4m = motion_workspace.Workspace(bpy.context.scene)
    with work4m.override():
        copy4m = work4m.copy_rig(rig4m, motion_workspace.values_at(rig4m, 1))
        mbs.person_under(copy4m, act_m, slot_m, 1, 21)
        work4m.scene.frame_set(1)
        m_start = copy4m.pose.bones["CTRL"].scale[0]
        work4m.scene.frame_set(21)
        m_end = copy4m.pose.bones["CTRL"].scale[0]
    work4m.close()
    # Scale jump on leaf bone caught by judge + failure_detail names "scale" (NIT-1).
    rig4s = control_rig("ScaleCheck")
    merged_action(rig4s, None)
    des4s = played(rig4s, Plan(rig4s))
    scaled_des = {f: dict(b) for f, b in des4s.items()}
    scaled_des[11] = dict(scaled_des[11], DEF=scaled_des[11]["DEF"] @ Matrix.Diagonal((2.0, 2.0, 2.0, 1.0)))
    res_scale = run(rig4s, Plan(rig4s), scaled_des)
    detail_scale = mbc.failure_detail(res_scale)
    check("underlay_reproduces_active_action_across_nla_off_slots_and_manual_range",
          abs(mid_scale - 1.5) < 1e-4 and abs(end_scale - 2.0) < 1e-4
          and abs(m_start - 1.0) < 1e-4 and abs(m_end - 2.0) < 1e-4
          and not res_scale["ok"] and res_scale["worst"][2][5] > 1.0 and "scale" in detail_scale,
          {"mid_scale": mid_scale, "end_scale": end_scale, "m_start": m_start, "m_end": m_end,
           "detail": detail_scale})

    # MUST-5 & MUST-6: Armature datablock switch, transitive unkeyed helper driver, gap-start evaluation vs playhead,
    # zero-weight Armature target skipped (free inactive branch; keying target weight refused), and exact switch
    # constancy catching 0.49999975 -> 0.50000025 across v >= 0.5.
    rig5 = control_rig("DeepSwitch")
    add_bone(rig5, "MCH_ACTIVE", (1.0, 0.0, 1.0))
    add_bone(rig5, "MCH_OFF", (2.0, 0.0, 1.0))
    ad5 = rig5.animation_data_create()
    ad5.action = bpy.data.actions.new("DeepObj")
    ad5.action_slot = ad5.action.slots.new('OBJECT', rig5.name)
    rig5.data["ik_fk"] = 0.0
    ad5d = rig5.data.animation_data_create()
    ad5d.action = bpy.data.actions.new("DeepData")
    ad5d.action_slot = ad5d.action.slots.new('ARMATURE', rig5.data.name)
    bag5d = ad5d.action.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(ad5d.action_slot, ensure=True)
    c_data = bag5d.fcurves.new('["ik_fk"]')
    for f, v in ((FIRST, 0.0), (11.25, 1.0), (11.75, 0.0), (LAST, 0.0)):
        c_data.keyframe_points.insert(f, v).interpolation = 'CONSTANT'
    c_data.update()
    # Transitive unkeyed helper chain: DEF constraint -> MCH_ACTIVE["helper"] (unkeyed!) -> rig5.data["ik_fk"].
    rig5.pose.bones["MCH_ACTIVE"]["helper"] = 0.0
    h_drv = rig5.pose.bones["MCH_ACTIVE"].driver_add('["helper"]').driver
    h_var = h_drv.variables.new()
    h_var.name, h_var.type = "a", 'SINGLE_PROP'
    h_var.targets[0].id_type, h_var.targets[0].id = 'ARMATURE', rig5.data
    h_var.targets[0].data_path = '["ik_fk"]'
    h_drv.expression = "a"
    drive(rig5.pose.bones["DEF"].constraints[0], "influence", rig5, 'pose.bones["MCH_ACTIVE"]["helper"]', "1 - v")
    body5 = {"DEF", "DEF2", "OTHER", "CTRL"}
    bpy.context.scene.frame_set(FIRST)
    transitive_hit = mbc.switch_change(rig5, mcr._evaluate(rig5), body5, FIRST, LAST)
    # Now hold rig5.data["ik_fk"] steady and test zero-weight Armature target on DEF: inactive branch MCH_OFF free!
    bag5d.fcurves.remove(c_data)
    c_hold = bag5d.fcurves.new('["ik_fk"]')
    for f, v in ((FIRST, 0.0), (LAST, 0.0)):
        c_hold.keyframe_points.insert(f, v).interpolation = 'CONSTANT'
    c_hold.update()
    arm_c = rig5.pose.bones["DEF"].constraints.new('ARMATURE')
    t_on, t_off = arm_c.targets.new(), arm_c.targets.new()
    t_on.target, t_on.subtarget, t_on.weight = rig5, "MCH_ACTIVE", 1.0
    t_off.target, t_off.subtarget, t_off.weight = rig5, "MCH_OFF", 0.0
    rig5.pose.bones["CTRL"]["free_sw"] = 1.0
    off_con = rig5.pose.bones["MCH_OFF"].constraints.new('LIMIT_SCALE')
    drive(off_con, "influence", rig5, 'pose.bones["CTRL"]["free_sw"]', "v")
    keyed_switch(rig5, 'pose.bones["CTRL"]["free_sw"]', [(FIRST, 1.0), (LAST, 0.0)], 'LINEAR')
    zero_wt_free = mbc.switch_change(rig5, mcr._evaluate(rig5), body5, FIRST, LAST)
    # Keying targets[1].weight itself to activate inside gap IS refused!
    wt_path = 'pose.bones["DEF"].constraints["%s"].targets[1].weight' % arm_c.name
    keyed_switch(rig5, wt_path, [(FIRST, 0.0), (11.25, 1.0), (11.75, 0.0), (LAST, 0.0)], 'CONSTANT')
    wt_change_hit = mbc.switch_change(rig5, mcr._evaluate(rig5), body5, FIRST, LAST)
    # Remove weight curve; test gap-start evaluation when playhead is at frame 1 (weight=0) and gap starts at frame 11
    # (weight=1 -> MCH_OFF active at gap start!).
    bag5 = anim_channels.channelbag(rig5)
    bag5.fcurves.remove(bag5.fcurves.find(wt_path))
    keyed_switch(rig5, wt_path, [(1, 0.0), (11, 1.0), (21, 1.0)], 'CONSTANT')
    bpy.context.scene.frame_set(1)   # Playhead at 1 (MCH_OFF inactive at playhead, active at gap start 11!).
    runner5 = SimpleNamespace(target=rig5, copy=rig5, name=rig5.name, request={"between": [11, 21]},
                              work=SimpleNamespace(scene=bpy.context.scene))
    plan5 = SimpleNamespace(roles={n: n for n in body5}, order=())
    try:
        mbc.refuse(runner5, plan5)
        gap_start_refused = None
    except Exception as err:   # noqa: BLE001 - expected refusal at gap start 11.
        gap_start_refused = getattr(err, "fields", None)
    # MUST-6: thresholded driver v >= 0.5 with 0.49999975 -> 0.50000025 Constant step (5e-7 < old 1e-6 EPS) refused,
    # and 5e-7 Bezier handle bump refused, while exact equal 0.3 Bezier passes.
    rig6 = control_rig("ExactSwitch")
    ad6 = rig6.animation_data_create()
    ad6.action = bpy.data.actions.new("ExactAct")
    ad6.action_slot = ad6.action.slots.new('OBJECT', rig6.name)
    rig6.pose.bones["CTRL"]["thr"] = 0.49999975
    drive(rig6.pose.bones["DEF"].constraints[0], "mute", rig6, 'pose.bones["CTRL"]["thr"]', "v >= 0.5")
    c_thr = keyed_switch(rig6, 'pose.bones["CTRL"]["thr"]',
                         [(FIRST, 0.49999975), (11.25, 0.50000025), (11.75, 0.49999975), (LAST, 0.49999975)],
                         'CONSTANT')
    thr_step = mbc.held(c_thr, FIRST, LAST)
    c_bez = keyed_switch(rig6, 'pose.bones["CTRL"]["thr"]', [(FIRST, 0.49999975), (LAST, 0.49999975)], 'BEZIER')
    c_bez.keyframe_points[0].handle_right_type = 'FREE'
    c_bez.keyframe_points[0].handle_right = (5.0, 0.50000025)
    c_bez.update()
    thr_bez = mbc.held(c_bez, FIRST, LAST)
    c_flat03 = keyed_switch(rig6, 'pose.bones["CTRL"]["thr"]', [(FIRST, 0.3), (LAST, 0.3)], 'BEZIER')
    flat03_ok = mbc.held(c_flat03, FIRST, LAST)
    check("deep_switch_dependencies_gap_start_and_exact_constancy",
          transitive_hit == ('data["ik_fk"]', 11.25) and zero_wt_free is None and wt_change_hit == (wt_path, 11.25)
          and gap_start_refused is not None and gap_start_refused.get("channel") == 'pose.bones["CTRL"]["free_sw"]'
          and thr_step == 11.25 and thr_bez == FIRST and flat03_ok is None,
          {"transitive": transitive_hit, "zero_wt_free": zero_wt_free, "wt_change": wt_change_hit,
           "gap_start": gap_start_refused, "thr_step": thr_step, "thr_bez": thr_bez, "flat03": flat03_ok})

    # SHOULD-3 (functional dense-Action check; note Mac 2 is non-benchmark): 1000-frame multi-channel Action.
    import time as _time
    rig_d = control_rig("Dense")
    ad_d = rig_d.animation_data_create()
    ad_d.action = bpy.data.actions.new("DenseAct")
    ad_d.action_slot = ad_d.action.slots.new('OBJECT', rig_d.name)
    bag_d = ad_d.action.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(ad_d.action_slot, ensure=True)
    for bname in ("CTRL", "OTHER", "DEF2"):
        for idx in range(3):
            c = bag_d.fcurves.new('pose.bones["%s"].location' % bname, index=idx)
            c.keyframe_points.add(1000)
            coords = [v for f in range(1, 1001) for v in (float(f), 0.01 * math.sin(f * 0.05 + idx))]
            c.keyframe_points.foreach_set("co", coords)
            c.update()
    t0 = _time.perf_counter()
    sw_d = mbc.switch_change(rig_d, mcr._evaluate(rig_d), {"DEF", "DEF2", "OTHER", "CTRL"}, 400, 424)
    t_sw = _time.perf_counter() - t0
    inside_d = {('pose.bones["CTRL"].location', i): (
        "CTRL", [(float(f), 0.0) for f in range(401, 424)], 0.0, 0.0) for i in range(3)}
    t1 = _time.perf_counter()
    cnt_d, _ = jmb._replace_inside(rig_d, inside_d, 400, 424, {}, fade=True)
    t_merge = _time.perf_counter() - t1
    check("dense_multi_channel_action_functional",
          sw_d is None and cnt_d == 3,
          {"frames": 1000, "channels": 9, "switch_s": round(t_sw, 4), "merge_s": round(t_merge, 4),
           "note": "functional check (non-benchmark host)"})


def _between_run(target, clip, between):
    """Run the real ``BetweenRunner`` (admission checks, rig stage in Slices, apply in Slices with given ``clip``,
    and ``hand_over_ready`` assignment) without invoking the external motion model. Returns (receipt, error,
    rig_stats, apply_stats)."""
    from angelo_agent import (
        job_motion_apply, job_motion_between as jmb, motion_clip, motion_job_safety, motion_revision,
        motion_workspace,
    )
    from angelo_agent.motion_steps import Slices
    r = object.__new__(jmb.BetweenRunner)
    r.target, r.scene, r.name = target, bpy.context.scene, target.name
    r.request = {"between": list(between), "root_motion": "KEEP", "seed": 1}
    r.path_object, r.reach_objects, r.base = None, [], OUT
    r.plan, r.ready, r._reader = None, None, None
    jmb._refuse_curve_forms(target, target.name)
    from angelo_agent.motion_layers import absolute_refused
    if absolute_refused(target):
        raise jmb.refusal(jmb.LAYERED, "VALIDATION", name=target.name)
    jmb._refuse_nla(target, target.name)
    r.work = motion_workspace.Workspace(r.scene)
    r.copy_values, r.basis = r._copy_values(), r._basis()
    r.pose_basis = motion_revision.pose_values(target)
    with r.work.override():
        r.copy = r.work.copy_rig(target, r.copy_values)
    rig_slices = Slices(r._rig_steps(), context=r.work.override).run_here()
    rig_stats = rig_slices.stats()
    if rig_slices.error is not None:
        r.work.close()
        raise rig_slices.error
    r.plan = rig_slices.result
    with r.work.override():
        r.ends = jmb._joint_positions(r.reader(), tuple(between), r.work.scene)
    orig_read = motion_clip.read
    motion_clip.read = lambda _path: clip
    error, receipt, apply_stats = None, None, {}
    try:
        apply_slices = Slices(r._apply_steps({"clip": "given"}), context=r.work.override).run_here()
        r.apply_slices, error, apply_stats = apply_slices, apply_slices.error, apply_slices.stats()
        if error is None:
            try:
                job_motion_apply.hand_over_ready(r, lambda: {'FINISHED'})
                receipt = apply_slices.result
            except motion_job_safety.ApplyFailed as failure:
                error = failure
            except Exception as failure:   # noqa: BLE001 - reported to caller
                error = motion_job_safety.ApplyFailed(failure, r.rollback.undo() if r.rollback else [])
    finally:
        motion_clip.read = orig_read
        if r.work is not None:
            r.work.close()
    return receipt, error, rig_stats, apply_stats


def _pose_diff(rig_a, rig_b, bone_name, frames, scene_b):
    """(max_m, max_deg) between evaluated ``bone_name`` on ``rig_a`` (active scene) and ``rig_b`` (``scene_b``)."""
    main_scene = bpy.context.scene
    max_m = max_deg = 0.0
    for f in frames:
        main_scene.frame_set(f)
        ma = rig_a.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones[bone_name].matrix.copy()
        scene_b.frame_set(f)
        with bpy.context.temp_override(scene=scene_b, view_layer=scene_b.view_layers[0]):
            mb = rig_b.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones[bone_name].matrix.copy()
        max_m = max(max_m, (ma.translation - mb.translation).length)
        ang = ma.to_quaternion().rotation_difference(mb.to_quaternion()).angle
        max_deg = max(max_deg, math.degrees(min(ang, 2.0 * math.pi - ang)))
    return max_m, max_deg


def _clip_slice(start=0, count=26):
    """A ``count``-frame slice of ``real_walk()`` as a ``motion_clip.Clip`` (matching a real ~1 s in-between gap)."""
    from angelo_agent import motion_clip
    from motion_clip_fixtures import real_walk
    header, arrays = real_walk()
    sub = {k: v[start:start + count].copy() for k, v in arrays.items()}
    return motion_clip.from_data(header, sub)


def _walk_on_custom(rig, count=45):
    """Apply a real ``count``-frame 30 fps walk starting at frame 1 onto ``custom_ik_rig`` so In-between fills a real
    matching gap."""
    import motion_job_harness as harness
    bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 30, 1.0
    bpy.context.scene.frame_set(1)
    r = harness.rig_stage(rig)
    receipt, err, _ = harness.apply(r, _clip_slice(0, count))
    assert err is None and receipt is not None, repr(err)
    return rig.animation_data.action, rig.animation_data.action_slot


def f9_regression_cases():
    """Coverage for F9 MUST 1-6, SHOULD 1 & 3 (dense Action real Slices + World unlisted-time contract), and NIT 1."""
    from mathutils import Matrix, Quaternion, Vector
    from angelo_agent import (
        anim_channels, job_motion_between as jmb, motion_between_control as mbc, motion_between_seam as mbs,
        motion_clip, motion_control_bake as bake, motion_control_rig as mcr, motion_layers,
        motion_seam_rotation as msr, motion_workspace, motion_world,
    )
    from angelo_agent.motion_steps import drain
    import motion_job_harness as harness
    from motion_clip_fixtures import real_walk
    from qa_control_rig import custom_ik_rig

    # MUST-1: temporary underlay plays the exact same evaluated pose as active Action for (a) multi-layer with empty
    # active upper layer, (b) muted upper layer with keys active, and (c) partially keyed quaternion.
    rig1 = control_rig("UnderlayLayers")
    ad1 = rig1.animation_data_create()
    act1 = bpy.data.actions.new("UnderlayLayersAct")
    slot1 = act1.slots.new('OBJECT', rig1.name)
    ad1.action, ad1.action_slot = act1, slot1
    base1 = act1.layers.new("Base").strips.new(type='KEYFRAME').channelbag(slot1, ensure=True)
    c1 = base1.fcurves.new('pose.bones["OTHER"].location', index=1)
    c1.keyframe_points.insert(1, 0.0).interpolation = 'LINEAR'
    c1.keyframe_points.insert(21, 0.5).interpolation = 'LINEAR'
    c1.update()
    empty1 = act1.layers.new("Empty")
    empty1.strips.new(type='KEYFRAME')
    act1.layers.active = empty1
    admitted_empty = not motion_layers.absolute_refused(rig1)
    w1a = motion_workspace.Workspace(bpy.context.scene)
    with w1a.override():
        copy1a = w1a.copy_rig(rig1, motion_workspace.values_at(rig1, 1))
        mbs.person_under(copy1a, act1, slot1, 1, 21)
    err_empty_m, _ = _pose_diff(rig1, copy1a, "OTHER", [1, 6, 11, 16, 21], w1a.scene)
    w1a.close()
    muted1 = act1.layers.new("MutedTake")
    muted1.mute = True
    mbag1 = muted1.strips.new(type='KEYFRAME').channelbag(slot1, ensure=True)
    mc1 = mbag1.fcurves.new('pose.bones["OTHER"].location', index=1)
    mc1.keyframe_points.insert(1, 2.0).interpolation = 'LINEAR'
    mc1.keyframe_points.insert(21, 2.0).interpolation = 'LINEAR'
    mc1.update()
    act1.layers.active = muted1
    admitted_muted = not motion_layers.absolute_refused(rig1)
    w1b = motion_workspace.Workspace(bpy.context.scene)
    with w1b.override():
        copy1b = w1b.copy_rig(rig1, motion_workspace.values_at(rig1, 1))
        mbs.person_under(copy1b, act1, slot1, 1, 21)
    err_muted_m, _ = _pose_diff(rig1, copy1b, "OTHER", [1, 6, 11, 16, 21], w1b.scene)
    w1b.close()
    rig1q = control_rig("UnderlayPartialQuat")
    pb1q = rig1q.pose.bones["OTHER"]
    pb1q.rotation_mode = 'QUATERNION'
    pb1q.rotation_quaternion = (math.sqrt(0.5), 0.0, math.sqrt(0.5), 0.0)
    ad1q = rig1q.animation_data_create()
    act1q = bpy.data.actions.new("UnderlayPartialQuatAct")
    slot1q = act1q.slots.new('OBJECT', rig1q.name)
    ad1q.action, ad1q.action_slot = act1q, slot1q
    qbag = act1q.layers.new("Base").strips.new(type='KEYFRAME').channelbag(slot1q, ensure=True)
    qc1 = qbag.fcurves.new('pose.bones["OTHER"].rotation_quaternion', index=1)
    qc1.keyframe_points.insert(1, 0.0).interpolation = 'LINEAR'
    qc1.keyframe_points.insert(21, 0.4).interpolation = 'LINEAR'
    qc1.update()
    w1c = motion_workspace.Workspace(bpy.context.scene)
    with w1c.override():
        copy1c = w1c.copy_rig(rig1q, motion_workspace.values_at(rig1q, 1))
        mbs.person_under(copy1c, act1q, slot1q, 1, 21)
    err_pq_m, err_pq_deg = _pose_diff(rig1q, copy1c, "OTHER", [1, 6, 11, 16, 21], w1c.scene)
    w1c.close()
    check("underlay_matches_active_action_multilayer_and_partial_quaternion",
          admitted_empty and admitted_muted and err_empty_m < 1e-5 and err_muted_m < 1e-5
          and err_pq_deg < 1e-3 and err_pq_m < 1e-5,
          {"err_empty_m": round(err_empty_m, 6), "err_muted_m": round(err_muted_m, 6),
           "err_pq_deg": round(err_pq_deg, 5)})

    # MUST-2: real bake -> seam_neighbors -> played_steps -> _replace_inside -> verify_steps with a Constant
    # quaternion sign change at the last key and small turn approaching it.
    data2 = bpy.data.armatures.new("QuatSignBake")
    rig2 = bpy.data.objects.new("QuatSignBake", data2)
    bpy.context.scene.collection.objects.link(rig2)
    bpy.context.view_layer.objects.active = rig2
    bpy.ops.object.mode_set(mode='EDIT')
    for bname in ("CTRL", "DEF"):
        b = data2.edit_bones.new(bname)
        b.head, b.tail = (0.0, 0.0, 1.0), (0.0, 0.0, 1.3)
    bpy.ops.object.mode_set(mode='OBJECT')
    con2 = rig2.pose.bones["DEF"].constraints.new('COPY_TRANSFORMS')
    con2.target, con2.subtarget = rig2, "CTRL"
    rig2.pose.bones["CTRL"].rotation_mode = 'QUATERNION'
    ad2 = rig2.animation_data_create()
    orig2 = bpy.data.actions.new("QuatSignOrig")
    slot2 = orig2.slots.new('OBJECT', rig2.name)
    ad2.action, ad2.action_slot = orig2, slot2
    bag2 = orig2.layers.new("Base").strips.new(type='KEYFRAME').channelbag(slot2, ensure=True)
    q_end2 = Quaternion((-0.98, 0.2, 0.0, 0.0)).normalized()
    for idx in range(4):
        c = bag2.fcurves.new('pose.bones["CTRL"].rotation_quaternion', index=idx)
        for f, qv, interp in ((1, (1, 0, 0, 0), 'CONSTANT'), (10, (1, 0, 0, 0), 'CONSTANT'),
                              (20, (-1, 0, 0, 0), 'CONSTANT'), (25, tuple(q_end2), 'LINEAR')):
            c.keyframe_points.insert(f, qv[idx]).interpolation = interp
        c.update()
    w2 = motion_workspace.Workspace(bpy.context.scene)
    f0, f1 = 10, 20
    frames2, times2 = list(range(f0, f1 + 1)), mbc.sample_times(f0, f1)
    with w2.override():
        copy2 = w2.copy_rig(rig2, motion_workspace.values_at(rig2, f0))
        under2 = w2.adopt(mbs.person_under(copy2, orig2, slot2, f0, f1))
        rest2 = copy2.data.bones["DEF"].matrix_local.copy()
        des2 = {f: {"DEF": rest2 @ Matrix.Rotation(math.radians(15.0 * math.sin(math.pi * (f - f0) / (f1 - f0))),
                                                   4, 'X')} for f in frames2}
        plan2 = SimpleNamespace(
            rig=copy2, roles={"Hips": "DEF"}, handles={"Hips": "CTRL"}, travel="CTRL",
            role_of={"CTRL": "Hips"}, order=["CTRL"],
            follows={"CTRL": SimpleNamespace(evaluate=False, place=lambda _a: Matrix.Identity(4))},
            offsets={"Hips": Matrix.Identity(4)}, static={"CTRL": Matrix.Identity(4)},
            swing_only=set(), twist_elsewhere=set(), chains={}, positioned=set(),
            modes={}, height=1.7, world=motion_world.static(copy2.matrix_world, 1.0),
        )
        drain(bake.bake_steps(plan2, des2, frames2, scale=False, active_layer=True))
        with msr.seam_neighbors(copy2, rig2, f0, f1):
            baked_played2 = drain(mbs.played_steps(copy2, times2, w2))
        w2.scene.frame_set(19, subframe=0.5)
        ev2 = copy2.evaluated_get(bpy.context.evaluated_depsgraph_get())
        baked_19_5 = math.degrees(ev2.pose.bones["DEF"].matrix.to_quaternion().rotation_difference(
            rest2.to_quaternion()).angle)
        inside2 = jmb._curves_inside(copy2, under2, f0, f1)
        merged2 = w2.adopt(orig2.copy())
        reader2 = w2.copy_rig(rig2)
        reader2.animation_data.action = merged2
        reader2.animation_data.action_slot = merged2.slots.get(slot2.identifier)
        jmb._replace_inside(rig2, inside2, f0, f1, {}, carrier=reader2, fade=False)
        res2 = drain(mbc.verify_steps(plan2, reader2, baked_played2, f0, f1, w2, reference=des2))
    w2.close()
    check("baked_rotation_sequence_normalized_before_seam_sampling",
          res2["ok"] and baked_19_5 < 10.0 and max(res2["inside"]) < 0.1,
          {"ok": res2["ok"], "baked_19_5_deg": round(baked_19_5, 3), "inside": res2["inside"],
           "worst": res2["worst"]})

    # MUST-3: external corrective shape-key driver on a skinned mesh reading a control's Euler channel via SINGLE_PROP.
    # (a) 0 -> 2*pi seam requiring tail shift is refused with the affected channel named, leaving driver untouched.
    rig3 = control_rig("ExtDrvConflict")
    pb3 = rig3.pose.bones["CTRL"]
    pb3.rotation_mode = 'XYZ'
    ad3 = rig3.animation_data_create()
    act3 = bpy.data.actions.new("ExtDrvConflictAct")
    slot3 = act3.slots.new('OBJECT', rig3.name)
    ad3.action, ad3.action_slot = act3, slot3
    for f, ang in ((1, 0.0), (10, 0.0), (20, 2.0 * math.pi), (25, 2.0 * math.pi + 0.3)):
        pb3.rotation_euler = (ang, 0.0, 0.0)
        rig3.keyframe_insert('pose.bones["CTRL"].rotation_euler', frame=f)
    mesh3 = bpy.data.objects.new("SkinConflict", bpy.data.meshes.new("SkinConflict"))
    bpy.context.scene.collection.objects.link(mesh3)
    mesh3.shape_key_add(name="Basis")
    corr3 = mesh3.shape_key_add(name="Corrective")
    drv3 = corr3.driver_add("value").driver
    v3 = drv3.variables.new()
    v3.name, v3.type, v3.targets[0].id = "ang", 'SINGLE_PROP', rig3
    v3.targets[0].data_path = 'pose.bones["CTRL"].rotation_euler[0]'
    drv3.type, drv3.expression = 'SCRIPTED', "min(1.0, max(0.0, ang / 6.2831853))"
    bpy.context.scene.frame_set(25)
    before3 = mesh3.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value
    inside3 = {('pose.bones["CTRL"].rotation_euler', i): ("CTRL", [(f, 0.0) for f in range(11, 20)], 0.0, 0.0)
               for i in range(3)}
    refused3 = None
    try:
        jmb._replace_inside(rig3, inside3, 10, 20, {}, fade=False)
    except ValueError as err:
        refused3 = str(err)
    bpy.context.scene.frame_set(25)
    after3 = mesh3.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value
    # (b) Compatible full In-between through actual hand-over preserves external shape-key driver outside the fill.
    rig3b = custom_ik_rig("ExtDrvHandover")
    rig3b.pose.bones["ctl_Head"].rotation_mode = 'XYZ'
    _walk_on_custom(rig3b, 45)
    # Shift ctl_Head's Euler X by +2*pi across the entire authored walk so an external corrective reads ~2*pi.
    c3b = anim_channels.channelbag(rig3b).fcurves.find('pose.bones["ctl_Head"].rotation_euler', index=0)
    for kp in c3b.keyframe_points:
        kp.co.y += 2.0 * math.pi
        kp.handle_left.y += 2.0 * math.pi
        kp.handle_right.y += 2.0 * math.pi
    c3b.update()
    mesh3b = bpy.data.objects.new("SkinHandover", bpy.data.meshes.new("SkinHandover"))
    bpy.context.scene.collection.objects.link(mesh3b)
    mesh3b.shape_key_add(name="Basis")
    corr3b = mesh3b.shape_key_add(name="Corrective")
    drv3b = corr3b.driver_add("value").driver
    v3b = drv3b.variables.new()
    v3b.name, v3b.type, v3b.targets[0].id = "ang", 'SINGLE_PROP', rig3b
    v3b.targets[0].data_path = 'pose.bones["ctl_Head"].rotation_euler[0]'
    drv3b.type, drv3b.expression = 'SCRIPTED', "min(1.0, max(0.0, ang / 6.2831853))"
    bpy.context.scene.frame_set(35)
    before3b = mesh3b.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value
    rec3b, err3b, _, _ = _between_run(rig3b, _clip_slice(11, 21), (12, 32))
    bpy.context.scene.frame_set(35)
    after3b = mesh3b.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value
    check("external_single_prop_driver_preserved_across_handover",
          refused3 is not None and 'pose.bones["CTRL"].rotation_euler' in refused3
          and abs(after3 - before3) < 1e-4 and err3b is None and rec3b is not None
          and "+ in-between" in rig3b.animation_data.action.name and before3b > 0.8
          and abs(after3b - before3b) < 1e-4,
          {"refused": refused3, "before3": round(before3, 4), "after3": round(after3, 4),
           "err3b": repr(err3b), "before3b": round(before3b, 4), "after3b": round(after3b, 4)})

    # MUST-4: populated muted stash keying world-space Limit Location influence on control rig with object travel,
    # exercised through full BetweenRunner assignment, while Solo/tweak/unmuted/animated-NLA remain refused.
    rig4 = custom_ik_rig("PopStashRig")
    orig4, _ = _walk_on_custom(rig4, 45)
    rig4.location = (0.0, 0.0, 0.0)
    rig4.keyframe_insert("location", frame=1)
    rig4.location = (0.0, 1.0, 0.0)
    rig4.keyframe_insert("location", frame=40)
    lim4 = rig4.pose.bones["PopStashRig_Hips"].constraints.new('LIMIT_LOCATION')
    lim4.owner_space, lim4.use_min_z, lim4.influence = 'WORLD', True, 0.0
    stash_act4 = bpy.data.actions.new("OldPopTake")
    stash_slot4 = stash_act4.slots.new('OBJECT', rig4.name)
    sbag4 = stash_act4.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(stash_slot4, ensure=True)
    sc4 = sbag4.fcurves.new('pose.bones["PopStashRig_Hips"].constraints["%s"].influence' % lim4.name)
    sc4.keyframe_points.insert(1, 0.0)
    sc4.keyframe_points.insert(20, 1.0)
    sc4.update()
    tr4 = rig4.animation_data.nla_tracks.new()
    tr4.name = "[Action Stash]"
    st4 = tr4.strips.new("OldPopTake", 1, stash_act4)
    st4.action_slot = stash_slot4
    tr4.mute = True
    # Also add a populated muted stash on armature data.
    d_act4 = bpy.data.actions.new("OldDataStash")
    d_slot4 = d_act4.slots.new('ARMATURE', rig4.data.name)
    dbag4 = d_act4.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(d_slot4, ensure=True)
    dbag4.fcurves.new('bones["PopStashRig_Hips"].use_inherit_rotation').keyframe_points.insert(1, 1.0)
    dtr4 = rig4.data.animation_data_create().nla_tracks.new()
    dtr4.name = "[Action Stash]"
    dst4 = dtr4.strips.new("OldDataStash", 1, d_act4)
    dst4.action_slot = d_slot4
    dtr4.mute = True
    rec4, err4, _, _ = _between_run(rig4, _clip_slice(11, 21), (12, 32))
    assigned4 = (rig4.animation_data.action != orig4 and "+ in-between" in rig4.animation_data.action.name
                 and orig4.use_fake_user)
    tr4.is_solo = True
    solo4 = motion_world.unbounded(rig4)
    tr4.is_solo, tr4.mute = False, False
    unmuted4 = motion_world.unbounded(rig4)
    tr4.mute = True
    rig4.animation_data.nla_tracks.active = tr4
    tr4.strips[0].select = True
    rig4.animation_data.use_tweak_mode = True
    tweak4 = motion_world.unbounded(rig4)
    rig4.animation_data.use_tweak_mode = False
    rig4.animation_data.action.fcurve_ensure_for_datablock(
        rig4, 'animation_data.nla_tracks["%s"].mute' % tr4.name)
    anim4 = motion_world.unbounded(rig4)
    check("populated_muted_stash_admitted_through_inbetween_assignment",
          err4 is None and rec4 is not None and assigned4 and bool(solo4) and bool(unmuted4)
          and bool(tweak4) and bool(anim4),
          {"err": repr(err4), "assigned": assigned4, "solo": solo4, "unmuted": unmuted4,
           "tweak": tweak4, "anim": anim4})

    # MUST-5 (+ r2 MUST-3): Copy Transforms mix mode honored when pruning in _deps (AFTER_FULL / AFTER / LOCAL owner
    # space keep upstream parent switch; disconnected WORLD REPLACE prunes it; connected child under WORLD REPLACE
    # keeps parent dependency because Blender restores pre-constraint head location after solving), and Armature/
    # PoseBone custom properties are followed only from actual solver reads.
    rig5a = control_rig("MixModeDeps")
    bpy.context.view_layer.objects.active = rig5a
    bpy.ops.object.mode_set(mode='EDIT')
    par5 = rig5a.data.edit_bones.new("PARENT")
    par5.head, par5.tail = (0.0, 0.0, 0.2), (0.0, 0.0, 0.4)
    par5.use_deform = False
    space5 = rig5a.data.edit_bones.new("SPACE_REF")
    space5.head, space5.tail = (1.0, 0.0, 0.0), (1.0, 0.0, 0.3)
    space5.use_deform = False
    rig5a.data.edit_bones["DEF"].parent = par5
    rig5a.data.edit_bones["DEF"].use_connect = False
    bpy.ops.object.mode_set(mode='OBJECT')
    up5 = rig5a.pose.bones["PARENT"].constraints.new('CHILD_OF')
    up5.target, up5.subtarget, up5.influence = rig5a, "SPACE_REF", 0.0
    up5_path = 'pose.bones["PARENT"].constraints["%s"].influence' % up5.name
    ad5a = rig5a.animation_data_create()
    act5a = bpy.data.actions.new("MixModeAct")
    ad5a.action, ad5a.action_slot = act5a, act5a.slots.new('OBJECT', rig5a.name)
    keyed_switch(rig5a, up5_path, [(1, 0.0), (11, 1.0), (21, 0.0)], 'CONSTANT')
    ct5 = rig5a.pose.bones["DEF"].constraints[0]
    ct5.influence = 1.0
    ct5.mix_mode = 'AFTER_FULL'
    bpy.context.scene.frame_set(1)
    hit_after_full = mbc.switch_change(rig5a, mcr._evaluate(rig5a), {"DEF"}, 1, 21)
    ct5.mix_mode = 'AFTER'
    hit_after = mbc.switch_change(rig5a, mcr._evaluate(rig5a), {"DEF"}, 1, 21)
    ct5.mix_mode, ct5.owner_space = 'REPLACE', 'LOCAL'
    hit_local_replace = mbc.switch_change(rig5a, mcr._evaluate(rig5a), {"DEF"}, 1, 21)
    ct5.mix_mode, ct5.owner_space = 'REPLACE', 'WORLD'
    hit_world_replace = mbc.switch_change(rig5a, mcr._evaluate(rig5a), {"DEF"}, 1, 21)
    bpy.context.view_layer.objects.active = rig5a
    bpy.ops.object.mode_set(mode='EDIT')
    rig5a.data.edit_bones["DEF"].head = rig5a.data.edit_bones["PARENT"].tail.copy()
    rig5a.data.edit_bones["DEF"].use_connect = True
    bpy.ops.object.mode_set(mode='OBJECT')
    hit_connected_world_replace = mbc.switch_change(rig5a, mcr._evaluate(rig5a), {"DEF"}, 1, 21)

    rig5b = control_rig("ArmCustomProp")
    add_bone(rig5b, "MCH_IK", (1.0, 0.0, 1.0))
    ik5 = rig5b.pose.bones["DEF"].constraints.new('COPY_LOCATION')
    ik5.target, ik5.subtarget, ik5.influence = rig5b, "MCH_IK", 0.0
    rig5b.data.bones["CTRL"]["ik_only"] = 1.0
    mch_con5 = rig5b.pose.bones["MCH_IK"].constraints.new('LIMIT_SCALE')
    drv5 = mch_con5.driver_add("influence").driver
    v5 = drv5.variables.new()
    v5.name, v5.type = "v", 'SINGLE_PROP'
    v5.targets[0].id_type, v5.targets[0].id = 'ARMATURE', rig5b.data
    v5.targets[0].data_path = 'bones["CTRL"]["ik_only"]'
    drv5.type, drv5.expression = 'SCRIPTED', "v"
    dad5 = rig5b.data.animation_data_create()
    dact5 = bpy.data.actions.new("DataCustomProp")
    dslot5 = dact5.slots.new('ARMATURE', rig5b.data.name)
    dad5.action, dad5.action_slot = dact5, dslot5
    dbag5 = dact5.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(dslot5, ensure=True)
    dc5 = dbag5.fcurves.new('bones["CTRL"]["ik_only"]')
    dc5.keyframe_points.insert(1, 1.0).interpolation = 'LINEAR'
    dc5.keyframe_points.insert(21, 0.0).interpolation = 'LINEAR'
    dc5.update()
    bpy.context.scene.frame_set(1)
    parked_free = mbc.switch_change(rig5b, mcr._evaluate(rig5b), {"DEF", "CTRL"}, 1, 21)
    ik5.influence = 1.0
    active_hit = mbc.switch_change(rig5b, mcr._evaluate(rig5b), {"DEF", "CTRL"}, 1, 21)
    ik5.influence = 0.0
    ad5b = rig5b.animation_data_create()
    act5b = bpy.data.actions.new("ObjAct5b")
    ad5b.action, ad5b.action_slot = act5b, act5b.slots.new('OBJECT', rig5b.name)
    ik5_inf_path = 'pose.bones["DEF"].constraints["%s"].influence' % ik5.name
    keyed_switch(rig5b, ik5_inf_path, [(1, 0.0), (11, 1.0), (21, 0.0)], 'CONSTANT')
    parked_activation_hit = mbc.switch_change(rig5b, mcr._evaluate(rig5b), {"DEF", "CTRL"}, 1, 21)
    check("constraint_mix_mode_and_solver_read_custom_props",
          hit_after_full == (up5_path, 11.0) and hit_after == (up5_path, 11.0)
          and hit_local_replace == (up5_path, 11.0) and hit_world_replace is None
          and hit_connected_world_replace == (up5_path, 11.0)
          and parked_free is None and active_hit == ('data.bones["CTRL"]["ik_only"]', 1.0)
          and parked_activation_hit == (ik5_inf_path, 11.0),
          {"after_full": hit_after_full, "after": hit_after, "local_replace": hit_local_replace,
           "world_replace": hit_world_replace, "connected_world_replace": hit_connected_world_replace,
           "parked_free": parked_free, "active_hit": active_hit, "parked_act": parked_activation_hit})

    # MUST-6: Motion from Words replacement Action keys control scale so switching away to a scaled take and back
    # restores the generated take's scale.
    rig6 = custom_ik_rig("ReplaceScale")
    clip6 = motion_clip.from_data(*real_walk())
    r6 = harness.rig_stage(rig6)
    head_ctrl = r6.plan.handles["Head"]
    rec6, err6, _ = harness.apply(r6, clip6)
    take_a, slot_a = rig6.animation_data.action, rig6.animation_data.action_slot
    take_b = bpy.data.actions.new("ScaledHeadTake")
    slot_b = take_b.slots.new('OBJECT', rig6.name)
    rig6.animation_data.action, rig6.animation_data.action_slot = take_b, slot_b
    rig6.pose.bones[head_ctrl].scale = (2.0, 2.0, 2.0)
    rig6.keyframe_insert('pose.bones["%s"].scale' % head_ctrl, frame=1)
    bpy.context.scene.frame_set(1)
    scale_b = tuple(round(v, 4) for v in rig6.pose.bones[head_ctrl].scale)
    rig6.animation_data.action, rig6.animation_data.action_slot = take_a, slot_a
    bpy.context.scene.frame_set(2)
    bpy.context.scene.frame_set(1)
    scale_back = tuple(round(v, 4) for v in rig6.pose.bones[head_ctrl].scale)
    check("motion_from_words_keeps_control_scale_keys_on_switch_back",
          err6 is None and rec6 is not None and scale_b == (2.0, 2.0, 2.0)
          and all(abs(v - 1.0) < 1e-4 for v in scale_back),
          {"err": repr(err6), "head_ctrl": head_ctrl, "scale_b": scale_b, "scale_back": scale_back})

    # SHOULD-1, SHOULD-3, SHOULD-4, NIT-1: dense 1000-frame multi-channel Action with >= 10 independent switch inputs
    # (crossing the 8-curve yield interval) in a populated scene, verifying deferred user_map walk (0 calls when no
    # rotation tail shift is proposed); World covered-interval & unlisted-time contract; failure_detail clarity.
    scene_props = []
    for i in range(60):
        m_prop = bpy.data.meshes.new("ScenePropMesh_%02d" % i)
        o_prop = bpy.data.objects.new("SceneProp_%02d" % i, m_prop)
        bpy.context.scene.collection.objects.link(o_prop)
        scene_props.append((o_prop, m_prop))
    rig_d = custom_ik_rig("DenseBetween")
    _walk_on_custom(rig_d, 45)
    bag_d = anim_channels.channelbag(rig_d)
    # Expand every baked control curve to 1000 dense keys (frames 1..1000, frames 400..420 matching walk frames 12..32).
    for c in list(bag_d.fcurves):
        vals = [c.evaluate(min(max(12 + (f - 400), 1), 45)) for f in range(1, 1001)]
        while len(c.keyframe_points):
            c.keyframe_points.remove(c.keyframe_points[-1], fast=True)
        c.keyframe_points.add(1000)
        c.keyframe_points.foreach_set("co", [v for f, y in enumerate(vals, 1) for v in (float(f), float(y))])
        c.update()
    sw_c = bag_d.fcurves.new('pose.bones["props"]["ik_fk"]')
    sw_c.keyframe_points.add(1000)
    sw_c.keyframe_points.foreach_set("co", [v for f in range(1, 1001) for v in (float(f), 0.0)])
    for kp in sw_c.keyframe_points:
        kp.interpolation = 'CONSTANT'
    sw_c.update()
    # Add 32 independent keyed/driven switch inputs on reached bones so switch_change_steps crosses several 8-curve
    # batch yields without rebuilding the Python playing-curve index per batch.
    for i in range(32):
        con_d = rig_d.pose.bones["DenseBetween_Hips"].constraints.new('LIMIT_SCALE')
        con_d.name = "DenseSw_%02d" % i
        con_d.influence = 0.0
        prop_name = "sw_%02d" % i
        rig_d.pose.bones["props"][prop_name] = 0.0
        drive(con_d, "influence", rig_d, 'pose.bones["props"]["%s"]' % prop_name, "v")
        sc_d = bag_d.fcurves.new('pose.bones["props"]["%s"]' % prop_name)
        sc_d.keyframe_points.add(1000)
        sc_d.keyframe_points.foreach_set("co", [v for f in range(1, 1001) for v in (float(f), 0.0)])
        for kp in sc_d.keyframe_points:
            kp.interpolation = 'CONSTANT'
        sc_d.update()
    dense_channels = len(bag_d.fcurves)
    # Count deferred user_map walks on (a) a no-shift merge (must be 0) and (b) a shift merge (must be 1), plus
    # count switch yields and playing-curve index scans during the populated-scene dense BetweenRunner run.
    from angelo_agent import motion_between_switches as mbsw
    reader_calls, sw_index_scans, sw_yields = [], [], []
    real_readers = msr._raw_driven_readers
    real_all_sw = mbsw._all_switch_curves
    real_sw_steps = mbsw.switch_change_steps

    def counted_readers(*args, **kwargs):
        reader_calls.append(1)
        return real_readers(*args, **kwargs)

    def counted_all_sw(*args, **kwargs):
        sw_index_scans.append(1)
        return real_all_sw(*args, **kwargs)

    def counted_sw_steps(*args, **kwargs):
        gen = real_sw_steps(*args, **kwargs)
        while True:
            try:
                val = next(gen)
            except StopIteration as stop:
                return stop.value
            sw_yields.append(1)
            yield val

    msr._raw_driven_readers = counted_readers
    mbsw._all_switch_curves = counted_all_sw
    mbsw.switch_change_steps = counted_sw_steps
    try:
        rig_d.pose.bones["ctl_Head"].rotation_mode = 'XYZ'
        no_shift_in = {('pose.bones["ctl_Head"].rotation_euler', i): ("ctl_Head", [(f, 0.0) for f in range(401, 420)],
                                                                      0.0, 0.0) for i in range(3)}
        msr.continuous_merge(rig_d, no_shift_in, {k: (0.0, 0.0) for k in no_shift_in}, 400, 420, fade_ends=False)
        no_shift_um_calls = len(reader_calls)
        shift_own = {('pose.bones["ctl_Head"].rotation_euler', 0): (0.0, 2.0 * math.pi),
                     ('pose.bones["ctl_Head"].rotation_euler', 1): (0.0, 0.0),
                     ('pose.bones["ctl_Head"].rotation_euler', 2): (0.0, 0.0)}
        msr.continuous_merge(rig_d, no_shift_in, shift_own, 400, 420, fade_ends=False)
        with_shift_um_calls = len(reader_calls) - no_shift_um_calls
        rig_d.pose.bones["ctl_Head"].rotation_mode = 'QUATERNION'
        rec_d, err_d, rig_stats_d, apply_stats_d = _between_run(rig_d, _clip_slice(11, 21), (400, 420))
    finally:
        msr._raw_driven_readers = real_readers
        mbsw._all_switch_curves = real_all_sw
        mbsw.switch_change_steps = real_sw_steps
    for o_prop, m_prop in scene_props:
        bpy.data.objects.remove(o_prop)
        bpy.data.meshes.remove(m_prop)
    # SHOULD-3 / SHOULD-4: Elastic curve refuses unlisted times; Linear curve admits in-span (10.5) and refuses
    # outside its covered [10, 11] span (9.0 and 12.0).
    rig_el = control_rig("ElasticScale")
    for f, s in ((10, 1.0), (11, 2.0)):
        rig_el.scale = (s, s, s)
        rig_el.keyframe_insert("scale", frame=f)
    for c in anim_channels.channelbag(rig_el).fcurves:
        c.keyframe_points[0].interpolation = 'LINEAR'
        c.update()
    w_lin = motion_world.of(rig_el, [10.0, 11.0], 1.0)
    lin_in_span_ok = w_lin.stretch(10.5) >= 2.0 - 1e-6
    lin_out_refused = []
    for bad_t in (9.0, 12.0):
        try:
            w_lin.stretch(bad_t)
            lin_out_refused.append(False)
        except ValueError:
            lin_out_refused.append(True)
    for c in anim_channels.channelbag(rig_el).fcurves:
        c.keyframe_points[0].interpolation = 'ELASTIC'
        c.update()
    w_el = motion_world.of(rig_el, [10.0, 10.5, 11.0], 1.0)
    el_listed_ok = w_el.stretch(10.5) > 0.0
    el_unlisted_refused = False
    try:
        w_el.stretch(10.25)
    except ValueError:
        el_unlisted_refused = True
    # NIT-1: endpoint failure vs seamed reference vs interior failure vs bake.
    rig_n = control_rig("NitDetail")
    merged_action(rig_n, None)
    plan_n = Plan(rig_n)
    des_n = played(rig_n, plan_n)
    ref_n = {f: dict(b) for f, b in des_n.items()}
    ref_n[FIRST] = dict(ref_n[FIRST], DEF=Matrix.Translation((0.05, 0.0, 0.0)) @ ref_n[FIRST]["DEF"])
    res_ref_n = drain(mbc.verify_steps(plan_n, rig_n, des_n, FIRST, LAST, SimpleNamespace(scene=bpy.context.scene),
                                       reference=ref_n))
    msg_ref = mbc.failure_detail(res_ref_n)
    res_bake_n = run(rig_n, plan_n, moved(des_n, {"DEF": lambda f: 0.05 if f == (FIRST + LAST) // 2 else 0.0}))
    msg_bake = mbc.failure_detail(res_bake_n)
    check("dense_action_real_between_slices_world_contract_and_failure_detail",
          err_d is None and rec_d is not None and dense_channels >= 100
          and no_shift_um_calls == 0 and with_shift_um_calls == 1
          and len(sw_yields) >= 4 and len(sw_index_scans) == 1
          and lin_in_span_ok and all(lin_out_refused) and el_listed_ok and el_unlisted_refused
          and not res_ref_n["ok"] and "seamed reference" in msg_ref.lower()
          and "beyond its two ends" not in msg_ref.lower() and "distance (world)" in msg_ref
          and not res_bake_n["ok"] and "vs bake beyond its two ends" in msg_bake.lower(),
          {"dense_channels": dense_channels, "no_shift_um_calls": no_shift_um_calls,
           "with_shift_um_calls": with_shift_um_calls, "sw_yields": len(sw_yields),
           "sw_index_scans": len(sw_index_scans), "rig_stats": rig_stats_d, "apply_stats": apply_stats_d,
           "lin_in_span": lin_in_span_ok, "lin_out_refused": lin_out_refused,
           "el_listed": el_listed_ok, "el_unlisted_refused": el_unlisted_refused,
           "msg_ref": msg_ref, "msg_bake": msg_bake})


def _where_func(steps):
    import types
    frame = None
    while steps is not None:
        if not hasattr(steps, "gi_frame") and hasattr(steps, "generator"):
            steps = steps.generator
        frame = getattr(steps, "gi_frame", None) or frame
        inner = getattr(steps, "gi_yieldfrom", None)
        if inner is None and frame is not None:
            inner = frame.f_locals.get("steps")
            inner = inner if isinstance(inner, types.GeneratorType) and inner is not steps else None
        steps = inner
    return "" if frame is None else "%s:%s" % (
        frame.f_code.co_filename.replace("\\", "/").rsplit("/", 1)[-1], frame.f_code.co_name)


def _start_between_sliced(rig, clip, between):
    """Build a real ``BetweenRunner`` advanced through its rig stage with a budget=0 apply ``Slices`` ready to step."""
    from angelo_agent import (
        job_motion_apply, job_motion_between as jmb, motion_clip, motion_revision, motion_steps, motion_workspace,
    )
    from angelo_agent.job_runners import Runner
    r = jmb.BetweenRunner.__new__(jmb.BetweenRunner)
    win = bpy.context.window_manager.windows[0] if bpy.context.window_manager.windows else None
    Runner.__init__(r, win, {"kind": "MOTION", "between": list(between), "seed": 7}, None)
    r.scene, r.target, r.name, r.base, r.identity = bpy.context.scene, rig, rig.name, OUT, "r2"
    r.clip_stem = None
    r.pending = SimpleNamespace(answer={"ok": True, "clip": "given"})
    r.stage, r.ready = "generate", None
    r.work = motion_workspace.Workspace(r.scene)
    r.copy_values = r._copy_values()
    r.basis = job_motion_apply.measured_basis(r)
    r.pose_basis = motion_revision.pose_values(rig)
    with r.work.override():
        r.copy = r.work.copy_rig(rig, r.copy_values)
    rig_slices = motion_steps.Slices(r._rig_steps(), context=r.work.override).run_here()
    assert rig_slices.error is None, repr(rig_slices.error)
    r.plan, r.rig_done = rig_slices.result, True
    with r.work.override():
        r.ends = jmb._joint_positions(r.reader(), tuple(between), r.work.scene)
    r.stage, r.applied_from, r.applying = "apply", 0.0, r.pending.answer
    orig_read = motion_clip.read
    motion_clip.read = lambda _path: clip
    r.apply_slices = motion_steps.Slices(r._apply_steps(r.pending.answer), context=r.work.override, budget=0.0)
    r.apply_slices.tick()
    motion_clip.read = orig_read
    return r


def _advance_to(slices, marker, max_ticks=5000):
    for _ in range(max_ticks):
        if slices.done:
            return False, _where_func(slices.steps)
        where = _where_func(slices.steps)
        if marker in where:
            return True, where
        slices.tick()
    return False, _where_func(slices.steps)


def f9_r2_regression_cases():
    """Coverage for F9 r2 MUST 1, MUST 2, MUST 4, and SHOULD 1."""
    from angelo_agent import (
        anim_channels, job_motion_between as jmb, motion_between_control as mbc, motion_between_switches as mbsw,
        motion_control_rig as mcr, motion_runtime, motion_steps, motion_workspace,
    )
    from qa_control_rig import custom_ik_rig

    # r2 MUST-1: Cancel and file abandonment while suspended in seam playback sampling (played_steps) with >= 8 curves
    # having exterior neighbours must not raise GeneratorExit RuntimeError and must finish worker/workspace cleanup.
    rig_c1 = custom_ik_rig("CancelSeamRig")
    orig_c1, _ = _walk_on_custom(rig_c1, 45)
    r_c1 = _start_between_sliced(rig_c1, _clip_slice(11, 21), (12, 32))
    hit_c1, _ = _advance_to(r_c1.apply_slices, "motion_between_seam.py:played_steps")
    stops_c1, real_stop = [], motion_runtime.stop_all
    motion_runtime.stop_all = lambda: stops_c1.append(True)
    err_c1, status_c1 = None, None
    try:
        r_c1.stop()
        status_c1, _, _ = r_c1.finish(stopped=True)
    except BaseException as exc:   # noqa: BLE001 - captured for check.
        err_c1 = "%s: %s" % (type(exc).__name__, exc)
        if r_c1.work is not None:
            r_c1.work.close()
    finally:
        motion_runtime.stop_all = real_stop
    left_c1 = ([s.name for s in bpy.data.scenes if s.get(motion_workspace.MARK)]
               + [a.name for a in bpy.data.actions if a.get(motion_workspace.MARK)])

    rig_c2 = custom_ik_rig("AbandonSeamRig")
    orig_c2, _ = _walk_on_custom(rig_c2, 45)
    r_c2 = _start_between_sliced(rig_c2, _clip_slice(11, 21), (12, 32))
    hit_c2, _ = _advance_to(r_c2.apply_slices, "motion_between_seam.py:played_steps")
    stops_c2 = []
    motion_runtime.stop_all = lambda: stops_c2.append(True)
    err_c2 = None
    try:
        r_c2.abandon()
    except BaseException as exc:   # noqa: BLE001 - captured for check.
        err_c2 = "%s: %s" % (type(exc).__name__, exc)
        if r_c2.work is not None:
            r_c2.work.close()
    finally:
        motion_runtime.stop_all = real_stop
    left_c2 = ([s.name for s in bpy.data.scenes if s.get(motion_workspace.MARK)]
               + [a.name for a in bpy.data.actions if a.get(motion_workspace.MARK)])
    check("cancel_and_abandon_during_seam_playback_clean",
          hit_c1 and err_c1 is None and len(stops_c1) == 1 and status_c1 == "cancelled" and not left_c1
          and rig_c1.animation_data.action == orig_c1
          and hit_c2 and err_c2 is None and len(stops_c2) == 1 and r_c2.work is None and not left_c2
          and rig_c2.animation_data.action == orig_c2,
          {"hit_c1": hit_c1, "err_c1": err_c1, "stops_c1": len(stops_c1), "status_c1": status_c1, "left_c1": left_c1,
           "hit_c2": hit_c2, "err_c2": err_c2, "stops_c2": len(stops_c2), "work_closed": r_c2.work is None,
           "left_c2": left_c2})

    # r2 MUST-2: corrective shape-key driver using Transform Channel + Transform Space + Auto Euler rotation.
    rig_t1 = control_rig("AutoEulerConflict")
    pb_t1 = rig_t1.pose.bones["CTRL"]
    pb_t1.rotation_mode = 'XYZ'
    ad_t1 = rig_t1.animation_data_create()
    act_t1 = bpy.data.actions.new("AutoEulerConflictAct")
    ad_t1.action, ad_t1.action_slot = act_t1, act_t1.slots.new('OBJECT', rig_t1.name)
    for f, ang in ((1, 0.0), (10, 0.0), (20, 2.0 * math.pi), (25, 2.0 * math.pi + 0.3)):
        pb_t1.rotation_euler = (ang, 0.0, 0.0)
        rig_t1.keyframe_insert('pose.bones["CTRL"].rotation_euler', frame=f)
    mesh_t1 = bpy.data.objects.new("SkinAutoConflict", bpy.data.meshes.new("SkinAutoConflict"))
    bpy.context.scene.collection.objects.link(mesh_t1)
    mesh_t1.shape_key_add(name="Basis")
    corr_t1 = mesh_t1.shape_key_add(name="Corrective")
    drv_t1 = corr_t1.driver_add("value").driver
    v_t1 = drv_t1.variables.new()
    v_t1.name, v_t1.type = "rot_x", 'TRANSFORMS'
    v_t1.targets[0].id, v_t1.targets[0].bone_target = rig_t1, "CTRL"
    v_t1.targets[0].transform_type = 'ROT_X'
    v_t1.targets[0].transform_space = 'TRANSFORM_SPACE'
    v_t1.targets[0].rotation_mode = 'AUTO'
    drv_t1.type, drv_t1.expression = 'SCRIPTED', "min(1.0, max(0.0, rot_x / 6.2831853))"
    bpy.context.scene.frame_set(25)
    before_t1 = mesh_t1.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value
    inside_t1 = {('pose.bones["CTRL"].rotation_euler', i): ("CTRL", [(f, 0.0) for f in range(11, 20)], 0.0, 0.0)
                 for i in range(3)}
    refused_t1 = None
    try:
        jmb._replace_inside(rig_t1, inside_t1, 10, 20, {}, fade=False)
    except ValueError as err:
        refused_t1 = str(err)
    bpy.context.scene.frame_set(25)
    after_t1 = mesh_t1.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value

    rig_t2 = custom_ik_rig("AutoEulerHandover")
    rig_t2.pose.bones["ctl_Head"].rotation_mode = 'XYZ'
    _walk_on_custom(rig_t2, 45)
    c_t2 = anim_channels.channelbag(rig_t2).fcurves.find('pose.bones["ctl_Head"].rotation_euler', index=0)
    for kp in c_t2.keyframe_points:
        kp.co.y += 2.0 * math.pi
        kp.handle_left.y += 2.0 * math.pi
        kp.handle_right.y += 2.0 * math.pi
    c_t2.update()
    mesh_t2 = bpy.data.objects.new("SkinAutoHandover", bpy.data.meshes.new("SkinAutoHandover"))
    bpy.context.scene.collection.objects.link(mesh_t2)
    mesh_t2.shape_key_add(name="Basis")
    corr_t2 = mesh_t2.shape_key_add(name="Corrective")
    drv_t2 = corr_t2.driver_add("value").driver
    v_t2 = drv_t2.variables.new()
    v_t2.name, v_t2.type = "rot_x", 'TRANSFORMS'
    v_t2.targets[0].id, v_t2.targets[0].bone_target = rig_t2, "ctl_Head"
    v_t2.targets[0].transform_type = 'ROT_X'
    v_t2.targets[0].transform_space = 'TRANSFORM_SPACE'
    v_t2.targets[0].rotation_mode = 'AUTO'
    drv_t2.type, drv_t2.expression = 'SCRIPTED', "min(1.0, max(0.0, rot_x / 6.2831853))"
    bpy.context.scene.frame_set(35)
    before_t2 = mesh_t2.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value
    rec_t2, err_t2, _, _ = _between_run(rig_t2, _clip_slice(11, 21), (12, 32))
    bpy.context.scene.frame_set(35)
    after_t2 = mesh_t2.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value
    check("auto_euler_transform_channel_driver_protected_and_preserved",
          refused_t1 is not None and 'pose.bones["CTRL"].rotation_euler' in refused_t1
          and before_t1 > 0.9 and abs(after_t1 - before_t1) < 1e-4
          and err_t2 is None and rec_t2 is not None and "+ in-between" in rig_t2.animation_data.action.name
          and before_t2 > 0.8 and abs(after_t2 - before_t2) < 1e-4,
          {"refused": refused_t1, "before1": round(before_t1, 4), "after1": round(after_t1, 4),
           "err2": repr(err_t2), "before2": round(before_t2, 4), "after2": round(after_t2, 4)})

    # r2 MUST-4: keyed target weight on a zero-influence Armature constraint stays free in steady FK; active Armature
    # constraint checks target weight even when starting at zero; constraint's own influence is always checked.
    rig_a4 = control_rig("ZeroInfArmature")
    add_bone(rig_a4, "ALT_ARM", (1.0, 0.0, 0.0))
    arm4 = rig_a4.pose.bones["DEF"].constraints.new('ARMATURE')
    arm4.influence = 0.0
    t4 = arm4.targets.new()
    t4.target, t4.subtarget, t4.weight = rig_a4, "ALT_ARM", 0.0
    ad_a4 = rig_a4.animation_data_create()
    act_a4 = bpy.data.actions.new("ZeroInfArmAct")
    ad_a4.action, ad_a4.action_slot = act_a4, act_a4.slots.new('OBJECT', rig_a4.name)
    wt4_path = 'pose.bones["DEF"].constraints["%s"].targets[0].weight' % arm4.name
    inf4_path = 'pose.bones["DEF"].constraints["%s"].influence' % arm4.name
    keyed_switch(rig_a4, wt4_path, [(1, 0.0), (11, 1.0), (21, 0.0)], 'CONSTANT')
    bpy.context.scene.frame_set(1)
    hit_arm_off = mbc.switch_change(rig_a4, mcr._evaluate(rig_a4), {"DEF"}, 1, 21)
    arm4.influence = 1.0
    hit_arm_on_zero_start = mbc.switch_change(rig_a4, mcr._evaluate(rig_a4), {"DEF"}, 1, 21)
    arm4.influence = 0.0
    keyed_switch(rig_a4, inf4_path, [(1, 0.0), (11, 1.0), (21, 0.0)], 'CONSTANT')
    hit_arm_inf_anim = mbc.switch_change(rig_a4, mcr._evaluate(rig_a4), {"DEF"}, 1, 21)
    check("zero_influence_armature_target_weight_and_active_zero_start",
          hit_arm_off is None and hit_arm_on_zero_start == (wt4_path, 11.0)
          and hit_arm_inf_anim == (inf4_path, 11.0),
          {"off": hit_arm_off, "on_zero_start": hit_arm_on_zero_start, "inf_anim": hit_arm_inf_anim})

    # r2 SHOULD-1: deleting authored channels during suspended seam prep / switch checks or slot rebind during merge
    # never raises ReferenceError and produces the stale-action failure receipt cleanly.
    rig_s1 = custom_ik_rig("StaleSeamDel")
    orig_s1, _ = _walk_on_custom(rig_s1, 45)
    r_s1 = _start_between_sliced(rig_s1, _clip_slice(11, 21), (12, 32))
    hit_s1, _ = _advance_to(r_s1.apply_slices, "motion_seam_rotation.py:prepare_seam_neighbors_steps")
    bag_s1 = anim_channels.channelbag(rig_s1)
    for fc in list(bag_s1.fcurves)[8:]:
        bag_s1.fcurves.remove(fc)
    r_s1.apply_slices.run_here()
    status_s1, reason_s1, receipt_s1 = r_s1.finish(stopped=False)

    rig_s2 = custom_ik_rig("StaleSwitchDel")
    orig_s2, _ = _walk_on_custom(rig_s2, 45)
    bag_s2 = anim_channels.channelbag(rig_s2)
    sw_fcs = []
    for i in range(12):
        con_s2 = rig_s2.pose.bones["StaleSwitchDel_Hips"].constraints.new('LIMIT_SCALE')
        con_s2.name = "SwDel_%02d" % i
        con_s2.influence = 0.0
        fc = bag_s2.fcurves.new('pose.bones["StaleSwitchDel_Hips"].constraints["%s"].influence' % con_s2.name)
        for f in (1, 12, 32, 45):
            fc.keyframe_points.insert(f, 0.0).interpolation = 'CONSTANT'
        fc.update()
        sw_fcs.append(fc)
    # r3 SHOULD-4: drive switch deletion through the real BetweenRunner and assert the stale-action receipt.
    from angelo_agent import job_motion_apply as jma, motion_clip as mclip, motion_revision as mrev
    from angelo_agent.job_runners import Runner
    r_s2 = jmb.BetweenRunner.__new__(jmb.BetweenRunner)
    win_s2 = bpy.context.window_manager.windows[0] if bpy.context.window_manager.windows else None
    Runner.__init__(r_s2, win_s2, {"kind": "MOTION", "between": [12, 32], "seed": 7}, None)
    r_s2.scene, r_s2.target, r_s2.name, r_s2.base, r_s2.identity = bpy.context.scene, rig_s2, rig_s2.name, OUT, "r3sw"
    r_s2.clip_stem, r_s2.stage, r_s2.ready = None, "generate", None
    r_s2.pending = SimpleNamespace(answer={"ok": True, "clip": "given"})
    r_s2.work = motion_workspace.Workspace(r_s2.scene)
    r_s2.copy_values = r_s2._copy_values()
    r_s2.basis = jma.measured_basis(r_s2)
    r_s2.pose_basis = mrev.pose_values(rig_s2)
    with r_s2.work.override():
        r_s2.copy = r_s2.work.copy_rig(rig_s2, r_s2.copy_values)
    r_s2.rig_slices = motion_steps.Slices(r_s2._rig_steps(), context=r_s2.work.override, budget=0.0)
    hit_s2, _ = _advance_to(r_s2.rig_slices, "motion_between_switches.py:switch_change_steps")
    for fc in sw_fcs[8:]:
        bag_s2.fcurves.remove(fc)
    r_s2.rig_slices.run_here()
    err_s2 = repr(r_s2.rig_slices.error) if r_s2.rig_slices.error is not None else None
    status_s2, reason_s2, receipt_s2 = None, "", {}
    if r_s2.rig_slices.error is None:
        r_s2.plan, r_s2.rig_done = r_s2.rig_slices.result, True
        r_s2.stage, r_s2.applied_from, r_s2.applying = "apply", 0.0, r_s2.pending.answer
        orig_read_s2 = mclip.read
        mclip.read = lambda _path: _clip_slice(11, 21)
        try:
            r_s2.apply_slices = motion_steps.Slices(r_s2._apply_steps(r_s2.pending.answer),
                                                    context=r_s2.work.override).run_here()
        finally:
            mclip.read = orig_read_s2
        status_s2, reason_s2, receipt_s2 = r_s2.finish(stopped=False)
    elif r_s2.work is not None:
        r_s2.work.close()
        r_s2.work = None

    rig_s3 = custom_ik_rig("StaleSlotDel")
    orig_s3, _ = _walk_on_custom(rig_s3, 45)
    r_s3 = _start_between_sliced(rig_s3, _clip_slice(11, 21), (12, 32))
    hit_s3, _ = _advance_to(r_s3.apply_slices, "job_motion_between.py:_replace_inside_steps")
    rig_s3.animation_data.action_slot = None
    orig_s3.slots.remove(orig_s3.slots[0])
    r_s3.apply_slices.run_here()
    status_s3, reason_s3, receipt_s3 = r_s3.finish(stopped=False)
    check("intervening_channel_and_slot_edits_produce_stale_receipt",
          hit_s1 and status_s1 == "failed" and "ReferenceError" not in reason_s1
          and "changed while the motion was being made" in reason_s1 and receipt_s1.get("scene_changed") is False
          and rig_s1.animation_data.action == orig_s1
          and hit_s2 and err_s2 is None and status_s2 == "failed" and "ReferenceError" not in reason_s2
          and "action changed" in reason_s2 and receipt_s2.get("scene_changed") is False
          and rig_s2.animation_data.action == orig_s2 and r_s2.work is None
          and hit_s3 and status_s3 == "failed" and "ReferenceError" not in reason_s3
          and "changed while the motion was being made" in reason_s3 and receipt_s3.get("scene_changed") is False,
          {"hit_s1": hit_s1, "reason_s1": reason_s1, "hit_s2": hit_s2, "err_s2": err_s2,
           "status_s2": status_s2, "reason_s2": reason_s2, "scene_changed_s2": receipt_s2.get("scene_changed"),
           "hit_s3": hit_s3, "reason_s3": reason_s3})


def f9_r3_regression_cases():
    """Coverage for F9 r3 MUST 1 (slot handle binding + verification) and MUST 2 (muted drivers + hand-over recheck)."""
    from angelo_agent import anim_channels, motion_workspace
    from qa_control_rig import custom_ik_rig

    # r3 MUST-1: Rig Hero with two populated Object slots (Walk + Hero), bound to Walk; rename Walk during verify.
    rig_h = custom_ik_rig("Hero")
    act_h, walk_slot = _walk_on_custom(rig_h, 45)
    walk_slot.name_display = "Walk"
    walk_handle = walk_slot.handle
    hero_slot = act_h.slots.new('OBJECT', "Hero")
    hero_handle = hero_slot.handle
    walk_bag = act_h.layers[0].strips[0].channelbag(walk_slot)
    hero_bag = act_h.layers[0].strips[0].channelbag(hero_slot, ensure=True)
    for fc in walk_bag.fcurves:
        nfc = hero_bag.fcurves.new(fc.data_path, index=fc.array_index)
        bump = 0.5 if fc.data_path.endswith(".location") and fc.array_index == 2 else 0.0
        for kp in fc.keyframe_points:
            nkp = nfc.keyframe_points.insert(kp.co.x, kp.co.y + bump, options={'FAST'})
            nkp.interpolation = kp.interpolation
        nfc.update()
    rig_h.animation_data.action_slot = walk_slot
    bpy.context.scene.frame_set(5)
    walk_hips_z = (rig_h.matrix_world @ rig_h.pose.bones["Hero_Hips"].head).z
    rig_h.animation_data.action_slot = hero_slot
    bpy.context.scene.frame_set(5)
    hero_hips_z = (rig_h.matrix_world @ rig_h.pose.bones["Hero_Hips"].head).z
    rig_h.animation_data.action_slot = walk_slot
    bpy.context.scene.frame_set(1)
    r_h = _start_between_sliced(rig_h, _clip_slice(11, 21), (12, 32))
    hit_h, _ = _advance_to(r_h.apply_slices, "motion_between_control.py:verify_steps")
    walk_slot.name_display = "WalkRenamed"
    r_h.apply_slices.run_here()
    st_h, rsn_h, _ = r_h.finish(stopped=False)
    pub_slot = rig_h.animation_data.action_slot
    pub_handle = pub_slot.handle if pub_slot is not None else None
    bpy.context.scene.frame_set(5)
    pub_hips_z = (rig_h.matrix_world @ rig_h.pose.bones["Hero_Hips"].head).z

    # Negative verification guard: if the copied verified slot handle is missing at hand-over, refuse cleanly.
    rig_m = custom_ik_rig("HeroMissing")
    act_m, walk_m = _walk_on_custom(rig_m, 45)
    walk_m.name_display = "Walk"
    walk_m_handle = walk_m.handle
    hero_m = act_m.slots.new('OBJECT', "HeroMissing")
    hero_m_bag = act_m.layers[0].strips[0].channelbag(hero_m, ensure=True)
    for fc in act_m.layers[0].strips[0].channelbag(walk_m).fcurves:
        nfc = hero_m_bag.fcurves.new(fc.data_path, index=fc.array_index)
        for kp in fc.keyframe_points:
            nfc.keyframe_points.insert(kp.co.x, kp.co.y, options={'FAST'})
        nfc.update()
    rig_m.animation_data.action_slot = walk_m
    r_m = _start_between_sliced(rig_m, _clip_slice(11, 21), (12, 32))
    r_m.apply_slices.run_here()
    copied_walk = next(s for s in r_m.ready["action"].slots if s.handle == walk_m_handle)
    r_m.ready["action"].slots.remove(copied_walk)
    st_m, rsn_m, rec_m = r_m.finish(stopped=False)
    check("slot_rename_during_verify_binds_by_handle",
          hit_h and st_h == "done" and "+ in-between" in rig_h.animation_data.action.name
          and pub_handle == walk_handle and pub_handle != hero_handle
          and rig_h.animation_data.action_slot_handle == walk_handle
          and abs(pub_hips_z - walk_hips_z) < 1e-4 and abs(pub_hips_z - hero_hips_z) > 0.3
          and st_m == "failed" and rec_m.get("scene_changed") is False
          and rig_m.animation_data.action == act_m and rig_m.animation_data.action_slot_handle == walk_m_handle,
          {"hit_h": hit_h, "st_h": st_h, "rsn_h": rsn_h, "walk_handle": walk_handle, "hero_handle": hero_handle,
           "pub_handle": pub_handle, "walk_z": round(walk_hips_z, 4), "hero_z": round(hero_hips_z, 4),
           "pub_z": round(pub_hips_z, 4), "st_m": st_m, "rsn_m": rsn_m, "rec_m_sc": rec_m.get("scene_changed")})

    # r3 MUST-2: same whole-turn Auto Euler seam across both mute states + unmuted during verification.
    def make_euler_seam(name, muted):
        rig_e = custom_ik_rig(name)
        rig_e.pose.bones["ctl_Head"].rotation_mode = 'XYZ'
        orig_e, _ = _walk_on_custom(rig_e, 45)
        fc_e = anim_channels.channelbag(rig_e).fcurves.find('pose.bones["ctl_Head"].rotation_euler', index=0)
        for kp in fc_e.keyframe_points:
            if kp.co.x >= 32 - 1e-4:
                kp.co.y += 2.0 * math.pi
                kp.handle_left.y += 2.0 * math.pi
                kp.handle_right.y += 2.0 * math.pi
        fc_e.update()
        mesh_e = bpy.data.objects.new(name + "_Skin", bpy.data.meshes.new(name + "_Skin"))
        bpy.context.scene.collection.objects.link(mesh_e)
        mesh_e.shape_key_add(name="Basis")
        corr_e = mesh_e.shape_key_add(name="Corrective")
        drv_fc = corr_e.driver_add("value")
        drv = drv_fc.driver
        var = drv.variables.new()
        var.name, var.type = "rot_x", 'TRANSFORMS'
        var.targets[0].id, var.targets[0].bone_target = rig_e, "ctl_Head"
        var.targets[0].transform_type = 'ROT_X'
        var.targets[0].transform_space = 'TRANSFORM_SPACE'
        var.targets[0].rotation_mode = 'AUTO'
        drv.type, drv.expression = 'SCRIPTED', "min(1.0, max(0.0, rot_x / 6.2831853))"
        drv_fc.mute = muted
        return rig_e, orig_e, mesh_e, drv_fc

    def corr_at(mesh_e, frame=35):
        bpy.context.scene.frame_set(frame)
        return mesh_e.evaluated_get(bpy.context.evaluated_depsgraph_get()).data.shape_keys.key_blocks["Corrective"].value

    rig_u, orig_u, mesh_u, _ = make_euler_seam("MuteSeamUnmuted", muted=False)
    before_u = corr_at(mesh_u, 35)
    r_u = _start_between_sliced(rig_u, _clip_slice(11, 21), (12, 32))
    r_u.apply_slices.run_here()
    st_u, rsn_u, rec_u = r_u.finish(stopped=False)
    after_u = corr_at(mesh_u, 35)

    rig_mt, _, _, _ = make_euler_seam("MuteSeamMuted", muted=True)
    r_mt = _start_between_sliced(rig_mt, _clip_slice(11, 21), (12, 32))
    r_mt.apply_slices.run_here()
    st_mt, rsn_mt, _ = r_mt.finish(stopped=False)

    rig_v, orig_v, mesh_v, drv_v = make_euler_seam("MuteSeamUnmuteVerify", muted=True)
    r_v = _start_between_sliced(rig_v, _clip_slice(11, 21), (12, 32))
    hit_v, _ = _advance_to(r_v.apply_slices, "motion_between_control.py:verify_steps")
    drv_v.mute = False
    before_v = corr_at(mesh_v, 35)
    r_v.apply_slices.run_here()
    verify_v_ok = (r_v.apply_slices.done and r_v.apply_slices.error is None
                   and isinstance(r_v.apply_slices.result, dict) and "control" in r_v.apply_slices.result)
    st_v, rsn_v, rec_v = r_v.finish(stopped=False)
    after_v = corr_at(mesh_v, 35)
    left_v = ([s.name for s in bpy.data.scenes if s.get(motion_workspace.MARK)]
              + [a.name for a in bpy.data.actions if a.get(motion_workspace.MARK)])
    key_u = mesh_u.data.shape_keys.name
    key_v = mesh_v.data.shape_keys.name
    head_ch = 'pose.bones["ctl_Head"].rotation_euler[0]'
    refusal_u_ok = (head_ch in rsn_u and "shifting its tail by" in rsn_u
                    and ("which is read by a driver on %s" % key_u) in rsn_u)
    refusal_v_ok = (head_ch in rsn_v and "shifting its tail by" in rsn_v
                    and ("which is read by a driver on %s" % key_v) in rsn_v)
    check("muted_auto_euler_driver_allowed_and_unmute_caught_at_handover",
          st_u == "failed" and refusal_u_ok and rec_u.get("scene_changed") is False
          and rig_u.animation_data.action == orig_u
          and before_u > 0.8 and abs(after_u - before_u) < 1e-4
          and st_mt == "done" and "+ in-between" in rig_mt.animation_data.action.name
          and hit_v and verify_v_ok and st_v == "failed" and refusal_v_ok and rec_v.get("scene_changed") is False
          and rig_v.animation_data.action == orig_v and before_v > 0.8 and abs(after_v - before_v) < 1e-4
          and not left_v,
          {"st_u": st_u, "rsn_u": rsn_u, "refusal_u_ok": refusal_u_ok,
           "before_u": round(before_u, 4), "after_u": round(after_u, 4),
           "st_mt": st_mt, "rsn_mt": rsn_mt, "hit_v": hit_v, "verify_v_ok": verify_v_ok,
           "st_v": st_v, "rsn_v": rsn_v, "refusal_v_ok": refusal_v_ok,
           "before_v": round(before_v, 4), "after_v": round(after_v, 4), "left_v": left_v})

    # SHOULD-1 (0055): changing armature-data switch after eight held inputs lands in a post-yield batch resolved via
    # _resolve_batch on rig.data's channelbag and produces a SWITCHES refusal naming both path and frame.
    from angelo_agent import job_motion_between as jmb, motion_between_switches as mbsw
    rig_da = custom_ik_rig("ResumedArmatureSwitch")
    orig_da, _ = _walk_on_custom(rig_da, 45)
    ad_da = rig_da.data.animation_data_create()
    act_da = bpy.data.actions.new("ResumedArmatureSwitchData")
    slot_da = act_da.slots.new('ARMATURE', rig_da.data.name)
    ad_da.action, ad_da.action_slot = act_da, slot_da
    bag_da = act_da.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(slot_da, ensure=True)
    change_prop = "arm_sw_08"
    change_path = 'data["%s"]' % change_prop
    change_frame = 21.5
    for i in range(9):
        prop_name = "arm_sw_%02d" % i
        rig_da.data[prop_name] = 0.0
        con_da = rig_da.pose.bones["ResumedArmatureSwitch_Hips"].constraints.new('LIMIT_SCALE')
        con_da.name = "ArmSw_%02d" % i
        con_da.influence = 0.0
        drv_da = con_da.driver_add("influence").driver
        var_da = drv_da.variables.new()
        var_da.name, var_da.type = "v", 'SINGLE_PROP'
        var_da.targets[0].id_type, var_da.targets[0].id = 'ARMATURE', rig_da.data
        var_da.targets[0].data_path = '["%s"]' % prop_name
        drv_da.type, drv_da.expression = 'SCRIPTED', "v"
        fc_da = bag_da.fcurves.new('["%s"]' % prop_name)
        keys_da = ((1, 0.0), (12, 0.0), (change_frame, 1.0), (32, 1.0), (45, 0.0)) if i == 8 else (
            (1, 0.0), (12, 0.0), (32, 0.0), (45, 0.0))
        for f_da, v_da in keys_da:
            fc_da.keyframe_points.insert(f_da, v_da).interpolation = 'CONSTANT'
        fc_da.update()
    resolve_batches, sw_yields_da = [], []
    real_resolve_da = mbsw._resolve_batch
    real_sw_steps_da = mbsw.switch_change_steps

    def counted_resolve_da(rig_arg, batch_arg):
        resolve_batches.append(list(batch_arg))
        return real_resolve_da(rig_arg, batch_arg)

    def counted_sw_steps_da(*args, **kwargs):
        gen = real_sw_steps_da(*args, **kwargs)
        while True:
            try:
                val = next(gen)
            except StopIteration as stop:
                return stop.value
            sw_yields_da.append(1)
            yield val

    mbsw._resolve_batch = counted_resolve_da
    mbsw.switch_change_steps = counted_sw_steps_da
    refusal_da = None
    try:
        _between_run(rig_da, _clip_slice(11, 21), (12, 32))
    except Exception as err:   # noqa: BLE001 - expected SWITCHES refusal on post-yield armature-data switch.
        refusal_da = err
    finally:
        mbsw._resolve_batch = real_resolve_da
        mbsw.switch_change_steps = real_sw_steps_da
    left_da = ([s.name for s in bpy.data.scenes if s.get(motion_workspace.MARK)]
               + [a.name for a in bpy.data.actions if a.get(motion_workspace.MARK)])
    da_msg = str(refusal_da) if refusal_da is not None else ""
    da_fields = getattr(refusal_da, "fields", None) or {}
    resolved_data_change = any(
        spec[0] == change_path and spec[1] is True for batch in resolve_batches for spec in batch)
    check("changing_armature_data_switch_after_first_batch_refused",
          refusal_da is not None and getattr(refusal_da, "template", None) == jmb.SWITCHES
          and getattr(refusal_da, "code", None) == "VALIDATION"
          and len(sw_yields_da) >= 1 and resolved_data_change
          and da_fields.get("channel") == change_path and da_fields.get("frame") == change_frame
          and change_path in da_msg and str(change_frame) in da_msg
          and rig_da.animation_data.action == orig_da and not left_da,
          {"template_match": getattr(refusal_da, "template", None) == jmb.SWITCHES,
           "code": getattr(refusal_da, "code", None), "fields": da_fields, "msg": da_msg,
           "sw_yields": len(sw_yields_da), "resolve_batches": resolve_batches, "left_da": left_da})


def main():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    merge_cases()
    switch_cases()
    switch_input_cases()
    layer_case()
    seam_cases()
    r5_regression_cases()
    f9_regression_cases()
    f9_r2_regression_cases()
    f9_r3_regression_cases()
    guard_cases()
    object_constraint_case()
    playback_case()
    nla_case()
    linked_case()   # Last: it saves and reopens the file.
    state["success"] = len(state["checks"]) == 50 and all(state["checks"].values())


try:
    main()
except Exception as error:   # noqa: BLE001 - reported, the suite fails.
    state["error"] = "".join(traceback.format_exception(error))
finally:
    state["failed"] = [name for name, ok in state["checks"].items() if not ok]
    (OUT / "motion-between-control.json").write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_BETWEEN_CONTROL", json.dumps({"success": state["success"], "failed": state["failed"]}),
          flush=True)
