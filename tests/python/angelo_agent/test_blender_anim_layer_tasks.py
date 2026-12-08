# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's anim-layers set graded without a model (eval_anim_layer_tasks): every task fails as its fixture
leaves it, passes after the edit a person would make with Angelo's operation, and fails for the wrong edit that looks
close (the motion keyed into the base layer instead of a layer of its own; the wrong influence; baking that changes
the motion; deleting the layer instead of muting it). Writes anim-layer-tasks.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy

import eval_anim_layer_tasks as tasks  # noqa: E402
import survey_checks  # noqa: E402
import survey_fixtures  # noqa: E402
from angelo_agent import anim_layers  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layer-tasks"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"success": False, "checks": {}, "details": {}}
WAVE = [[1, [1, 1, 1]], [24, [1.04, 1.08, 1.04]], [48, [1, 1, 1]]]
SWAY = [[1, [0, 0, 0]], [12, [0.5, 0, 0]], [24, [0, 0, 0]], [36, [-0.5, 0, 0]], [48, [0, 0, 0]]]


def graded(task):
    scene = bpy.context.scene
    result = survey_checks.evaluate(bpy, scene, task["result_checks"], lambda alias: [])
    return result["success"], result


def fresh(task):
    bpy.ops.wm.read_factory_settings(use_empty=True)
    for fixture in task["fixtures"]:
        survey_fixtures.apply(bpy, bpy.context.scene, fixture)
    return bpy.context.view_layer.objects.active


def run(obj, params):
    anim_layers.run(bpy.context, obj, params)


EDITS = {   # task id -> (right edit, wrong edit)
    "breathing_30": (
        lambda obj: run(obj, {"operation": "ADD", "layer": "Breathing", "influence": 0.3, "cyclic": True,
                              "keys": [{"property": 'pose.bones["chest"].scale', "frames": WAVE}]}),
        lambda obj: run(obj, {"operation": "SET", "layer": "Base",
                              "keys": [{"property": 'pose.bones["chest"].scale', "frames": WAVE}]})),
    "sway_half": (
        lambda obj: run(obj, {"operation": "ADD", "layer": "Sway", "influence": 0.5,
                              "keys": [{"property": "location", "frames": SWAY}]}),
        lambda obj: run(obj, {"operation": "ADD", "layer": "Sway", "influence": 1.0,
                              "keys": [{"property": "location", "frames": SWAY}]})),
    "merge_sway": (
        lambda obj: run(obj, {"operation": "MERGE_DOWN", "layer": tasks.SWAY}),
        lambda obj: run(obj, {"operation": "REMOVE", "layer": tasks.SWAY})),
    "camera_shake_20": (
        lambda obj: run(obj, {"operation": "ADD", "layer": "Shake", "influence": 0.2, "keys": [
            {"property": "rotation_euler", "frames": [[f, [0.02 * ((f * 7) % 5 - 2), 0.0, 0.015 * ((f * 3) % 4 - 1.5)]]
                                                      for f in range(1, 49, 2)]}]}),
        lambda obj: run(obj, {"operation": "SET", "layer": "Base", "keys": [
            {"property": "rotation_euler", "frames": [[f, [1.5708 + 0.02 * ((f * 7) % 5 - 2), 0.0, 0.0]]
                                                      for f in range(1, 49, 2)]}]})),
    "lamp_swing_40": (
        lambda obj: run(obj, {"operation": "ADD", "layer": "Swing", "influence": 0.4, "cyclic": True, "keys": [
            {"property": "rotation_euler", "index": 1, "frames": [[1, 0.0], [12, 0.15], [24, 0.0], [36, -0.15],
                                                                  [48, 0.0]]}]}),
        lambda obj: run(obj, {"operation": "ADD", "layer": "Swing", "influence": 0.4, "keys": [
            {"property": "location", "index": 0, "frames": [[1, 0.0], [24, 0.3], [48, 0.0]]}]})),
    "target_bob_70": (
        lambda obj: run(obj, {"operation": "ADD", "layer": "Bob", "influence": 0.7, "cyclic": True, "keys": [
            {"property": "location", "index": 2, "frames": [[1, 0.0], [24, 0.4], [48, 0.0]]}]}),
        lambda obj: run(obj, {"operation": "SET", "layer": "Base", "keys": [
            {"property": "location", "index": 2, "frames": [[1, 1.0], [24, 1.4], [48, 1.0]]}]})),
    "mute_sway": (
        lambda obj: run(obj, {"operation": "SET", "layer": tasks.SWAY, "mute": "ON"}),
        lambda obj: run(obj, {"operation": "REMOVE", "layer": tasks.SWAY})),
}


def nla_path():
    """A build without animation layers (plain 2.1.0) gets the Sway on an NLA track; the same checks grade it."""
    original = tasks.layers_supported
    tasks.layers_supported = lambda bpy_: False
    try:
        by_id = {task["id"]: task for task in tasks.build_anim_layer_tasks()}
        obj = fresh(by_id["mute_sway"])
        sway = obj.animation_data.nla_tracks.get(tasks.SWAY)
        REPORT["checks"]["nla:fixture_puts_the_sway_on_a_track"] = sway is not None and \
            abs(bpy.context.scene.frame_set(12) or obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).location.x
                - 0.3) < 1e-3
        REPORT["checks"]["nla:mute_fails_before"] = not graded(by_id["mute_sway"])[0]
        sway.mute = True
        passed, detail = graded(by_id["mute_sway"])
        REPORT["checks"]["nla:muting_the_track_passes"] = passed
        REPORT["details"]["nla:mute"] = detail
        obj = fresh(by_id["merge_sway"])
        REPORT["checks"]["nla:merge_fails_before"] = not graded(by_id["merge_sway"])[0]
        obj = fresh(by_id["sway_half"])
        track = obj.animation_data.nla_tracks.new()
        track.name = "Sideways"
        action = bpy.data.actions.new("Sideways")
        slot = action.slots.new('OBJECT', obj.name)
        bag = action.layers.new("Layer").strips.new(type='KEYFRAME').channelbag(slot, ensure=True)
        curve = bag.fcurves.new("location", index=0)
        for frame, x in ((1, 0.0), (24, 1.0), (48, 0.0)):
            curve.keyframe_points.insert(frame, x)
        strip = track.strips.new("Sideways", 1, action)
        strip.action_slot = slot
        strip.blend_type, strip.use_animated_influence, strip.influence = 'ADD', True, 0.5
        strip.keyframe_insert("influence", frame=1)   # As the strip's Influence field keys it in the NLA editor.
        obj.animation_data.action_blend_type = 'COMBINE'
        passed, detail = graded(by_id["sway_half"])
        REPORT["checks"]["nla:a_track_at_half_strength_passes"] = passed
        REPORT["details"]["nla:sway_half"] = detail
    finally:
        tasks.layers_supported = original


def main():
    try:
        for task in tasks.build_anim_layer_tasks():
            right, wrong = EDITS[task["id"]]
            obj = fresh(task)
            before, detail = graded(task)
            REPORT["checks"][task["id"] + ":fails_before"] = not before
            right(obj)
            after, detail = graded(task)
            REPORT["checks"][task["id"] + ":passes_after_the_edit"] = after
            REPORT["details"][task["id"] + ":after"] = detail
            obj = fresh(task)
            wrong(obj)
            close, detail = graded(task)
            REPORT["checks"][task["id"] + ":fails_the_wrong_edit"] = not close
            REPORT["details"][task["id"] + ":wrong"] = detail
        nla_path()
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "anim-layer-tasks.json").write_text(json.dumps(REPORT, indent=1, default=str), encoding="utf-8")
    print("ANGELO_ANIM_LAYER_TASKS", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
