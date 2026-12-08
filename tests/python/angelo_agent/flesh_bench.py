# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Flesh benchmark: per-frame cost of the Flesh modifier on an animated character (doc/angelo/flesh.rst, Performance).

    <angelo> -b --factory-startup --python flesh_bench.py -- --arm ARM --out result.json [--subdivide 2] [--frames 24]
    <angelo> --factory-startup --python flesh_bench.py -- --playback --arm ARM --out result.json   (a window)

The scene (``scene``): the bundled stylized male body rigged by ``flesh_fixture_rig``, its mesh subdivided
``--subdivide`` times with the weights interpolated (level 2: about 200,000 vertices), a 48-frame animation bending
knees, hips and elbows, a seat under the thighs and a hand-sized ellipsoid pressing the right thigh.

Arms: ``armature`` (skinning only), ``joints`` (Flesh, no colliders), ``contact`` (Flesh with the seat and the hand),
``press`` (``contact`` with the seat's top 7.5% of the body's height higher, its bottom kept: a deep flat press
flattening the thighs; the bench reports how many vertices each arm's colliders hold, ``pressed``),
``cage`` (``--subdivide`` 0 with Flesh and contact, then a Subdivision Surface modifier at that level: the production
layout, where Flesh runs on the cage).

Background mode: one untimed pass over the frames, then three timed passes; each frame's time is the depsgraph update
after ``frame_set`` (``evaluated_get`` plus the Flesh modifier's own ``execution_time``). Reported: median per frame
with p25 and p75, and the modifier's median. ``--render``: also the wall time of rendering frames (EEVEE, 960x540,
16 samples) with the arm's modifiers, median of 3. Playback mode: frames per second while the timeline plays in a
window (Solid shading, frame dropping off), after ``--warm`` seconds, over ``--seconds``.
"""

import argparse
import json
import statistics
import sys
import time
from pathlib import Path

import bpy

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import flesh_fixture_rig as rigging  # noqa: E402
import flesh_scene  # noqa: E402
from flesh_scene import animate, colliders, subdivide  # noqa: E402,F401  (the scenes the bench times)

BODY = "body_male_stylized.blend"


def arguments():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--arm", choices=("armature", "joints", "contact", "press", "cage"), required=True)
    parser.add_argument("--out", required=True)
    parser.add_argument("--subdivide", type=int, default=2)
    parser.add_argument("--frames", type=int, default=24)
    parser.add_argument("--render", action="store_true")
    parser.add_argument("--playback", action="store_true")
    parser.add_argument("--warm", type=float, default=3.0)
    parser.add_argument("--seconds", type=float, default=8.0)
    return parser.parse_args(argv)


def load_body():
    return flesh_scene.load_body(BODY)


def scene(arm, levels):
    from angelo_agent import flesh_body
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    body = load_body()
    rig = rigging.rig_body(body)
    subdivide(body, 0 if arm == "cage" else levels)
    animate(rig)
    if arm != "armature":
        flesh_body.setup(body)
    if arm in {"contact", "press", "cage"}:
        seat, hand = colliders(body, rig)
        if arm == "press":   # Only the top face rises: the box keeps every contact below it and gains depth.
            rise = 0.075 * body.dimensions.z
            for vertex in seat.data.vertices:
                if vertex.co.z > 0.0:
                    vertex.co.z += rise
            seat.data.update()
        flesh_body.add_colliders(body, [seat, hand])
    if arm == "cage":
        smooth = body.modifiers.new("Subdivision", 'SUBSURF')
        smooth.levels = smooth.render_levels = levels
    return body, rig


def measure(body, frames):
    scene = bpy.context.scene
    flesh = next((m for m in body.modifiers if m.type == 'FLESH'), None)
    for frame in range(1, frames + 1):   # Untimed pass: caches, first evaluation.
        scene.frame_set(frame)
    runs = []
    for _ in range(3):
        totals, own = [], []
        for frame in range(1, frames + 1):
            start = time.perf_counter()
            scene.frame_set(frame)
            evaluated = body.evaluated_get(bpy.context.evaluated_depsgraph_get())
            totals.append(1000.0 * (time.perf_counter() - start))
            if flesh is not None:
                own.append(1000.0 * evaluated.modifiers[flesh.name].execution_time)
        quartiles = statistics.quantiles(totals, n=4, method="inclusive")
        tail = statistics.quantiles(totals, n=20, method="inclusive")
        runs.append({"median_ms": round(statistics.median(totals), 3), "p25_ms": round(quartiles[0], 3),
                     "p75_ms": round(quartiles[2], 3), "p95_ms": round(tail[18], 3), "max_ms": round(max(totals), 3),
                     "flesh_ms": round(statistics.median(own), 3) if own else None})
    return runs


def render_times(body):
    scene = bpy.context.scene
    scene.render.engine = 'BLENDER_EEVEE'
    scene.eevee.taa_render_samples = 16
    scene.render.resolution_x, scene.render.resolution_y = 960, 540
    camera = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
    scene.collection.objects.link(camera)
    camera.location = (1.2, -3.2, 1.0)
    camera.rotation_euler = (1.35, 0, 0.35)
    scene.camera = camera
    times = []
    for frame in (5, 13, 25, 37):
        scene.frame_set(frame)
        start = time.perf_counter()
        bpy.ops.render.render(write_still=False)
        times.append(1000.0 * (time.perf_counter() - start))
    return {"render_ms": [round(t, 1) for t in times], "render_median_ms": round(statistics.median(times[1:]), 1)}


def main():
    args = arguments()
    body, _ = scene(args.arm, args.subdivide)
    result = {"arm": args.arm, "subdivide": args.subdivide, "vertices": len(body.data.vertices),
              "blender": bpy.app.version_string, "threads": bpy.context.scene.render.threads}
    if args.playback:
        playback(args, body, result)
        return
    if args.arm in {"contact", "press", "cage"}:
        result["pressed"] = pressed(body)
    result["runs"] = measure(body, args.frames)
    if args.render:
        result.update(render_times(body))
    Path(args.out).write_text(json.dumps(result, indent=1))
    print("FLESH_BENCH", json.dumps(result), flush=True)


def pressed(body, frame=13):
    """How many skinned vertices (Flesh off) lie inside the seat's box at the first fully bent pose: the contacts the
    arm's seat gives Flesh to resolve there."""
    import numpy as np
    seat = bpy.data.objects["Seat"]
    flesh = next(m for m in body.modifiers if m.type == 'FLESH')
    scene = bpy.context.scene
    flesh.show_viewport = False
    try:
        scene.frame_set(frame)
        mesh = body.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh()
        co = np.empty(len(mesh.vertices) * 3)
        mesh.vertices.foreach_get("co", co)
        body.evaluated_get(bpy.context.evaluated_depsgraph_get()).to_mesh_clear()
    finally:
        flesh.show_viewport = True
    world = np.array(body.matrix_world)
    co = co.reshape(-1, 3) @ world[:3, :3].T + world[:3, 3]
    corners = np.array([seat.matrix_world @ v.co for v in seat.data.vertices])
    low, high = corners.min(axis=0), corners.max(axis=0)
    return int(np.all((co > low) & (co < high), axis=1).sum())


def playback(args, body, result):
    state = {"stamps": [], "start": None}
    window = bpy.context.window_manager.windows[0]
    area = max((a for a in window.screen.areas if a.type == 'VIEW_3D'), key=lambda a: a.width * a.height)
    space = area.spaces.active
    space.shading.type = 'SOLID'
    region = next(r for r in area.regions if r.type == 'WINDOW')
    bpy.context.scene.sync_mode = 'NONE'   # Frame dropping off: every frame evaluated and drawn.
    with bpy.context.temp_override(window=window, area=area, region=region):
        for obj in bpy.context.view_layer.objects:
            obj.select_set(obj == body)
        bpy.ops.view3d.view_selected()

    def on_frame(scene, depsgraph=None):
        state["stamps"].append(time.perf_counter())

    def finish():
        bpy.ops.screen.animation_cancel(restore_frame=False)
        stamps = [s for s in state["stamps"] if s >= state["start"]]
        intervals = sorted(1000.0 * (b - a) for a, b in zip(stamps, stamps[1:]))
        quartiles = statistics.quantiles(intervals, n=4) if len(intervals) > 3 else [0, 0, 0]
        result.update(fps=round((len(stamps) - 1) / (stamps[-1] - stamps[0]), 2) if len(stamps) > 1 else 0.0,
                      frames=len(stamps), median_ms=round(statistics.median(intervals), 2) if intervals else None,
                      p25_ms=round(quartiles[0], 2), p75_ms=round(quartiles[2], 2),
                      view=[region.width, region.height])
        Path(args.out).write_text(json.dumps(result, indent=1))
        print("FLESH_PLAYBACK", json.dumps(result), flush=True)
        bpy.ops.wm.quit_blender()

    def start():
        state["start"] = time.perf_counter()
        bpy.app.timers.register(lambda: (finish(), None)[1], first_interval=args.seconds)

    bpy.app.handlers.frame_change_post.append(on_frame)
    with bpy.context.temp_override(window=window, area=area, region=region):
        bpy.ops.screen.animation_play()
    bpy.app.timers.register(lambda: (start(), None)[1], first_interval=args.warm)


if __name__ == "__main__":
    main()
