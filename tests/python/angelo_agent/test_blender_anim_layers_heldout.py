# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation layers on animated files the work was never developed on (doc/angelo/animation_layers.rst,
"Validation"): Blender's own animation test files (``tests/files/animation``: a lamp, a dolphin, a chinchilla rig, IK,
path and constraint scenes). For every animated object, sampled on the scene's frames: an empty layer changes nothing;
an Offset layer at 0.4 adds 0.4 of its location keys and composes 0.5 of a bone rotation (against ``mathutils``); a
key inserted on that layer gives the posed location; merging it down keeps every sampled frame and leaves the layer
count as it was. Driven channels are left out (a driver overrides animation). Writes anim-layers-heldout.json under
ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import traceback
from pathlib import Path

import bpy
from mathutils import Quaternion

from angelo_agent import anim_layers  # noqa: E402

ROOT = Path(__file__).resolve().parents[3]
FILES = ("luxo.blend", "dolphin.blend", "chinchilla_mdef.blend", "IK.blend", "pathJumper.blend", "CtrlObject.blend",
         "cubesphere.blend")
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-anim-layers"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = {"phase": "start", "success": False, "checks": {}, "details": {}, "facts": {}}
EPS = 1e-4
MAX_FRAMES = 30


def check(name, passed, detail=""):
    REPORT["checks"][name] = bool(passed)
    REPORT["details"][name] = detail


def frames(scene):
    count = scene.frame_end - scene.frame_start + 1
    step = max(1, count // MAX_FRAMES)
    return list(range(scene.frame_start, scene.frame_end + 1, step))


def driven(obj):
    animation = obj.animation_data
    return {(curve.data_path, curve.array_index) for curve in (animation.drivers if animation else ())}


def sample(objects, paths, at):
    scene = bpy.context.scene
    values = {}
    for frame in at:
        scene.frame_set(frame)
        depsgraph = bpy.context.evaluated_depsgraph_get()
        for obj in objects:
            target = obj.evaluated_get(depsgraph)
            for path in paths[obj.name]:
                values[(obj.name, path, frame)] = list(target.path_resolve(path))
    return values


def worst(a, b):
    return max((abs(x - y) for key in a for x, y in zip(a[key], b[key])), default=0.0)


def rotation_path(owner, prefix=""):
    mode = owner.rotation_mode
    name = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}.get(mode, "rotation_euler")
    return prefix + name


def heldout(name):
    folder = Path(os.environ.get("ANGELO_QA_ANIMATION_FILES") or ROOT / "tests/files/animation")   # The input.
    bpy.ops.wm.open_mainfile(filepath=str(folder / name), load_ui=False)
    scene = bpy.context.scene
    at = frames(scene)
    objects = [obj for obj in scene.objects if obj.library is None and anim_layers.action_and_slot(obj)[0]]
    if not objects:
        REPORT["facts"][name] = "no animated object"
        return
    paths = {}
    for obj in objects:
        paths[obj.name] = ["location", rotation_path(obj), "scale"]
        if obj.type == 'ARMATURE' and obj.pose and obj.pose.bones:
            bone = obj.pose.bones[0]
            prefix = 'pose.bones["%s"].' % bone.name
            paths[obj.name] += [prefix + "location", rotation_path(bone, prefix)]
    base = sample(objects, paths, at)
    counts = {obj.name: len(obj.animation_data.action.layers) for obj in objects}

    # An empty layer changes nothing.
    for obj in objects:
        bpy.context.view_layer.objects.active = obj
        anim_layers.run(bpy.context, obj, {"operation": "ADD", "layer": "Held", "influence": 0.4})
    check(name + ":empty_layer_changes_nothing", worst(base, sample(objects, paths, at)) <= 1e-6)

    # Offset keys: 0.4 of a location wave, and 0.5 of a bone rotation (set below to influence 0.5 on a second layer).
    mid = at[len(at) // 2]
    for obj in objects:
        bpy.context.view_layer.objects.active = obj
        keys = [{"property": "location", "frames": [[at[0], [0, 0, 0]], [mid, [0.3, -0.2, 0.5]], [at[-1], [0, 0, 0]]]}]
        keys = [key for key in keys if not {("location", i) for i in range(3)} & driven(obj)]
        if keys:
            anim_layers.run(bpy.context, obj, {"operation": "SET", "layer": "Held", "keys": keys})
    wave = sample(objects, paths, at)
    misses = []
    for obj in objects:
        action, slot = anim_layers.action_and_slot(obj)
        bag = anim_layers.channelbag(action, action.layers["Held"], slot)
        for frame in at:
            for index in range(3):
                curve = bag.fcurves.find("location", index=index) if bag else None
                if curve is None:
                    continue
                want = base[(obj.name, "location", frame)][index] + 0.4 * curve.evaluate(frame)
                got = wave[(obj.name, "location", frame)][index]
                if abs(want - got) > EPS:
                    misses.append((obj.name, frame, index, round(got - want, 6)))
    check(name + ":offset_adds_its_share", not misses, str(misses[:5]))

    bone_misses = []
    for obj in objects:
        if obj.type != 'ARMATURE' or not obj.pose.bones or obj.pose.bones[0].rotation_mode != 'QUATERNION':
            continue
        bpy.context.view_layer.objects.active = obj
        bone_path = 'pose.bones["%s"].rotation_quaternion' % obj.pose.bones[0].name
        turn = Quaternion((0, 0, 1), 0.6)
        anim_layers.run(bpy.context, obj, {"operation": "ADD", "layer": "Turn", "influence": 0.5, "keys": [
            {"property": bone_path, "frames": [[at[0], list(turn)]]}]})
        turned = sample([obj], {obj.name: [bone_path]}, at)
        for frame in at:
            want = Quaternion(base[(obj.name, bone_path, frame)]) @ Quaternion((0, 0, 1), 0.3)
            got = Quaternion(turned[(obj.name, bone_path, frame)])
            if got.rotation_difference(want).angle > 1e-3:
                bone_misses.append((obj.name, frame))
        anim_layers.run(bpy.context, obj, {"operation": "REMOVE", "layer": "Turn"})
        anim_layers.run(bpy.context, obj, {"operation": "ACTIVATE", "layer": "Held"})
    check(name + ":bone_rotation_composes", not bone_misses, str(bone_misses[:5]))

    # A key on the layer gives the pose.
    key_misses = []
    for obj in objects:
        if {("location", i) for i in range(3)} & driven(obj):
            continue
        scene.frame_set(mid)
        posed = [v + d for v, d in zip(obj.evaluated_get(bpy.context.evaluated_depsgraph_get()).location,
                                       (0.25, 0.5, -0.75))]
        obj.location = posed
        obj.keyframe_insert("location")
        got = sample([obj], {obj.name: ["location"]}, [mid])[(obj.name, "location", mid)]
        if max(abs(a - b) for a, b in zip(got, posed)) > 1e-3:
            key_misses.append((obj.name, got, posed))
    check(name + ":keying_gives_the_pose", not key_misses, str(key_misses[:3]))

    # Merge down keeps every sampled frame.
    before = sample(objects, paths, at)
    for obj in objects:
        bpy.context.view_layer.objects.active = obj
        anim_layers.run(bpy.context, obj, {"operation": "MERGE_DOWN", "layer": "Held",
                                           "frame_range": [scene.frame_start, scene.frame_end]})
    after = sample(objects, paths, at)
    check(name + ":merge_keeps_the_animation", worst(before, after) <= EPS, "worst %.2e" % worst(before, after))
    check(name + ":merge_restores_layer_count",
          all(len(obj.animation_data.action.layers) == max(counts[obj.name], 1) for obj in objects))
    REPORT["facts"][name] = {"objects": [obj.name for obj in objects], "frames": len(at)}


def main():
    try:
        for name in FILES:
            REPORT["phase"] = name
            try:
                heldout(name)
            except Exception:
                REPORT["details"]["error_" + name] = traceback.format_exc()
                REPORT["checks"]["file_" + name] = False
        REPORT["phase"] = "complete"
        REPORT["failed_checks"] = [name for name, passed in REPORT["checks"].items() if not passed]
        REPORT["success"] = bool(REPORT["checks"]) and not REPORT["failed_checks"]
    except Exception:
        REPORT["error"] = traceback.format_exc()
    (OUT / "anim-layers-heldout.json").write_text(json.dumps(REPORT, indent=1, default=float), encoding="utf-8")
    print("ANGELO_ANIM_LAYERS_HELDOUT", "PASS" if REPORT["success"] else "FAIL", REPORT.get("failed_checks"))
    sys.exit(0 if REPORT["success"] else 1)


main()
