# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation layers: the 2.3.0 three-way audit's classes (AUD-AL-03 to AL-09), in the running app, background, no
account, network or GPU (doc/angelo/animation_layers.rst):

* whole-Action readers (AL-04): a bone rename renames every layer's curves; an NLA strip of a layered Action plays the
  whole stack, as the active Action does;
* keying a single (non-array) property into an upper layer is solved through the stack (AL-03);
* only the bottom layer is taken whole: an upper Replace layer over a muted bottom blends by its influence (AL-05);
* a merge that would lose keys refuses natively and in the agent's rules, changing nothing: an upper curve whose
  path does not resolve, a locked or muted lower curve (AL-06);
* the merged layer's Python reference is invalidated (AL-07); a malformed ``keys`` is a validation refusal and the
  operator works with no screen (AL-08);
* an in-between's starting values ignore layers that do not play (AL-09); ``keying_anchor`` refuses another
  Action's slot (AL-10).
Writes anim-layer-audit.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import anim_layers, anim_layers_spec  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layer-audit"))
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


def evaluated(obj, frame, path):
    bpy.context.scene.frame_set(frame)
    value = obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).path_resolve(path)
    return list(value) if hasattr(value, "__len__") else [value]


def close(a, b, eps=1e-4):
    return len(a) == len(b) and all(abs(x - y) <= eps for x, y in zip(a, b))


def keys_of(action):
    return [(layer.name, curve.data_path, curve.array_index, tuple(tuple(p.co) for p in curve.keyframe_points))
            for layer in action.layers for strip in layer.strips for bag in strip.channelbags
            for curve in bag.fcurves]


def whole_action_readers():
    scene = fresh()
    data = bpy.data.armatures.new("Rig")
    rig = bpy.data.objects.new("Rig", data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    bone = data.edit_bones.new("Arm")
    bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
    bpy.ops.object.mode_set(mode='OBJECT')
    key(rig, 'pose.bones["Arm"].location', 1, (0.0, 0.0, 0.0))
    top = new_layer(rig, "Top")
    key(rig, 'pose.bones["Arm"].location', 1, (0.0, 0.5, 0.0), top)
    data.bones["Arm"].name = "Hand"
    paths = {curve.data_path for layer in rig.animation_data.action.layers for strip in layer.strips
             for bag in strip.channelbags for curve in bag.fcurves}
    check("bone_rename_renames_every_layer", paths == {'pose.bones["Hand"].location'}, sorted(paths))

    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (1.0, 0.0, 0.0))
    up = new_layer(obj, "Up", "ADD")
    key(obj, "location", 1, (2.0, 0.0, 0.0), up)
    playing = evaluated(obj, 1, "location")
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    track = obj.animation_data.nla_tracks.new()
    strip = track.strips.new("Clip", 1, action)
    strip.action_slot = slot
    obj.animation_data.action = None
    check("nla_strip_of_a_layered_action_plays_every_layer",
          close(playing, [3.0, 0.0, 0.0]) and close(evaluated(obj, 1, "location"), playing),
          [playing, evaluated(obj, 1, "location")])


def scalar_and_bottom_rules():
    scene = fresh()
    obj = empty(scene)
    obj.empty_display_size = 1.0
    obj.keyframe_insert("empty_display_size", frame=1)
    new_layer(obj, "Top")   # Offset, active.
    obj.empty_display_size = 2.0
    obj.keyframe_insert("empty_display_size", frame=1)
    check("scalar_key_on_a_layer_gives_the_value", close(evaluated(obj, 1, "empty_display_size"), [2.0]),
          evaluated(obj, 1, "empty_display_size"))

    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (5.0, 0.0, 0.0))
    over = new_layer(obj, "Over", "REPLACE", 0.5)
    key(obj, "location", 1, (2.0, 0.0, 0.0), over)
    obj.animation_data.action.layers[0].mute = True
    # Below the upper layer only the property's default (0) plays, so half of 2 is 1: never 2 taken whole.
    check("only_the_bottom_layer_is_taken_whole", close(evaluated(obj, 1, "location"), [1.0, 0.0, 0.0]),
          evaluated(obj, 1, "location"))


def _refused_both_ways(name, obj, layer_name, reason):
    action = obj.animation_data.action
    before = keys_of(action)
    try:
        anim_layers.run(bpy.context, obj, {"operation": "MERGE_DOWN", "layer": layer_name})
        agent = None
    except RefusalError as error:
        agent = error.details.get("reason")
    try:
        action.layers.merge_down(action.layers[layer_name], frame_start=1, frame_end=24)
        native = False
    except RuntimeError:
        native = True
    check(name, agent == reason and native and keys_of(action) == before and len(action.layers) == 2,
          [agent, native])


def merges_keep_every_key():
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    top = new_layer(obj, "Top")
    key(obj, "location", 12, (0.0, 0.0, 1.0), top)
    bag = anim_layers.channelbag(obj.animation_data.action, top, obj.animation_data.action_slot)
    lost = bag.fcurves.new("no_such_property", index=0)
    lost.keyframe_points.insert(1, 1.0)
    _refused_both_ways("merge_refuses_a_path_that_does_not_resolve", obj, "Top", "MERGE_UNRESOLVED")
    bag.fcurves.remove(lost)
    base = anim_layers.channelbag(obj.animation_data.action, obj.animation_data.action.layers[0],
                                  obj.animation_data.action_slot)
    base.fcurves.find("location", index=2).lock = True
    _refused_both_ways("merge_refuses_a_locked_curve_below", obj, "Top", "MERGE_LOCKED")
    base.fcurves.find("location", index=2).lock = False
    base.fcurves.find("location", index=2).mute = True
    _refused_both_ways("merge_refuses_a_muted_curve_below", obj, "Top", "MERGE_LOCKED")
    base.fcurves.find("location", index=2).mute = False
    action = obj.animation_data.action
    keys = action.layers.merge_down(top, frame_start=1, frame_end=24)
    try:
        top.name
        stale = False
    except ReferenceError:
        stale = True
    check("merged_layer_reference_is_invalidated", keys > 0 and stale and len(action.layers) == 1, keys)


def operator_and_spec():
    for raw in ({"operation": "ADD", "layer": "X", "keys": [{}]},
                {"operation": "ADD", "layer": "X", "keys": [{"property": "location", "frames": [[1]]}]},
                {"operation": "ADD", "layer": "X", "keys": {"property": "location"}},
                {"operation": "MERGE_DOWN", "frame_range": ["a", "b"]},
                {"operation": "MOVE", "to_index": "1"},
                {"operation": "SET", "layer": "X", "keys": [{"property": "location", "index": -2,
                                                              "frames": [[1, 0.0]]}]}):
        try:
            anim_layers_spec.canonical(raw)
            code = None
        except RefusalError as error:
            code = error.code
        except Exception as error:   # noqa: BLE001 - the class under test: any other error is the defect.
            code = type(error).__name__
        check("malformed_parameters_are_a_validation_refusal_%s" % json.dumps(raw, sort_keys=True)[:60],
              code == "VALIDATION", code)
    scene = fresh()
    from angelo_agent import anim_layers_ui
    if not hasattr(bpy.types, "ANGELO_OT_anim_layer"):
        anim_layers_ui.register()   # The add-on is not enabled in a factory-startup background run.
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    try:
        result = bpy.ops.angelo.anim_layer(operation='ADD', layer="Top")
    except RuntimeError as error:
        result = str(error)
    check("operator_works_with_no_screen", result == {'FINISHED'} and len(obj.animation_data.action.layers) == 2,
          result)
    try:
        bpy.ops.angelo.anim_layer(operation='SET', layer="Top", keys_json='[{}]')
        refused = False
    except RuntimeError as error:
        refused = "parameters" in str(error)
    check("operator_refuses_malformed_keys", refused)


def inbetween_values_and_slots():
    from angelo_agent import motion_workspace
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (1.0, 0.0, 0.0))
    muted = new_layer(obj, "Muted", "REPLACE")
    key(obj, "location", 1, (5.0, 0.0, 0.0), muted)
    muted.mute = True
    silent = new_layer(obj, "Silent", "REPLACE", 0.0)
    key(obj, "location", 1, (7.0, 0.0, 0.0), silent)
    values = motion_workspace.values_at(obj, 1)
    check("inbetween_values_ignore_layers_that_do_not_play", abs(values.get(("location", 0), 0) - 1.0) < 1e-5,
          values)
    other = bpy.data.actions.new("Other")
    foreign = other.slots.new('OBJECT', "Elsewhere")
    try:
        obj.animation_data.action.layers[1].keying_anchor(slot=foreign, data_path="location", index=0)
        refused = False
    except RuntimeError:
        refused = True
    check("keying_anchor_refuses_another_actions_slot", refused)


def _xs(obj, path="location", index=0):
    return [evaluated(obj, f, path)[index] for f in range(1, 25)]


def merge_all_is_one_pass():
    """Merge All samples the stack as it plays and writes it in one pass (v11 reviews)."""
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (5.0, 0.0, 0.0))
    half = new_layer(obj, "Half", "REPLACE", 0.5)
    key(obj, "location", 1, (4.0, 0.0, 0.0), half)
    key(obj, "location", 24, (6.0, 0.0, 0.0), half)
    plus = new_layer(obj, "Plus", "ADD")
    key(obj, "location", 1, (1.0, 0.0, 0.0), plus)
    action = obj.animation_data.action
    action.layers[0].mute = True   # The lowest playing layer blends over the defaults: X plays 3 at frame 1.
    before = _xs(obj)
    anim_layers.run(bpy.context, obj, {"operation": "FLATTEN"}, bounded=False)
    check("merge_all_over_a_muted_bottom_keeps_playback", all(abs(a - b) < 1e-4 for a, b in zip(before, _xs(obj)))
          and len(action.layers) == 2 and action.layers[0].name == "Half" and action.layers[1].mute,
          [before[:3], _xs(obj)[:3], [layer.name for layer in action.layers]])

    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    for name, mode, x in (("Times", "MULTIPLY", 2.0), ("Over", "REPLACE", 1.0), ("Plus", "ADD", 1.0)):
        key(obj, "location", 1, (x, 0.0, 0.0), new_layer(obj, name, mode))
    action = obj.animation_data.action
    names = [layer.name for layer in action.layers]
    before = _xs(obj)
    try:   # Replace into Multiply over 0 cannot replay 1: refused, changing nothing.
        action.layers.merge_down(action.layers["Over"], frame_start=1, frame_end=24)
        native = False
    except RuntimeError:
        native = True
    check("merge_down_refuses_a_value_the_layer_below_cannot_replay",
          native and [layer.name for layer in action.layers] == names and _xs(obj) == before)
    anim_layers.run(bpy.context, obj, {"operation": "FLATTEN"}, bounded=False)
    check("merge_all_merges_what_pairwise_merges_could_not", len(action.layers) == 1
          and all(abs(a - b) < 1e-4 for a, b in zip(before, _xs(obj))), _xs(obj)[:3])


def merges_replay_or_refuse():
    from math import radians
    from mathutils import Quaternion
    scene = fresh()
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
    new_layer(obj, "Quarter", "OFFSET", 0.25)
    turn = new_layer(obj, "Turn", "OFFSET")
    key(obj, "rotation_quaternion", 1, tuple(Quaternion((1, 0, 0), radians(120))), turn)
    action = obj.animation_data.action
    before = keys_of(action)
    try:   # A quarter of the solved rotation would wrap past half a turn and play -60 degrees.
        action.layers.merge_down(turn, frame_start=1, frame_end=24)
        native = False
    except RuntimeError:
        native = True
    check("merge_down_refuses_a_rotation_that_would_wrap", native and keys_of(action) == before)

    scene = fresh()
    obj = empty(scene)
    key(obj, "hide_render", 1, (0.0,))
    new_layer(obj, "ThreeQuarters", "ADD", 0.75)
    on = new_layer(obj, "On", "REPLACE")
    key(obj, "hide_render", 1, (1.0,), on)
    action = obj.animation_data.action
    before = keys_of(action)
    try:   # 1 1/3 rounds to 1 in a boolean curve, which plays 0.75: refused.
        action.layers.merge_down(on, frame_start=1, frame_end=24)
        native = False
    except RuntimeError:
        native = True
    check("merge_down_refuses_a_rounded_value_that_would_not_replay", native and keys_of(action) == before)

    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    top = new_layer(obj, "Top")
    bag = key(obj, "location", 12, (0.0, 0.0, 1.0), top)
    bag.fcurves.find("location", index=1).mute = True
    _refused_both_ways("merge_refuses_a_muted_curve_in_the_merged_layer", obj, "Top", "MERGE_LOCKED")


def keying_over_a_silent_bottom():
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (5.0, 0.0, 0.0))
    half = new_layer(obj, "Half", "REPLACE", 0.5)
    action = obj.animation_data.action
    action.layers[0].mute = True
    action.layers.active = half
    obj.location = (8.0, 0.0, 0.0)
    obj.keyframe_insert("location", index=0, frame=1)
    check("keying_the_only_playing_upper_layer_gives_the_pose", close(evaluated(obj, 1, "location")[:1], [8.0]),
          evaluated(obj, 1, "location"))

    scene = fresh()
    obj = empty(scene)
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    half = new_layer(obj, "Half", "REPLACE", 0.5)
    for layer, value in ((action.layers[0], 5.0), (half, 1.0)):   # Z only: the bottom's, muted, and Half's.
        curve = anim_layers.channelbag(action, layer, slot, ensure=True).fcurves.new("location", index=2)
        curve.keyframe_points.insert(1, value)
    action.layers[0].mute = True
    new_layer(obj, "Top")
    obj.location.x = 4.0   # X: animated nowhere, at 4.
    anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Top",
                                       "keys": [{"property": "location", "index": 0, "frames": [[1, 0.0]]}]})
    check("a_neutral_key_over_a_silent_bottom_keeps_the_pose", close(evaluated(obj, 1, "location")[:1], [4.0]),
          evaluated(obj, 1, "location"))

    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (5.0, 0.0, 0.0))
    key(obj, "location", 24, (5.0, 0.0, 0.0))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers[0].mute = True   # A single muted layer plays nothing, in a strip as well.
    strip = obj.animation_data.nla_tracks.new().strips.new("Clip", 1, action)
    strip.action_slot = slot
    obj.animation_data.action = None
    obj.location.x = 0.0
    check("nla_strip_of_a_single_muted_layer_plays_nothing", close(evaluated(obj, 12, "location")[:1], [0.0]),
          evaluated(obj, 12, "location"))


def v12_classes():
    """The v12 review's cases."""
    from math import radians
    from mathutils import Quaternion
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    obj.animation_data.action.layers[0].strips[0].channelbag(obj.animation_data.action_slot).fcurves.find(
        "location", index=0).modifiers.new('CYCLES')
    silent = new_layer(obj, "Silent", "REPLACE", 0.0)
    key(obj, "location", 1, (3.0, 0.0, 0.0), silent)
    _refused_both_ways("merge_down_refuses_a_layer_with_no_influence", obj, "Silent", "LAYER_SILENT")
    base = obj.animation_data.action.layers[0].strips[0].channelbag(obj.animation_data.action_slot)
    check("merge_down_refusal_keeps_the_modifier_below", len(base.fcurves.find("location", index=0).modifiers) == 1)

    # A re-key is in the layer's own values, anchored with the layer as it is (v14 review P1: an anchor solved with
    # the new key cancelled it): the same value keeps the pose, another replaces the layer's contribution, so an
    # Offset of 0 shows the value below it.
    for name, value, shown in (("a_neutral_rekey_keeps_the_pose", 2.0, 2.0),
                               ("a_rekey_replaces_the_layers_own_value", 0.0, 0.0)):
        scene = fresh()
        obj = empty(scene)
        action, slot = anim_layers.ensure_action(obj)
        anim_layers.ensure_base(action)
        anim_layers.channelbag(action, action.layers[0], slot, ensure=True).fcurves.new("location", index=2) \
            .keyframe_points.insert(1, 0.0)
        top = new_layer(obj, "Top")
        anim_layers.channelbag(action, top, slot, ensure=True).fcurves.new("location", index=0) \
            .keyframe_points.insert(1, 2.0)
        posed = evaluated(obj, 1, "location")[0]
        anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Top",
                                           "keys": [{"property": "location", "index": 0, "frames": [[1, value]]}]})
        check(name, abs(posed - 2.0) < 1e-4 and close(evaluated(obj, 1, "location")[:1], [shown]),
              [posed, evaluated(obj, 1, "location")])

    scene = fresh()   # A custom property of a bone whose name holds a dot merges (its path resolves).
    data = bpy.data.armatures.new("Rig")
    rig = bpy.data.objects.new("Rig", data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode='EDIT')
    bone = data.edit_bones.new("Hand.L")
    bone.head, bone.tail = (0, 0, 0), (0, 0, 1)
    bpy.ops.object.mode_set(mode='OBJECT')
    rig.pose.bones["Hand.L"]["IK_FK"] = 0.0
    path = 'pose.bones["Hand.L"]["IK_FK"]'
    key(rig, path, 1, (0.0,))
    upper = new_layer(rig, "Switch", "REPLACE")
    key(rig, path, 12, (1.0,), upper)
    try:
        anim_layers.run(bpy.context, rig, {"operation": "MERGE_DOWN", "layer": "Switch"})
        merged = len(rig.animation_data.action.layers) == 1
    except RefusalError as error:
        merged = str(error)
    check("merge_resolves_a_custom_property_on_a_dotted_bone_name", merged is True, merged)

    # A boolean blended to 0.75 plays false, but the Action outputs 0.75, which an NLA blend of it reads (the v15
    # reviews): a curve with Blender's boolean flags keeps whole numbers and cannot hold it, so Merge All refuses
    # with nothing changed.
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    three_quarters = new_layer(obj, "ThreeQuarters", "ADD", 0.75)
    key(obj, "hide_render", 1, (1.0,), three_quarters)
    for layer in obj.animation_data.action.layers:
        for strip in layer.strips:
            for bag in strip.channelbags:
                for fcurve in bag.fcurves:
                    fcurve.update_autoflags(obj)
    before = keys_of(obj.animation_data.action)
    try:
        anim_layers.run(bpy.context, obj, {"operation": "FLATTEN"}, bounded=False)
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    check("merge_all_refuses_a_discrete_fraction_its_curve_cannot_hold", reason == "MERGE_FAILED"
          and keys_of(obj.animation_data.action) == before, reason)

    scene = fresh()   # A promoted Offset layer's quaternion: all four elements of its blend are written.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    key(obj, "location", 1, (5.0, 0.0, 0.0), action.layers[0])
    half = new_layer(obj, "Half", "OFFSET", 0.5)
    anim_layers.channelbag(action, half, slot, ensure=True).fcurves.new("rotation_quaternion", index=1) \
        .keyframe_points.insert(1, Quaternion((1, 0, 0), radians(90))[1])
    top = new_layer(obj, "Top", "REPLACE")
    key(obj, "location", 1, (0.0, 0.0, 1.0), top)
    action.layers[0].mute = True
    before = evaluated(obj, 1, "rotation_quaternion")
    anim_layers.run(bpy.context, obj, {"operation": "FLATTEN"}, bounded=False)
    after = evaluated(obj, 1, "rotation_quaternion")
    check("merge_all_writes_a_promoted_layers_whole_quaternion", close(before, after), [before, after])

    scene = fresh()   # An anchor its layer's mix mode cannot reach is refused, nothing written.
    obj = empty(scene)
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    times = new_layer(obj, "Times", "MULTIPLY")
    anim_layers.channelbag(action, times, slot, ensure=True).fcurves.new("location", index=2) \
        .keyframe_points.insert(1, 1.0)
    action.layers[0].mute = True
    new_layer(obj, "Top")
    obj.location.x = 4.0
    before = keys_of(action)
    try:
        anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Top",
                                           "keys": [{"property": "location", "index": 0, "frames": [[1, 0.0]]}]})
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    check("an_unreachable_anchor_is_refused_with_nothing_written", reason == "ANCHOR_UNREACHABLE"
          and keys_of(action) == before, reason)
    try:
        anim_layers.run(bpy.context, obj, {"operation": "ADD", "layer": "More",
                                           "keys": [{"property": "location", "index": 0, "frames": [[1, 0.0]]}]})
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    check("an_unreachable_anchor_takes_the_new_layer_back_out", reason == "ANCHOR_UNREACHABLE"
          and "More" not in action.layers and keys_of(action) == before, reason)

    scene = fresh()   # A layer above blends the raw quaternion: the merge must replay it with its sign.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
    new_layer(obj, "Half", "OFFSET", 0.5)
    full = new_layer(obj, "Full", "REPLACE")
    key(obj, "rotation_quaternion", 1, (-0.5, 3 ** 0.5 / 2, 0.0, 0.0), full)
    over = new_layer(obj, "Over", "REPLACE", 0.5)
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0), over)
    action = obj.animation_data.action
    before = evaluated(obj, 1, "rotation_quaternion")
    try:
        action.layers.merge_down(full, frame_start=1, frame_end=24)
        merged = True
    except RuntimeError:
        merged = False
    check("merge_down_keeps_what_the_layers_above_play", not merged
          or close(evaluated(obj, 1, "rotation_quaternion"), before, 1e-3), [before, merged])


def main():
    try:
        for phase in (whole_action_readers, scalar_and_bottom_rules, merges_keep_every_key, operator_and_spec,
                      inbetween_values_and_slots, merge_all_is_one_pass, merges_replay_or_refuse,
                      keying_over_a_silent_bottom, v12_classes):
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
    (OUT / "anim-layer-audit.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_ANIM_LAYER_AUDIT", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
