# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""NLA evaluation of an F-Curve whose array index does not fit its property (anim_sys.cc, nlasnapshot_from_action).

Background, run with --debug-memory. A single-value property's curve can carry any array index (a file holds one, and
the channelbag API accepts one). Before the fix the NLA validated such a curve as index 0 but wrote its value, and its
blend-domain bit, at the curve's own index into a one-value snapshot: a write past the allocation (guardedalloc:
"Memoryblock NlaEvalChannelSnapshot: end corrupt") and a property that never animated. The NLA now agrees with
evaluation outside it (BKE_animsys_rna_path_resolve): a single-value property takes its curve whatever the index, and
an array index past an array property's length writes nothing.

Checks, each against an independent expectation (the keyed linear values, a control at index 0, the same curve
outside the NLA, seeded values no valid curve writes), in a strip and as the active action: a single-value curve at
array index 1 or -1 animates exactly as the index-0 control; an array property's curve at location[5] or
location[-1] writes nothing while location[0] beside it plays and the other components keep their seeds; a
quaternion curve at component 4, alone, leaves a non-identity rotation as it was (before the fix the NLA flushed the
identity quaternion over it). All of it holds again after saving the file and opening it, which keeps every stored
index. Stated limit (coordinator, 2026-12-01): two curves on one single-value property ([0] and [1]) may resolve
in a different order with and without the NLA, as before this branch (no memory access; a behaviour follow-up).
Negative indices go in through the layered strip's key_insert (``fcurves.new`` refuses them); the animrig
GTest AnimationEvaluationTest.rna_path_resolve_array_index_bounds covers the resolver too. Insert Keyframes in the
Graph Editor on a selected curve at such an index: an array curve at -1 keys nothing (never the whole property), a
single-value curve at index 1 keys nothing and creates no index-0 one, and a location[0] control keys as usual.
The same scenario also runs in a child Blender started
with --debug-memory, whose guardedalloc checks every block it frees: the suite reads the child's output and fails on any
"end corrupt" or other "Memoryblock" report, so a regression fails here without anyone reading a log. Before the fix
both fail (the value went to an out-of-bounds slot, so the property never animated, and the child reported the
corrupt snapshot on every frame).
Writes nla-scalar-index.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import subprocess
import tempfile
import traceback
from pathlib import Path

import bpy
from bpy_extras import anim_utils

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-nla-scalar-index"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}}
KEYS = ((1, 2.0), (10, 5.0))   # Linear keys: frame 4 plays 3.0.
FRAMES = (1, 4, 10)
PLAYED = [2.0, 3.0, 5.0]
SEED_LOCATION = (0.0, 0.5, -0.75)            # Components no valid curve writes: they must keep these.
SEED_QUATERNION = (0.7071068, 0.7071068, 0.0, 0.0)   # Not identity, so a flush of the default shows.


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = str(detail)[:300]


def add_curve(action, slot, bag, path, index, keys):
    """A curve keying ``path[index]``. A negative index, which a file can hold and ``fcurves.new`` refuses, goes in
    through the layered strip's ``key_insert``, which takes any index."""
    if index >= 0:
        curve = bag.fcurves.new(path, index=index)
        for frame, value in keys:
            curve.keyframe_points.insert(frame, value)
    else:
        strip = action.layers[0].strips[0]
        for frame, value in keys:
            assert strip.key_insert(slot, path, index, value, frame), (path, index)
        curve = next(item for item in bag.fcurves if item.data_path == path and item.array_index == index)
    for point in curve.keyframe_points:
        point.interpolation = "LINEAR"
    return curve


def keyed_object(name, curves, in_strip):
    """An Empty whose action keys each ``(path, index, keys)``, played from an NLA strip or as its active action."""
    scene = bpy.context.scene
    obj = bpy.data.objects.new(name, None)
    scene.collection.objects.link(obj)
    obj.location = SEED_LOCATION
    obj.rotation_mode = "QUATERNION"
    obj.rotation_quaternion = SEED_QUATERNION
    action = bpy.data.actions.new(name)
    slot = action.slots.new(id_type="OBJECT", name=name)
    bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
    for path, index, keys in curves:
        add_curve(action, slot, bag, path, index, keys)
    animation = obj.animation_data_create()
    if in_strip:
        strip = animation.nla_tracks.new().strips.new(name, 1, action)
        strip.action_slot = slot
    else:
        animation.action = action
        animation.action_slot = slot
    return obj


def rounded(value):
    """One property value, rounded per component (a float or a sequence of floats)."""
    if isinstance(value, float):
        return round(value, 4)
    return tuple(round(component, 4) for component in value)


def values_at(read):
    scene = bpy.context.scene
    out = []
    for frame in FRAMES:
        scene.frame_set(frame)
        out.append(rounded(read()))
    return out


def evaluate(prefix):
    """``prefix`` names the checks of one pass (before saving, after reopening)."""
    objects = bpy.data.objects
    want = values_at(lambda: objects["Control"].empty_display_size)
    for name in ("ScalarNLA", "ScalarAction", "ScalarNegativeNLA", "ScalarNegativeAction"):
        got = values_at(lambda: objects[name].empty_display_size)
        check(prefix + name + "_a_single_value_curve_at_another_index_animates", got == want == PLAYED, (got, want))
    # location[5] and location[-1] write nothing (the property has 0 to 2), while location[0] beside them plays, in a
    # strip and outside one.
    seeded = [rounded(SEED_LOCATION[1:])] * len(FRAMES)
    for name in ("ArrayNLA", "ArrayAction", "ArrayNegativeNLA", "ArrayNegativeAction"):
        x = values_at(lambda: objects[name].location[0])
        rest = values_at(lambda: objects[name].location[1:])
        check(prefix + name + "_an_array_index_past_the_length_writes_nothing", x == PLAYED and rest == seeded,
              (x, rest))
    # rotation_quaternion[4] alone (the property has 4 components) writes nothing: the rotation keeps its value.
    kept = [rounded(SEED_QUATERNION)] * len(FRAMES)
    for name in ("QuaternionNLA", "QuaternionAction"):
        rotation = values_at(lambda: objects[name].rotation_quaternion)
        check(prefix + name + "_an_invalid_quaternion_component_alone_keeps_the_rotation", rotation == kept, rotation)


def stored_curves(name):
    """The (path, array index) of every curve the fixture object ``name`` plays, as stored, in channelbag order: from
    its NLA strip or its active action. Raises when the object, its action or its slot is missing."""
    animation = bpy.data.objects[name].animation_data
    if animation.nla_tracks:
        strip = animation.nla_tracks[0].strips[0]
        action, slot = strip.action, strip.action_slot
    else:
        action, slot = animation.action, animation.action_slot
    if action is None or slot is None:
        raise RuntimeError(f"{name}: no action or slot")
    bag = anim_utils.action_get_channelbag_for_slot(action, slot)
    return [(curve.data_path, curve.array_index) for curve in bag.fcurves]


def stored_indices():
    """Every fixture object's stored curves (``FIXTURE``), to compare before saving and after opening."""
    return {name: stored_curves(name) for name in FIXTURE}


FIXTURE = {   # name: (curves, in_strip)
    "ScalarNLA": ([("empty_display_size", 1, KEYS)], True),
    "Control": ([("empty_display_size", 0, KEYS)], True),
    "ScalarAction": ([("empty_display_size", 1, KEYS)], False),
    "ScalarNegativeNLA": ([("empty_display_size", -1, KEYS)], True),
    "ScalarNegativeAction": ([("empty_display_size", -1, KEYS)], False),
    "ArrayNLA": ([("location", 0, KEYS), ("location", 5, ((1, 7.0), (10, 9.0)))], True),
    "ArrayAction": ([("location", 0, KEYS), ("location", 5, ((1, 7.0), (10, 9.0)))], False),
    "ArrayNegativeNLA": ([("location", 0, KEYS), ("location", -1, ((1, 7.0), (10, 9.0)))], True),
    "ArrayNegativeAction": ([("location", 0, KEYS), ("location", -1, ((1, 7.0), (10, 9.0)))], False),
    "QuaternionNLA": ([("rotation_quaternion", 4, ((1, 0.3), (10, 0.9)))], True),
    "QuaternionAction": ([("rotation_quaternion", 4, ((1, 0.3), (10, 0.9)))], False),
}


def build():
    for name, (curves, in_strip) in FIXTURE.items():
        keyed_object(name, curves, in_strip)


def in_editor(ui_type, operator, names, index=None, **props):
    """Runs ``operator`` in an area shown as ``ui_type`` (the Graph Editor "FCURVES", the Dope Sheet "DOPESHEET") with
    only the curves of objects ``names`` selected (only those at stored ``index``, when given), keys included."""
    for obj in bpy.data.objects:
        obj.select_set(obj.name in names)
        animation = obj.animation_data
        action = animation.action if animation else None
        if action is not None:
            for curve in anim_utils.action_get_channelbag_for_slot(action, animation.action_slot).fcurves:
                curve.select = obj.name in names and (index is None or curve.array_index == index)
                for point in curve.keyframe_points:
                    point.select_control_point = curve.select
    bpy.context.view_layer.objects.active = bpy.data.objects[names[0]]
    window = bpy.context.window_manager.windows[0]
    area = window.screen.areas[0]
    kind, area.ui_type = area.ui_type, ui_type
    try:
        area.spaces.active.dopesheet.show_only_selected = False
        region = next(item for item in area.regions if item.type == "WINDOW")
        with bpy.context.temp_override(window=window, area=area, region=region):
            return operator(**props)
    finally:
        area.ui_type = kind


def insert_keyframes_on(name, index, ui_type="FCURVES"):
    """Insert Keyframes (Only Selected Channels) at frame 20, in the Graph Editor or the Dope Sheet, with only
    ``name``'s curve at stored ``index`` selected. Returns the operator's result."""
    bpy.context.scene.frame_set(20)
    operator = bpy.ops.graph.keyframe_insert if ui_type == "FCURVES" else bpy.ops.action.keyframe_insert
    return in_editor(ui_type, operator, [name], index, type="SEL")


def keyed_at(name, frame):
    """(path, index) of every curve of ``name``'s active action with a key at ``frame``, and the curve count."""
    animation = bpy.data.objects[name].animation_data
    curves = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot).fcurves
    return sorted((c.data_path, c.array_index) for c in curves
                  if any(abs(p.co[0] - frame) < 1e-4 for p in c.keyframe_points)), len(curves)


def keying(prefix=""):
    """Insert Keyframes on a selected curve whose stored index is not a component of its property: an array curve at
    -1 keys nothing (never the whole property, which -1 asks for in a keying request); a single-value curve at index 1
    keys nothing either (as before this branch) and creates no index-0 curve. Control: location[0] selected keys that
    curve."""
    for editor in ("FCURVES", "DOPESHEET"):   # Graph Editor and Dope Sheet: the same rule.
        tag = prefix + editor.lower() + "_"
        names = {kind: tag + kind for kind in ("array", "scalar", "control")}
        keyed_object(names["array"], [("location", 0, KEYS), ("location", -1, KEYS)], False)
        keyed_object(names["scalar"], [("empty_display_size", 1, KEYS)], False)
        keyed_object(names["control"], [("location", 0, KEYS)], False)
        results = {kind: (insert_keyframes_on(name, index, editor), *keyed_at(name, 20))
                   for kind, name, index in (("array", names["array"], -1), ("scalar", names["scalar"], 1),
                                             ("control", names["control"], 0))}
        check(tag + "insert_keyframes_on_an_array_curve_at_minus_1_keys_nothing",
              results["array"][1:] == ([], 2), results["array"])
        check(tag + "insert_keyframes_on_a_scalar_curve_at_index_1_keys_nothing",
              results["scalar"][1:] == ([], 1), results["scalar"])
        check(tag + "insert_keyframes_control_keys_the_selected_component",
              results["control"] == ({"FINISHED"}, [("location", 0)], 1), results["control"])
    # A deliberate whole-property request (index -1 from Python) still keys every component.
    whole = bpy.data.objects.new(prefix + "WholeKey", None)
    bpy.context.scene.collection.objects.link(whole)
    whole.keyframe_insert("location", index=-1, frame=5)
    bag = anim_utils.action_get_channelbag_for_slot(whole.animation_data.action, whole.animation_data.action_slot)
    check(prefix + "a_deliberate_whole_property_request_keys_every_component",
          sorted((c.data_path, c.array_index) for c in bag.fcurves) == [("location", i) for i in range(3)],
          [(c.data_path, c.array_index) for c in bag.fcurves])


def class_sites(prefix=""):
    """The other sites this fix bounds, run where guardedalloc watches (the --debug-memory child): pose blending and
    applying from an action with rotation_quaternion[4] and rotation_euler[-1] curves beside a valid location key;
    Blend to Default and Clean Channels on single-key location[5] and location[-1] curves, which have no default
    (their keys are kept), beside a valid control that Blend to Default does move."""
    scene = bpy.context.scene
    arm = bpy.data.armatures.new(prefix + "Rig")
    rig = bpy.data.objects.new(prefix + "Rig", arm)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    bone = arm.edit_bones.new("B")
    bone.head, bone.tail = (0.0, 0.0, 0.0), (0.0, 0.0, 1.0)
    bpy.ops.object.mode_set(mode="OBJECT")
    pose_bone = rig.pose.bones["B"]
    pose_bone.rotation_mode = "QUATERNION"
    pose_bone.rotation_quaternion = SEED_QUATERNION
    action = bpy.data.actions.new(prefix + "RigPose")
    slot = action.slots.new(id_type="OBJECT", name=prefix + "Rig")
    bag = anim_utils.action_ensure_channelbag_for_slot(action, slot)
    add_curve(action, slot, bag, 'pose.bones["B"].location', 0, ((1, 2.0), (10, 2.0)))
    add_curve(action, slot, bag, 'pose.bones["B"].rotation_quaternion', 4, ((1, 0.3), (10, 0.3)))
    add_curve(action, slot, bag, 'pose.bones["B"].rotation_euler', -1, ((1, 1.0), (10, 1.0)))
    rig.pose.blend_pose_from_action(action, blend_factor=1.0, evaluation_time=1.0)
    blended = (round(pose_bone.location[0], 4), rounded(pose_bone.rotation_quaternion))
    pose_bone.location[0] = 0.0
    rig.pose.apply_pose_from_action(action, evaluation_time=1.0)
    applied = (round(pose_bone.location[0], 4), rounded(pose_bone.rotation_quaternion))
    want = (2.0, rounded(SEED_QUATERNION))
    check(prefix + "pose_blend_and_apply_skip_rotation_components_the_bone_lacks", blended == applied == want,
          (blended, applied, want))
    keyed_object(prefix + "Defaults", [("location", 5, ((1, 3.0),)), ("location", -1, ((1, 0.0),))], False)
    keyed_object(prefix + "DefaultsControl", [("location", 1, ((1, 3.0),))], False)
    names = [prefix + "Defaults", prefix + "DefaultsControl"]
    scene.frame_set(1)
    blend = in_editor("FCURVES", bpy.ops.graph.blend_to_default, names, factor=1.0)
    clean = in_editor("FCURVES", bpy.ops.graph.clean, [prefix + "Defaults"], channels=True)
    kept = {(path, index): values for path, index, values in curve_values(prefix + "Defaults")}
    control = curve_values(prefix + "DefaultsControl")
    check(prefix + "clean_and_blend_to_default_keep_keys_without_a_default",
          blend == clean == {"FINISHED"} and kept == {("location", 5): [3.0], ("location", -1): [0.0]}
          and control == [("location", 1, [0.0])], (blend, clean, kept, control))


def curve_values(name):
    """(path, stored index, key values) of every curve of ``name``'s active action."""
    animation = bpy.data.objects[name].animation_data
    curves = anim_utils.action_get_channelbag_for_slot(animation.action, animation.action_slot).fcurves
    return [(c.data_path, c.array_index, [round(p.co[1], 4) for p in c.keyframe_points]) for c in curves]


CHILD = "--nla-scalar-index-child"
MEMORY_REPORTS = ("end corrupt", "Memoryblock")   # guardedalloc's reports of a damaged block (--debug-memory).


def child():
    """The scenario alone, in a child Blender with --debug-memory: its output is what the parent reads."""
    build()
    evaluate("")
    keying("child_")
    class_sites("child_")
    print("ANGELO_NLA_CHILD", json.dumps({"checks": REPORT["checks"], "details": REPORT["details"]}))


def guarded_run():
    """Run the scenario in a child Blender with --debug-memory and check its own output for damaged blocks."""
    command = [bpy.app.binary_path, "-b", "--factory-startup", "--debug-memory", "--python-exit-code", "1",
               "--python", os.path.abspath(__file__), "--", CHILD]
    try:   # Shorter than the suite runner's own deadline, so this report is still written.
        run = subprocess.run(command, capture_output=True, text=True, timeout=180)
    except subprocess.TimeoutExpired as error:
        out = lambda data: data.decode(errors="replace") if isinstance(data, bytes) else (data or "")  # noqa: E731
        REPORT["child_stdout_tail"], REPORT["child_stderr_tail"] = out(error.stdout)[-2000:], out(error.stderr)[-2000:]
        check("debug_memory_reports_no_damaged_block", False, "the child ran past 180 s")
        check("the_child_checks_pass_too", False, "the child ran past 180 s")
        return
    output = run.stdout + run.stderr
    damaged = [line for line in output.splitlines() if any(token in line for token in MEMORY_REPORTS)]
    reported = next((line.split(" ", 1)[1] for line in output.splitlines() if line.startswith("ANGELO_NLA_CHILD ")),
                    None)
    try:
        marker = json.loads(reported) if reported else {}
        child_checks = dict(marker.get("checks", {}))
        REPORT["child_details"] = marker.get("details", {})   # The observed values behind each child check.
    except (ValueError, AttributeError, TypeError):   # A malformed marker: kept in the tails below.
        child_checks = {}
    healthy = run.returncode == 0 and not damaged and bool(child_checks) and all(child_checks.values())
    detail = f"exit {run.returncode}; {damaged[:3]}"
    if not healthy:   # Keep the child's own words: a Python error before the marker says nothing otherwise.
        REPORT["child_stdout_tail"], REPORT["child_stderr_tail"] = run.stdout[-2000:], run.stderr[-2000:]
        detail += f"; stderr tail: {run.stderr[-200:]!r}"
    check("debug_memory_reports_no_damaged_block", healthy, detail)
    check("the_child_checks_pass_too", bool(child_checks) and all(child_checks.values()), child_checks)


def main():
    if CHILD in sys.argv:
        child()
        return
    try:
        REPORT["phase"] = "guarded"
        guarded_run()
        REPORT["phase"] = "build"
        build()
        REPORT["phase"] = "evaluate"
        evaluate("")
        REPORT["phase"] = "reload"   # The file-load path: the same curves read back from a saved file.
        before = stored_indices()
        expected = {name: [(path, index) for path, index, _keys in curves] for name, (curves, _s) in FIXTURE.items()}
        check("the_fixture_stores_every_index", before == expected, before)
        path = OUT / "nla_scalar_index.blend"
        saved = bpy.ops.wm.save_as_mainfile(filepath=str(path), copy=True)
        if saved != {"FINISHED"}:
            raise RuntimeError(f"saving {path.name} returned {saved}")
        opened = bpy.ops.wm.open_mainfile(filepath=str(path))
        after = stored_indices()
        check("the_file_keeps_every_stored_index", opened == {"FINISHED"} and after == expected, (opened, after))
        evaluate("reloaded_")
        REPORT["phase"] = "keying"
        keying()
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "nla-scalar-index.json").write_text(json.dumps(REPORT, indent=1), encoding="utf-8")
    print("ANGELO_NLA_SCALAR_INDEX", "PASS" if REPORT["success"] else "FAIL")
    sys.exit(0 if REPORT["success"] else 1)


main()
