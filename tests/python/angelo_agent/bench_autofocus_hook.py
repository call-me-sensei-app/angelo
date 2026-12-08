# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Cost of the camera autofocus pass per evaluation (doc/angelo/camera_look.rst, "Autofocus", cost).

    Angelo -b --factory-startup --python bench_autofocus_hook.py -- MODE SCENE OUT.json

MODE ``off``: cameras without autofocus (runs on any build, the base included, so the post-evaluation hook's cost
when no camera asks is base against branch on the same scene); ``on``: one camera with autofocus on the subject;
``on3``: three such cameras. SCENE ``light``: 50 cameras whose lens and focus distance are keyed (animated camera
data that cannot switch autofocus on, which must leave the hook's gate closed) and a small animated cube, so the
hook's own cost with no camera asking is not hidden by heavy work; ``deform``: a ~1M-triangle sphere deformed every frame (Wave: the triangle test
every frame); ``static``: the same sphere still (its tree is built once, then reused). Both with 2,000 collection
instances. Timed: the first frame change after building (cold), then frame changes (``Scene.frame_set``) and edits
at one frame (a property change plus ``depsgraph.update``), each the median of several blocks. Stock Python API only,
apart from ``use_autofocus`` in the ``on`` modes.
"""

import json
import math
import statistics
import sys
import time

import bmesh
import bpy

MODE, SCENE, OUT = sys.argv[sys.argv.index("--") + 1:][:3]


def build():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    cameras = []
    for n in range(50 if SCENE == "light" else 3):
        camera = bpy.data.objects.new("Camera%d" % n, bpy.data.cameras.new("Camera%d" % n))
        scene.collection.objects.link(camera)
        camera.location, camera.rotation_euler = (n * 0.4 - 0.4, -12, 2), (math.radians(85), 0, 0)
        camera.data.dof.use_dof = True
        if SCENE == "light":
            for frame, lens, distance in ((1, 35.0, 4.0), (200, 85.0, 9.0)):
                camera.data.lens, camera.data.dof.focus_distance = lens, distance
                camera.data.keyframe_insert("lens", frame=frame)
                camera.data.keyframe_insert("dof.focus_distance", frame=frame)
        cameras.append(camera)
    scene.camera = cameras[0]
    if SCENE == "light":   # Every frame evaluates (an animated cube), so the hook runs on each.
        bpy.ops.mesh.primitive_cube_add(size=1.0, location=(0, 0, 1))
        heavy = bpy.context.active_object
        heavy.keyframe_insert("location", frame=1)
        heavy.location.x = 3.0
        heavy.keyframe_insert("location", frame=200)
    else:
        bpy.ops.mesh.primitive_uv_sphere_add(radius=2.0, segments=1024, ring_count=512, location=(0, 0, 2))
        heavy = bpy.context.active_object
    if SCENE == "deform":
        heavy.modifiers.new("Wave", "WAVE").height = 0.1
    if SCENE == "static":   # Something animated, so every timed frame change evaluates (and the pass runs).
        ticker = bpy.data.objects.new("Ticker", None)
        scene.collection.objects.link(ticker)
        ticker.keyframe_insert("location", frame=1)
        ticker.location.z = 5.0
        ticker.keyframe_insert("location", frame=200)
    pebble = bpy.data.objects.new("Pebble", bpy.data.meshes.new("Pebble"))
    mesh = bmesh.new()
    bmesh.ops.create_icosphere(mesh, subdivisions=2, radius=0.05)
    mesh.to_mesh(pebble.data)
    mesh.free()
    collection = bpy.data.collections.new("Pebbles")
    collection.objects.link(pebble)
    for i in range(0 if SCENE == "light" else 2000):
        item = bpy.data.objects.new("P%d" % i, None)
        item.instance_type, item.instance_collection = "COLLECTION", collection
        item.location = ((i % 50) * 0.3 - 7.5, (i // 50) * 0.3, 0.0)
        scene.collection.objects.link(item)
    for camera in cameras[:{"off": 0, "on": 1, "on3": 3}[MODE]]:
        camera.data.dof.use_autofocus = True
    return scene, heavy


def timed_frames(scene, start, count):
    begin = time.perf_counter()
    for frame in range(start, start + count):
        scene.frame_set(frame)
    return (time.perf_counter() - begin) / count


def timed_edits(scene, light_object, count):
    depsgraph = bpy.context.evaluated_depsgraph_get()
    begin = time.perf_counter()
    for i in range(count):
        light_object.data.energy = 100.0 + (i % 2)
        depsgraph.update()
    return (time.perf_counter() - begin) / count


def main():
    scene, heavy = build()
    light = bpy.data.objects.new("Light", bpy.data.lights.new("Light", "POINT"))
    scene.collection.objects.link(light)
    scene.frame_set(1)
    begin = time.perf_counter()
    scene.frame_set(2)   # Cold: the first frame change after building (a static mesh's tree is built here).
    cold = (time.perf_counter() - begin) * 1000
    frames, edits = [], []
    frame = 3
    for _ in range(7):
        frames.append(timed_frames(scene, frame, 5) * 1000)
        frame += 5
        edits.append(timed_edits(scene, light, 20) * 1000)
    triangles = sum(len(p.vertices) - 2 for p in heavy.data.polygons)
    # Proof the timed path ran: with autofocus on, camera 0 focuses on the subject, not its manual 10 units.
    evaluated = scene.camera.evaluated_get(bpy.context.evaluated_depsgraph_get())
    focus = getattr(evaluated, "angelo_focus_distance", None)
    result = {"mode": MODE, "scene": SCENE, "version": bpy.app.version_string,
              "build_hash": bpy.app.build_hash.decode(), "triangles": triangles, "instances": 0 if SCENE == "light" else 2000, "cameras": len(bpy.data.cameras),
              "cold_frame_ms": cold, "camera0_focus": focus,
              "camera0_missed": getattr(evaluated, "angelo_autofocus_missed", None),
              "frame_ms_median": statistics.median(frames), "frame_ms": frames,
              "edit_ms_median": statistics.median(edits), "edit_ms": edits}
    with open(OUT, "w", encoding="utf-8") as out:
        json.dump(result, out, indent=1)
    print("AUTOFOCUS_BENCH", json.dumps({k: result[k] for k in ("mode", "scene", "cold_frame_ms", "frame_ms_median",
                                                              "edit_ms_median")}))


main()
