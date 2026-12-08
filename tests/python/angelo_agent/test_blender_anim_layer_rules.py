# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The rules an animation-layer edit is checked against before it writes (anim_layer_rules; doc/angelo/
animation_layers.rst, "Rules"), in the running app, background, no account, network or GPU:

* Merge All refused for a playing layer at influence 0 with nothing changed (no merge, no reorder), the native
  merge's refusal a RuntimeError that changes nothing, and the panel's buttons disabled for it;
* a merge over the scene's range keeps a lower layer's Cycles walk playing on every scene frame, and a shorter range
  is refused (MERGE_RANGE_SHORT) with nothing changed;
* one anchor rule (``ActionLayer.keying_anchor``): into the bottom playing layer, never a muted one;
* unique layer names: ``layers.new`` and a rename make a name unique; ADD and SET refuse a taken one (NAME_TAKEN);
* channel rules on the run route: a path into another datablock (parent, a constraint's target), the data's
  channels, a name and a driven channel are refused before any Action or layer is made;
* the agent's merge bound (TOO_MANY_KEYS), which the panel's Merge All does not apply;
* writers and readers with several layers: bake into a layered Action refused (bake_action and Bake Action), the
  ``bpy_extras`` channelbag only the active layer's, the keyframes check reading the active layer, the engine
  preflight's ``animation_layers`` section.
Writes anim-layer-rules.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

from angelo_agent import anim_channels, anim_layers, anim_layer_rules  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layer-rules"))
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
    obj.select_set(True)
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


def sampled(obj, frames, path="location"):
    rows = []
    for frame in frames:
        bpy.context.scene.frame_set(frame)
        rows.append(list(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).path_resolve(path)))
    return rows


def worst(a, b):
    return max((abs(x - y) for row_a, row_b in zip(a, b) for x, y in zip(row_a, row_b)), default=0.0)


def state(action):
    return [(layer.name, layer.mute, round(layer.influence, 4), sum(len(curve.keyframe_points)
             for strip in layer.strips for bag in strip.channelbags for curve in bag.fcurves)) for layer in action.layers]


def refused(name, call, reason):
    try:
        call()
    except Exception as error:   # noqa: BLE001  The reason is the test.
        check(name, anim_layer_rules.reason_of(error) == reason, error)
        return
    check(name, False, "not refused")


def ui():
    from angelo_agent import anim_layers_ui
    if not hasattr(bpy.types, "ANGELO_OT_anim_layer_flatten"):
        anim_layers_ui.register()   # The add-on is not enabled in a factory-startup background run.
    return anim_layers_ui


def merge_all_or_nothing():
    panel = ui()
    obj = empty(fresh())
    key(obj, "location", 1, (0, 0, 0))
    key(obj, "location", 24, (2, 0, 0))
    for name, influence, muted in (("A", 1.0, False), ("Muted", 1.0, True), ("Zero", 0.0, False), ("Top", 0.5, False)):
        layer = new_layer(obj, name, influence=influence)
        layer.mute = muted
        key(obj, "location", 12, (0, 0, 1), layer)
    action = obj.animation_data.action
    before = state(action)
    refused("merge_all_refuses_a_zero_influence_layer",
            lambda: anim_layers.run(bpy.context, obj, {"operation": "FLATTEN"}), "LAYER_ZERO_INFLUENCE")
    check("merge_all_refusal_changes_nothing", state(action) == before, state(action))
    check("merge_all_button_disabled", not bpy.ops.angelo.anim_layer_flatten.poll()
          and panel.ANGELO_OT_anim_layer_flatten.refusal(action) == panel.ZERO_PLAYING)
    action.layers.active = action.layers["Top"]
    check("merge_down_button_disabled", not bpy.ops.angelo.anim_layer_merge.poll()
          and panel.ANGELO_OT_anim_layer_merge.refusal(action) == panel.ZERO_BELOW)
    try:
        action.layers.merge_down(action.layers["Top"], frame_start=1, frame_end=24)
        native = False
    except RuntimeError:
        native = True
    check("native_merge_refusal_raises_and_changes_nothing", native and state(action) == before, state(action))


def merge_keeps_the_scene():
    for short in (False, True):
        obj = empty(fresh(96))
        bag = key(obj, "location", 1, (0, 0, 0))
        for frame, x in ((12, 1.0), (24, 0.0)):
            key(obj, "location", frame, (x, 0, 0))
        for curve in bag.fcurves:   # A 24-frame walk cycle playing over a 96-frame scene.
            curve.modifiers.new('CYCLES')
        layer = new_layer(obj, "Lift", influence=0.5)
        key(obj, "location", 6, (0, 0, 1), layer)
        frames = list(range(0, 98))   # The scene's frames and the one past each end (motion blur reads them).
        before, layers_before = sampled(obj, frames), state(obj.animation_data.action)
        params = {"operation": "MERGE_DOWN", "layer": "Lift", "frame_range": [1, 24] if short else []}
        if short:
            refused("merge_shorter_than_the_scene_refused", lambda: anim_layers.run(bpy.context, obj, params),
                    "MERGE_RANGE_SHORT")
            check("short_merge_refusal_changes_nothing", state(obj.animation_data.action) == layers_before)
        else:
            anim_layers.run(bpy.context, obj, params)
            gap = worst(before, sampled(obj, frames))
            check("merge_keeps_every_scene_frame_and_its_neighbours_with_a_cycles_layer_below", gap <= 1e-4,
                  "worst %.2e" % gap)


def anchor_rule():
    obj = empty(fresh())
    key(obj, "location", 1, (0, 0, 0))
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    middle = new_layer(obj, "Middle")
    top = new_layer(obj, "Top")
    action.layers[0].mute = True
    obj.rotation_euler = (0, 0, 0.3)
    check("anchor_is_the_bottom_playing_layer",
          top.keying_anchor(slot=slot, data_path="rotation_euler", index=2) == middle)
    check("no_anchor_for_the_bottom_playing_layer",
          middle.keying_anchor(slot=slot, data_path="rotation_euler", index=2) is None)
    anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Top", "keys": [
        {"property": "rotation_euler", "index": 2, "frames": [[1, 0.0], [12, 0.2]]}]})
    mid_bag = anim_layers.channelbag(action, middle, slot)
    base_bag = anim_layers.channelbag(action, action.layers[0], slot)
    check("anchor_lands_in_the_playing_layer", mid_bag is not None and mid_bag.fcurves.find("rotation_euler", index=2)
          is not None and base_bag.fcurves.find("rotation_euler", index=2) is None)
    check("anchored_value_kept", abs(sampled(obj, [1], "rotation_euler")[0][2] - 0.3) < 1e-4)
    # Keying an element nothing below supplies solves against its default: for a custom property with no UI data that
    # is 0, never memory the default array left unwritten (RNA_property_float_get_default_array; the suite once read
    # 1.4e23 here). A muted curve below supplies nothing and is never overwritten by an anchor.
    bare = empty(bpy.context.scene, "Bare")
    bare["bare"] = [3.0] * 70
    key(bare, "location", 1, (0, 0, 0))
    base_bag = anim_layers.channelbag(bare.animation_data.action, bare.animation_data.action.layers[0],
                                      bare.animation_data.action_slot)
    for index in (5, 66):
        base_bag.fcurves.new('["bare"]', index=index).mute = True
    offset = new_layer(bare, "Offset")
    bare.animation_data.action.layers.active = offset
    for index in (5, 66):
        bare.keyframe_insert('["bare"]', index=index, frame=1)
    values = sampled(bare, [1], '["bare"]')[0]
    check("a_custom_element_solves_against_zero", abs(values[5] - 3.0) < 1e-4 and abs(values[66] - 3.0) < 1e-4,
          [values[5], values[66]])
    # Only a curve that plays supplies the element: one on a layer at influence 0 does not (v7 review).
    still = empty(bpy.context.scene, "Still")
    key(still, "location", 1, (0, 0, 0))
    silent = new_layer(still, "Silent", influence=0.0)
    key(still, "rotation_euler", 1, (0, 0, 0.4), silent)
    above = new_layer(still, "Above")
    bottom = still.animation_data.action.layers[0]
    check("an_influence_0_curve_supplies_nothing",
          above.keying_anchor(slot=still.animation_data.action_slot, data_path="rotation_euler", index=2) == bottom)
    # A curve the person muted on the anchor layer is never overwritten by an anchor (v8 review).
    muted = key(still, "rotation_euler", 1, (0, 0, 0.7), bottom).fcurves.find("rotation_euler", index=2)
    muted.mute = True
    check("a_muted_anchor_curve_is_left_alone",
          above.keying_anchor(slot=still.animation_data.action_slot, data_path="rotation_euler", index=2) is None)
    # Any element of any array: a custom property of 70 numbers anchors element 64 as it does element 0, so the
    # value holds at any influence of the layer keyed (v6 review M6: an index cap left element 64 blending to 0).
    wide = empty(bpy.context.scene, "Wide")
    wide["wide"] = [5.0] * 70
    key(wide, "location", 1, (0, 0, 0))   # The bottom layer plays (for another channel).
    upper = new_layer(wide, "Upper")
    wide.animation_data.action.layers.active = upper
    wide.keyframe_insert('["wide"]', index=64, frame=1)
    bottom = anim_layers.channelbag(wide.animation_data.action, wide.animation_data.action.layers[0],
                                    wide.animation_data.action_slot)
    anchored = bottom.fcurves.find('["wide"]', index=64) if bottom is not None else None
    upper.influence = 0.5
    check("a_long_arrays_element_is_anchored", anchored is not None and abs(anchored.evaluate(1) - 5.0) < 1e-5
          and abs(sampled(wide, [1], '["wide"]')[0][64] - 5.0) < 1e-4,
          [anchored is not None, sampled(wide, [1], '["wide"]')[0][64]])


def unique_names():
    obj = empty(fresh())
    key(obj, "location", 1, (0, 0, 0))
    action = obj.animation_data.action
    first, second = action.layers.new("Dup"), action.layers.new("Dup")
    check("new_layer_names_are_unique", first.name == "Dup" and second.name == "Dup.001", second.name)
    second.name = "Dup"
    check("rename_keeps_names_unique", second.name != "Dup" and first.name == "Dup", second.name)
    refused("add_taken_name", lambda: anim_layers.run(bpy.context, obj, {"operation": "ADD", "layer": "Dup"}),
            "NAME_TAKEN")
    refused("set_taken_name", lambda: anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": second.name,
                                                                          "name": "Dup"}), "NAME_TAKEN")


def channel_rules():
    scene = fresh()
    other = empty(scene, "Other")
    obj = empty(scene)
    obj.parent = other
    follow = obj.constraints.new('COPY_LOCATION')
    follow.name, follow.target = "Follow", other
    for name, path, reason in (("parent", "parent.location", "ID_POINTER"), ("data", "data.lens", "OWNER_TYPE_MISMATCH"),
                               ("constraint_target", 'constraints["Follow"].target.location', "ID_POINTER"),
                               ("constraint_name", 'constraints["Follow"].name', "NOT_ANIMATABLE"),
                               ("name", "name", "NOT_ANIMATABLE")):
        refused("run_refuses_" + name, lambda: anim_layers.run(bpy.context, obj, {
            "operation": "ADD", "layer": "Bad", "keys": [{"property": path, "index": 0, "frames": [[1, 1.0]]}]}),
            reason)
    check("refused_keys_make_no_action", obj.animation_data is None or obj.animation_data.action is None)
    obj.driver_add("scale", 0).driver.expression = "1"
    refused("run_refuses_a_driven_channel", lambda: anim_layers.run(bpy.context, obj, {
        "operation": "ADD", "layer": "Bad", "keys": [{"property": "scale", "index": 0, "frames": [[1, 1.0]]}]}),
        "DRIVEN")


def more_codes():
    """INDEX_RANGE, RNA_ARRAY_LENGTH, a material's channel, TOO_MANY_CHANNELS (the run route has no schema cap),
    SLOT_NO_USER on real data; MERGE_FAILED (Merge Down and Merge All) and LAYER_AMBIGUOUS on stand-ins."""
    scene = fresh()
    bpy.ops.mesh.primitive_cube_add()
    cube = bpy.context.active_object
    cube.data.materials.append(bpy.data.materials.new("Paint"))

    def add(keys, target=cube):
        return lambda: anim_layers.run(bpy.context, target, {"operation": "ADD", "layer": "Bad", "keys": keys})
    refused("index_range", add([{"property": "location", "index": 5, "frames": [[1, 1.0]]}]), "INDEX_RANGE")
    refused("rna_array_length", add([{"property": "location", "frames": [[1, [1, 2, 3, 4, 5]]]}]), "RNA_ARRAY_LENGTH")
    refused("material_channel", add([{"property": "active_material.diffuse_color", "frames": [[1, [1, 0, 0, 1]]]}]),
            "ID_POINTER")
    many = empty(scene, "Many")
    for index in range(1025):
        many["p%04d" % index] = 0.0
    refused("too_many_channels", add([{"property": '["p%04d"]' % index, "index": 0, "frames": [[1, 1.0]]}
                                       for index in range(1025)], many), "TOO_MANY_CHANNELS")
    obj = empty(scene, "Loose")
    key(obj, "location", 1, (0, 0, 0))
    action = obj.animation_data.action
    upper = new_layer(obj, "Upper")
    nobody = action.slots.new('OBJECT', "Nobody")
    upper.strips[0].channelbag(nobody, ensure=True).fcurves.new("location", index=0).keyframe_points.insert(1, 1.0)
    sampled_obj = empty(scene, "Sampled")
    key(sampled_obj, "location", 1, (0, 0, 0))
    key(sampled_obj, "location", 24, (0, 0, 1))
    lower_bag = anim_layers.channelbag(sampled_obj.animation_data.action, sampled_obj.animation_data.action.layers[0],
                                      sampled_obj.animation_data.action_slot)
    lower_bag.fcurves.find("location", index=2).convert_to_samples(1, 24)
    top = new_layer(sampled_obj, "Top")
    key(sampled_obj, "location", 12, (0, 0, 0.5), top)
    before = state(sampled_obj.animation_data.action)
    refused("merge_into_samples", lambda: anim_layers.run(bpy.context, sampled_obj,
                                                          {"operation": "MERGE_DOWN", "layer": "Top"}), "MERGE_SAMPLED")
    try:   # Natively too, before anything changes (the write loop read a keyframe array samples do not have).
        sampled_obj.animation_data.action.layers.merge_down(top, frame_start=1, frame_end=24)
        native = False
    except RuntimeError as error:
        native = "samples" in str(error)
    check("merge_into_samples_refused_natively", native and state(sampled_obj.animation_data.action) == before)
    refused("slot_no_user", lambda: anim_layers.run(bpy.context, obj, {"operation": "MERGE_DOWN", "layer": "Upper"}),
            "SLOT_NO_USER")

    class Layer:
        def __init__(self, name, mute=False):
            self.name, self.mute, self.solo, self.influence, self.strips, self.mix_mode = name, mute, False, 1.0, (), \
                "OFFSET"


    class Layers(list):
        def merge_down(self, layer, **_settings):
            raise RuntimeError("a native refusal past the checks")

        def flatten(self, **_settings):
            raise RuntimeError("a native refusal past the checks")

    class Action:
        def __init__(self, *layers):
            self.layers, self.name = Layers(layers), "Stand-in"
    refused("merge_failed", lambda: anim_layers._merge(Action(Layer("Top")), Layer("Top"), 1, 24, 1.0), "MERGE_FAILED")
    refused("merge_all_failed", lambda: anim_layers.flatten(Action(Layer("Base"), Layer("Top")), scene, {},
                                                            bounded=False), "MERGE_FAILED")
    refused("layer_ambiguous", lambda: anim_layers.find_layer(Action(Layer("Twin"), Layer("Twin")), "Twin"),
            "LAYER_AMBIGUOUS")


def locked_animation():
    """A linked Action (M5) and NLA tweak mode (S9): every route and button refuses; the RNA functions refuse the
    linked Action too. A key index past the cap (M6) is refused at once."""
    panel = ui()
    path = Path(tempfile.mkdtemp()) / "library.blend"
    obj = empty(fresh())
    key(obj, "location", 1, (0, 0, 0))
    obj.animation_data.action.name = "Shared"
    new_layer(obj, "Second")
    bpy.ops.wm.save_as_mainfile(filepath=str(path))
    obj = empty(fresh(), "Local")
    with bpy.data.libraries.load(str(path), link=True) as (_source, target):
        target.actions = ["Shared"]
    linked = bpy.data.actions["Shared"]
    animation = obj.animation_data_create()
    animation.action = linked
    animation.action_slot = linked.slots[0]
    check("linked_action_is_not_editable", not linked.is_editable)
    refused("run_refuses_a_linked_action", lambda: anim_layers.run(bpy.context, obj, {"operation": "ADD",
                                                                                       "layer": "More"}), "LINKED")
    check("linked_action_buttons_disabled", not bpy.ops.angelo.anim_layer_add.poll()
          and not bpy.ops.angelo.anim_layer_flatten.poll() and panel.locked(obj) == panel.LINKED_ACTION)
    for name, call in (("new", lambda: linked.layers.new("More")),
                       ("move", lambda: linked.layers.move(linked.layers[1], 0)),
                       ("remove", lambda: linked.layers.remove(linked.layers[1])),
                       ("merge_down", lambda: linked.layers.merge_down(linked.layers[1], frame_start=1, frame_end=24))):
        try:
            call()
            native = False
        except RuntimeError as error:
            native = "linked or overridden" in str(error)
        check("rna_%s_refuses_a_linked_action" % name, native and len(linked.layers) == 2)
    obj = empty(fresh(), "Tweaked")
    key(obj, "location", 1, (0, 0, 0))
    animation = obj.animation_data
    track = animation.nla_tracks.new()
    strip = track.strips.new("Take", 1, animation.action)
    track.select = strip.select = True
    animation.nla_tracks.active = track
    animation.action = None
    animation.use_tweak_mode = True
    check("tweak_mode_entered", animation.use_tweak_mode)
    refused("run_refuses_tweak_mode", lambda: anim_layers.run(bpy.context, obj, {"operation": "ADD",
                                                                                  "layer": "More"}), "TWEAK_MODE")
    check("tweak_mode_buttons_disabled", not bpy.ops.angelo.anim_layer_add.poll()
          and panel.locked(obj) == panel.TWEAK)
    animation.use_tweak_mode = False
    obj = empty(fresh(), "Anchored")
    key(obj, "location", 1, (0, 0, 0))
    top = new_layer(obj, "Top")
    import time
    began = time.perf_counter()
    try:   # The element is looked up directly, so a huge index answers at once, as index 63 does.
        huge = top.keying_anchor(slot=obj.animation_data.action_slot, data_path="location", index=10 ** 9)
    except (TypeError, ValueError):
        huge = "refused"
    seconds = time.perf_counter() - began
    last = top.keying_anchor(slot=obj.animation_data.action_slot, data_path="location", index=63)
    check("anchor_index_is_capped", seconds < 0.5 and huge in ("refused", last), [seconds, str(huge), str(last)])
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    base = anim_layers.channelbag(action, action.layers[0], slot)
    check("absolute_writers_write_the_bottom_layer_while_it_alone_plays",
          anim_channels.absolute_channelbag(obj, ensure=True) == base)   # The new Top layer is active but empty.
    key(obj, "location", 5, (0, 0, 1), top)
    refused_absolute = False
    try:
        anim_channels.absolute_channelbag(obj, ensure=True)
    except Exception as error:   # noqa: BLE001
        refused_absolute = getattr(error, "code", None) == "ACTION_LAYERED"
    check("absolute_writers_refuse_when_another_layer_plays", refused_absolute)


def merge_bound():
    obj = empty(fresh(1000))
    key(obj, "location", 1, (0, 0, 0))
    layer = new_layer(obj, "Wide")
    for path in ("location", "rotation_euler", "scale"):
        key(obj, path, 10, (0.1, 0.1, 1.1) if path == "scale" else (0.1, 0.1, 0.1), layer)
    refused("agent_merge_bound", lambda: anim_layers.run(bpy.context, obj, {"operation": "FLATTEN"}), "TOO_MANY_KEYS")
    ui()
    result = bpy.ops.angelo.anim_layer_flatten()   # The person's own bake: no bound.
    check("panel_merge_all_is_not_bounded", result == {"FINISHED"} and len(obj.animation_data.action.layers) == 1)


def writers_and_readers():
    from bpy_extras import anim_utils
    from angelo_agent import validation_animation
    obj = empty(fresh())
    key(obj, "location", 1, (0, 0, 0))
    top = new_layer(obj, "Top")
    action, slot = obj.animation_data.action, obj.animation_data.action_slot
    action.layers.active = top
    check("bpy_extras_channelbag_is_only_the_active_layers", anim_utils.action_get_channelbag_for_slot(action, slot)
          is None)
    key(obj, "scale", 1, (1, 1, 1), top)
    bag = anim_utils.action_get_channelbag_for_slot(action, slot)
    check("one_channelbag_rule", bag is not None and bag == anim_channels.channelbag(obj)
          and validation_animation._channelbag(obj) == bag)
    try:
        anim_utils.bake_action(obj, action=action, frames=range(1, 5),
                               bake_options=anim_utils.BakeOptions(
                                   only_selected=False, do_pose=False, do_object=True, do_visual_keying=False,
                                   do_constraint_clear=False, do_parents_clear=False, do_clean=False,
                                   do_location=True, do_rotation=True, do_scale=True, do_bbone=False,
                                   do_custom_props=False))
        baked = False
    except RuntimeError:
        baked = True
    check("bake_into_a_layered_action_refused", baked and len(action.layers) == 2)
    try:   # An operator's error report reaches Python as a RuntimeError.
        result = bpy.ops.nla.bake(frame_start=1, frame_end=4, bake_types={'OBJECT'}, use_current_action=True)
    except RuntimeError as error:
        result = "several animation layers" in str(error)
    check("bake_action_operator_refuses", result is True and len(action.layers) == 2, result)
    section = anim_layers.export_section(None, {"exported": [obj.name]})
    check("engine_preflight_names_the_layers", section is not None and section["layered"][0]["layers"] == 2,
          json.dumps(section))


def main():
    try:
        for phase in (merge_all_or_nothing, merge_keeps_the_scene, anchor_rule, unique_names, channel_rules,
                      more_codes, locked_animation, merge_bound, writers_and_readers):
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
    (OUT / "anim-layer-rules.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_ANIM_LAYER_RULES", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
