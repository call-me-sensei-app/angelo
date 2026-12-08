# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation layers: keys, anchors and merges that must leave the rest of the animation as it played (the v13 review
classes; doc/angelo/animation_layers.rst), in the running app, background, no account, network or GPU:

* the agent's keys at another frame leave the frame keyed before as it was; a SET that unmutes a layer anchors with
  the layer as the edit leaves it; an element is refused only for its own unreachable anchor, never another axis's;
  a quaternion anchor whose power would wrap is refused with nothing changed;
* viewport keying re-keys one frame and leaves the layer's other frames as they played;
* an empty curve in the merged layer rewrites nothing below it (the Cycles modifier stays); a discrete value a layer
  above blends raw is refused rather than rounded; Merge All writes a promoted Offset layer's four quaternion curves;
* the v14 classes: a first Offset key adds to the pose; a full Replace layer that supplies the pose is no refusal; a
  quarter-strength quaternion anchor Blender's power reaches is solved; one quaternion element anchors the whole
  rotation; a refused SET keeps keys and their selection; a re-key of an integer the stack shows truncated moves no
  other frame (viewport and agent); merges write only curves that play (a Replace layer's quaternion elements, not an
  empty curve, nor a muted one above, nor an unused slot's muted curve), keep a quaternion's components with their
  sign, and keep a whole discrete sum raw;
* the v15 classes: Merge All refuses a discrete output its curve cannot hold (near-whole 1 - 1/16384, a fraction
  1.75) and Merge Down a contribution a later layer lifts past a boolean's threshold, both with nothing changed; a
  quaternion anchor beyond a 0.05% layer's reach is refused and one within it solved; an empty curve, muted or
  unresolved, blocks neither merge; a refused ADD makes no slot; the agent's Merge All counts only the quaternion
  elements a Replace layer writes, at the key bound's edge;
* the v16 classes: a discrete output is kept exactly (a large integer's 4096.0039 refused by both merges into curves
  keeping whole numbers; 1.75 kept raw by a curve without the flag), a value past reach over a zero blend is not
  solved, and a late refused ADD leaves the slots and the remembered slot name; the bounded receipt counts 2001 keys;
* the v17 classes: viewport keying writes no key for a rotation past its layer's reach; Merge Down replays only the
  elements it writes; an unflagged destination holds Merge Down's 1.75; small angles measured in double precision;
* the v18 classes: a refused viewport key takes its anchors back out; a mirrored scale keys and merges; a single
  quaternion element keyed on an Offset layer writes all four; an integer key its curve cannot hold is refused;
* the v19 classes (viewport keying is a verified transaction): a locked curve, a partial Only Insert Available
  quaternion and a rounding writer are refused with every curve put back; low-influence scales reach through the
  linear branch; an unrelated element never vetoes a Replace key; the agent's new anchor curve holds a fraction; a
  neutral integer re-key keeps its key; Merge Down writes a whole Offset quaternion;
* the v20 classes: a zero-influence layer takes the posed value; an integer the curve rounds, a quaternion past reach
  and an unsolvable anchor are refused; a refused key puts the whole curve back (its flags too); the agent's SET stores
  a fractional anchor; a bottom Offset layer takes an X-only merge as X alone;
* the v21 classes: a full Replace re-key and an anchor a rounding curve cannot hold leave the anchor out; a pose no whole
  anchor reaches is refused; an anchor under Only Insert Needed reports success; NLA-remapped keys play the pose; a
  silent layer stores the pose; a bottom Offset layer keys W alone; an unsolved active key is refused; a refused key
  keeps the curve's own modifier; merges refuse a quaternion the object completes, count one curve into a bottom
  Offset layer and keep a value one float step from its inverse;
* the v22 classes: a refused cycle-aware key leaves no modifier; an anchor its writer rounds, and a partial base
  quaternion's, is taken back out; a W-only re-key writes no part of a whole Offset anchor; a large integer anchor is
  replayed as its curve rounds; Merge Down keeps a destination value its inverse misses;
* the v23 classes: a cycle range completed under Only Insert Needed reports success; a neutral full Replace re-key
  writes no hidden anchor; the agent's SET refuses to anchor part of a quaternion an Offset layer composes;
* the v24 class: the agent's whole quaternion into a full Replace layer needs no anchor;
* the v25 class: an Offset layer animating something else composes no rotation for the agent's SET;
* the v26 classes: Tweak Mode keying with Evaluate Upper Stack (changed Multiply key, neutral discrete re-key under
  Location-only, muted/soloed-out/zero-influence upper layers, upper Add strip, and partial-influence NLA Replace;
  whole-quaternion pass-through with opposite-sign replay), clamped integer raw recovery, and the agent's quaternion
  guard ignoring muted/empty/soloed-out/zero-influence Offset curves while catching an Offset layer receiving anchors.
Writes anim-layer-anchors.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import anim_layers  # noqa: E402
from angelo_agent.refusal_codes import RefusalError  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layer-anchors"))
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



def set_keys(obj, layer, path, index, frame, value, **extra):
    params = {"operation": "SET", "layer": layer, "keys": [{"property": path, "index": index,
                                                            "frames": [[frame, value]]}]}
    params.update(extra)
    try:
        anim_layers.run(bpy.context, obj, params)
        return None
    except RefusalError as error:
        return error.details.get("reason")


def curve(action, layer, slot, path, index):
    return anim_layers.channelbag(action, layer, slot, ensure=True).fcurves.new(path, index=index)


def agent_keys():
    scene = fresh()
    obj = empty(scene)
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    curve(action, action.layers[0], slot, "location", 2).keyframe_points.insert(1, 0.0)
    top = new_layer(obj, "Top")
    curve(action, top, slot, "location", 0).keyframe_points.insert(1, 2.0)
    scene.frame_set(1)
    reason = set_keys(obj, "Top", "location", 0, 12, 0.0)   # Keyed at another frame than the current one.
    check("keys_at_another_frame_leave_the_keyed_frame", reason is None
          and close(evaluated(obj, 1, "location")[:1], [2.0]), [reason, evaluated(obj, 1, "location")])

    scene = fresh()
    obj = empty(scene)
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    curve(action, action.layers[0], slot, "location", 2).keyframe_points.insert(1, 0.0)
    quiet = new_layer(obj, "Quiet")
    quiet.mute = True
    obj.location.x = 4.0
    reason = set_keys(obj, "Quiet", "location", 0, 1, 0.0, mute="OFF")   # Unmuted by the same edit.
    check("a_set_that_unmutes_anchors_as_the_edit_leaves_the_layer", reason is None and not quiet.mute
          and close(evaluated(obj, 1, "location")[:1], [4.0]), [reason, evaluated(obj, 1, "location")])

    scene = fresh()
    obj = empty(scene)
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    curve(action, action.layers[0], slot, "location", 2).keyframe_points.insert(1, 0.0)
    new_layer(obj, "Edit")
    over = new_layer(obj, "Over", "REPLACE")
    curve(action, over, slot, "location", 1).keyframe_points.insert(1, 3.0)   # Y: Replace at 1 has no inverse.
    obj.location.x = 4.0
    reason = set_keys(obj, "Edit", "location", 0, 1, 0.0)
    check("another_axis_never_refuses_an_anchor", reason is None
          and close(evaluated(obj, 1, "location")[:1], [4.0]), [reason, evaluated(obj, 1, "location")])

    from math import radians
    from mathutils import Quaternion
    scene = fresh()
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    curve(action, action.layers[0], slot, "location", 2).keyframe_points.insert(1, 0.0)
    action.layers[0].mute = True
    new_layer(obj, "Quarter", "OFFSET", 0.25)
    curve(action, action.layers["Quarter"], slot, "location", 2).keyframe_points.insert(1, 0.0)
    new_layer(obj, "Top")
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(120))
    before = keys_of(action)
    try:
        anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Top", "keys": [
            {"property": "rotation_quaternion", "index": -1, "frames": [[1, [1.0, 0.0, 0.0, 0.0]]]}]})
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    check("a_wrapping_quaternion_anchor_is_refused_with_nothing_changed", reason == "ANCHOR_UNREACHABLE"
          and keys_of(action) == before, reason)


def same_rotation(a, b, eps=1e-4):
    """Whether two quaternions are one rotation (q and -q)."""
    from mathutils import Quaternion
    return abs(Quaternion(a).normalized().dot(Quaternion(b).normalized())) >= 1.0 - eps


def angle_between(a, b):
    """The rotation angle between two quaternions in double precision, from the scalar and vector parts of
    ``a^-1 b`` (``Quaternion.angle`` reads a float scalar and reports 0 below about 0.02 degrees)."""
    import math
    def unit(q):
        n = math.sqrt(sum(float(x) * float(x) for x in q))
        return [float(x) / n for x in q]
    (aw, ax, ay, az), (bw, bx, by, bz) = unit(a), unit(b)
    w = aw * bw + ax * bx + ay * by + az * bz
    x = aw * bx - ax * bw - ay * bz + az * by
    y = aw * by - ay * bw - az * bx + ax * bz
    z = aw * bz - az * bw - ax * by + ay * bx
    return 2.0 * math.atan2(math.sqrt(x * x + y * y + z * z), abs(w))


def only_z_below(name="Thing"):
    """An object whose bottom layer animates only location Z, so X, rotation and pass_index anchor."""
    scene = fresh()
    obj = empty(scene, name)
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    curve(action, action.layers[0], slot, "location", 2).keyframe_points.insert(1, 0.0)
    scene.frame_set(1)
    return scene, obj, action, slot


def keys_v14():
    """The v14 review's keying cases (review-anim-layers-230-v14-{native,python}-5b74508131a.md)."""
    from math import radians
    from mathutils import Quaternion
    _scene, obj, action, _slot = only_z_below()
    new_layer(obj, "Lift")
    obj.location.x = 4.0
    reason = set_keys(obj, "Lift", "location", 0, 1, 2.0)
    moved = evaluated(obj, 1, "location")[0]
    action.layers["Lift"].mute = True
    check("a_first_offset_key_adds_to_the_pose", reason is None and abs(moved - 6.0) < 1e-4
          and close(evaluated(obj, 1, "location")[:1], [4.0]), [reason, moved, evaluated(obj, 1, "location")])

    _scene, obj, action, slot = only_z_below()
    full = new_layer(obj, "Full", "REPLACE")
    curve(action, full, slot, "location", 0).keyframe_points.insert(12, 4.0)   # Already supplies X = 4 at frame 1.
    obj.location.x = 4.0
    reason = set_keys(obj, "Full", "location", 0, 1, 4.0)
    check("a_full_replace_key_of_the_pose_is_not_refused", reason is None
          and close(evaluated(obj, 1, "location")[:1], [4.0]), [reason, evaluated(obj, 1, "location")])

    _scene, obj, action, slot = only_z_below()
    obj.rotation_mode = 'QUATERNION'
    action.layers[0].mute = True
    new_layer(obj, "Quarter", "OFFSET", 0.25)
    curve(action, action.layers["Quarter"], slot, "location", 2).keyframe_points.insert(1, 0.0)
    new_layer(obj, "Top")
    posed = Quaternion((1, 0, 0), radians(60))
    obj.rotation_quaternion = posed
    try:   # +60 at 25% is the stored +240: Blender's power keeps the stored sign.
        anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Top", "keys": [
            {"property": "rotation_quaternion", "index": -1, "frames": [[1, [1.0, 0.0, 0.0, 0.0]]]}]})
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    shown = evaluated(obj, 1, "rotation_quaternion")
    check("a_reachable_quarter_quaternion_anchor_is_solved", reason is None and same_rotation(shown, posed),
          [reason, shown])

    _scene, obj, action, _slot = only_z_below()
    obj.rotation_mode = 'QUATERNION'
    new_layer(obj, "Fix")
    posed = Quaternion((0, 1, 0), radians(90))
    obj.rotation_quaternion = posed
    reason = set_keys(obj, "Fix", "rotation_quaternion", 1, 1, 0.0)   # One element of an Offset quaternion.
    shown = evaluated(obj, 1, "rotation_quaternion")
    check("one_quaternion_element_anchors_the_whole_rotation", reason is None and same_rotation(shown, posed),
          [reason, shown])

    _scene, obj, action, slot = only_z_below()
    obj.rotation_mode = 'QUATERNION'
    action.layers[0].mute = True
    new_layer(obj, "Quarter", "OFFSET", 0.25)
    curve(action, action.layers["Quarter"], slot, "location", 2).keyframe_points.insert(1, 0.0)
    top = new_layer(obj, "Top")
    x = curve(action, top, slot, "location", 0)
    for frame in (1, 12):
        x.keyframe_points.insert(frame, 1.0)
    x.keyframe_points[1].select_control_point = False
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(120))   # Unreachable at 25%.
    before = keys_of(action)
    selection = [(p.select_control_point, p.select_left_handle, p.select_right_handle) for p in x.keyframe_points]
    try:
        anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Top", "keys": [
            {"property": "location", "index": 0, "frames": [[5, 2.0]]},
            {"property": "rotation_quaternion", "index": -1, "frames": [[1, [1.0, 0.0, 0.0, 0.0]]]}]})
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    after = [(p.select_control_point, p.select_left_handle, p.select_right_handle) for p in x.keyframe_points]
    check("a_refused_set_keeps_keys_and_their_selection", reason == "ANCHOR_UNREACHABLE" and keys_of(action) == before
          and after == selection, [reason, selection, after])

    for route in ("viewport", "agent"):
        scene, obj, action, slot = only_z_below()
        add = new_layer(obj, "Add", "ADD", 0.75)
        index = curve(action, add, slot, "pass_index", 0)
        index.keyframe_points.insert(1, 1.0)
        index.keyframe_points.insert(12, 4.0)
        index.update_autoflags(obj)
        shown = (evaluated(obj, 1, "pass_index")[0], evaluated(obj, 12, "pass_index")[0])
        scene.frame_set(1)
        if route == "viewport":
            obj.keyframe_insert("pass_index", frame=1)   # The I key on the 0 it shows (0.75 truncated).
        else:
            set_keys(obj, "Add", "pass_index", 0, 1, 1.0)   # The layer's own value again.
        again = (evaluated(obj, 1, "pass_index")[0], evaluated(obj, 12, "pass_index")[0])
        check("a_shown_integer_rekey_moves_no_other_frame_" + route, shown == (0, 3) and again == shown,
              [shown, again])

    _scene, obj, action, slot = only_z_below()
    obj.rotation_mode = 'QUATERNION'
    action.layers[0].mute = True
    new_layer(obj, "Quarter", "OFFSET", 0.25)
    curve(action, action.layers["Quarter"], slot, "location", 2).keyframe_points.insert(1, 0.0)
    obj.animation_data.action_slot = None   # Assigned again by the ADD, which is then refused.
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(120))
    names = [layer.name for layer in action.layers]
    try:
        anim_layers.run(bpy.context, obj, {"operation": "ADD", "layer": "Top", "keys": [
            {"property": "rotation_quaternion", "index": -1, "frames": [[1, [1.0, 0.0, 0.0, 0.0]]]}]})
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    check("a_refused_add_leaves_the_slot_and_layers_as_they_were", reason == "ANCHOR_UNREACHABLE"
          and obj.animation_data.action_slot is None and [layer.name for layer in action.layers] == names,
          [reason, obj.animation_data.action_slot, [layer.name for layer in action.layers]])


def viewport_rekey():
    scene = fresh()
    obj = empty(scene)
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    curve(action, action.layers[0], slot, "location", 2).keyframe_points.insert(1, 0.0)
    offset = new_layer(obj, "Offset")
    x = curve(action, offset, slot, "location", 0)
    x.keyframe_points.insert(1, 2.0)
    x.keyframe_points.insert(12, 4.0)
    frame_12 = evaluated(obj, 12, "location")[0]
    evaluated(obj, 1, "location")
    obj.keyframe_insert("location", index=0, frame=1)   # The I key on the value it already has.
    check("viewport_rekey_leaves_other_frames", abs(frame_12 - 4.0) < 1e-4
          and close(evaluated(obj, 12, "location")[:1], [4.0]) and close(evaluated(obj, 1, "location")[:1], [2.0]),
          [frame_12, evaluated(obj, 1, "location"), evaluated(obj, 12, "location")])


def merges_keep_what_they_do_not_merge():
    scene = fresh()
    obj = empty(scene)
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    lower_x = curve(action, action.layers[0], slot, "location", 0)
    lower_x.keyframe_points.insert(1, 1.0)
    lower_x.keyframe_points.insert(5, 2.0)
    lower_x.modifiers.new('CYCLES')
    upper = new_layer(obj, "Upper", "REPLACE")
    curve(action, upper, slot, "location", 0)   # Empty: plays nothing.
    curve(action, upper, slot, "location", 1).keyframe_points.insert(1, 3.0)
    action.layers.merge_down(upper, frame_start=1, frame_end=24)
    kept = action.layers[0].strips[0].channelbag(slot).fcurves.find("location", index=0)
    check("an_empty_merged_curve_rewrites_nothing_below", len(kept.modifiers) == 1 and len(kept.keyframe_points) == 2,
          [len(kept.modifiers), len(kept.keyframe_points)])

    for flagged in (True, False):
        scene = fresh()
        obj = empty(scene)
        key(obj, "hide_render", 1, (0.0,))
        for name, influence in (("Quarter", 0.25), ("ThreeQuarters", 0.75)):
            key(obj, "hide_render", 1, (1.0,), new_layer(obj, name, "ADD", influence))
        action = obj.animation_data.action
        if flagged:   # Blender's boolean flags: the bottom curve keeps whole numbers.
            autoflag(obj)
        before = keys_of(action)
        try:   # The layer above adds 0.75 to the raw 0.25: rounding it to 0 would make the stack play false.
            action.layers.merge_down(action.layers["Quarter"], frame_start=1, frame_end=24)
            native = False
        except RuntimeError:
            native = True
        if flagged:
            check("a_discrete_value_a_layer_above_reads_raw_is_refused", native and keys_of(action) == before)
        else:   # A script's curve without the flag holds 0.25: merged exactly, the stack still plays true.
            held = action.layers[0].strips[0].channelbags[0].fcurves.find("hide_render").evaluate(1)
            check("a_discrete_value_a_curve_holds_raw_is_merged", not native and abs(held - 0.25) < 1e-6
                  and "Quarter" not in [layer.name for layer in action.layers]
                  and bool(evaluated(obj, 1, "hide_render")[0]), [native, held, evaluated(obj, 1, "hide_render")])

    from math import radians
    from mathutils import Quaternion
    scene = fresh()
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    curve(action, action.layers[0], slot, "location", 0).keyframe_points.insert(1, 5.0)
    half = new_layer(obj, "Half", "OFFSET", 0.5)
    q = curve(action, half, slot, "rotation_quaternion", 1)
    q.keyframe_points.insert(1, Quaternion((1, 0, 0), radians(90))[1])
    q.keyframe_points.insert(24, 0.0)
    key(obj, "location", 1, (0.0, 0.0, 1.0), new_layer(obj, "Top", "REPLACE"))
    action.layers[0].mute = True
    before = [evaluated(obj, f, "rotation_quaternion") for f in (1, 12, 24)]
    anim_layers.run(bpy.context, obj, {"operation": "FLATTEN"}, bounded=False)
    bag = action.layers[0].strips[0].channelbag(slot)
    after = [evaluated(obj, f, "rotation_quaternion") for f in (1, 12, 24)]
    check("merge_all_writes_the_promoted_quaternions_four_curves", action.layers[0].name == "Half"
          and all(bag.fcurves.find("rotation_quaternion", index=i) for i in range(4))
          and all(close(a, b, 1e-3) for a, b in zip(before, after)), [before, after])


def run_reason(obj, params):
    try:
        anim_layers.run(bpy.context, obj, params, bounded=False)
        return None
    except RefusalError as error:
        return error.details.get("reason")


def merges_v14():
    """The v14 review's merge cases: write sets from curves that play, a quaternion's components kept with their
    sign, a whole discrete sum kept raw."""
    from math import radians
    from mathutils import Quaternion
    _scene, obj, action, slot = only_z_below()
    obj.rotation_mode = 'QUATERNION'
    w = None
    for i, value in enumerate((1.0, 0.0, 0.0, 0.0)):
        c = curve(action, action.layers[0], slot, "rotation_quaternion", i)
        c.keyframe_points.insert(1, value)
        c.keyframe_points.insert(24, value)
        w = w or c
    w.modifiers.new('CYCLES')
    over = new_layer(obj, "Over", "REPLACE", 0.5)
    curve(action, over, slot, "rotation_quaternion", 1).keyframe_points.insert(1, 0.2)
    reason = run_reason(obj, {"operation": "FLATTEN"})
    kept = action.layers[0].strips[0].channelbag(slot).fcurves.find("rotation_quaternion", index=0)
    check("merge_all_writes_only_the_quaternion_elements_a_replace_layer_keys", reason is None
          and len(kept.modifiers) == 1 and len(kept.keyframe_points) == 2, [reason, len(kept.modifiers)])

    _scene, obj, action, slot = only_z_below()
    lower_x = curve(action, action.layers[0], slot, "location", 0)
    for frame, value in ((1, 1.0), (5, 2.0)):
        lower_x.keyframe_points.insert(frame, value)
    lower_x.modifiers.new('CYCLES')
    upper = new_layer(obj, "Upper", "REPLACE")
    curve(action, upper, slot, "location", 0)   # Empty: plays nothing.
    curve(action, upper, slot, "location", 1).keyframe_points.insert(1, 3.0)
    reason = run_reason(obj, {"operation": "FLATTEN"})
    kept = action.layers[0].strips[0].channelbag(slot).fcurves.find("location", index=0)
    check("merge_all_leaves_a_curve_an_empty_one_above_does_not_play", reason is None and len(kept.modifiers) == 1
          and len(kept.keyframe_points) == 2, [reason, len(kept.modifiers), len(kept.keyframe_points)])

    _scene, obj, action, slot = only_z_below()
    locked = curve(action, action.layers[0], slot, "location", 0)
    locked.keyframe_points.insert(1, 1.0)
    locked.lock = True
    upper = new_layer(obj, "Upper", "ADD")
    curve(action, upper, slot, "location", 0)   # Empty: writes nothing into the locked X.
    curve(action, upper, slot, "location", 1).keyframe_points.insert(1, 3.0)
    muted_above = new_layer(obj, "Muted", "ADD")
    vis = curve(action, muted_above, slot, "hide_render", 0)
    vis.keyframe_points.insert(1, 1.0)
    vis.mute = True
    action.layers.active = upper
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Upper"})
    check("merge_down_ignores_an_empty_curve_and_a_muted_one_above", reason is None and "Upper" not in
          [layer.name for layer in action.layers], reason)

    scene, obj, action, slot = only_z_below()
    action.layers[0].mute = True
    promoted = new_layer(obj, "Promoted")
    curve(action, promoted, slot, "location", 0).keyframe_points.insert(1, 1.0)
    other = action.slots.new(id_type='OBJECT', name="Elsewhere")
    stray = anim_layers.channelbag(action, promoted, other, ensure=True).fcurves.new("location", index=1)
    stray.keyframe_points.insert(1, 9.0)
    stray.mute = True
    key(obj, "location", 1, (0.0, 2.0, 0.0), new_layer(obj, "Top", "ADD"))
    reason = run_reason(obj, {"operation": "FLATTEN"})
    check("merge_all_leaves_an_unused_slot_whose_only_curve_is_muted", reason is None, reason)

    for kind in ("FLATTEN", "MERGE_DOWN"):
        _scene, obj, action, slot = only_z_below()
        obj.rotation_mode = 'QUATERNION'
        for name in ("Turn", "Again"):
            turn = new_layer(obj, name)
            for i, value in enumerate(Quaternion((1, 0, 0), radians(120))):
                curve(action, turn, slot, "rotation_quaternion", i).keyframe_points.insert(1, value)
        before = [evaluated(obj, f, "rotation_quaternion") for f in (1, 12)]
        reason = run_reason(obj, {"operation": kind} if kind == "FLATTEN" else {"operation": kind, "layer": "Again"})
        after = [evaluated(obj, f, "rotation_quaternion") for f in (1, 12)]
        check("a_merge_keeps_the_quaternion_components_" + kind.lower(), reason is None
              and all(close(a, b, 1e-4) for a, b in zip(before, after)), [reason, before, after])

    _scene, obj, action, slot = only_z_below()
    key(obj, "hide_render", 1, (1.0,), action.layers[0])
    key(obj, "hide_render", 1, (1.0,), new_layer(obj, "Again", "ADD"))
    reason = run_reason(obj, {"operation": "FLATTEN"})
    summed = action.layers[0].strips[0].channelbag(slot).fcurves.find("hide_render").evaluate(1)
    check("merge_all_keeps_a_whole_discrete_sum_raw", reason is None and abs(summed - 2.0) < 1e-4, [reason, summed])


def autoflag(obj):
    """Every curve of the object's Action with Blender's own flags for its property (an integer, boolean or enum
    curve keeps whole numbers), as keying from the interface gives them."""
    action = obj.animation_data.action
    for bag in (b for layer in action.layers for strip in layer.strips for b in strip.channelbags):
        for c in bag.fcurves:
            c.update_autoflags(obj)


def bounded_receipt(obj, params):
    try:
        return anim_layers.run(bpy.context, obj, params), None
    except RefusalError as error:
        return None, error.details.get("reason")


def review_v15():
    """The v15 reviews' cases (review-anim-layers-230-v15-{native-3009f381d7d,python-a0ae5b6d584}.md)."""
    from math import radians
    from mathutils import Quaternion
    near = 1.0 - 1.0 / 16384   # Exact in single precision.
    for prop in ("hide_render", "pass_index"):
        scene = fresh()
        obj = empty(scene)
        key(obj, prop, 1, (0.0,))
        key(obj, prop, 1, (1.0,), new_layer(obj, "Near", "ADD", near))
        action = obj.animation_data.action
        for bag in (b for layer in action.layers for strip in layer.strips for b in strip.channelbags):
            for c in bag.fcurves:
                c.update_autoflags(obj)
        before = keys_of(action)
        reason = run_reason(obj, {"operation": "FLATTEN"})
        check("merge_all_refuses_a_near_whole_discrete_output_" + prop, reason == "MERGE_FAILED"
              and keys_of(action) == before, reason)

    scene = fresh()
    obj = empty(scene)
    key(obj, "hide_render", 1, (0.0,))
    for name, influence in (("Sliver", 1.0 / 16384), ("Rest", near)):
        key(obj, "hide_render", 1, (1.0,), new_layer(obj, name, "ADD", influence))
    action = obj.animation_data.action
    for bag in (b for layer in action.layers for strip in layer.strips for b in strip.channelbags):
        for c in bag.fcurves:
            c.update_autoflags(obj)
    before = keys_of(action)
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Sliver"})
    check("merge_down_refuses_a_contribution_a_later_layer_lifts_past_a_threshold", reason == "MERGE_FAILED"
          and keys_of(action) == before and bool(evaluated(obj, 1, "hide_render")[0]), reason)

    for flagged in (True, False):   # Outputs 1.75, which an NLA strip reads.
        scene = fresh()
        obj = empty(scene)
        key(obj, "pass_index", 1, (1.0,))
        key(obj, "pass_index", 1, (1.0,), new_layer(obj, "Most", "ADD", 0.75))
        action = obj.animation_data.action
        if flagged:
            autoflag(obj)
        before = keys_of(action)
        reason = run_reason(obj, {"operation": "FLATTEN"})
        if flagged:   # Its curve keeps whole numbers: refused, nothing changed.
            check("merge_all_refuses_a_fraction_a_whole_number_curve_cannot_hold", reason == "MERGE_FAILED"
                  and keys_of(action) == before, reason)
        else:   # A script's curve without the flag holds 1.75 as it is.
            held = action.layers[0].strips[0].channelbags[0].fcurves.find("pass_index").evaluate(1)
            check("merge_all_keeps_a_fraction_a_curve_without_the_flag_holds", reason is None
                  and abs(held - 1.75) < 1e-6, [reason, held])

    for kind in ("FLATTEN", "MERGE_DOWN"):   # 4096 + 1 at 0.4%: 4096.0039, which an NLA Subtract strip reads.
        scene = fresh()
        obj = empty(scene)
        key(obj, "pass_index", 1, (4096.0,))
        key(obj, "pass_index", 1, (1.0,), new_layer(obj, "Hint", "ADD", 0.004))
        autoflag(obj)
        action = obj.animation_data.action
        before = keys_of(action)
        reason = run_reason(obj, {"operation": kind} if kind == "FLATTEN" else {"operation": kind, "layer": "Hint"})
        check("a_large_integer_keeps_its_fraction_or_is_refused_" + kind.lower(), reason == "MERGE_FAILED"
              and keys_of(action) == before, reason)

    for degrees, reachable in ((0.3, False), (0.1, True)):   # At 0.05% the power reaches 0.18 degrees.
        _scene, obj, action, slot = only_z_below()
        obj.rotation_mode = 'QUATERNION'
        action.layers[0].mute = True
        tiny = new_layer(obj, "Tiny", "OFFSET", 0.0005)
        curve(action, tiny, slot, "location", 2).keyframe_points.insert(1, 0.0)
        new_layer(obj, "Top")
        posed = Quaternion((1, 0, 0), radians(degrees))
        obj.rotation_quaternion = posed
        before = keys_of(action)
        try:
            anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Top", "keys": [
                {"property": "rotation_quaternion", "index": -1, "frames": [[1, [1.0, 0.0, 0.0, 0.0]]]}]})
            reason = None
        except RefusalError as error:
            reason = error.details.get("reason")
        shown = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
        if reachable:
            check("a_low_influence_quaternion_in_reach_is_solved", reason is None
                  and angle_between(shown, posed) < 1e-4, [reason, tuple(shown), angle_between(shown, posed)])
        else:
            check("a_low_influence_quaternion_out_of_reach_is_refused", reason == "ANCHOR_UNREACHABLE"
                  and keys_of(action) == before, reason)

    for kind in ("MERGE_DOWN", "FLATTEN"):
        _scene, obj, action, slot = only_z_below()
        upper = new_layer(obj, "Upper", "ADD")
        curve(action, upper, slot, "location", 1).keyframe_points.insert(1, 3.0)
        curve(action, upper, slot, "location", 0).mute = True   # Empty and muted: plays nothing.
        curve(action, upper, slot, "not_a_property", 0)   # Empty and unresolved.
        reason = run_reason(obj, {"operation": kind, "layer": "Upper"} if kind == "MERGE_DOWN" else {"operation": kind})
        check("an_empty_muted_or_unresolved_curve_blocks_no_merge_" + kind.lower(), reason is None, reason)

    scene = fresh()
    obj = empty(scene)
    other = bpy.data.actions.new("ForMaterials")
    other.slots.new('MATERIAL', "Paint")   # No slot an object can use.
    anim_layers.keystrip(other, other.layers.new("Base"))
    obj.animation_data_create().action = other
    slots = len(other.slots)
    reason = run_reason(obj, {"operation": "ADD", "layer": "Base"})
    check("a_refused_add_makes_no_slot", reason == "NAME_TAKEN" and len(other.slots) == slots
          and obj.animation_data.action_slot is None, [reason, len(other.slots), slots])

    scene = fresh(end=1999)   # 2001 samples with the margin: one curve fits the agent's 8000 keys, four would not.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    action, slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    for i, value in enumerate((1.0, 0.0, 0.0, 0.0)):
        c = curve(action, action.layers[0], slot, "rotation_quaternion", i)
        for frame in (1, 1999):
            c.keyframe_points.insert(frame, value)
    over = new_layer(obj, "Over", "REPLACE", 0.5)
    curve(action, over, slot, "rotation_quaternion", 1).keyframe_points.insert(1, 0.2)
    receipt, reason = bounded_receipt(obj, {"operation": "FLATTEN"})
    check("the_agents_merge_all_counts_only_the_quaternion_elements_written", reason is None
          and (receipt or {}).get("merged_keys") == 2001, [reason, (receipt or {}).get("merged_keys")])

    scene = fresh()   # A 50% Replace between q and -q blends to zero, which Blender plays as a half turn about X.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
    key(obj, "rotation_quaternion", 1, (-1.0, 0.0, 0.0, 0.0), new_layer(obj, "Flip", "REPLACE", 0.5))
    top = new_layer(obj, "Quarter", "OFFSET", 0.25)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    scene.frame_set(1)
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(60))   # 120 degrees from the half turn: out of reach.
    try:
        top.anchor_value(id=obj, slot=slot, data_path="rotation_quaternion", index=0, frame=1.0)
        solved = True
    except RuntimeError:
        solved = False
    check("a_value_past_reach_over_a_zero_blend_is_not_solved", not solved, solved)

    scene = fresh()   # Refused after the ADD made and assigned a slot: the remembered slot name comes back too.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    other = bpy.data.actions.new("Shared")
    other.slots.new('MATERIAL', "Paint")
    anim_layers.keystrip(other, other.layers.new("Base")).channelbag(other.slots[0], ensure=True)
    other.layers["Base"].mute = True
    quarter = other.layers.new("Quarter")
    anim_layers.keystrip(other, quarter)
    quarter.mix_mode, quarter.influence = 'OFFSET', 0.25
    obj.animation_data_create().action = other
    obj.animation_data.last_slot_identifier = "OBRemembered"
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(120))
    slots, remembered = len(other.slots), obj.animation_data.last_slot_identifier
    try:
        anim_layers.run(bpy.context, obj, {"operation": "ADD", "layer": "Top", "keys": [
            {"property": "rotation_quaternion", "index": -1, "frames": [[1, [1.0, 0.0, 0.0, 0.0]]]}]})
        reason = None
    except RefusalError as error:
        reason = error.details.get("reason")
    check("a_late_refused_add_leaves_slots_and_the_remembered_name", reason == "ANCHOR_UNREACHABLE"
          and len(other.slots) == slots and obj.animation_data.action_slot is None
          and obj.animation_data.last_slot_identifier == remembered,
          [reason, len(other.slots), slots, obj.animation_data.last_slot_identifier, remembered])


def review_v17():
    """The v17 reviews' cases (review-anim-layers-230-v17-{native,python}-c0a5bb745a5.md)."""
    from math import radians
    from mathutils import Quaternion
    scene = fresh()   # A pose past a 25% Offset layer's 90-degree reach: viewport keying writes no key.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
    quarter = new_layer(obj, "Quarter", "OFFSET", 0.25)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers.active = quarter
    scene.frame_set(1)
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(120))
    try:
        keyed = obj.keyframe_insert("rotation_quaternion", frame=1)
    except RuntimeError:
        keyed = False
    bag = anim_layers.channelbag(action, quarter, slot)
    written = [c for c in (bag.fcurves if bag is not None else ()) if c.data_path == "rotation_quaternion"]
    shown = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
    check("viewport_keying_refuses_a_rotation_past_the_layers_reach", not written
          and angle_between(shown, Quaternion()) < 1e-6, [keyed, len(written), tuple(shown)])

    scene = fresh()   # Merge Down replays only the elements it writes: element 1 of an integer array is left alone.
    obj = empty(scene)
    obj["counts"] = [0, 0]
    for layer_name, mode, influence, index, value in ((None, None, None, 1, 4096.0), ("Hint", "ADD", 0.004, 1, 1.0),
                                                      ("Lower", "REPLACE", 1.0, 0, 5.0),
                                                      ("Upper", "REPLACE", 1.0, 0, 7.0)):
        action, slot = anim_layers.ensure_action(obj)
        anim_layers.ensure_base(action)
        layer = action.layers[0] if layer_name is None else new_layer(obj, layer_name, mode, influence)
        curve(action, layer, slot, '["counts"]', index).keyframe_points.insert(1, value)
    autoflag(obj)
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Upper"})
    lower_bag = action.layers["Lower"].strips[0].channelbags[0]
    check("merge_down_checks_only_the_elements_it_writes", reason is None and "Upper" not in
          [layer.name for layer in action.layers] and lower_bag.fcurves.find('["counts"]', index=1) is None, reason)

    scene = fresh()   # A script's bottom curve, without the integer flag, holds the 1.75 Merge Down gives it.
    obj = empty(scene)
    key(obj, "pass_index", 1, (1.0,))
    most = new_layer(obj, "Most", "ADD", 0.75)
    key(obj, "pass_index", 1, (1.0,), most)
    action = obj.animation_data.action
    most.strips[0].channelbags[0].fcurves.find("pass_index").update_autoflags(obj)   # The source keeps whole numbers.
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Most"})
    held = action.layers[0].strips[0].channelbags[0].fcurves.find("pass_index").evaluate(1)
    check("merge_down_keeps_a_fraction_a_curve_without_the_flag_holds", reason is None and abs(held - 1.75) < 1e-6,
          [reason, held])


def review_v18():
    """The v18 reviews' cases (review-anim-layers-230-v18-{native,python}-41d937a239b.md)."""
    from math import radians
    from mathutils import Quaternion
    scene = fresh()   # A refused viewport key takes its anchors back out: frame 2 plays as before.
    obj = empty(scene)
    key(obj, "location", 1, (0.0,) * 3)
    action = obj.animation_data.action
    for i in (0, 2):   # Base keys Y only.
        bag = action.layers[0].strips[0].channelbags[0]
        bag.fcurves.remove(bag.fcurves.find("location", index=i))
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    x = curve(action, times, obj.animation_data.action_slot, "location", 0)
    x.keyframe_points.insert(1, 2.0)
    x.keyframe_points.insert(2, 3.0)
    before = (evaluated(obj, 2, "location"), keys_of(action))
    scene.frame_set(1)
    obj.location = (4.0, 2.0, 0.0)   # Y cannot leave 0 under Multiply: refused.
    try:
        obj.keyframe_insert("location", frame=1)
    except RuntimeError:
        pass
    check("a_refused_viewport_key_changes_no_frame", keys_of(action) == before[1]
          and close(evaluated(obj, 2, "location"), before[0]), [before, evaluated(obj, 2, "location")])

    scene = fresh()   # A mirrored scale is reachable through the Offset blend's linear branch.
    obj = empty(scene)
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    mirror = new_layer(obj, "Mirror", "OFFSET", 1.0)
    obj.animation_data.action.layers.active = mirror
    scene.frame_set(1)
    obj.scale.x = -1.0
    obj.keyframe_insert("scale", index=0, frame=1)
    mirrored = next(c for c in mirror.strips[0].channelbags[0].fcurves if c.data_path == "scale" and c.array_index == 0)
    mirrored.modifiers.new('NOISE').strength = 0.0   # A modifier the Y-only merge below must leave as it is.
    check("a_mirrored_scale_keys_through_an_offset_layer", close(evaluated(obj, 1, "scale")[:1], [-1.0]),
          evaluated(obj, 1, "scale"))
    over = new_layer(obj, "Over", "REPLACE", 1.0)   # Merging a Y-only layer leaves the mirrored X alone.
    curve(obj.animation_data.action, over, obj.animation_data.action_slot, "scale", 1).keyframe_points.insert(1, 2.0)
    mirror_x = lambda: [(tuple(tuple(k.co) for k in c.keyframe_points), [(m.type, m.strength) for m in c.modifiers])
                         for c in mirror.strips[0].channelbags[0].fcurves if c.data_path == "scale" and c.array_index == 0]
    x_before = mirror_x()
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Over"})
    check("merge_down_leaves_a_mirrored_element_it_does_not_write", reason is None and mirror_x() == x_before
          and close(evaluated(obj, 1, "scale")[:2], [-1.0, 2.0]), [reason, evaluated(obj, 1, "scale")])

    scene = fresh()   # Insert Single Keyframe on W of an Offset layer's quaternion writes all four.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
    turn = new_layer(obj, "Turn", "OFFSET", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers.active = turn
    scene.frame_set(1)
    posed = Quaternion((1, 0, 0), radians(90))
    obj.rotation_quaternion = posed
    obj.keyframe_insert("rotation_quaternion", index=0, frame=1)
    bag = anim_layers.channelbag(action, turn, slot)
    written = sorted(c.array_index for c in (bag.fcurves if bag else ()) if c.data_path == "rotation_quaternion")
    check("a_single_quaternion_key_on_an_offset_layer_writes_all_four", written == [0, 1, 2, 3]
          and angle_between(Quaternion(evaluated(obj, 1, "rotation_quaternion")), posed) < 1e-4, written)

    scene = fresh()   # 3 over 2 under a full Multiply needs 1.5, which an integer curve plays as 2: refused.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    autoflag(obj)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers.active = times
    scene.frame_set(1)
    obj.pass_index = 3
    try:
        obj.keyframe_insert("pass_index", frame=1)
    except RuntimeError:
        pass
    bag = anim_layers.channelbag(action, times, slot)
    check("a_viewport_integer_key_its_curve_cannot_hold_is_refused",
          not [c for c in (bag.fcurves if bag else ()) if c.data_path == "pass_index"]
          and evaluated(obj, 1, "pass_index")[0] == 2, evaluated(obj, 1, "pass_index"))


def viewport_key(obj, path, index=-1, options=None):
    try:
        if options:
            return obj.keyframe_insert(path, index=index, frame=1, options=options)
        return obj.keyframe_insert(path, index=index, frame=1)
    except RuntimeError:
        return False


def review_v19():
    """The v19 reviews' cases (review-anim-layers-230-v19-{native,python}-e4280b70d9b.md): viewport keying writes, then
    checks what the stack plays, and puts every touched curve back when it does not play what was wanted."""
    from math import radians
    from mathutils import Quaternion
    scene = fresh()   # A locked Multiply curve takes no key: the Base X anchor written for it comes back out.
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    bag = action.layers[0].strips[0].channelbags[0]
    bag.fcurves.remove(bag.fcurves.find("location", index=0))
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    x = curve(action, times, slot, "location", 0)
    for frame, value in ((1, 2.0), (2, 3.0)):
        x.keyframe_points.insert(frame, value)
    x.lock = True
    before = (keys_of(action), evaluated(obj, 2, "location")[0])
    scene.frame_set(1)
    obj.location.x = 4.0
    viewport_key(obj, "location", 0)
    check("a_key_a_locked_curve_refuses_changes_no_frame", keys_of(action) == before[0]
          and abs(evaluated(obj, 2, "location")[0] - before[1]) < 1e-6, [before, evaluated(obj, 2, "location")])

    for influence, value in ((0.01, 0.25), (0.005, 0.5)):   # The power branch underflows: the linear one reaches it.
        scene = fresh()
        obj = empty(scene)
        key(obj, "scale", 1, (1.0, 1.0, 1.0))
        small = new_layer(obj, "Small", "OFFSET", influence)
        obj.animation_data.action.layers.active = small
        scene.frame_set(1)
        obj.scale.x = value
        viewport_key(obj, "scale", 0)
        check("a_low_influence_scale_keys_through_the_linear_branch_%g" % influence,
              close(evaluated(obj, 1, "scale")[:1], [value], 1e-3), evaluated(obj, 1, "scale"))

    scene = fresh()   # Only Insert Available with only W on the Offset layer: a partial quaternion is refused.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
    turn = new_layer(obj, "Turn", "OFFSET", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, turn, slot, "rotation_quaternion", 0).keyframe_points.insert(1, 1.0)
    action.layers.active = turn
    before = keys_of(action)
    scene.frame_set(1)
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(90))
    viewport_key(obj, "rotation_quaternion", 0, {'INSERTKEY_AVAILABLE'})
    check("a_quaternion_only_insert_available_would_key_in_part_is_refused", keys_of(action) == before
          and angle_between(Quaternion(evaluated(obj, 1, "rotation_quaternion")), Quaternion()) < 1e-6,
          evaluated(obj, 1, "rotation_quaternion"))

    scene = fresh()   # A Replace stack: a W key is not vetoed by an X anchor a full Replace layer above blocks.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    mid = new_layer(obj, "Mid", "REPLACE", 1.0)
    top = new_layer(obj, "Top", "REPLACE", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, top, slot, "rotation_quaternion", 1).keyframe_points.insert(1, 0.5)
    action.layers.active = mid
    scene.frame_set(1)
    obj.rotation_quaternion = (0.8, 0.2, 0.0, 0.0)
    viewport_key(obj, "rotation_quaternion", 0)
    bag = anim_layers.channelbag(action, mid, slot)
    check("an_unrelated_quaternion_element_does_not_veto_a_replace_key",
          bag is not None and bag.fcurves.find("rotation_quaternion", index=0) is not None,
          [c.array_index for c in (bag.fcurves if bag else ())])

    scene = fresh()   # 3 over 2 under a full Multiply with an existing unflagged curve: native insertion rounds 1.5.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    autoflag(obj)
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, times, slot, "pass_index", 0).keyframe_points.insert(1, 1.0)   # A script's curve: no flag.
    action.layers.active = times
    before = keys_of(action)
    scene.frame_set(1)
    obj.pass_index = 3
    viewport_key(obj, "pass_index")
    check("a_viewport_key_its_writer_rounds_is_refused", keys_of(action) == before
          and evaluated(obj, 1, "pass_index")[0] == 2, [keys_of(action), evaluated(obj, 1, "pass_index")])

    scene = fresh()   # The agent's anchor: a new unflagged curve holds 1.5, so anchor_value gives it.
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, times, slot, "pass_index", 0).keyframe_points.insert(1, 2.0)
    scene.frame_set(1)
    obj.pass_index = 3
    try:
        anchored = action.layers[0].anchor_value(id=obj, slot=slot, data_path="pass_index", index=0, frame=1.0)
    except RuntimeError as error:
        anchored = str(error)
    check("the_agents_new_anchor_curve_holds_a_fraction", anchored == 1.5, anchored)

    scene = fresh()   # A neutral re-key of an integer shown over a 10% Add: the stored 1 replays exactly.
    obj = empty(scene)
    key(obj, "pass_index", 1, (10.0,))
    add = new_layer(obj, "Tenth", "ADD", 0.1)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, add, slot, "pass_index", 0).keyframe_points.insert(1, 1.0)
    autoflag(obj)
    action.layers.active = add
    before = keys_of(action)
    scene.frame_set(1)
    inserted = viewport_key(obj, "pass_index")
    check("a_neutral_integer_rekey_keeps_its_key", inserted and keys_of(action) == before
          and evaluated(obj, 1, "pass_index")[0] == 10, [keys_of(action), before])

    from math import cos, sin
    for case, keyed in (("whole", (cos(radians(2.5)), sin(radians(2.5)), 0.0, 0.0)), ("x_only", (None, 0.05, None, None))):
        scene = fresh()   # Merge Down into a 2% Offset layer (reach 7.2 degrees), a quaternion solved and written whole.
        obj = empty(scene)
        obj.rotation_mode = 'QUATERNION'
        key(obj, "location", 1, (0.0, 0.0, 0.0))
        offset = new_layer(obj, "Small", "OFFSET", 0.02)
        upper = new_layer(obj, "Upper", "REPLACE", 1.0)
        action, slot = obj.animation_data.action, obj.animation_data.action_slot
        for i, value in enumerate(keyed):
            if value is not None:
                curve(action, upper, slot, "rotation_quaternion", i).keyframe_points.insert(1, value)
        shown = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
        before = keys_of(action)
        reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Upper"})
        if case == "whole":   # A unit 5-degree rotation: the Offset layer plays it, all four elements written.
            after = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
            written = sorted(c.array_index for c in offset.strips[0].channelbags[0].fcurves
                             if c.data_path == "rotation_quaternion") if reason is None else []
            check("merge_down_writes_a_whole_offset_quaternion", reason is None and written == [0, 1, 2, 3]
                  and angle_between(shown, after) < 1e-4, [reason, written, tuple(shown), tuple(after)])
        else:   # X alone on a Replace layer outputs (1, 0.05, 0, 0), no unit quaternion: refused, nothing changed.
            check("merge_down_refuses_a_raw_quaternion_an_offset_layer_cannot_output", reason == "MERGE_FAILED"
                  and keys_of(action) == before, reason)


def review_v20():
    """The v20 reviews' cases (review-anim-layers-230-v20-{native,python}-61e526cd9fe.md)."""
    from math import radians
    from mathutils import Quaternion
    scene = fresh()   # A zero-influence top layer under ordinary Action keying takes the posed value.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    silent = new_layer(obj, "Silent", "REPLACE", 0.0)
    autoflag(obj)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers.active = silent
    scene.frame_set(1)
    obj.pass_index = 3
    inserted = viewport_key(obj, "pass_index")
    bag = anim_layers.channelbag(action, silent, slot)
    held = bag.fcurves.find("pass_index").evaluate(1) if bag and bag.fcurves.find("pass_index") else None
    check("a_zero_influence_layer_takes_the_posed_value", inserted and held == 3.0, [inserted, held])

    scene = fresh()   # 10001 over 2 under a full Multiply needs 5000.5, which the integer curve plays as 5001.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    autoflag(obj)
    action = obj.animation_data.action
    action.layers.active = times
    before = keys_of(action)
    scene.frame_set(1)
    obj.pass_index = 10001
    viewport_key(obj, "pass_index")
    check("a_large_integer_key_its_curve_rounds_is_refused", keys_of(action) == before
          and evaluated(obj, 1, "pass_index")[0] == 2, evaluated(obj, 1, "pass_index"))

    scene = fresh()   # 0.1 degrees past a 0.01% Offset layer's 0.036-degree reach: refused, nothing written.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
    tiny = new_layer(obj, "Tiny", "OFFSET", 0.0001)
    action = obj.animation_data.action
    action.layers.active = tiny
    before = keys_of(action)
    scene.frame_set(1)
    obj.rotation_quaternion = Quaternion((1, 0, 0), radians(0.1))
    viewport_key(obj, "rotation_quaternion")
    check("a_quaternion_past_reach_is_refused_by_the_solvers_measure", keys_of(action) == before, keys_of(action))

    scene = fresh()   # An anchor its layer cannot solve (a zero multiplier above it) is left out; nothing moves.
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    x = curve(action, times, slot, "scale", 0)
    for frame, value in ((1, 0.0), (2, 3.0)):
        x.keyframe_points.insert(frame, value)
    action.layers.active = times
    before = (keys_of(action), evaluated(obj, 2, "scale")[0])
    scene.frame_set(1)
    viewport_key(obj, "scale", 0)
    check("an_unsolvable_anchor_is_left_out_and_nothing_moves", keys_of(action) == before[0]
          and abs(evaluated(obj, 2, "scale")[0] - before[1]) < 1e-6, [before, evaluated(obj, 2, "scale")])

    scene = fresh()   # A refused key puts the whole curve back, its flags too: frame 2 still plays 3.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    autoflag(obj)
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    m = curve(action, times, slot, "pass_index", 0)   # A script's curve: no integer flag, so 1.75 plays.
    m.keyframe_points.insert(1, 1.0)
    m.keyframe_points.insert(2, 1.75)
    action.layers.active = times
    before = (keys_of(action), evaluated(obj, 2, "pass_index")[0])
    scene.frame_set(1)
    obj.pass_index = 3
    viewport_key(obj, "pass_index")
    check("a_refused_key_puts_the_curve_back_flags_and_all", keys_of(action) == before[0]
          and evaluated(obj, 2, "pass_index")[0] == before[1] == 3, [before, evaluated(obj, 2, "pass_index")])

    scene = fresh()   # The agent's SET stores the fractional anchor its new unflagged curve holds.
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, times, slot, "pass_index", 0).keyframe_points.insert(1, 2.0)
    scene.frame_set(1)
    obj.pass_index = 3
    reason = set_keys(obj, "Times", "pass_index", 0, 1, 2.0)
    base = action.layers[0].strips[0].channelbags[0].fcurves.find("pass_index")
    check("the_agents_set_stores_a_fractional_anchor", reason is None and base is not None
          and base.evaluate(1) == 1.5, [reason, base.evaluate(1) if base else None])

    scene = fresh()   # An Offset layer at the bottom plays whole: an X-only Replace merges into it as X alone.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers[0].mix_mode = 'OFFSET'
    upper = new_layer(obj, "Upper", "REPLACE", 1.0)
    curve(action, upper, slot, "rotation_quaternion", 1).keyframe_points.insert(1, 0.05)
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Upper"})
    written = sorted(c.array_index for c in action.layers[0].strips[0].channelbags[0].fcurves
                     if c.data_path == "rotation_quaternion")
    check("merge_down_into_a_bottom_offset_layer_writes_what_the_upper_keys", reason is None and written == [1],
          [reason, written])


def lower_strip(obj, path, values, blend="REPLACE", influence=1.0):
    """An NLA strip under ``obj``'s Action playing ``path`` = ``values``, and the Action's own blend set: an NLA
    remapping then applies to viewport keying (BKE_animsys_get_nla_keyframing_context), with no tweak mode."""
    ad = obj.animation_data_create()
    held = ad.action
    ad.action = None
    lower = bpy.data.actions.new("Lower")
    ad.action = lower
    slot = ad.action_slot
    if slot is None:
        slot = lower.slots.new(obj.id_type, obj.name)
        ad.action_slot = slot
    layer = lower.layers.new("Layer")
    bag = layer.strips.new(type='KEYFRAME').channelbags.new(slot)
    for index, value in enumerate(values):
        bag.fcurves.new(path, index=index).keyframe_points.insert(1, value)
    ad.action = None
    track = ad.nla_tracks.new()
    strip = track.strips.new("Lower", 1, lower)
    strip.action_slot = slot
    strip.frame_end = 100
    ad.action = held
    ad.action_blend_type, ad.action_influence = blend, influence
    return strip


def review_v21():
    """The v21 reviews' cases (review-anim-layers-230-v21-{native,python}-16b18786ea0.md)."""
    from math import cos, radians, sin
    from mathutils import Quaternion
    scene = fresh()   # A full Replace layer re-keys to the pose: no anchor is needed, since nothing below shows.
    obj = empty(scene)
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    over = new_layer(obj, "Over", "REPLACE", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, over, slot, "location", 0).keyframe_points.insert(1, 2.0)
    action.layers.active = over
    scene.frame_set(1)
    obj.location.x = 3.0
    inserted = viewport_key(obj, "location", 0)
    base = action.layers[0].strips[0].channelbags[0].fcurves.find("location", index=0)
    check("a_full_replace_layer_rekeys_to_the_pose", inserted and evaluated(obj, 1, "location")[0] == 3.0
          and base is None, [inserted, evaluated(obj, 1, "location"), base])

    scene = fresh()   # An anchor a curve keeping whole numbers cannot hold (0.5) is left out; the key layer takes it.
    obj = empty(scene)
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    half = new_layer(obj, "Half", "ADD", 0.5)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, half, slot, "pass_index", 0).keyframe_points.insert(1, 1.0)
    autoflag(obj)
    action.layers.active = half
    scene.frame_set(1)
    obj.pass_index = 1
    inserted = viewport_key(obj, "pass_index")
    base = action.layers[0].strips[0].channelbags[0].fcurves.find("pass_index")
    held = anim_layers.channelbag(action, half, slot).fcurves.find("pass_index").evaluate(1)
    check("an_anchor_its_curve_cannot_hold_is_left_out", inserted and base is None and held == 2.0
          and evaluated(obj, 1, "pass_index")[0] == 1, [inserted, base, held, evaluated(obj, 1, "pass_index")])

    scene = fresh()   # 4 under a full Multiply of 3 needs 4/3 below, which no whole number gives: refused, unchanged.
    obj = empty(scene)
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, times, slot, "pass_index", 0).keyframe_points.insert(1, 3.0)
    autoflag(obj)
    action.layers.active = times
    before = (keys_of(action), evaluated(obj, 1, "pass_index")[0])
    scene.frame_set(1)
    obj.pass_index = 4
    viewport_key(obj, "pass_index")
    check("a_pose_no_whole_anchor_reaches_is_refused", keys_of(action) == before[0]
          and evaluated(obj, 1, "pass_index")[0] == before[1], [before, keys_of(action)])

    scene = fresh()   # Only Insert Needed: the anchor changed what plays, so the key reports success.
    obj = empty(scene)
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    plus = new_layer(obj, "Plus", "ADD", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, plus, slot, "location", 0).keyframe_points.insert(1, 2.0)
    action.layers.active = plus
    scene.frame_set(1)
    obj.location.x = 3.0
    inserted = viewport_key(obj, "location", 0, {'INSERTKEY_NEEDED'})
    base = action.layers[0].strips[0].channelbags[0].fcurves.find("location", index=0)
    check("an_anchor_written_under_only_insert_needed_reports_success", inserted is True and base is not None
          and abs(base.evaluate(1) - 1.0) < 1e-6 and evaluated(obj, 1, "location")[0] == 3.0,
          [inserted, base.evaluate(1) if base else None, evaluated(obj, 1, "location")])

    scene = fresh()   # Under an NLA remapping the Action's raw output is what the NLA blend reads: exactly 2 for 4.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    half = new_layer(obj, "Half", "ADD", 0.5)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, half, slot, "pass_index", 0).keyframe_points.insert(1, 1.0)
    autoflag(obj)
    action.layers.active = half
    lower_strip(obj, "pass_index", (2.0,), "MULTIPLY", 1.0)
    shown = evaluated(obj, 1, "pass_index")[0]
    before = keys_of(action)
    scene.frame_set(1)
    obj.pass_index = 4
    inserted = viewport_key(obj, "pass_index")
    now = evaluated(obj, 1, "pass_index")[0]
    check("an_nla_remapped_integer_key_plays_the_pose", shown == 5 and inserted and now == 4, [shown, inserted, now])

    scene = fresh()   # A 50% NLA Replace consumes a quaternion's components: an Offset key plays the pose or none.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
    turn = new_layer(obj, "Turn", "OFFSET", 1.0)
    action = obj.animation_data.action
    action.layers.active = turn
    lower_strip(obj, "rotation_quaternion", (1.0, 0.0, 0.0, 0.0), "REPLACE", 0.5)
    before = (keys_of(action), Quaternion(evaluated(obj, 1, "rotation_quaternion")))
    scene.frame_set(1)
    pose = Quaternion((1.0, 0.0, 0.0), radians(90.0))
    obj.rotation_quaternion = pose
    inserted = viewport_key(obj, "rotation_quaternion")
    now = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
    check("an_nla_remapped_quaternion_key_plays_the_pose_or_is_refused",
          angle_between(now, pose) < 1e-3 if inserted else
          keys_of(action) == before[0] and angle_between(now, before[1]) < 1e-6,
          [inserted, tuple(now), tuple(pose)])

    scene = fresh()   # A zero-influence top layer stores the posed 2 as it is, not the stack's raw 2.5.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    half = new_layer(obj, "Half", "ADD", 0.5)
    silent = new_layer(obj, "Silent", "REPLACE", 0.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, half, slot, "pass_index", 0).keyframe_points.insert(1, 1.0)
    autoflag(obj)
    action.layers.active = silent
    scene.frame_set(1)
    inserted = viewport_key(obj, "pass_index")
    held = anim_layers.channelbag(action, silent, slot).fcurves.find("pass_index").evaluate(1)
    check("a_zero_influence_top_layer_stores_the_shown_value", inserted and held == 2.0, [inserted, held])

    scene = fresh()   # A zero-influence middle layer stores the posed 4, not 4 less the full Add above it.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    silent = new_layer(obj, "Silent", "REPLACE", 0.0)
    plus = new_layer(obj, "Plus", "ADD", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, plus, slot, "pass_index", 0).keyframe_points.insert(1, 1.0)
    autoflag(obj)
    action.layers.active = silent
    scene.frame_set(1)
    obj.pass_index = 4
    inserted = viewport_key(obj, "pass_index")
    held = anim_layers.channelbag(action, silent, slot).fcurves.find("pass_index").evaluate(1)
    check("a_zero_influence_middle_layer_stores_the_pose", inserted and held == 4.0, [inserted, held])

    scene = fresh()   # A bottom Offset layer plays its elements as they are: a W key writes W alone.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0,))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers[0].mix_mode = 'OFFSET'
    loc = new_layer(obj, "Loc", "REPLACE", 1.0)
    curve(action, loc, slot, "location", 0).keyframe_points.insert(1, 1.0)
    action.layers.active = action.layers[0]
    scene.frame_set(1)
    obj.rotation_quaternion = (0.9, 0.0, 0.0, 0.0)
    inserted = viewport_key(obj, "rotation_quaternion", 0, {'INSERTKEY_AVAILABLE'})
    written = sorted(c.array_index for c in action.layers[0].strips[0].channelbags[0].fcurves
                     if c.data_path == "rotation_quaternion")
    w = action.layers[0].strips[0].channelbags[0].fcurves.find("rotation_quaternion", index=0)
    check("a_bottom_offset_layer_keys_w_alone", inserted and written == [0] and abs(w.evaluate(1) - 0.9) < 1e-6,
          [inserted, written, w.evaluate(1) if w else None])

    scene = fresh()   # A pose no Multiply key gives over a zero below (5e-7 over 0): refused, not passed by tolerance.
    obj = empty(scene)
    key(obj, "scale", 1, (0.0, 1.0, 1.0))
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, times, slot, "scale", 0).keyframe_points.insert(1, 2.0)
    action.layers.active = times
    before = keys_of(action)
    scene.frame_set(1)
    obj.scale.x = 5e-7
    viewport_key(obj, "scale", 0)
    check("an_unsolved_active_key_is_refused", keys_of(action) == before, keys_of(action))

    scene = fresh()   # A refused key keeps the curve's own Cycles modifier: the same node, still the curve's.
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    autoflag(obj)
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    m = curve(action, times, slot, "pass_index", 0)   # A script's curve: no integer flag, so 1.75 plays.
    m.keyframe_points.insert(1, 1.0)
    m.keyframe_points.insert(2, 1.75)
    node = m.modifiers.new('CYCLES').as_pointer()
    action.layers.active = times
    before = keys_of(action)
    scene.frame_set(1)
    obj.pass_index = 3
    viewport_key(obj, "pass_index")
    m = anim_layers.channelbag(action, times, slot).fcurves.find("pass_index")
    check("a_refused_key_keeps_the_curves_own_modifier", keys_of(action) == before and len(m.modifiers) == 1
          and m.modifiers[0].as_pointer() == node, [keys_of(action), [x.as_pointer() for x in m.modifiers], node])

    scene = fresh()   # An X-only Replace over a Y the object supplies: written whole it would key Y from identity.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    offset = new_layer(obj, "Small", "OFFSET", 0.02)
    upper = new_layer(obj, "Upper", "REPLACE", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, upper, slot, "rotation_quaternion", 1).keyframe_points.insert(1, 0.005)
    obj.rotation_quaternion = (cos(radians(10.0)), 0.0, sin(radians(10.0)), 0.0)
    before = keys_of(action)
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Upper"})
    check("merge_down_refuses_a_quaternion_the_object_completes", reason == "MERGE_FAILED"
          and keys_of(action) == before, reason)

    scene = fresh(end=1999)   # Into a bottom Offset layer an X-only merge writes X alone: 2001 keys, one curve.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "location", 1, (0.0, 0.0, 0.0))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers[0].mix_mode = 'OFFSET'
    upper = new_layer(obj, "Upper", "REPLACE", 1.0)
    curve(action, upper, slot, "rotation_quaternion", 1).keyframe_points.insert(1, 0.05)
    receipt, reason = bounded_receipt(obj, {"operation": "MERGE_DOWN", "layer": "Upper"})
    check("the_agents_merge_into_a_bottom_offset_layer_counts_one_curve", reason is None
          and (receipt or {}).get("merged_keys") == 2001, [reason, receipt])

    import struct   # A scripted Multiply curve whose inverse lands one float step from its own value: it merges.

    def f32(x):
        return struct.unpack("f", struct.pack("f", x))[0]
    lower_value, base_value = None, None
    for base_candidate in range(2, 300):
        for value in (-0.2, 0.15, -0.35, 0.3, 0.7):
            b, v = f32(base_candidate), f32(value)
            played = f32(b * v)
            solved = f32(f32(f32(played - b) / b) + 1.0)
            if f32(b * solved) != played:
                lower_value, base_value = value, base_candidate
                break
        if lower_value is not None:
            break
    scene = fresh()
    obj = empty(scene)
    key(obj, "pass_index", 1, (float(base_value),))
    autoflag(obj)
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    upper = new_layer(obj, "Upper", "ADD", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, times, slot, "pass_index", 0).keyframe_points.insert(1, lower_value)   # No integer flag.
    curve(action, upper, slot, "pass_index", 0).keyframe_points.insert(1, 0.0)
    before = evaluated(obj, 1, "pass_index")[0]
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Upper"})
    held = anim_layers.channelbag(action, times, slot).fcurves.find("pass_index").evaluate(1)
    check("merge_down_keeps_a_value_one_float_step_from_its_inverse", lower_value is not None and reason is None
          and f32(base_value * held) == f32(f32(base_value) * f32(lower_value))
          and evaluated(obj, 1, "pass_index")[0] == before, [base_value, lower_value, reason, held])


def review_v22():
    """The v22 reviews' cases (review-anim-layers-230-v22-{native,python}-9f64a31a7ea.md)."""
    from math import radians
    from mathutils import Quaternion
    scene = fresh()   # Cycle-aware keying adds Cycles to the trial curve: a refused key takes it back out.
    scene.tool_settings.use_keyframe_cycle_aware = True
    obj = empty(scene)
    key(obj, "pass_index", 1, (2.0,))
    autoflag(obj)
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.use_frame_range, action.use_cyclic = True, True
    action.frame_start, action.frame_end = 1, 24
    m = curve(action, times, slot, "pass_index", 0)   # A script's curve: no integer flag, so 1.75 plays.
    m.keyframe_points.insert(1, 1.0)
    m.keyframe_points.insert(2, 1.75)
    action.layers.active = times
    before = keys_of(action)
    scene.frame_set(1)
    obj.pass_index = 3
    inserted = viewport_key(obj, "pass_index", options={'INSERTKEY_CYCLE_AWARE'})
    m = anim_layers.channelbag(action, times, slot).fcurves.find("pass_index")
    check("a_refused_cycle_aware_key_leaves_no_modifier", inserted is False and keys_of(action) == before
          and len(m.modifiers) == 0, [inserted, keys_of(action), [x.type for x in m.modifiers]])

    scene = fresh()   # An empty unflagged Base curve the writer flags: the 0.5 anchor rounds, so it is taken out.
    obj = empty(scene)
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    half = new_layer(obj, "Half", "ADD", 0.5)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, half, slot, "pass_index", 0).keyframe_points.insert(1, 1.0)
    autoflag(obj)
    curve(action, action.layers[0], slot, "pass_index", 0)   # Empty and unflagged (made after the autoflags).
    action.layers.active = half
    scene.frame_set(1)
    obj.pass_index = 1
    inserted = viewport_key(obj, "pass_index")
    base = action.layers[0].strips[0].channelbags[0].fcurves.find("pass_index")
    held = anim_layers.channelbag(action, half, slot).fcurves.find("pass_index").evaluate(1)
    check("an_anchor_its_writer_rounds_is_taken_out", inserted and base is not None and len(base.keyframe_points) == 0
          and held == 2.0 and evaluated(obj, 1, "pass_index")[0] == 1,
          [inserted, len(base.keyframe_points) if base else None, held, evaluated(obj, 1, "pass_index")])

    scene = fresh()   # Base keys W alone: a partial anchor would play another rotation, so the Offset layer keys it.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0,))
    turn = new_layer(obj, "Turn", "OFFSET", 1.0)
    action = obj.animation_data.action
    action.layers.active = turn
    scene.frame_set(1)
    pose = Quaternion((0.0, 1.0, 0.0), radians(90.0))
    obj.rotation_quaternion = pose
    inserted = viewport_key(obj, "rotation_quaternion")
    now = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
    check("a_partial_base_quaternion_lets_the_offset_layer_key", inserted and angle_between(now, pose) < 1e-3,
          [inserted, tuple(now)])

    scene = fresh()   # A W-only re-key over an Offset anchor layer leaves the rotation it blends whole alone.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers[0].mute = True
    offset = new_layer(obj, "Offset", "OFFSET", 1.0)
    curve(action, offset, slot, "location", 0).keyframe_points.insert(1, 0.0)
    over = new_layer(obj, "Over", "REPLACE", 1.0)
    pose = Quaternion((0.0, 1.0, 0.0), radians(90.0))
    curve(action, over, slot, "rotation_quaternion", 0).keyframe_points.insert(1, pose.w)
    action.layers.active = over
    scene.frame_set(1)
    obj.rotation_quaternion = pose
    inserted = viewport_key(obj, "rotation_quaternion", 0)
    now = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
    rotation_in_offset = [c.array_index for c in anim_layers.channelbag(action, offset, slot).fcurves
                          if c.data_path == "rotation_quaternion"]
    check("a_w_only_rekey_writes_no_part_of_a_whole_offset_anchor", inserted and rotation_in_offset == []
          and close(list(now), list(pose), 1e-4), [inserted, rotation_in_offset, tuple(now)])

    scene = fresh()   # 8388609 on an integer curve plays 8388610: the agent's anchor is refused or plays the pose.
    obj = empty(scene)
    obj["n"] = 0
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    plus = new_layer(obj, "Plus", "ADD", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, plus, slot, '["n"]', 0).keyframe_points.insert(1, 0.0)
    curve(action, action.layers[0], slot, '["n"]', 0)
    autoflag(obj)
    scene.frame_set(1)
    obj["n"] = 8388609
    before = keys_of(action)
    reason = set_keys(obj, "Plus", '["n"]', 0, 1, 0.0)
    check("a_large_integer_anchor_is_replayed_as_its_curve_rounds", reason == "ANCHOR_UNREACHABLE"
          and keys_of(action) == before, [reason, keys_of(action)])

    scene = fresh()   # A scripted Multiply key ten float steps from its inverse: its own value is tried and kept.
    obj = empty(scene)
    key(obj, "pass_index", 1, (1.0,))
    autoflag(obj)
    times = new_layer(obj, "Times", "MULTIPLY", 1.0)
    upper = new_layer(obj, "Upper", "ADD", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, times, slot, "pass_index", 0).keyframe_points.insert(1, 0.01)
    curve(action, upper, slot, "pass_index", 0).keyframe_points.insert(1, 0.0)
    own = anim_layers.channelbag(action, times, slot).fcurves.find("pass_index").evaluate(1)
    reason = run_reason(obj, {"operation": "MERGE_DOWN", "layer": "Upper"})
    held = anim_layers.channelbag(action, times, slot).fcurves.find("pass_index").evaluate(1)
    check("merge_down_keeps_a_destination_value_its_inverse_misses", reason is None and held == own,
          [reason, own, held])


def review_v23():
    """The v23 reviews' cases (review-anim-layers-230-v23-{native,python}-a29839049db.md)."""
    from math import radians
    from mathutils import Quaternion
    scene = fresh()   # Cycle-aware Only Insert Needed completes the cycle range: an edit, so the key reports success.
    obj = empty(scene)
    key(obj, "location", 1, (0.0, 0.0, 0.0))   # Base X keyed: no anchor, so only the range completion edits.
    plus = new_layer(obj, "Plus", "ADD", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.use_frame_range, action.use_cyclic = True, True
    action.frame_start, action.frame_end = 1, 24
    x = curve(action, plus, slot, "location", 0)
    x.keyframe_points.insert(1, 0.0)
    x.modifiers.new('CYCLES')
    action.layers.active = plus
    scene.frame_set(1)
    obj.location.x = 0.0
    inserted = viewport_key(obj, "location", 0, {'INSERTKEY_NEEDED', 'INSERTKEY_CYCLE_AWARE'})
    frames = sorted(k.co[0] for k in anim_layers.channelbag(action, plus, slot).fcurves.find("location", index=0)
                    .keyframe_points)
    check("a_cycle_range_completion_reports_success", inserted is True and frames == [1.0, 24.0], [inserted, frames])

    scene = fresh()   # A neutral re-key under a full Replace key writes no hidden Base anchor.
    obj = empty(scene)
    key(obj, "scale", 1, (1.0, 1.0, 1.0))
    over = new_layer(obj, "Over", "REPLACE", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, over, slot, "location", 0).keyframe_points.insert(1, 2.0)
    action.layers.active = over
    scene.frame_set(1)
    obj.location.x = 2.0
    viewport_key(obj, "location", 0, {'INSERTKEY_NEEDED'})
    base = action.layers[0].strips[0].channelbags[0].fcurves.find("location", index=0)
    check("a_neutral_full_replace_rekey_writes_no_hidden_anchor", base is None, base)

    scene = fresh()   # The agent's SET never anchors part of a quaternion: W keyed alone below is refused.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0,))
    new_layer(obj, "Turn", "OFFSET", 1.0)
    action = obj.animation_data.action
    scene.frame_set(1)
    obj.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), radians(90.0))
    before = keys_of(action)
    params = {"operation": "SET", "layer": "Turn", "keys": [{"property": "rotation_quaternion", "index": i,
                                                              "frames": [[1, v]]} for i, v in
                                                             enumerate((1.0, 0.0, 0.0, 0.0))]}
    reason = run_reason(obj, params)
    check("the_agents_set_refuses_a_partial_quaternion_anchor", reason == "ANCHOR_UNREACHABLE"
          and keys_of(action) == before, [reason, keys_of(action)])


def review_v24():
    """The v24 reviews' cases (review-anim-layers-230-v24-{native,python}-e0f2ca1cf72.md)."""
    from math import radians
    from mathutils import Quaternion
    scene = fresh()   # The agent keys a whole quaternion into a full Replace layer over a W-only Base: nothing to anchor.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0,))
    new_layer(obj, "Over", "REPLACE", 1.0)
    scene.frame_set(1)
    pose = Quaternion((0.0, 1.0, 0.0), radians(90.0))
    params = {"operation": "SET", "layer": "Over", "keys": [{"property": "rotation_quaternion", "index": i,
                                                              "frames": [[1, v]]} for i, v in enumerate(pose)]}
    reason = run_reason(obj, params)
    now = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
    base = [c.array_index for c in obj.animation_data.action.layers[0].strips[0].channelbags[0].fcurves
            if c.data_path == "rotation_quaternion"]
    check("the_agents_whole_quaternion_into_a_full_replace_layer_needs_no_anchor", reason is None and base == [0]
          and angle_between(now, pose) < 1e-4, [reason, base, tuple(now)])


def review_v25():
    """The v25 reviews' cases (review-anim-layers-230-v25-{native,python}-2fffa17734c.md)."""
    from mathutils import Quaternion
    scene = fresh()   # An Offset layer animating only Location does not compose the rotation: the agent's SET keys.
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "rotation_quaternion", 1, (1.0,))
    half = new_layer(obj, "Half", "REPLACE", 0.5)
    loc = new_layer(obj, "Loc", "OFFSET", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    curve(action, loc, slot, "location", 0).keyframe_points.insert(1, 0.0)
    action.layers.active = half
    scene.frame_set(1)
    pose = Quaternion((0.0, 1.0, 0.0), 0.5)
    params = {"operation": "SET", "layer": "Half", "keys": [{"property": "rotation_quaternion", "index": i,
                                                              "frames": [[1, v]]} for i, v in enumerate(pose)]}
    reason = run_reason(obj, params)
    half_bag = anim_layers.channelbag(action, half, slot)
    written = [half_bag.fcurves.find("rotation_quaternion", index=i) for i in range(4)]
    keyed = [c.evaluate(1) for c in written] if all(written) else []
    now = evaluated(obj, 1, "rotation_quaternion")
    expected = [0.5 * 1.0 + 0.5 * pose[0], 0.5 * pose[1], 0.5 * pose[2], 0.5 * pose[3]]
    check("an_offset_layer_animating_something_else_composes_no_rotation",
          reason is None and close(keyed, list(pose)) and close(now, expected),
          [reason, keyed, now, expected])


def fresh_nla(end=24):
    """Startup screen with an NLA-capable area (for tweakmode_enter with Evaluate Upper Stack) and no default objects."""
    bpy.ops.wm.read_factory_settings(use_empty=False)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, end
    for obj in list(scene.objects):
        bpy.data.objects.remove(obj, do_unlink=True)
    return scene


def enter_tweak_upper(obj, tweaked_track, tweaked_strip):
    """Enter NLA Tweak Mode on ``tweaked_strip`` with Evaluate Upper Stack on (ADT_NLA_EVAL_UPPER_TRACKS)."""
    ad = obj.animation_data
    for item in bpy.context.scene.objects:
        item.select_set(item == obj)
    bpy.context.view_layer.objects.active = obj
    for track in ad.nla_tracks:
        track.select = (track == tweaked_track)
        for strip in track.strips:
            strip.select = (strip == tweaked_strip)
    ad.nla_tracks.active = tweaked_track
    window = bpy.context.window_manager.windows[0]
    area = window.screen.areas[0]
    kind, area.ui_type = area.ui_type, "NLA_EDITOR"
    region = next(item for item in area.regions if item.type == "WINDOW")
    try:
        with bpy.context.temp_override(window=window, area=area, region=region):
            result = bpy.ops.nla.tweakmode_enter(use_upper_stack_evaluation=True)
    finally:
        area.ui_type = kind
    assert result == {"FINISHED"} and ad.use_tweak_mode, (result, ad.use_tweak_mode)


def setup_tweak_pass_index(base_val, add_keys, add_influence, upper_setup, upper_blend="REPLACE", upper_influence=1.0):
    """Tweaked full-influence Replace strip with Base + linear int-flagged Add layer under an upper NLA clip."""
    scene = fresh_nla()
    obj = empty(scene)
    key(obj, "pass_index", 1, (base_val,))
    add_layer = new_layer(obj, "Add", "ADD", add_influence)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    fc = curve(action, add_layer, slot, "pass_index", 0)
    for frame, value in add_keys:
        fc.keyframe_points.insert(frame, value).interpolation = 'LINEAR'
    fc.update()
    autoflag(obj)
    action.layers.active = add_layer

    upper_action = bpy.data.actions.new("Upper")
    upper_slot = upper_action.slots.new(obj.id_type, obj.name)
    upper_setup(upper_action, upper_slot)

    ad = obj.animation_data
    ad.action = None
    tweak_track = ad.nla_tracks.new()
    tweak_track.name = "Tweaked"
    tweak_strip = tweak_track.strips.new("Tweaked", 1, action)
    tweak_strip.action_slot = slot
    tweak_strip.frame_end = 24
    tweak_strip.blend_type = 'REPLACE'

    upper_track = ad.nla_tracks.new()
    upper_track.name = "Upper"
    upper_strip = upper_track.strips.new("Upper", 1, upper_action)
    upper_strip.action_slot = upper_slot
    upper_strip.frame_end = 24
    upper_strip.blend_type = upper_blend
    if upper_influence != 1.0:
        upper_strip.use_animated_influence = True
        upper_strip.influence = upper_influence

    enter_tweak_upper(obj, tweak_track, tweak_strip)
    action.layers.active = add_layer
    return scene, obj, action, slot, add_layer


def _upper_curve(action, slot, layer_name, path, value, index=0, mix_mode="REPLACE", influence=1.0,
                 mute=False, solo=False):
    layer = action.layers.new(layer_name)
    anim_layers.keystrip(action, layer)
    layer.mix_mode, layer.influence, layer.mute, layer.solo = mix_mode, influence, mute, solo
    fc = curve(action, layer, slot, path, index)
    fc.keyframe_points.insert(1, value).interpolation = 'LINEAR'
    fc.update()
    return layer, fc


def review_v26():
    """The v26 reviews' cases (0031-anim-layers-v26-combined.md): Tweak Mode keying, playing-layer parity, clamped
    discrete recovery, quaternion pass-through, and the agent's quaternion composition guard."""
    from math import cos, radians, sin
    from mathutils import Quaternion

    # 1. Tweak Mode + upper Multiply (* 2) on pass_index: changed pose 1 -> 0 keys 0 (v25 Multiply MUST),
    #    and neutral re-key of 1 preserves raw 0.75 and frame 2's displayed value.
    def upper_mult2(u_act, u_slot):
        _upper_curve(u_act, u_slot, "Base", "pass_index", 2.0)

    scene, obj, action, slot, add_layer = setup_tweak_pass_index(
        0.0, [(1, 1.0), (5, 3.0)], 0.75, upper_mult2, upper_blend="MULTIPLY")
    before_f1 = evaluated(obj, 1, "pass_index")[0]
    scene.frame_set(1)
    obj.pass_index = 0
    inserted = viewport_key(obj, "pass_index")
    held = anim_layers.channelbag(action, add_layer, slot).fcurves.find("pass_index").evaluate(1)
    after_f1 = evaluated(obj, 1, "pass_index")[0]
    check("tweak_mode_upper_multiply_changed_pose_keys_zero",
          before_f1 == 1 and inserted and held == 0.0 and after_f1 == 0,
          [before_f1, inserted, held, after_f1])

    scene, obj, action, slot, add_layer = setup_tweak_pass_index(
        0.0, [(1, 1.0), (5, 3.0)], 0.75, upper_mult2, upper_blend="MULTIPLY")
    before_f1, before_f2 = evaluated(obj, 1, "pass_index")[0], evaluated(obj, 2, "pass_index")[0]
    scene.frame_set(1)
    inserted = viewport_key(obj, "pass_index")
    held = anim_layers.channelbag(action, add_layer, slot).fcurves.find("pass_index").evaluate(1)
    after_f1, after_f2 = evaluated(obj, 1, "pass_index")[0], evaluated(obj, 2, "pass_index")[0]
    check("tweak_mode_upper_multiply_neutral_rekey_preserves_later_frame",
          before_f1 == 1 and before_f2 == 3 and inserted and held == 1.0 and after_f1 == 1 and after_f2 == 3,
          [before_f1, before_f2, inserted, held, after_f1, after_f2])

    # 2. Tweak Mode + upper Location-only clip: neutral re-key preserves raw 2.5 and frame 2's 3.
    def upper_loc_only(u_act, u_slot):
        _upper_curve(u_act, u_slot, "Base", "location", 5.0, index=0)

    scene, obj, action, slot, add_layer = setup_tweak_pass_index(
        2.0, [(1, 1.0), (5, 3.0)], 0.5, upper_loc_only)
    before_f1, before_f2 = evaluated(obj, 1, "pass_index")[0], evaluated(obj, 2, "pass_index")[0]
    scene.frame_set(1)
    inserted = viewport_key(obj, "pass_index")
    held = anim_layers.channelbag(action, add_layer, slot).fcurves.find("pass_index").evaluate(1)
    after_f2 = evaluated(obj, 2, "pass_index")[0]
    check("tweak_mode_location_only_upper_preserves_raw_key",
          before_f1 == 2 and before_f2 == 3 and inserted and held == 1.0 and after_f2 == 3,
          [before_f1, before_f2, inserted, held, after_f2])

    # 3. Tweak Mode + upper clip with pass_index only on a muted, soloed-out, or zero-influence layer (item 1).
    for variant, builder in (
        ("muted", lambda a, s: (
            _upper_curve(a, s, "Base", "location", 5.0),
            _upper_curve(a, s, "Silent", "pass_index", 10.0, mute=True))),
        ("soloed_out", lambda a, s: (
            _upper_curve(a, s, "Base", "location", 5.0, solo=True),
            _upper_curve(a, s, "Silent", "pass_index", 10.0, solo=False))),
        ("zero_influence", lambda a, s: (
            _upper_curve(a, s, "Base", "location", 5.0),
            _upper_curve(a, s, "Silent", "pass_index", 10.0, influence=0.0))),
    ):
        scene, obj, action, slot, add_layer = setup_tweak_pass_index(
            2.0, [(1, 1.0), (5, 3.0)], 0.5, builder)
        before_f1, before_f2 = evaluated(obj, 1, "pass_index")[0], evaluated(obj, 2, "pass_index")[0]
        scene.frame_set(1)
        inserted = viewport_key(obj, "pass_index")
        held = anim_layers.channelbag(action, add_layer, slot).fcurves.find("pass_index").evaluate(1)
        after_f2 = evaluated(obj, 2, "pass_index")[0]
        check(f"tweak_mode_upper_{variant}_layer_preserves_raw_key",
              before_f1 == 2 and before_f2 == 3 and inserted and held == 1.0 and after_f2 == 3,
              [before_f1, before_f2, inserted, held, after_f2])

    # 4. Tweak Mode + ordinary upper Add strip on pass_index (item 2): neutral re-key preserves f1 key & f2 value,
    #    both for +1 and +0, while a changed pose (+1 -> 4) keys the new value.
    for tag, add_val, want_f1, want_f2 in (("plus1", 1.0, 3, 4), ("plus0", 0.0, 2, 3)):
        scene, obj, action, slot, add_layer = setup_tweak_pass_index(
            2.0, [(1, 1.0), (5, 3.0)], 0.5,
            lambda a, s, v=add_val: _upper_curve(a, s, "Base", "pass_index", v),
            upper_blend="ADD")
        before_f1, before_f2 = evaluated(obj, 1, "pass_index")[0], evaluated(obj, 2, "pass_index")[0]
        scene.frame_set(1)
        inserted = viewport_key(obj, "pass_index")
        held = anim_layers.channelbag(action, add_layer, slot).fcurves.find("pass_index").evaluate(1)
        after_f1, after_f2 = evaluated(obj, 1, "pass_index")[0], evaluated(obj, 2, "pass_index")[0]
        check(f"tweak_mode_upper_add_{tag}_neutral_rekey_preserves_later_frame",
              before_f1 == want_f1 and before_f2 == want_f2 and inserted and held == 1.0
              and after_f1 == want_f1 and after_f2 == want_f2,
              [before_f1, before_f2, inserted, held, after_f1, after_f2])

    scene, obj, action, slot, add_layer = setup_tweak_pass_index(
        2.0, [(1, 1.0), (5, 3.0)], 0.5,
        lambda a, s: _upper_curve(a, s, "Base", "pass_index", 1.0),
        upper_blend="ADD")
    scene.frame_set(1)
    obj.pass_index = 4
    inserted = viewport_key(obj, "pass_index")
    held = anim_layers.channelbag(action, add_layer, slot).fcurves.find("pass_index").evaluate(1)
    after_f1 = evaluated(obj, 1, "pass_index")[0]
    check("tweak_mode_upper_add_changed_pose_updates_key",
          inserted and held == 2.0 and after_f1 == 4, [inserted, held, after_f1])

    # 5. Partial-influence NLA Replace over a lower strip: neutral discrete re-key preserves raw 3.5 & frame 2's 3.
    scene = fresh()
    obj = empty(scene)
    key(obj, "pass_index", 1, (3.0,))
    add_layer = new_layer(obj, "Add", "ADD", 0.5)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    fc = curve(action, add_layer, slot, "pass_index", 0)
    for frame, value in ((1, 1.0), (5, 5.0)):
        fc.keyframe_points.insert(frame, value).interpolation = 'LINEAR'
    fc.update()
    autoflag(obj)
    action.layers.active = add_layer
    lower_strip(obj, "pass_index", (2.0,), "REPLACE", 0.5)
    before_f1, before_f2 = evaluated(obj, 1, "pass_index")[0], evaluated(obj, 2, "pass_index")[0]
    scene.frame_set(1)
    inserted = viewport_key(obj, "pass_index")
    held = anim_layers.channelbag(action, add_layer, slot).fcurves.find("pass_index").evaluate(1)
    after_f2 = evaluated(obj, 2, "pass_index")[0]
    check("partial_replace_nla_neutral_rekey_preserves_later_frame",
          before_f1 == 2 and before_f2 == 3 and inserted and held == 1.0 and after_f2 == 3,
          [before_f1, before_f2, inserted, held, after_f2])

    # 6. Clamped raw integer (-1 on unsigned pass_index displays 0): neutral re-key preserves -1 & frame 2's 0.
    scene = fresh()
    obj = empty(scene)
    key(obj, "pass_index", 1, (0.0,))
    add_layer = new_layer(obj, "Add", "ADD", 1.0)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    fc = curve(action, add_layer, slot, "pass_index", 0)
    for frame, value in ((1, -1.0), (5, 3.0)):
        fc.keyframe_points.insert(frame, value).interpolation = 'LINEAR'
    fc.update()
    autoflag(obj)
    action.layers.active = add_layer
    before_f1, before_f2 = evaluated(obj, 1, "pass_index")[0], evaluated(obj, 2, "pass_index")[0]
    scene.frame_set(1)
    inserted = viewport_key(obj, "pass_index")
    held = anim_layers.channelbag(action, add_layer, slot).fcurves.find("pass_index").evaluate(1)
    after_f2 = evaluated(obj, 2, "pass_index")[0]
    check("clamped_raw_integer_neutral_rekey_preserves_key",
          before_f1 == 0 and before_f2 == 0 and inserted and held == -1.0 and after_f2 == 0,
          [before_f1, before_f2, inserted, held, after_f2])

    # 7. Tweak Mode quaternion pass-through (Native SHOULD 4 / Python SHOULD 1): a 50% Offset key whose replay
    #    produces equivalent -q commits under a Location-only upper strip or muted upper rotation layer.
    for variant, builder in (
        ("location_only", lambda a, s: _upper_curve(a, s, "Base", "location", 5.0)),
        ("muted_rot_layer", lambda a, s: (
            _upper_curve(a, s, "Base", "location", 5.0),
            _upper_curve(a, s, "MutedRot", "rotation_quaternion", 1.0, index=0, mute=True))),
    ):
        scene = fresh_nla()
        obj = empty(scene)
        obj.rotation_mode = 'QUATERNION'
        key(obj, "rotation_quaternion", 1, (1.0, 0.0, 0.0, 0.0))
        turn = new_layer(obj, "Turn", "OFFSET", 0.5)
        action, slot = obj.animation_data.action, obj.animation_data.action_slot
        action.layers.active = turn

        upper_action = bpy.data.actions.new("Upper")
        upper_slot = upper_action.slots.new(obj.id_type, obj.name)
        builder(upper_action, upper_slot)

        ad = obj.animation_data
        ad.action = None
        tweak_track = ad.nla_tracks.new()
        tweak_strip = tweak_track.strips.new("Tweaked", 1, action)
        tweak_strip.action_slot = slot
        tweak_strip.frame_end = 24
        tweak_strip.blend_type = 'REPLACE'
        upper_track = ad.nla_tracks.new()
        upper_strip = upper_track.strips.new("Upper", 1, upper_action)
        upper_strip.action_slot = upper_slot
        upper_strip.frame_end = 24

        enter_tweak_upper(obj, tweak_track, tweak_strip)
        action.layers.active = turn
        scene.frame_set(1)
        pose = Quaternion((-cos(radians(30.0)), -sin(radians(30.0)), 0.0, 0.0))
        obj.rotation_quaternion = pose
        inserted = viewport_key(obj, "rotation_quaternion")
        now = Quaternion(evaluated(obj, 1, "rotation_quaternion"))
        check(f"tweak_mode_quaternion_passthrough_{variant}_accepts_opposite_sign_replay",
              inserted and angle_between(now, pose) < 1e-4, [inserted, tuple(now), tuple(pose)])

    # 8. Agent SET quaternion guard (Python MUST 4): muted curve, empty curve, soloed-out Offset, and
    #    zero-influence Offset do not compose the rotation, so SET succeeds and plays the pose.
    pose = Quaternion((0.0, 1.0, 0.0), 0.5)
    expected = [0.5 * 1.0 + 0.5 * pose[0], 0.5 * pose[1], 0.5 * pose[2], 0.5 * pose[3]]
    for variant in ("muted_curve", "empty_curve", "soloed_out", "zero_influence"):
        scene = fresh()
        obj = empty(scene)
        obj.rotation_mode = 'QUATERNION'
        key(obj, "rotation_quaternion", 1, (1.0,))
        half = new_layer(obj, "Half", "REPLACE", 0.5)
        loc = new_layer(obj, "Loc", "OFFSET", 1.0)
        action, slot = obj.animation_data.action, obj.animation_data.action_slot
        curve(action, loc, slot, "location", 0).keyframe_points.insert(1, 0.0)
        rc = curve(action, loc, slot, "rotation_quaternion", 0)
        if variant == "muted_curve":
            rc.keyframe_points.insert(1, 1.0)
            rc.mute = True
        elif variant == "empty_curve":
            pass
        elif variant == "soloed_out":
            rc.keyframe_points.insert(1, 1.0)
            action.layers[0].solo = True
            half.solo = True
        elif variant == "zero_influence":
            rc.keyframe_points.insert(1, 1.0)
            loc.influence = 0.0
        action.layers.active = half
        scene.frame_set(1)
        params = {"operation": "SET", "layer": "Half", "keys": [{"property": "rotation_quaternion", "index": i,
                                                                  "frames": [[1, v]]} for i, v in enumerate(pose)]}
        reason = run_reason(obj, params)
        half_bag = anim_layers.channelbag(action, half, slot)
        written = [half_bag.fcurves.find("rotation_quaternion", index=i) for i in range(4)]
        keyed = [c.evaluate(1) for c in written] if all(written) else []
        now = evaluated(obj, 1, "rotation_quaternion")
        check(f"agent_set_ignores_{variant}_offset_rotation",
              reason is None and close(keyed, list(pose)) and close(now, expected),
              [reason, keyed, now, expected])

    # 9. Agent SET quaternion guard (Python SHOULD 2): with Base muted, a Location-only Offset becomes the anchor
    #    layer below a W-only Replace, so anchoring X/Y/Z into it would activate rotation composition: refused.
    scene = fresh()
    obj = empty(scene)
    obj.rotation_mode = 'QUATERNION'
    key(obj, "location", 1, (0.0,))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers[0].mute = True
    anchor_off = new_layer(obj, "AnchorOff", "OFFSET", 1.0)
    curve(action, anchor_off, slot, "location", 0).keyframe_points.insert(1, 0.0)
    mid_w = new_layer(obj, "MidW", "REPLACE", 1.0)
    curve(action, mid_w, slot, "rotation_quaternion", 0).keyframe_points.insert(1, 1.0)
    half = new_layer(obj, "Half", "REPLACE", 0.5)
    action.layers.active = half
    scene.frame_set(1)
    obj.rotation_quaternion = Quaternion((0.0, 1.0, 0.0), radians(90.0))
    before = keys_of(action)
    params = {"operation": "SET", "layer": "Half", "keys": [{"property": "rotation_quaternion", "index": i,
                                                              "frames": [[1, v]]} for i, v in
                                                             enumerate(obj.rotation_quaternion)]}
    reason = run_reason(obj, params)
    check("agent_set_refuses_partial_anchor_into_offset_layer",
          reason == "ANCHOR_UNREACHABLE" and keys_of(action) == before, [reason, keys_of(action)])

    # 10. Stacked multi-layer NLA strips (outside Tweak Mode): NlaEvalData owns its channel RNA paths so evaluating a
    #     second layered strip does not overwrite or free the first strip's path before flushing to original data
    #     (both short SSO paths like pass_index and long heap-allocated paths beyond SSO).
    scene = fresh()
    obj = empty(scene)
    long_key = "long_custom_property_path_beyond_sso_buffer"
    obj[long_key] = 0.0
    long_path = f'["{long_key}"]'
    lower_action = bpy.data.actions.new("LowerLayered")
    lower_slot = lower_action.slots.new(obj.id_type, obj.name)
    for lname, mix_mode, val in (("Base", "REPLACE", 2.0), ("Add", "ADD", 1.0)):
        layer = lower_action.layers.new(lname)
        anim_layers.keystrip(lower_action, layer)
        layer.mix_mode = mix_mode
        for path in ("pass_index", long_path):
            fc = curve(lower_action, layer, lower_slot, path, 0)
            fc.keyframe_points.insert(1, val)
            fc.update()
    upper_action = bpy.data.actions.new("UpperLayered")
    upper_slot = upper_action.slots.new(obj.id_type, obj.name)
    _upper_curve(upper_action, upper_slot, "Base", "location", 5.0, index=0)
    _upper_curve(upper_action, upper_slot, "Silent", "pass_index", 9.0, mute=True)
    ad = obj.animation_data_create()
    t1 = ad.nla_tracks.new()
    s1 = t1.strips.new("Lower", 1, lower_action)
    s1.action_slot, s1.frame_end = lower_slot, 24
    t2 = ad.nla_tracks.new()
    s2 = t2.strips.new("Upper", 1, upper_action)
    s2.action_slot, s2.frame_end = upper_slot, 24
    scene.frame_set(1)
    ev = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    check("nla_stacked_layered_strips_flush_original_short_and_long_paths",
          obj.pass_index == 3 and ev.pass_index == 3
          and close([obj[long_key]], [3.0]) and close([ev[long_key]], [3.0])
          and close([obj.location[0]], [5.0]) and close([ev.location[0]], [5.0]),
          [obj.pass_index, ev.pass_index, obj[long_key], ev[long_key], obj.location[0], ev.location[0]])


def main():
    try:
        for phase in (agent_keys, viewport_rekey, merges_keep_what_they_do_not_merge, keys_v14, merges_v14,
                      review_v15, review_v17, review_v18, review_v19, review_v20, review_v21, review_v22, review_v23,
                      review_v24, review_v25, review_v26):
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
    (OUT / "anim-layer-anchors.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_ANIM_LAYER_ANCHORS", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
