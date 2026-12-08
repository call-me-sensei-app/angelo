# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation layers in the running app (doc/angelo/animation_layers.rst, "Validation").

Background, no account, network or GPU. Each check reads the evaluated object after a frame change, so it measures
Blender's own evaluation: one layer plays exactly as before; Offset adds location, composes quaternions (against
mathutils) and multiplies scale; Replace lerps by influence; Add, Subtract and Multiply per channel; a muted layer and,
with a soloed layer, every other layer play nothing; keying with the active layer anywhere in the stack (Replace and
Offset, layers above and below) gives exactly the posed values; a channel nothing below animates is anchored in the
bottom layer so a layer never makes the object jump to rest; merge down and flatten keep every sampled frame within
1e-4 for an object and an armature's bones; the editors' channels are the active layer's; save and reload keep it all;
``angelo.anim_layer`` from its properties (the agent's path), its receipt and its refusals; and the evaluation cost of
1 against 4 layers. Writes anim-layers.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
from mathutils import Euler, Quaternion

from angelo_agent import anim_layers  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layers"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}
EPS = 1e-4


def write_report():
    (OUT / "anim-layers.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def close(a, b, eps=EPS):
    a, b = list(a) if hasattr(a, "__len__") else [a], list(b) if hasattr(b, "__len__") else [b]
    return len(a) == len(b) and all(abs(x - y) <= eps for x, y in zip(a, b))


def fresh():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 24
    return scene


def empty(scene, name="Thing"):
    obj = bpy.data.objects.new(name, None)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    return obj


def evaluated(obj, frame, path):
    scene = bpy.context.scene
    scene.frame_set(int(frame), subframe=frame - int(frame))
    target = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    value = target.path_resolve(path)
    return list(value) if hasattr(value, "__len__") else [value]


def key(obj, path, frame, value, layer=None):
    """A raw key in ``layer`` (default: active), as a curve editor writes it."""
    action, slot = anim_layers.ensure_action(obj)
    if not len(action.layers):
        anim_layers.ensure_base(action)
    layer = layer or action.layers.active
    bag = anim_layers.channelbag(action, layer, slot, ensure=True)
    values = value if isinstance(value, (list, tuple)) else [value]
    for index, item in enumerate(values):
        curve = bag.fcurves.find(path, index=index) or bag.fcurves.new(path, index=index)
        curve.keyframe_points.insert(frame, item)
        curve.update()


def new_layer(obj, name, mix_mode="OFFSET", influence=1.0):
    action, _slot = anim_layers.ensure_action(obj)
    anim_layers.ensure_base(action)
    layer = action.layers.new(name)
    anim_layers.keystrip(action, layer)
    layer.mix_mode, layer.influence = mix_mode, influence
    return layer


def single_layer():
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0, 0, 0))
    key(obj, "location", 11, (1, 2, 3))
    curves = anim_layers.channelbag(obj.animation_data.action, obj.animation_data.action.layers[0],
                                    obj.animation_data.action_slot).fcurves
    expected = [curve.evaluate(6) for curve in sorted(curves, key=lambda c: c.array_index)]
    check("one_layer_plays_its_curves", close(evaluated(obj, 6, "location"), expected), str(expected))
    action = obj.animation_data.action
    check("one_layer_is_active", action.layers.active == action.layers[0] and action.layers.active_index == 0)


def offset_mode():
    scene = fresh()
    obj = empty(scene)
    obj.rotation_mode = "QUATERNION"
    key(obj, "location", 1, (0, 0, 0))
    key(obj, "location", 11, (1, 2, 3))
    base_q = Quaternion((0, 0, 1), math.radians(90))
    key(obj, "rotation_quaternion", 1, tuple(base_q))
    key(obj, "scale", 1, (2, 2, 2))
    layer = new_layer(obj, "Wave", "OFFSET", 0.5)
    key(obj, "location", 1, (0, 0, 2), layer)
    layer_q = Quaternion((1, 0, 0), math.radians(90))
    key(obj, "rotation_quaternion", 1, tuple(layer_q), layer)
    key(obj, "scale", 1, (1.5, 1, 1), layer)
    check("offset_adds_location", close(evaluated(obj, 11, "location"), (1, 2, 3 + 2 * 0.5)))
    expected_q = base_q @ Quaternion((1, 0, 0), math.radians(90) * 0.5)
    got = Quaternion(evaluated(obj, 11, "rotation_quaternion"))
    check("offset_composes_quaternions", got.rotation_difference(expected_q).angle < 1e-3,
          "%s vs %s" % (tuple(got), tuple(expected_q)))
    check("offset_multiplies_scale", close(evaluated(obj, 11, "scale"), (2 * 1.5 ** 0.5, 2, 2)))


def per_channel_modes():
    for mode, expect in (("REPLACE", lambda b, v, w: b * (1 - w) + v * w), ("ADD", lambda b, v, w: b + v * w),
                         ("SUBTRACT", lambda b, v, w: b - v * w),
                         ("MULTIPLY", lambda b, v, w: w * (b * v) + (1 - w) * b)):
        scene = fresh()
        obj = empty(scene)
        key(obj, "location", 1, (4, 0, 0))
        layer = new_layer(obj, mode.title(), mode, 0.25)
        key(obj, "location", 1, (2, 0, 0), layer)
        got = evaluated(obj, 1, "location")[0]
        check("mode_%s" % mode.lower(), abs(got - expect(4, 2, 0.25)) < EPS, "%s vs %s" % (got, expect(4, 2, 0.25)))


def mute_and_solo():
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (1, 0, 0))
    a = new_layer(obj, "A", "ADD")
    key(obj, "location", 1, (10, 0, 0), a)
    b = new_layer(obj, "B", "ADD")
    key(obj, "location", 1, (100, 0, 0), b)
    check("all_play", close(evaluated(obj, 1, "location")[0], 111))
    a.mute = True
    check("muted_layer_plays_nothing", close(evaluated(obj, 1, "location")[0], 101))
    a.mute = False
    b.solo = True
    # Only B plays: the bottom layer it becomes is taken as is.
    check("solo_plays_only_soloed", close(evaluated(obj, 1, "location")[0], 100))
    a.solo = True
    check("two_soloed_play", close(evaluated(obj, 1, "location")[0], 110))
    a.solo = b.solo = False
    a.influence = 0.0
    check("zero_influence_plays_nothing", close(evaluated(obj, 1, "location")[0], 101))


def keying():
    for mode in ("OFFSET", "REPLACE"):
        scene = fresh()
        obj = empty(scene)
        obj.rotation_mode = "QUATERNION"
        key(obj, "location", 1, (1, 1, 1))
        key(obj, "location", 21, (3, 1, 1))
        key(obj, "rotation_quaternion", 1, tuple(Quaternion((0, 0, 1), 0.4)))
        middle = new_layer(obj, "Middle", mode, 0.6)
        top = new_layer(obj, "Top", "OFFSET", 0.5)
        key(obj, "location", 1, (0, 0, 2), top)
        key(obj, "rotation_quaternion", 1, tuple(Quaternion((1, 0, 0), 0.3)), top)
        action = obj.animation_data.action
        action.layers.active = middle
        scene.frame_set(11)
        want_location = (0.5, -2.0, 4.0)
        want_rotation = Quaternion((0, 1, 0), 0.7)
        obj.location = want_location
        obj.rotation_quaternion = want_rotation
        obj.keyframe_insert("location")
        obj.keyframe_insert("rotation_quaternion")
        got = evaluated(obj, 11, "location")
        check("keying_%s_location" % mode.lower(), close(got, want_location, 1e-3), str(got))
        rotation = Quaternion(evaluated(obj, 11, "rotation_quaternion"))
        check("keying_%s_rotation" % mode.lower(), rotation.rotation_difference(want_rotation).angle < 1e-3,
              str(tuple(rotation)))
        bag = anim_layers.channelbag(action, middle, obj.animation_data.action_slot)
        check("keying_%s_into_active" % mode.lower(), bag is not None and bag.fcurves.find("location", index=0))
        check("keying_%s_top_untouched" % mode.lower(),
              len(anim_layers.channelbag(action, top, obj.animation_data.action_slot).fcurves) == 7)


def anchoring():
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0, 0, 0))   # The object is animated, but not its scale.
    obj.scale = (2, 2, 2)
    receipt = anim_layers.run(bpy.context, obj, {
        "operation": "ADD", "layer": "Breath", "influence": 1.0,
        "keys": [{"property": "scale", "frames": [[1, [1, 1, 1]], [11, [1.1, 1.1, 1.1]]]}]})
    check("anchored_layer_scales_the_static_value", close(evaluated(obj, 11, "scale"), (2.2, 2.2, 2.2)))
    check("anchored_frame_keeps_the_value", close(evaluated(obj, 1, "scale"), (2, 2, 2)))
    base = receipt["layers"][0]
    check("anchor_in_bottom_layer", base["channels"] == 6, json.dumps(receipt["layers"]))
    # Keying from the viewport anchors too.
    scene.frame_set(5)
    obj.location = (0, 0, 0)
    obj.rotation_euler = (0.0, 0.0, 0.5)
    obj.keyframe_insert("rotation_euler")
    check("keyframe_insert_anchors", close(evaluated(obj, 5, "rotation_euler"), (0, 0, 0.5)) and
          close(evaluated(obj, 20, "rotation_euler"), (0, 0, 0.5)))


def stack(obj, layers):
    """Sampled values of ``layers`` (paths) on frames 1..24 and quarter frames between."""
    frames = [1 + i * 0.25 for i in range(93)]
    return {path: [evaluated(obj, frame, path) for frame in frames] for path in layers}


def same(before, after, eps=EPS):
    worst = 0.0
    for path, rows in before.items():
        for a, b in zip(rows, after[path]):
            worst = max([worst] + [abs(x - y) for x, y in zip(a, b)])
    return worst <= eps, worst


def merging():
    scene = fresh()
    obj = empty(scene)
    obj.rotation_mode = "QUATERNION"
    key(obj, "location", 1, (0, 0, 0))
    key(obj, "location", 24, (5, 1, 0))
    key(obj, "rotation_quaternion", 1, (1, 0, 0, 0))
    key(obj, "rotation_quaternion", 24, tuple(Quaternion((0, 0, 1), 1.2)))
    over = new_layer(obj, "Override", "REPLACE", 0.4)
    key(obj, "location", 1, (2, 2, 2), over)
    key(obj, "location", 12, (-1, 0, 3), over)
    wave = new_layer(obj, "Wave", "OFFSET", 0.7)
    for frame, z in ((1, 0), (7, 1), (13, 0), (19, -1), (24, 0)):
        key(obj, "location", frame, (0, 0, z), wave)
    key(obj, "rotation_quaternion", 6, tuple(Quaternion((1, 0, 0), 0.5)), wave)
    paths = ("location", "rotation_quaternion")
    before = stack(obj, paths)
    action = obj.animation_data.action
    keys = action.layers.merge_down(wave, frame_start=1, frame_end=24, step=0.25)
    ok, worst = same(before, stack(obj, paths))
    check("merge_down_keeps_the_animation", ok and len(action.layers) == 2 and keys > 0, "worst %.2e" % worst)
    check("merge_down_activates_lower", action.layers.active.name == "Override")
    try:   # The merge frees the layer: its Python reference is invalidated, never left reading freed memory.
        wave.name
        stale = False
    except ReferenceError:
        stale = True
    check("merge_down_invalidates_the_merged_layer", stale)
    anim_layers.flatten(action, scene, {"step": 0.25})
    ok, worst = same(before, stack(obj, paths))
    check("flatten_keeps_the_animation", ok and len(action.layers) == 1, "worst %.2e" % worst)
    # Whole-frame merges: exact on the frames, close between.
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0, 0, 0))
    key(obj, "location", 24, (2, 0, 0))
    up = new_layer(obj, "Up", "ADD", 0.5)
    key(obj, "location", 1, (0, 0, 1), up)
    key(obj, "location", 24, (0, 0, 3), up)
    whole = [evaluated(obj, f, "location") for f in range(1, 25)]
    obj.animation_data.action.layers.merge_down(up, frame_start=1, frame_end=24, step=1.0)
    check("merge_whole_frames", all(close(a, evaluated(obj, f, "location")) for f, a in zip(range(1, 25), whole)))


def armature():
    scene = fresh()
    data = bpy.data.armatures.new("Rig")
    rig = bpy.data.objects.new("Rig", data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    for name, head, tail in (("hips", (0, 0, 1), (0, 0, 1.3)), ("chest", (0, 0, 1.3), (0, 0, 1.7))):
        bone = data.edit_bones.new(name)
        bone.head, bone.tail = head, tail
    data.edit_bones["chest"].parent = data.edit_bones["hips"]
    bpy.ops.object.mode_set(mode="OBJECT")
    chest = 'pose.bones["chest"].rotation_quaternion'
    key(rig, chest, 1, (1, 0, 0, 0))
    key(rig, chest, 24, tuple(Quaternion((0, 1, 0), 0.8)))
    receipt = anim_layers.run(bpy.context, rig, {
        "operation": "ADD", "layer": "Breathing", "influence": 0.3, "cyclic": True,
        "keys": [{"property": 'pose.bones["chest"].scale', "frames": [[1, [1, 1, 1]], [12, [1.04, 1.06, 1.04]],
                                                                       [24, [1, 1, 1]]]},
                 {"property": chest, "frames": [[1, [1, 0, 0, 0]], [12, list(Quaternion((1, 0, 0), 0.1))],
                                               [24, [1, 0, 0, 0]]]}]})
    layer = next(item for item in receipt["layers"] if item["name"] == "Breathing")
    check("bone_layer_added", layer["active"] and layer["channels"] == 7 and abs(layer["influence"] - 0.3) < 1e-6,
          json.dumps(layer))
    scale = evaluated(rig, 12, 'pose.bones["chest"].scale')
    check("bone_breathing_scales", close(scale, (1.04 ** 0.3, 1.06 ** 0.3, 1.04 ** 0.3)), str(scale))
    # Keys on frames 1-24 repeat every 23 frames.
    check("bone_breathing_cycles", close(evaluated(rig, 35, 'pose.bones["chest"].scale'), scale))
    paths = (chest, 'pose.bones["chest"].scale')
    before = stack(rig, paths)
    anim_layers.run(bpy.context, rig, {"operation": "MERGE_DOWN", "layer": "Breathing", "step": 0.25})
    ok, worst = same(before, stack(rig, paths))
    check("bone_merge_keeps_the_animation", ok, "worst %.2e" % worst)


def editors_and_api():
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0, 0, 0))
    top = new_layer(obj, "Top", "OFFSET", 1.0)
    obj["wobble"] = 0.0
    key(obj, '["wobble"]', 1, 0.5, top)
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    from bpy_extras import anim_utils
    bag = anim_utils.action_get_channelbag_for_slot(action, slot)
    check("api_channelbag_is_the_active_layers", bag is not None and bag.fcurves.find('["wobble"]') is not None)
    action.layers.active = action.layers[0]
    bag = anim_utils.action_get_channelbag_for_slot(action, slot)
    check("api_follows_the_active_layer", bag.fcurves.find("location", index=0) is not None
          and bag.fcurves.find('["wobble"]') is None)
    check("custom_property_layer", close(evaluated(obj, 1, '["wobble"]'), 0.5))
    action.layers.move(top, 0)
    check("move_keeps_active", action.layers.active.name == "Base" and action.layers[1].name == "Base")
    # A slot with no user cannot be merged; nothing changes.
    other = bpy.data.actions.new("Loose")
    loose_slot = other.slots.new('OBJECT', "Nobody")
    low = other.layers.new("Low")
    low.strips.new(type='KEYFRAME').channelbag(loose_slot, ensure=True).fcurves.new("location", index=0) \
        .keyframe_points.insert(1, 1.0)
    high = other.layers.new("High")
    high.strips.new(type='KEYFRAME').channelbag(loose_slot, ensure=True).fcurves.new("location", index=0) \
        .keyframe_points.insert(1, 2.0)
    try:
        refused = other.layers.merge_down(high, frame_start=1, frame_end=5) == -1
    except RuntimeError as error:
        refused = "no user" in str(error)
    check("merge_without_user_refused", refused and len(other.layers) == 2)
    # Removing a layer frees its strip data.
    data_before = len(other.layers[1].strips[0].channelbags)
    other.layers.remove(high)
    check("remove_layer", len(other.layers) == 1 and data_before == 1)


def save_reload():
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0, 0, 1))
    layer = new_layer(obj, "Kept", "REPLACE", 0.35)
    key(obj, "location", 1, (2, 0, 1), layer)
    layer.solo, layer.mute = False, False
    obj.animation_data.action.layers.active = obj.animation_data.action.layers[0]
    before = evaluated(obj, 1, "location")
    path = Path(tempfile.mkdtemp()) / "layers.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    bpy.ops.wm.open_mainfile(filepath=str(path))
    obj = bpy.data.objects["Thing"]
    action = obj.animation_data.action
    kept = action.layers.get("Kept")
    check("reload_keeps_layers", kept is not None and kept.mix_mode == "REPLACE" and abs(kept.influence - 0.35) < 1e-6
          and action.layers.active.name == "Base")
    check("reload_plays_the_same", close(evaluated(obj, 1, "location"), before))


def operator():
    if not hasattr(bpy.types, "ANGELO_OT_anim_layer"):
        from angelo_agent import anim_layers_ui
        anim_layers_ui.register()   # The add-on is not enabled in a factory-startup background run.
    scene = fresh()
    obj = empty(scene)
    key(obj, "location", 1, (0, 0, 0))
    result = bpy.ops.angelo.anim_layer("EXEC_DEFAULT", operation="ADD", layer="Wave", influence=0.5,
                                       keys_json=json.dumps([{"property": "location", "index": 2,
                                                         "frames": [[1, 0], [13, 1]]}]))
    action = obj.animation_data.action
    check("operator_adds", result == {"FINISHED"} and action.layers.active.name == "Wave"
          and abs(action.layers.active.influence - 0.5) < 1e-6)
    result = bpy.ops.angelo.anim_layer("EXEC_DEFAULT", operation="SET", layer="Wave", mute="ON")
    check("operator_sets_flags", result == {"FINISHED"} and action.layers["Wave"].mute)
    refusals = {"add_without_name": dict(operation="ADD"),
                "merge_bottom": dict(operation="MERGE_DOWN", layer="Base"),
                "unknown_layer": dict(operation="SET", layer="Gone", influence=0.2),
                "foreign_field": dict(operation="MOVE", influence=0.2),
                "keys_not_list_for_all": dict(operation="SET", layer="Wave",
                                              keys_json=json.dumps([{"property": "location",
                                                                     "frames": [[1, 2.0]]}]))}
    for name, props in refusals.items():
        count = len(action.layers)
        try:
            refused = bpy.ops.angelo.anim_layer("EXEC_DEFAULT", **props) == {"CANCELLED"}
        except RuntimeError as error:
            refused = True
            REPORT["facts"]["refusal_" + name] = str(error).strip()[:200]
        check("refuses_" + name, refused and len(action.layers) == count)
    action.layers["Wave"].solo = True
    try:
        refused = bpy.ops.angelo.anim_layer("EXEC_DEFAULT", operation="FLATTEN") == {"CANCELLED"}
    except RuntimeError:
        refused = True
    check("flatten_refused_while_soloed", refused and len(action.layers) == 2)


def cost():
    """Evaluation time of one layer against four (per frame change, 60 bones x 10 channels)."""
    timings = {}
    for count in (1, 4):
        scene = fresh()
        data = bpy.data.armatures.new("Rig")
        rig = bpy.data.objects.new("Rig", data)
        scene.collection.objects.link(rig)
        bpy.context.view_layer.objects.active = rig
        bpy.ops.object.mode_set(mode="EDIT")
        for index in range(60):
            bone = data.edit_bones.new("b%02d" % index)
            bone.head, bone.tail = (index * 0.1, 0, 0), (index * 0.1, 0, 0.1)
        bpy.ops.object.mode_set(mode="OBJECT")
        action, slot = anim_layers.ensure_action(rig)
        anim_layers.ensure_base(action)
        for layer_index in range(count):
            layer = action.layers[0] if layer_index == 0 else new_layer(rig, "L%d" % layer_index, "OFFSET", 0.5)
            bag = anim_layers.channelbag(action, layer, slot, ensure=True)
            for index in range(60):
                for path, size in (("location", 3), ("rotation_quaternion", 4), ("scale", 3)):
                    for element in range(size):
                        curve = bag.fcurves.new('pose.bones["b%02d"].%s' % (index, path), index=element)
                        for frame in (1, 12, 24):
                            curve.keyframe_points.insert(frame, (1.0 if path != "location" else 0.0) + 0.01 * frame)
        for frame in range(1, 25):   # Warm-up.
            scene.frame_set(frame)
        start = time.perf_counter()
        for _ in range(5):
            for frame in range(1, 25):
                scene.frame_set(frame)
        timings[count] = (time.perf_counter() - start) / 120 * 1000
    REPORT["facts"]["frame_change_ms"] = timings
    check("cost_measured", timings[1] > 0 and timings[4] > 0, json.dumps(timings))


def main():
    try:
        for phase in (single_layer, offset_mode, per_channel_modes, mute_and_solo, keying, anchoring, merging,
                      armature, editors_and_api, save_reload, operator, cost):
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
    write_report()
    print("ANGELO_ANIM_LAYERS", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
