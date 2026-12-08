# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Angelo's side of the engine round trip (run_engines.py): in a background Angelo, import each corpus FBX with
File > Import's importer, export it for Unity, Unreal and Godot with Angelo's engine export (``engine_export``), and
record what the scene holds in engine-neutral terms, BEFORE any engine sees a file:

* ``up``: the scene's height (world Z extent of every mesh, metres) and ``plan``: its two other extents, sorted;
* ``bones``: per exported armature, every bone's rest head in world metres (distances between them don't depend on
  an engine's axes or handedness);
* ``clips``: the intended source takes (name, seconds) and ``shape_keys``: every shape key name;
* Angelo's own verdict and read-back findings per engine.

    angelo -b --factory-startup --python make_exports.py -- CORPUS_DIR OUT_DIR [NAME ...]
"""

import json
import math
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import suite_isolation  # noqa: E402,F401

import bpy

ENGINES = ("UNITY", "UNREAL", "GODOT")


def clear():
    for name in ("objects", "meshes", "armatures", "materials", "images", "actions", "cameras", "lights", "curves",
                 "collections"):
        items = list(getattr(bpy.data, name))
        if items:
            bpy.data.batch_remove(items)


def facts(objects, scene):
    """The scene in engine-neutral terms, in the rest pose (what an engine's imported mesh and skeleton show)."""
    armatures = [obj.data for obj in objects if obj.type == "ARMATURE"]
    kept = [(arm, arm.pose_position) for arm in armatures]
    for arm in armatures:
        arm.pose_position = "REST"
    try:
        return _facts(objects, scene)
    finally:
        for arm, position in kept:
            arm.pose_position = position


def _facts(objects, scene):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    metres = scene.unit_settings.scale_length or 1.0
    lo, hi = [math.inf] * 3, [-math.inf] * 3
    keys, bones = set(), {}
    meshes = []
    for obj in objects:
        if obj.type == "MESH":
            # Every evaluated vertex in world space (skin, shape keys and modifiers applied), never the 8 corners
            # of the object's own box: a rotated box's world box is larger than the mesh (11-27: maya_rotation_order
            # read 0.022 m tall against the 0.0194 m both Godot and Unreal draw).
            ev = obj.evaluated_get(depsgraph)
            mesh = ev.to_mesh()
            try:
                if mesh.vertices:
                    meshes.append([obj.name, obj.data.name])
                world = ev.matrix_world
                for v in mesh.vertices:
                    p = world @ v.co
                    for i in range(3):
                        lo[i], hi[i] = min(lo[i], p[i] * metres), max(hi[i], p[i] * metres)
            finally:
                ev.to_mesh_clear()
            if obj.data.shape_keys:
                keys.update(k.name for k in obj.data.shape_keys.key_blocks[1:])
        if obj.type == "ARMATURE":
            # Where each bone is in the evaluated pose (the rest pose while pose_position is REST, in ``facts``).
            pose = obj.evaluated_get(depsgraph).pose
            bones[obj.name] = {b.name: [v * metres for v in obj.matrix_world @ b.head] for b in pose.bones}
    fps = scene.render.fps / scene.render.fps_base
    extents = [h - l for l, h in zip(lo, hi)] if lo[0] != math.inf else None
    return {"up": extents[2] if extents else None, "plan": sorted(extents[:2]) if extents else None,
            "meshes": sorted(meshes), "bones": bones, "shape_keys": sorted(keys), "fps": fps}


def source_clips(objects, actions, fps):
    """Use the source scene's assignments and named slots, including owners in NLA tweak mode."""
    owners, contributors = defaultdict(set), defaultdict(set)
    for obj in objects:
        companion = obj.data if obj.type == "CAMERA" else getattr(obj.data, "shape_keys", None)
        for owner in (obj, companion):
            if owner is None:
                continue
            owners[owner.id_type, owner.name].add(obj.name)
            data = owner.animation_data
            if data is None:
                continue
            for action in (data.action, data.action_tweak_storage):
                if action is not None:
                    contributors[action].add(obj.name)
            pending = [strip for track in data.nla_tracks for strip in track.strips]
            while pending:
                strip = pending.pop()
                pending.extend(strip.strips)
                if strip.action is not None:
                    contributors[strip.action].add(obj.name)
    for action in actions:
        for slot in action.slots:   # The corpus importer can leave a take inactive and only name its owners.
            matches = owners.get((slot.target_id_type, slot.name_display))
            if matches:
                contributors[action].update(matches)
    clips = []
    for action, objects_in_take in contributors.items():
        name = action.name
        if len(objects_in_take) == 1:
            name = next(iter(objects_in_take)) + "|" + name
        low, high = action.frame_range
        clips.append({"name": name, "seconds": (high - low) / fps})
    return sorted(clips, key=lambda clip: clip["name"])


def main():
    argv = sys.argv[sys.argv.index("--") + 1:]
    corpus, out = argv[0], argv[1]
    only = argv[2:]
    from angelo_agent import engine_export
    os.makedirs(out, exist_ok=True)
    expected = {}
    names = sorted(n for n in os.listdir(corpus) if n.lower().endswith(".fbx") and not n.startswith("."))
    for name in names:
        if only and not any(o in name for o in only):
            continue
        stem = os.path.splitext(name)[0].replace(" ", "_")
        clear()
        if "FINISHED" not in bpy.ops.wm.fbx_import(filepath=os.path.join(corpus, name)):
            raise RuntimeError("A selected source file could not be imported")
        blend = os.path.join(out, stem + ".blend")
        bpy.ops.wm.save_as_mainfile(filepath=blend, copy=True)
        entry = expected[stem] = {"source": name, "engines": {}}
        for engine in ENGINES:
            bpy.ops.wm.open_mainfile(filepath=blend)
            scene = bpy.context.scene
            objects = list(bpy.context.view_layer.objects)
            # Both poses the file holds: the rest (bind) pose and the one its nodes are written at (the scene's
            # frame when the export started); an engine may show either as its imported model (run_engines.grade).
            posed = _facts(objects, scene)
            wanted = facts(objects, scene)
            wanted["clips"] = source_clips(objects, bpy.data.actions, wanted["fps"])
            target = os.path.join(out, "%s.%s.fbx" % (stem, engine.lower()))
            report = engine_export.export(None, target, {"target": engine, "format": "FBX"})
            entry["engines"][engine] = dict(wanted, verdict=report["verdict"],
                                            posed={key: posed[key] for key in ("up", "plan", "bones")},
                                            verified=report["verified"],
                                            readback_clips=report["readback"].get("clips", []),
                                            readback=sorted({f["code"] for f in report["readback"]["findings"]}),
                                            preflight=sorted({f["code"] for f in report["preflight"]["findings"]}))
        os.remove(blend)
        print("exported", stem, flush=True)
    with open(os.path.join(out, "expected.json"), "w", encoding="utf-8") as handle:
        json.dump(expected, handle, indent=1)


if __name__ == "__main__":
    main()
