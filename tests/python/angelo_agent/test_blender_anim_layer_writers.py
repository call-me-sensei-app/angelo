# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Writers of absolute values with several animation layers (doc/angelo/animation_layers.rst, "RNA and Python"), in
the running app, background, no account, network or GPU:

* one rule on real layers: AI in-betweens (``motion_layers``) and the bakes and held poses
  (``anim_channels.absolute_channelbag``) agree for one layer, a muted single layer, an empty or keyed layer above,
  a muted or zero-influence one, and every solo case; the in-between's curves cover every layer;
* Extract Root Motion checks every action the rig plays before its first write: a layered NLA clip and a linked one
  are refused by name and the active action keeps every key (anim-layers v6 review: the first clip was rewritten,
  then the second refused, with no Undo step);
* a linked Action is refused to every absolute writer (``ACTION_LINKED``), and constant rest keys
  (``motion_workspace.key_constant``) go through the same rule.
Writes anim-layer-writers.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import anim_channels, anim_layers  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layer-writers"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)[:400]


def fresh(end=24):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, end
    return scene


def empty(scene, name="Thing"):
    obj = bpy.data.objects.new(name, None)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def key(obj, path, frame, values, layer=None):
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    bag = anim_layers.channelbag(action, layer or action.layers.active, slot, ensure=True)
    for index, value in enumerate(values):
        curve = bag.fcurves.find(path, index=index) or bag.fcurves.new(path, index=index)
        curve.keyframe_points.insert(frame, value)
        curve.update()
    return bag


def new_layer(obj, name, mix_mode="OFFSET", influence=1.0):
    action, _slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    layer = action.layers.new(name)
    anim_layers.keystrip(action, layer)
    layer.mix_mode, layer.influence = mix_mode, influence
    return layer


def state(action):
    return [(layer.name, layer.mute, layer.solo, round(layer.influence, 4)) for layer in action.layers]


def keys_of(action):
    """Every key of every layer, for a nothing-changed comparison."""
    return [(curve.data_path, curve.array_index, tuple(tuple(point.co) for point in curve.keyframe_points))
            for layer in action.layers for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves]


def one_absolute_rule():
    """AI in-betweens (motion_layers) and the bakes and held poses (anim_channels.absolute_channelbag) read one rule
    on real layers: the bottom layer, while it alone plays for the slot, any number of layers (2.3.0 merge with AI
    Motion; the v6 S8 follow-up's real-Blender check)."""
    from angelo_agent import motion_layers

    def refusal(obj):
        try:
            bag = anim_channels.absolute_channelbag(obj)
        except Exception as error:   # noqa: BLE001  Only ACTION_LAYERED is a refusal; anything else fails the check.
            return getattr(error, "code", None) == "ACTION_LAYERED" or repr(error), None
        return False, bag

    def agree(name, obj, expect):
        refused, bag = refusal(obj)
        base = motion_layers.base_bag(obj)
        check("one_rule_" + name, refused is expect and motion_layers.absolute_refused(obj) is expect
              and (expect or bag == base), [refused, motion_layers.absolute_refused(obj), state(
                  obj.animation_data.action)])
    single = empty(fresh(), "Single")
    key(single, "location", 1, (0, 0, 0))
    agree("one_layer", single, False)
    single.animation_data.action.layers[0].mute = True
    agree("one_muted_layer", single, True)
    obj = empty(bpy.context.scene, "Stack")
    key(obj, "location", 1, (0, 0, 0))
    top = new_layer(obj, "Top")
    agree("empty_layer_above", obj, False)
    key(obj, "location", 5, (0, 0, 1), top)
    agree("keyed_layer_above", obj, True)
    top.mute = True
    agree("muted_layer_above", obj, False)
    top.mute, top.influence = False, 0.0
    agree("zero_influence_above", obj, False)
    top.influence, top.solo = 1.0, True
    agree("only_the_upper_layer_soloed", obj, True)
    bottom = obj.animation_data.action.layers[0]
    bottom.solo = True
    agree("both_soloed_and_keyed", obj, True)
    top.solo = False
    agree("only_the_bottom_layer_soloed", obj, False)
    bags = [anim_layers.channelbag(obj.animation_data.action, layer, obj.animation_data.action_slot)
            for layer in obj.animation_data.action.layers]
    check("motion_curves_cover_every_layer", len(motion_layers.curves(obj)) == sum(len(bag.fcurves) for bag in bags)
          == 6, [len(motion_layers.curves(obj))])


def walking_rig(label):
    from qa_humanoid import humanoid, walk
    roles = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
        side + part for side in ("Left", "Right")
        for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
    names = {role: label + "_" + role for role in roles}
    obj = humanoid(label, names, 1.6, 0, clavicles=True, root=True)
    walk(obj, names)
    return obj, names


def as_clip(obj, action):
    track = obj.animation_data.nla_tracks.new()
    track.strips.new(action.name, 1, action)


def root_motion_checks_every_clip():
    from angelo_agent import root_motion
    from angelo_agent.rig_edit import RigError
    scene = fresh(40)
    obj, names = walking_rig("Walker")
    active = obj.animation_data.action
    layered = active.copy()
    layered.name = "Layered"
    upper = layered.layers.new("Upper")
    anim_layers.keystrip(layered, upper)
    bag = anim_layers.channelbag(layered, upper, layered.slots[0], ensure=True)
    curve = bag.fcurves.new('pose.bones["%s"].location' % names["Hips"], index=0)
    curve.keyframe_points.insert(1, 0.2)
    as_clip(obj, layered)
    # The clip plays its own slot: a second slot keyed in the upper layer, the strip on the first (v7 review: the
    # check read one slot, the bake another).
    other = layered.slots.new('OBJECT', "Other")
    obj.animation_data.nla_tracks[0].strips[0].action_slot = layered.slots[0]
    scene.frame_set(5, subframe=0.25)
    slot, remembered = obj.animation_data.action_slot, obj.animation_data.last_slot_identifier
    before = keys_of(active)
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE')
        refused = None
    except RigError as error:
        refused = list(error.args)
    check("a_layered_clip_is_refused_by_name", refused == ["action_layered", "Layered"], refused)
    check("the_first_clip_keeps_every_key", keys_of(active) == before and obj.animation_data.action == active)
    check("the_rig_keeps_its_slot_and_frame", obj.animation_data.action_slot == slot and
          obj.animation_data.last_slot_identifier == remembered and scene.frame_current == 5
          and abs(scene.frame_subframe - 0.25) < 1e-6, [scene.frame_current, scene.frame_subframe])
    check("the_strips_own_slot_is_the_one_checked", root_motion._destinations(obj)[1] == (layered, layered.slots[0]))
    # Two clips playing two slots of one action are two destinations, each checked by its own slot (v8, v9 reviews).
    split = active.copy()
    split.name = "Split"
    other = split.slots.new('OBJECT', "Other")
    top = split.layers.new("Top")
    anim_layers.keystrip(split, top)
    for track in list(obj.animation_data.nla_tracks):
        obj.animation_data.nla_tracks.remove(track)
    for start, slot in ((1, split.slots[0]), (60, other)):
        obj.animation_data.nla_tracks.new().strips.new("Clip", start, split).action_slot = slot
    hips = 'pose.bones["%s"].location' % names["Hips"]
    anim_layers.channelbag(split, top, other, ensure=True).fcurves.new(hips, index=0).keyframe_points.insert(1, 0.3)
    check("two_slots_of_one_action_are_two_destinations",
          [slot for action, slot in root_motion._destinations(obj) if action == split] == [split.slots[0], other])
    before = keys_of(active), keys_of(split)
    try:   # The first slot is admissible; the second plays its upper-layer curve: refused before any write.
        root_motion.extract_root_motion(obj, 'IN_PLACE')
        refused = None
    except RigError as error:
        refused = list(error.args)
    check("the_second_slot_is_checked_too", refused == ["action_layered", "Split"]
          and (keys_of(active), keys_of(split)) == before, refused)
    top.mute = True   # Now both slots bake: each into its own slot's bottom layer.
    root_motion.extract_root_motion(obj, 'IN_PLACE')
    baked = [anim_layers.channelbag(split, split.layers[0], slot) for slot in (split.slots[0], other)]
    check("each_slot_is_baked_into_its_own_channels", all(bag is not None and bag.fcurves.find(hips, index=0)
                                                          is not None for bag in baked))
    obj.animation_data_clear()
    obj.animation_data_create().action = active   # An active action whose slot the person cleared stays cleared.
    obj.animation_data.action_slot = None
    root_motion.extract_root_motion(obj, 'IN_PLACE')
    check("a_cleared_slot_stays_cleared", obj.animation_data.action == active and obj.animation_data.action_slot is None)
    path = Path(tempfile.mkdtemp()) / "clips.blend"
    library = empty(fresh(40), "Library")
    key(library, "location", 1, (0, 0, 0))
    library.animation_data.action.name = "Borrowed"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    scene = fresh(40)
    obj, names = walking_rig("Walker")
    active = obj.animation_data.action
    with bpy.data.libraries.load(str(path), link=True) as (_source, target):
        target.actions = ["Borrowed"]
    borrowed = bpy.data.actions["Borrowed"]
    as_clip(obj, borrowed)
    before = keys_of(active)
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE')
        refused = None
    except RigError as error:
        refused = list(error.args)
    check("a_linked_clip_is_refused_by_name", refused == ["action_linked", "Borrowed"], refused)
    check("the_first_clip_keeps_every_key_again", keys_of(active) == before)
    holder = empty(scene, "Holder")
    holder.animation_data_create().action = borrowed
    holder.animation_data.action_slot = borrowed.slots[0]
    try:
        anim_channels.absolute_channelbag(holder, ensure=True)
        code = None
    except Exception as error:   # noqa: BLE001  The code is the test.
        code = getattr(error, "code", repr(error))
    check("absolute_writers_refuse_a_linked_action", code == "ACTION_LINKED", code)


def other_writers():
    """Hand grab keys, face capture, Bake Action and the retarget fast path follow the same rule (v7 review)."""
    from bpy_extras import anim_utils
    from angelo_agent import face_rig_capture, face_rig_ops, hand_grab_keys, rig_pose_write
    scene = fresh(24)
    plain = bpy.data.objects.new("Plain", bpy.data.armatures.new("Plain"))
    scene.collection.objects.link(plain)
    bpy.context.view_layer.objects.active = plain
    bpy.ops.object.mode_set(mode='EDIT')
    bone = plain.data.edit_bones.new("Bone")
    bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
    bpy.ops.object.mode_set(mode='OBJECT')
    plain.pose.bones["Bone"].keyframe_insert("location", frame=1)
    was_plain = rig_pose_write.PlainPoses.plain(plain)
    new_layer(plain, "Over")   # Empty and active: the walk below still plays, the active layer has no curves.
    check("a_layered_rig_is_not_read_from_its_curves", was_plain and not rig_pose_write.PlainPoses.plain(plain),
          was_plain)
    obj, names = walking_rig("Grabber")
    new_layer(obj, "Over")
    key(obj, 'pose.bones["%s"].location' % names["Hips"], 3, (0, 0.1, 0), obj.animation_data.action.layers[1])
    try:
        hand_grab_keys.check_keying_preflight(obj)
        code = None
    except Exception as error:   # noqa: BLE001
        code = getattr(error, "code", repr(error))
    check("hand_grab_keys_refuse_a_layered_action", code == "VALIDATION", code)
    mesh = bpy.data.objects.new("Face", bpy.data.meshes.new("Face"))
    scene.collection.objects.link(mesh)
    mesh.data.vertices.add(1)
    mesh.shape_key_add(name="Basis")
    mesh.shape_key_add(name="jawOpen")
    shapes = mesh.data.shape_keys
    action = bpy.data.actions.new("FaceTake")
    shapes.animation_data_create().action = action
    shapes.animation_data.action_slot = action.slots.new(id_type='KEY', name="Key")
    base = action.layers.new("Base")
    anim_layers.keystrip(action, base)
    top = action.layers.new("Top")
    anim_layers.keystrip(action, top)
    curve = anim_layers.channelbag(action, top, shapes.animation_data.action_slot, ensure=True).fcurves.new(
        'key_blocks["jawOpen"].value')
    curve.keyframe_points.insert(1, 0.5)
    try:
        face_rig_ops._linked_action(shapes)
        refused = False
    except face_rig_capture.CaptureError:
        refused = True
    check("face_capture_refuses_a_layered_take_target", refused)
    path = Path(tempfile.mkdtemp()) / "baked.blend"
    library = empty(fresh(24), "Lib")
    key(library, "location", 1, (0, 0, 0))
    library.animation_data.action.name = "LinkedBake"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    holder = empty(fresh(24), "Baker")
    with bpy.data.libraries.load(str(path), link=True) as (_source, target):
        target.actions = ["LinkedBake"]
    try:
        anim_utils.bake_action(holder, action=bpy.data.actions["LinkedBake"], frames=range(1, 3),
                               bake_options=anim_utils.BakeOptions(
                                   only_selected=False, do_pose=False, do_object=True, do_visual_keying=False,
                                   do_constraint_clear=False, do_parents_clear=False, do_clean=False,
                                   do_location=True, do_rotation=True, do_scale=True, do_bbone=False,
                                   do_custom_props=False))
        baked = False
    except RuntimeError as error:
        baked = "linked or overridden" in str(error)
    check("bake_into_a_linked_action_refused", baked)


def sampled_destinations():
    """A curve baked to samples has no keyframe array: every absolute writer refuses it before its first write, and
    natively no key is added beside the samples (v8 review)."""
    from angelo_agent import action_recipes, root_motion
    from angelo_agent.rig_edit import RigError
    scene = fresh(40)
    obj, names = walking_rig("Sampled")
    action = obj.animation_data.action
    curve = anim_layers.channelbag(action, action.layers[0], obj.animation_data.action_slot).fcurves[0]
    curve.convert_to_samples(1, 40)
    before = keys_of(action)
    try:
        root_motion.extract_root_motion(obj, 'IN_PLACE')
        refused = None
    except RigError as error:
        refused = list(error.args)
    check("root_motion_refuses_a_sampled_curve", refused == ["action_sampled", action.name], refused)
    try:
        curve.keyframe_points.add(1)
        added = True
    except RuntimeError:
        added = False
    check("no_key_is_added_beside_samples", not added and len(curve.keyframe_points) == 0
          and curve.keyframe_points.insert(5, 1.0) is None and keys_of(action) == before)
    # Whole-Action readers: a keyed scale below an empty active layer still plays.
    cube = empty(scene, "Scaled")
    key(cube, "scale", 1, (1, 1, 1))
    key(cube, "scale", 10, (2, 2, 2))
    new_layer(cube, "Empty")
    check("a_keyed_scale_below_an_empty_layer_is_animated", action_recipes.scale_facts(cube)["animated_scale"])
    from angelo_agent import rig_pose_write
    plain = bpy.data.objects.new("Muted", bpy.data.armatures.new("Muted"))
    scene.collection.objects.link(plain)
    bpy.context.view_layer.objects.active = plain
    bpy.ops.object.mode_set(mode='EDIT')
    plain.data.edit_bones.new("Bone").tail = (0, 0, 1)
    bpy.ops.object.mode_set(mode='OBJECT')
    plain.pose.bones["Bone"].keyframe_insert("location", frame=1)
    was = rig_pose_write.PlainPoses.plain(plain)
    plain.animation_data.action.layers[0].mute = True
    check("a_muted_single_layer_is_evaluated_not_read", was and not rig_pose_write.PlainPoses.plain(plain), was)


def rest_keys_follow_the_rule():
    from angelo_agent import motion_workspace
    obj = empty(fresh(), "Rest")
    key(obj, "location", 1, (0, 0, 0))
    top = new_layer(obj, "Top")
    key(obj, "location", 5, (0, 0, 1), top)
    try:
        motion_workspace.key_constant(obj, {("rotation_euler", 2): 0.5}, 1)
        code = None
    except Exception as error:   # noqa: BLE001
        code = getattr(error, "code", repr(error))
    check("rest_keys_refused_while_another_layer_plays", code == "ACTION_LAYERED", code)
    top.mute = True
    added = motion_workspace.key_constant(obj, {("rotation_euler", 2): 0.5}, 1)
    base = anim_layers.channelbag(obj.animation_data.action, obj.animation_data.action.layers[0],
                                  obj.animation_data.action_slot)
    check("rest_keys_go_into_the_bottom_layer", added == 1 and base.fcurves.find("rotation_euler", index=2) is not None)


def main():
    try:
        for phase in (one_absolute_rule, root_motion_checks_every_clip, other_writers, sampled_destinations,
                      rest_keys_follow_the_rule):
            REPORT["phase"] = phase.__name__
            try:
                phase()
            except Exception:
                REPORT["details"]["error_" + phase.__name__] = traceback.format_exc()
                REPORT["checks"]["phase_" + phase.__name__] = False
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "anim-layer-writers.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_ANIM_LAYER_WRITERS", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
