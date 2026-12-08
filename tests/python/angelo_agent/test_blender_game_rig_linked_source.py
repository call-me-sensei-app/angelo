# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Make Game Rig never makes a slot in library data (W-10; doc/angelo/rigging.rst, "Game rig"), in a background
Blender: a control rig, or a library override of a linked rig, playing a source action linked from another file with no
object slot is refused by name before anything is made (no game rig, no new slot in the source); a linked source
that already has an object slot is read as it is, baked into its own game action (its keyed pose, kept in the file)
with its keys and slots unchanged. ``rig_edit.use_action`` refuses the same and leaves the rig's action and slot as
they were. Extract Root Motion leaves a linked clip with no slot alone and refuses a linked clip with one before its
first write. Every value sampling writes is restored raw and last (raw_restore). The linked legacy action (an untyped slot) is test_blender_game_rig_legacy_source's, which needs Git LFS.
Writes game-rig-linked-source.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import traceback
from pathlib import Path

import bpy  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-game-rig-linked-source"))
OUT.mkdir(parents=True, exist_ok=True)
from qa_humanoid import humanoid, walk  # noqa: E402
from angelo_agent import game_rig, root_motion  # noqa: E402
from angelo_agent.rig_edit import RigError, scene_time, set_time, use_action  # noqa: E402


ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
REPORT = {"success": False, "checks": {}, "details": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)[:400]


def library():
    """A file holding two source actions (one with no slot, one with an object slot keyed) and, in a collection, a
    walking control rig for a library override."""
    bpy.ops.wm.read_factory_settings(use_empty=True)
    names = {role: "L_" + role for role in ROLES}
    rigs = bpy.data.collections.new("Rigs")
    bpy.context.scene.collection.children.link(rigs)
    rig = humanoid("Linked", names, 1.6, 0, clavicles=True, root=True)
    for collection in list(rig.users_collection):
        collection.objects.unlink(rig)
    rigs.objects.link(rig)
    walk(rig, names)
    bare = bpy.data.actions.new("Bare")
    bare.use_fake_user = True
    slotted = bpy.data.actions.new("Slotted")   # An object slot keying the control rig's hips: a distinctive pose.
    slotted.use_fake_user = True
    slot = slotted.slots.new('OBJECT', "Holder")
    bag = slotted.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
    for path, index, value in (('pose.bones["C_Hips"].location', 2, 0.3), ('pose.bones["C_Hips"]["ik_fk"]', 0, 1.0)):
        curve = bag.fcurves.new(path, index=index)   # The hips raised, and a switch (as Rigify's IK/FK) set.
        for frame in (1, 24):
            curve.keyframe_points.insert(frame, value)
    path = Path(tempfile.mkdtemp()) / "sources.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    return path


def control(path, name):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    names = {role: "C_" + role for role in ROLES}
    rig = humanoid("Control", names, 1.6, 0, clavicles=True, root=True)
    walk(rig, names)
    rig.pose.bones["C_Hips"]["ik_fk"] = 0.0
    with bpy.data.libraries.load(str(path), link=True) as (source, target):
        target.actions = [name] if name else list(source.actions)
    return rig, (bpy.data.actions[name] if name else next(a for a in bpy.data.actions if a.library is not None))


def counts():
    return (len(bpy.data.objects), len(bpy.data.armatures), len(bpy.data.actions), len(bpy.data.collections))


def keys_of(action):
    return [(c.data_path, c.array_index, tuple(tuple(k.co) for k in c.keyframe_points))
            for layer in action.layers for strip in layer.strips for bag in strip.channelbags for c in bag.fcurves]


def refused(rig, action, label):
    made = counts()
    slots = len(action.slots)
    try:
        game_rig.make_game_rig(rig, 'UNREAL')
        error = None
    except RigError as caught:
        error = list(caught.args)
    check(label + "_refused_by_name", error == ["source_no_slot", action.name], error)
    check(label + "_nothing_made", counts() == made and len(action.slots) == slots, [made, counts()])


def clip(rig, assign):
    """A local clip keying, with values the hand-set pose doesn't have: a hips Euler component, the object's base and
    delta location, one component of a custom float array, a double custom property, a constraint's enum and a
    bone's rotation mode; and the hips' height."""
    pose = rig.pose.bones
    copy = pose["C_Chest"].constraints.new('COPY_TRANSFORMS')
    copy.name, copy.target, copy.subtarget, copy.mix_mode, copy.influence = "Copy", rig, "C_Spine", 'REPLACE', 0.0
    other = next(i.value for i in copy.bl_rna.properties["mix_mode"].enum_items if i.identifier != 'REPLACE')
    quaternion = next(i.value for i in pose["C_Neck"].bl_rna.properties["rotation_mode"].enum_items
                      if i.identifier == 'QUATERNION')
    action = bpy.data.actions.new("Clip")
    slot = action.slots.new('OBJECT', "Clip")
    bag = action.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
    for path, index, value in (('pose.bones["C_Hips"].rotation_euler', 0, 0.5), ('location', 0, 3.0),
                               ('delta_location', 0, 2.0), ('pose.bones["C_Spine"]["weights"]', 1, 0.9),
                               ('["blend"]', 0, 0.5), ('pose.bones["C_Chest"].constraints["Copy"].mix_mode', 0, other),
                               ('pose.bones["C_Neck"].rotation_mode', 0, quaternion),
                               ('pose.bones["C_Hips"].location', 2, 0.3)):
        curve = bag.fcurves.new(path, index=index)
        for frame in (1, 24):
            curve.keyframe_points.insert(frame, float(value))
    rig.animation_data.action = action
    rig.animation_data.action_slot = slot if assign else None
    return action


def hand_pose(rig):
    """The pose an animator left (nothing of it keyed), read back as Blender holds it."""
    pose = rig.pose.bones
    pose["C_Hips"].rotation_mode = 'XYZ'
    pose["C_Hips"].rotation_euler.x = math.radians(270)
    pose["C_Neck"].rotation_mode = 'XYZ'
    pose["C_Neck"].rotation_euler = (0.3, 0.2, 0.1)
    pose["C_Spine"]["weights"] = [0.1, 0.2, 0.3]
    rig["blend"] = 0.1234567890123
    rig.location.x, rig.delta_location.x = 0.25, 0.5
    pose["C_Hips"].location.z = 0.05


def as_left(rig):
    pose = rig.pose.bones
    return {"hips_euler_x": pose["C_Hips"].rotation_euler.x, "base_x": rig.location.x, "delta_x": rig.delta_location.x,
            "weights": pose["C_Spine"]["weights"].to_list(), "weights_type": pose["C_Spine"]["weights"].typecode,
            "blend": rig["blend"], "mix_mode": pose["C_Chest"].constraints["Copy"].mix_mode,
            "neck": (pose["C_Neck"].rotation_mode, tuple(pose["C_Neck"].rotation_euler)),
            "hips_z": pose["C_Hips"].location.z}


def restored_after_sampling(path):
    """Everything the bake's sampling writes comes back as the animator left it: with the clip's slot unassigned (no
    evaluation would put it back) and with it assigned (the time's evaluation would drop an edit not keyed yet), at a
    negative fractional time."""
    for label, assign in (("unassigned", False), ("assigned", True)):
        rig, _slotted = control(path, "Slotted")
        hand_pose(rig)
        action = clip(rig, assign)
        set_time(bpy.context.scene, -1.75)
        hand_pose(rig)   # Again after the time's evaluation: the edit an animator makes and hasn't keyed.
        before = as_left(rig)
        try:
            game_rig.make_game_rig(rig, 'UNREAL')
            error = None
        except RigError as caught:
            error = list(caught.args)
        after = as_left(rig)
        same = before.keys() == after.keys() and all(
            (abs(before[k] - after[k]) < 1e-6 if isinstance(before[k], float) else before[k] == after[k])
            for k in before if k != "neck") and before["neck"][0] == after["neck"][0] and all(
            abs(a - b) < 1e-6 for a, b in zip(before["neck"][1], after["neck"][1]))
        check(f"the_pose_is_left_as_it_was_{label}", error is None and same and after["weights_type"] == 'd'
              and after["weights"] == [0.1, 0.2, 0.3] and after["blend"] == 0.1234567890123,
              [error, before, after])
        slot = rig.animation_data.action_slot
        check(f"the_clip_and_time_are_as_they_were_{label}", rig.animation_data.action == action
              and (slot is not None) == assign and abs(scene_time(bpy.context.scene) + 1.75) < 1e-6,
              [rig.animation_data.action, slot, scene_time(bpy.context.scene)])


def raw_restore():
    """Make Game Rig puts back every value its sampling wrote, raw (W-10 r4/r5): with the clip's slot unassigned, a
    custom double array keyed on one element keeps all its elements, a double keeps its precision, a keyed constraint
    mode and rotation mode their values (the 270 degree Euler under the mode unconverted), base and delta location
    apart, and the scene time -1.75; with the slot assigned, a pose edit not keyed yet survives the final frame
    evaluation, as in Blender."""
    radians = math.radians
    bpy.ops.wm.read_factory_settings(use_empty=True)
    names = {role: "C_" + role for role in ROLES}
    rig = humanoid("Control", names, 1.6, 0, clavicles=True, root=True)
    walk(rig, names)
    hips, spine = rig.pose.bones["C_Hips"], rig.pose.bones["C_Spine"]
    hips["arr"], hips["fine"] = [0.1, 0.2, 0.3], 0.123456789012345
    copy = rig.pose.bones["C_Head"].constraints.new('COPY_TRANSFORMS')
    copy.mix_mode = 'REPLACE'
    spine.rotation_mode, spine.rotation_euler.x = 'XYZ', radians(270)
    rig.location, rig.delta_location = (0.5, 0.0, 0.0), (0.0, 0.25, 0.0)
    clip = bpy.data.actions.new("Clip")
    slot = clip.slots.new('OBJECT', "Control")
    bag = clip.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
    for path, index, value in (('pose.bones["C_Hips"]["arr"]', 1, 9.0), ('pose.bones["C_Hips"]["fine"]', 0, 5.0),
                               ('pose.bones["C_Head"].constraints["%s"].mix_mode' % copy.name, 0, 2.0),
                               ('pose.bones["C_Spine"].rotation_mode', 0, 0.0), ('location', 0, 2.0),
                               ('delta_location', 1, 3.0), ('pose.bones["C_Hips"].location', 2, 0.3)):
        curve = bag.fcurves.new(path, index=index)
        for frame in (1, 24):
            curve.keyframe_points.insert(frame, value)
    rig.animation_data.action = clip
    rig.animation_data.action_slot = None
    scene = bpy.context.scene
    set_time(scene, -1.75)
    try:
        game_rig.make_game_rig(rig, 'UNREAL')
        error = None
    except RigError as caught:
        error = list(caught.args)
    found = {"arr": list(hips["arr"]), "fine": hips["fine"], "mix_mode": copy.mix_mode, "mode": spine.rotation_mode,
             "euler_x": spine.rotation_euler.x, "location": tuple(rig.location), "delta": tuple(rig.delta_location),
             "time": scene_time(scene)}
    check("every_sampled_value_is_restored_raw", error is None and rig.animation_data.action_slot is None
          and found["arr"] == [0.1, 0.2, 0.3] and found["fine"] == 0.123456789012345
          and found["mix_mode"] == 'REPLACE' and found["mode"] == 'XYZ'
          and abs(found["euler_x"] - radians(270)) < 1e-5
          and all(abs(a - b) < 1e-6 for a, b in zip(found["location"] + found["delta"], (0.5, 0, 0, 0, 0.25, 0)))
          and abs(found["time"] + 1.75) < 1e-6, [error, found])   # The time, however Blender splits it.

    bpy.ops.wm.read_factory_settings(use_empty=True)
    rig = humanoid("Control", names, 1.6, 0, clavicles=True, root=True)
    walk(rig, names)   # Its own action and slot assigned: the hips are animated.
    hips = rig.pose.bones["C_Hips"]
    bpy.context.scene.frame_set(5)
    hips.location.z += 0.4   # Moved by hand, not keyed yet.
    edited = hips.location.z
    try:
        game_rig.make_game_rig(rig, 'UNREAL')
        error = None
    except RigError as caught:
        error = list(caught.args)
    check("a_pose_edit_not_keyed_yet_survives", error is None and abs(hips.location.z - edited) < 1e-6,
          [error, edited, hips.location.z])


def main():
    try:
        path = library()
        rig, bare = control(path, "Bare")
        rig.animation_data.nla_tracks.new().strips.new("Bare", 1, bare)
        refused(rig, bare, "linked")
        held = (rig.animation_data.action, rig.animation_data.action_slot)
        try:   # use_action, every caller's route, refuses too, before the rig's action changes.
            use_action(rig, bare)
            direct = None
        except RigError as caught:
            direct = caught.args[0]
        check("use_action_refuses_a_linked_action_without_a_slot", direct == "source_no_slot" and not len(bare.slots))
        check("use_action_refusal_keeps_the_rigs_action",
              (rig.animation_data.action, rig.animation_data.action_slot) == held and held[0] is not None)
        # Extract Root Motion: the linked clip has no slot assigned, so it plays nothing and is left alone.
        walk_keys = keys_of(rig.animation_data.action)
        try:
            moved = root_motion.extract_root_motion(rig, 'IN_PLACE')
        except RigError as caught:
            moved = {"error": list(caught.args)}
        check("root_motion_leaves_a_linked_clip_without_a_slot_alone",
              moved.get("actions") == [held[0].name] and not len(bare.slots), moved)
        check("root_motion_bakes_the_local_action", keys_of(rig.animation_data.action) != walk_keys)
        # A library override of a linked character rig (an override-protected ID) playing a linked source: an
        # override's actions stay linked, so the same rule refuses it, and nothing is made in the library.
        bpy.ops.wm.read_factory_settings(use_empty=True)
        with bpy.data.libraries.load(str(path), link=True) as (_source, target):
            target.collections, target.actions = ["Rigs"], ["Bare"]
        holder = bpy.data.objects.new("RigsInstance", None)
        holder.instance_type, holder.instance_collection = 'COLLECTION', bpy.data.collections["Rigs"]
        bpy.context.scene.collection.objects.link(holder)
        bpy.data.collections["Rigs"].override_hierarchy_create(bpy.context.scene, bpy.context.view_layer,
                                                              do_fully_editable=True)
        override = next((o for o in bpy.data.objects if o.type == 'ARMATURE' and o.override_library), None)
        check("override_made", override is not None, [o.name for o in bpy.data.objects])
        if override is not None:
            bare = bpy.data.actions["Bare"]
            override.animation_data.nla_tracks.new().strips.new("Bare", 1, bare)
            refused(override, bare, "override")
        rig, slotted = control(path, "Slotted")
        rig.animation_data.nla_tracks.new().strips.new("Slotted", 1, slotted)
        before, keys = [s.identifier for s in slotted.slots], keys_of(slotted)
        receipt = game_rig.make_game_rig(rig, 'UNREAL')
        baked = [name for name in receipt.get("actions") or () if name.startswith("Slotted_")]
        check("a_linked_source_with_a_slot_is_read", receipt.get("game_rig") is not None and len(baked) == 1
              and [s.identifier for s in slotted.slots] == before and keys_of(slotted) == keys, receipt.get("actions"))
        bake = bpy.data.actions[baked[0]] if baked else None   # The linked hips offset, 0.3, on the game's pelvis.
        pelvis = {frame: value for path, index, points in (keys_of(bake) if bake else ())
                  if path == 'pose.bones["pelvis"].location' and index == 2 for frame, value in points}
        check("the_linked_sources_pose_is_baked", all(abs(pelvis.get(float(f), 0.0) - 0.3) < 1e-3 for f in (1, 24)),
              pelvis)
        check("every_bake_is_kept_in_the_file", all(bpy.data.actions[name].use_fake_user
                                                     for name in receipt.get("actions") or ()))
        # The linked action active with its slot unassigned: afterwards the slot is still unassigned and the pose (the
        # hips raised by hand) is as it was, never the last value sampled.
        rig, slotted = control(path, "Slotted")
        rig.animation_data.action = slotted
        rig.animation_data.action_slot = None
        hips = rig.pose.bones["C_Hips"]
        hips.location = (0.0, 0.0, 0.05)
        try:
            game_rig.make_game_rig(rig, 'UNREAL')
            error = None
        except RigError as caught:
            error = list(caught.args)
        check("an_unassigned_slot_and_the_pose_are_restored", error is None
              and rig.animation_data.action_slot is None and abs(hips.location.z - 0.05) < 1e-5
              and hips["ik_fk"] == 0.0, [error, tuple(hips.location), hips["ik_fk"]])
        rig, slotted = control(path, "Slotted")
        rig.animation_data.nla_tracks.new().strips.new("Slotted", 1, slotted)
        before, keys = [s.identifier for s in slotted.slots], keys_of(slotted)
        # Extract Root Motion refuses a linked clip that has a slot before it writes the local action.
        strip = rig.animation_data.nla_tracks[-1].strips[0]
        strip.action_slot = slotted.slots[0]
        walk_keys = keys_of(rig.animation_data.action)
        try:
            root_motion.extract_root_motion(rig, 'IN_PLACE')
            code = None
        except RigError as caught:
            code = list(caught.args)
        check("root_motion_refuses_a_linked_clip_before_any_write",
              code == ["action_linked", "Slotted"] and keys_of(rig.animation_data.action) == walk_keys
              and keys_of(slotted) == keys, code)
        restored_after_sampling(path)
        raw_restore()
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "game-rig-linked-source.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_GAME_RIG_LINKED_SOURCE", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
