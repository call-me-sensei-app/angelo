# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Playback cost of a keyed Sky and Sun against a still one (doc/angelo/sky_atmosphere.rst, "Keys"); run by hand.

    blender --background --factory-startup --python measure_sky_keys_playback.py

A scene of a ground and a column under four skies: still; Through the Day (07:00 to 17:00 over 240 frames); a keyed
day with the same run plus weather and a star changing between three keys; the keyed day with wind changing (its
drift Bezier keys at the keys); and the worst a keyed sky may be (``sky_keys.MAX_KEYS`` keys a day apart, every value
changing, so its samples fill ``sky_keys.MAX_SAMPLES``): the bound its declaration states as constant. For each: F-Curves and keys made, the time to apply, and per frame the time of
``scene.frame_set`` (animation evaluated and the depsgraph updated, no render) over every frame of the range, twice
(median and 95th percentile of the second pass), and the evaluated World's Python-free check: no frame-change
handler and no Python driver is involved. Prints one JSON line and writes sky-keys-playback.json under ANGELO_QA_DIR.
"""

import json
import os
import statistics
import sys
import time
from pathlib import Path

import bpy

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from angelo_agent import sky_keys, sky_looks, sky_star, sky_system  # noqa: E402
from angelo_agent.anim_channels import channelbag  # noqa: E402

OUT = Path(os.environ.get("ANGELO_QA_DIR") or ".")
DAY = {"place": {"city": "Cape Town"}, "date": "2026-12-01"}
CASES = {
    "still": dict(DAY, time="07:00"),
    "through_the_day": dict(DAY, time="07:00", animate={"to": "17:00", "frames": [1, 240]}),
    "keyed_day": dict(DAY, keys=[{"frame": 1, "time": "07:00", "look": "FAIR"},
                                 {"frame": 120, "time": "12:00", "look": "PARTLY_CLOUDY", "star": "ORANGE_DWARF"},
                                 {"frame": 240, "time": "17:00", "look": "STORM"}]),
    "keyed_day_wind": dict(DAY, keys=[{"frame": 1, "time": "07:00", "look": "FAIR", "wind": 2.0},
                                      {"frame": 240, "time": "17:00", "look": "STORM", "wind": 15.0}]),
    "worst": dict(DAY, keys=[{"frame": 1 + 10 * i, "date": "2026-%02d-%02d" % (1 + i // 28 % 12, 1 + i % 28),
                              "time": "%02d:00" % (i % 24), "look": sky_looks.LOOK_ORDER[i % 10],
                              "star": sky_star.STAR_ORDER[i % 6], "wind": float(i % 7)}
                             for i in range(sky_keys.MAX_KEYS)]),
}


def scene_for():
    bpy.ops.wm.read_factory_settings(use_empty=True)
    scene = bpy.context.scene
    scene.frame_start, scene.frame_end = 1, 240   # Playback over the first 240 frames of every case.
    bpy.ops.mesh.primitive_plane_add(size=40)
    bpy.ops.mesh.primitive_cylinder_add(radius=0.5, depth=3.0, location=(0.0, 0.0, 1.5))
    return scene


def counts(scene):
    holders = [scene.world, scene.world.node_tree] if scene.world else []
    for key in (sky_system.HAZE_REF, sky_system.MOON_REF):
        obj = sky_system.ref(scene, key)
        if obj is not None:
            holders += [obj, obj.data] + [s.material.node_tree for s in obj.material_slots if s.material]
    curves = keys = drivers = python_drivers = 0
    for holder in holders:
        bag = channelbag(holder)
        if bag is not None:
            curves += len(bag.fcurves)
            keys += sum(len(c.keyframe_points) for c in bag.fcurves)
        animation = getattr(holder, "animation_data", None)
        for driver in (animation.drivers if animation else ()):
            drivers += 1
            python_drivers += not driver.driver.is_simple_expression
    return {"fcurves": curves, "keys": keys, "drivers": drivers, "python_drivers": python_drivers}


def main():
    result = {}
    for name, request in CASES.items():
        scene = scene_for()
        start = time.perf_counter()
        sky_system.apply(scene, request)
        applied = time.perf_counter() - start
        timings = []
        for _pass in range(2):
            timings = []
            for frame in range(1, 241):
                start = time.perf_counter()
                scene.frame_set(frame)
                timings.append(time.perf_counter() - start)
        timings.sort()
        renders = []   # A 16 x 16 Cycles render, one sample: the sky's sync (its tables) and one pass.
        scene.render.engine, scene.cycles.samples, scene.cycles.device = "CYCLES", 1, "CPU"
        scene.render.resolution_x = scene.render.resolution_y = 16
        cam = bpy.data.objects.new("Camera", bpy.data.cameras.new("Camera"))
        scene.collection.objects.link(cam)
        cam.location, cam.rotation_euler, scene.camera = (0.0, -10.0, 2.0), (1.4, 0.0, 0.0), cam
        for frame in (1, 60, 120, 180, 240):
            scene.frame_set(frame)
            start = time.perf_counter()
            bpy.ops.render.render()
            renders.append(time.perf_counter() - start)
        result[name] = dict(counts(scene), apply_ms=round(applied * 1000, 1),
                            frame_ms_median=round(statistics.median(timings) * 1000, 3),
                            frame_ms_p95=round(timings[int(len(timings) * 0.95)] * 1000, 3),
                            render_ms_median=round(statistics.median(renders) * 1000, 1),
                            frame_change_handlers=len(bpy.app.handlers.frame_change_pre)
                            + len(bpy.app.handlers.frame_change_post))
    result["machine"] = {"cpus": os.cpu_count(), "blender": bpy.app.version_string}
    (OUT / "sky-keys-playback.json").write_text(json.dumps(result, indent=1))
    print("ANGELO_SKY_KEYS_PLAYBACK", json.dumps(result))


main()
