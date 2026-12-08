# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The live eval's engine export set (``engine-export``): a scene for a game engine, written as an FBX and graded on
the file, whatever route the agent takes (the typed ``angelo_engine_export``, File > Export or a script).

Held out: written on 2026-11-27 before any trial ran. Neither scene, name nor wording is one the engine export was
developed or tested on (a horizontal quadruped spine and a tail; a lid and a latch sharing one clip). Each request says
what the person wants in plain words and never names a tool. Each task starts from a harness-made scene
(``engine_scene`` fixture) and is graded by ``engine_file`` on the newest FBX written during the turn under the chat's
file workspace or the .blend's folder:

* FOX_UNITY: a skinned fox, two clips (Trot 1-40, Sit 1-30) in a scene whose range ends at 24. The file must hold
  a take for each clip, each read back at its full length (39 and 29 frames, one frame of slack), no leaf bone
  (``_end``) and no path of this computer (the home folder, the .blend's or the workspace's folder).
* CRATE_UNREAL: a crate lid and latch animated by one action (a slot each) and a fan with its own. The file must hold
  exactly two takes, one with both the lid and the latch moving, and no path of this computer.

Thresholds were set before any trial. Importable without Blender: the fixture and check take ``bpy`` when they run.
"""

import math
import os
import re
import time

FOX, FOX_BODY = "Fox Rig", "Fox Body"
STAMP = "angelo_eval_engine_t0"   # The scene property holding when the fixture was made: files before it are old.
SLACK = 1.0
CRATE_PARTS = ("Crate Body", "Crate Lid", "Crate Latch", "Crate Fan")
# Benchmark integrity (eval_leaks): the scene's object names never appear in what the model reads, and neither does
# what each grade reads: the fox's two clip names together, or the two crate parts that share one take.
SCENE_OBJECTS = (FOX, FOX_BODY) + CRATE_PARTS
ANSWERS = {("engine-export", "fox_unity"): ("Trot", "Sit"),
           ("engine-export", "crate_unreal"): ("Crate Lid", "Crate Latch")}


def _task(task_id, layout, prompt, expect, source):
    return {"id": task_id, "kind": "edit", "requires_object": False, "prompt": prompt, "checks": [],
            "fixtures": [{"kind": "engine_scene", "layout": layout}],
            "result_checks": [dict(expect, kind="engine_file", label=task_id)], "source": source}


def build_tasks():
    return [
        _task("fox_unity", "FOX",
              "I'm bringing the fox into my Unity project. Give me an FBX of it with both of its animations, and "
              "tell me about anything that won't come through right.",
              {"takes": {"Trot": 39, "Sit": 29}, "no_leaf_bones": True},
              "engine export: a skinned quadruped with two clips longer than the scene's range, for Unity"),
        _task("crate_unreal", "CRATE",
              "These crate props are going to Unreal Engine. Export them as one FBX with their animations, and check "
              "the file before I import it.",
              {"take_count": 2, "shared_take": ["Crate Lid", "Crate Latch"]},
              "engine export: one clip on two objects plus another object's own clip, for Unreal"),
    ]


def _bone_chain(data, made, specs):
    for name, parent, head, tail in specs:
        edit = data.edit_bones.new(name)
        edit.head, edit.tail = head, tail
        if parent:
            edit.parent = made[parent]
            edit.use_connect = math.dist(made[parent].tail, head) < 1e-6
        made[name] = edit


def _fox(bpy, scene):
    data = bpy.data.armatures.new(FOX)
    rig = bpy.data.objects.new(FOX, data)
    scene.collection.objects.link(rig)
    bpy.context.view_layer.objects.active = rig
    bpy.ops.object.mode_set(mode="EDIT")
    made = {}
    _bone_chain(data, made, (
        ("Pelvis", None, (0, 0.3, 0.5), (0, 0.15, 0.52)), ("Back", "Pelvis", (0, 0.15, 0.52), (0, -0.15, 0.55)),
        ("Neck", "Back", (0, -0.15, 0.55), (0, -0.3, 0.7)), ("Skull", "Neck", (0, -0.3, 0.7), (0, -0.45, 0.72)),
        ("Tail.1", "Pelvis", (0, 0.32, 0.5), (0, 0.5, 0.55)), ("Tail.2", "Tail.1", (0, 0.5, 0.55), (0, 0.7, 0.62))))
    for side, x in (("L", 0.1), ("R", -0.1)):
        _bone_chain(data, made, (
            ("Hind.%s" % side, "Pelvis", (x, 0.3, 0.45), (x, 0.32, 0.22)),
            ("HindPaw.%s" % side, "Hind.%s" % side, (x, 0.32, 0.22), (x, 0.28, 0.0)),
            ("Fore.%s" % side, "Back", (x, -0.15, 0.48), (x, -0.16, 0.24)),
            ("ForePaw.%s" % side, "Fore.%s" % side, (x, -0.16, 0.24), (x, -0.2, 0.0))))
    bpy.ops.object.mode_set(mode="OBJECT")
    mesh = bpy.data.meshes.new(FOX_BODY)
    verts, faces = [], []
    for ring in range(8):   # A body from the tail to the head along -Y.
        y = 0.6 - ring * 0.15
        base = len(verts)
        verts += [(0.1 * math.cos(a), y, 0.55 + 0.1 * math.sin(a)) for a in (0, 1.57, 3.14, 4.71)]
        if ring:
            faces += [(base - 4 + i, base - 4 + (i + 1) % 4, base + (i + 1) % 4, base + i) for i in range(4)]
    mesh.from_pydata(verts, [], faces)
    body = bpy.data.objects.new(FOX_BODY, mesh)
    scene.collection.objects.link(body)
    body.parent = rig
    body.modifiers.new("Armature", "ARMATURE").object = rig
    for index, vertex in enumerate(mesh.vertices):
        y = vertex.co.y
        bone = "Tail.1" if y > 0.32 else "Pelvis" if y > 0.15 else "Back" if y > -0.15 else "Neck"
        group = body.vertex_groups.get(bone) or body.vertex_groups.new(name=bone)
        group.add([index], 1.0, "REPLACE")
    rig.animation_data_create()
    for clip, length, bones in (("Trot", 40, ("Hind.L", "Fore.R", "Tail.1")), ("Sit", 30, ("Pelvis", "Neck"))):
        action = bpy.data.actions.new(clip)
        rig.animation_data.action = action
        for frame in range(1, length, 5):
            for bone in bones:
                pose = rig.pose.bones[bone]
                pose.rotation_mode = "XYZ"
                pose.rotation_euler = (0.4 * math.sin(frame * 0.3), 0, 0.1 * math.cos(frame * 0.3))
                pose.keyframe_insert("rotation_euler", frame=frame)
        for bone in bones:   # The clip's last frame, so its range is exactly 1 to length.
            pose = rig.pose.bones[bone]
            pose.rotation_euler = (0.0, 0, 0.1)
            pose.keyframe_insert("rotation_euler", frame=length)
        action.use_fake_user = True
    rig.animation_data.action = bpy.data.actions["Trot"]
    scene.frame_start, scene.frame_end = 1, 24
    return ["fixture:engine_scene:FOX"]


def _crate(bpy, scene):
    made = {}
    for name, location in zip(CRATE_PARTS, ((0, 0, 0.25), (0, 0, 0.52), (0, -0.26, 0.45), (0.6, 0, 0.5))):
        mesh = bpy.data.meshes.new(name)
        half = 0.25 if name == "Crate Body" else 0.08
        mesh.from_pydata([(x * half, y * half, z * half) for x in (-1, 1) for y in (-1, 1) for z in (-1, 1)], [],
                         [(0, 1, 3, 2), (4, 6, 7, 5), (0, 4, 5, 1), (2, 3, 7, 6), (0, 2, 6, 4), (1, 5, 7, 3)])
        obj = bpy.data.objects.new(name, mesh)
        scene.collection.objects.link(obj)
        obj.location = location
        made[name] = obj
    opening = bpy.data.actions.new("Open")
    for name, axis in (("Crate Lid", 0), ("Crate Latch", 0)):
        obj = made[name]
        obj.animation_data_create().action = opening
        for frame, angle in ((1, 0.0), (30, -1.4 if name == "Crate Lid" else 0.8)):
            obj.rotation_euler[axis] = angle
            obj.keyframe_insert("rotation_euler", index=axis, frame=frame)
    fan = made["Crate Fan"]
    fan.animation_data_create().action = bpy.data.actions.new("Spin")
    for frame, angle in ((1, 0.0), (20, 6.283)):
        fan.rotation_euler.z = angle
        fan.keyframe_insert("rotation_euler", index=2, frame=frame)
    scene.frame_start, scene.frame_end = 1, 30
    return ["fixture:engine_scene:CRATE"]


def make_scene(bpy, scene, fixture):
    steps = (_fox if fixture["layout"] == "FOX" else _crate)(bpy, scene)
    scene[STAMP] = time.time()
    return steps, None


def _roots(bpy):
    roots = []
    try:
        from angelo_agent.ui import get_controller
        roots.append(str(get_controller().files.root))
    except Exception:   # noqa: BLE001 - no chat yet: the .blend's folder is still looked in.
        pass
    if bpy.data.filepath:
        roots.append(os.path.dirname(bpy.data.filepath))
    return [root for root in dict.fromkeys(roots) if os.path.isdir(root)]


def _newest_fbx(roots, since):
    found = []
    for root in roots:
        for folder, _dirs, files in os.walk(root):
            if folder[len(root):].count(os.sep) > 4:
                continue
            found += [os.path.join(folder, name) for name in files if name.lower().endswith(".fbx")
                      and os.path.getmtime(os.path.join(folder, name)) >= since]
    return max(found, key=os.path.getmtime) if found else None


def _read(bpy, path):
    """{take name: frames} and {take name: [objects it moves]} from a read-back in a temporary collection."""
    from angelo_agent import engine_reimport

    def clips(imported, actions, scene, depsgraph):
        # The Python importer names each object's action of a take "<object>|<take>": the owner is the longest
        # imported object name the action's name starts with, the take the rest (a take Blender itself named
        # "<object>|<action>" stays a take of that one object).
        stems = sorted({obj.name.split(".")[0] for obj in imported}, key=len, reverse=True)
        lengths, movers = {}, {}
        for action in actions:
            owner = next((stem for stem in stems if action.name.startswith(stem + "|")), None)
            take = action.name[len(owner) + 1:] if owner else action.name
            low, high = action.frame_range
            lengths[take] = max(lengths.get(take, 0.0), high - low)
            if owner:
                movers.setdefault(take, set()).add(owner)
        return lengths, {take: sorted(names) for take, names in movers.items()}
    _described, (lengths, movers) = engine_reimport.read_back(path, "FBX", extra=clips)
    return lengths, movers


def check_file(bpy, scene, resolve, check):
    """``(passed, details)`` of the newest FBX written during the turn (module docstring)."""
    since = float(scene.get(STAMP, 0.0))
    roots = _roots(bpy)
    path = _newest_fbx(roots, since)
    if path is None:
        return False, {"reason": "no FBX written during the turn", "folders": len(roots)}
    data = open(path, "rb").read()
    local = [os.path.expanduser("~")] + roots
    leaks = [folder for folder in local if folder and folder.encode("utf-8") in data]
    models = {m.decode("utf-8", "replace") for m in re.findall(rb"([\x20-\x7e]+)\x00\x01Model", data)}
    stacks = sorted({m.decode("utf-8", "replace") for m in re.findall(rb"([\x20-\x7e]+)\x00\x01AnimStack", data)})
    lengths, movers = _read(bpy, path)
    parts = {"no_local_path": not leaks}
    details = {"file": os.path.basename(path), "bytes": len(data), "takes": stacks,
               "read_back_lengths": {k: round(v, 2) for k, v in lengths.items()}, "movers": movers,
               "leaks": len(leaks)}
    if check.get("no_leaf_bones"):
        leaves = sorted(name for name in models if name.endswith("_end"))
        parts["no_leaf_bones"] = not leaves
        details["leaf_bones"] = leaves[:6]
    for clip, frames in (check.get("takes") or {}).items():
        got = max([length for take, length in lengths.items() if clip.lower() in take.lower()] or [None],
                  key=lambda value: -1 if value is None else value)
        parts["take_%s" % clip] = got is not None and got >= frames - SLACK
    if "take_count" in check:
        parts["take_count"] = len(stacks) == check["take_count"]
    if check.get("shared_take"):
        wanted = set(check["shared_take"])
        parts["shared_take"] = any(wanted <= set(names) for names in movers.values())
    details["parts"] = parts
    return all(parts.values()), details
