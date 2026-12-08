# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Real workloads for the native bake guard timings in the agent-start GUI suite."""

import sys
import time
from unittest.mock import patch

import bpy
import numpy

import bake_maps_fixtures as fx
import qa_waits
from angelo_agent import bake_maps_emit, parallel_capability
from angelo_agent.scene_queries import object_handle


def grid(name, side, materials, *, location=(0, 0, 0), uv_interval=(0, 1)):
    stride = side + 1
    vertices = [(2 * x / side - 1, 2 * y / side - 1, 0) for y in range(stride) for x in range(stride)]
    corners = (y * stride + x for y in range(side) for x in range(side))
    faces = [(i, i + 1, i + stride + 1, i + stride) for i in corners]
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata(vertices, [], faces)
    for material in materials:
        mesh.materials.append(material)
    mesh.polygons.foreach_set("material_index", [y * len(materials) // side for y in range(side) for _x in range(side)])
    lo, hi = uv_interval
    uvs = [(lo + (hi - lo) * (index % stride) / side, (index // stride) / side)
           for face in faces for index in face]
    mesh.uv_layers.new(name="UVMap").data.foreach_set("uv", [value for uv in uvs for value in uv])
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def timer_gaps(controller, record, replies, wait_for_job, started):
    previous, longest, samples = started, 0.0, 0
    for _ in wait_for_job(controller, record, replies):
        now = time.monotonic()
        longest, previous = max(longest, now - previous), now
        samples += 1
        yield
    ended = time.monotonic()
    return {"end_to_end_s": ended - started, "longest_main_thread_gap_s": max(longest, ended - previous),
            "main_thread_samples": samples}


def measure_guards(controller, workspace, check, measured, review, approve, wait_for_job):
    """Measure the staged wiring checks and timer gaps beside the native guard timings in the suite log."""
    materials = []
    for index in range(16):
        tree = fx.Tree(f"Guard material {index}")
        uv = tree.node("ShaderNodeTexCoord").outputs["UV"]
        vector = tree.node("ShaderNodeMapping", Vector=uv).outputs["Vector"]
        noise = tree.node("ShaderNodeTexNoise", Vector=vector, Scale=5.0).outputs["Fac"]
        wave = tree.node("ShaderNodeTexWave", Vector=vector, Scale=3.0).outputs["Color"]
        ramp = tree.node("ShaderNodeValToRGB", Fac=noise).outputs["Color"]
        bump = tree.node("ShaderNodeBump", Height=wave, Strength=0.25).outputs["Normal"]
        witness = tree.node("ShaderNodeValue")
        witness.name, witness.outputs[0].default_value = "Witness", 0.25 + index / 32
        materials.append(tree.surface(fx.principled(tree, **{"Base Color": ramp, "Roughness": noise, "Normal": bump})))
    node_maps = [{"material": materials[index].name, "node": "Witness", "output": "Value", "name": name}
                 for index, name in ((0, "LowerBand"), (8, "UpperBand"))]
    target = fx.plane("Guard dense target")
    target.data.materials.append(materials[0])
    sources = [grid(f"Guard dense source {index}", 128, materials, location=(x, y, 0.04))
               for index, (x, y) in enumerate(((-0.5, -0.5), (0.5, -0.5), (-0.5, 0.5), (0.5, 0.5)))]
    for source in sources:
        source.scale.x = source.scale.y = 0.5
    tiles = [grid(f"Guard atlas target {index}", 64, materials, location=(3 * index, 3, 0),
                  uv_interval=(index / 6, (index + 1) / 6)) for index in range(6)]
    measurements = measured["guard_workloads"] = {}
    hardware_gpu = parallel_capability.current().gpu
    wiring = bake_maps_emit._wiring
    for label, receiver, geometry, settings in (
        ("dense-projection", target, sources, {"sources": [object_handle(obj) for obj in sources],
                                               "extrusion": 0.1, "ray_distance": 0.2}),
        ("dense-atlas", None, tiles, {"atlas": True, "targets": [object_handle(obj) for obj in tiles]}),
    ):
        wiring_ms = []

        def timed_wiring(*args):
            start = time.perf_counter()
            try:
                return wiring(*args)
            finally:
                wiring_ms.append(1000 * (time.perf_counter() - start))

        started = time.monotonic()
        print(f"ANGELO_BAKE_GUARD_WORKLOAD_BEGIN {label}", file=sys.stderr, flush=True)
        try:
            with patch.object(bake_maps_emit, "_wiring", timed_wiring):
                call, _executor, replies = review(controller, label, receiver, node_maps, format="OPEN_EXR", **settings)
                record = approve(controller, call, replies)
                timings = yield from timer_gaps(controller, record, replies, wait_for_job, started)
        finally:
            print(f"ANGELO_BAKE_GUARD_WORKLOAD_END {label}", file=sys.stderr, flush=True)
        assert record["status"] == "done", record
        files = {entry["map"]: workspace / "identity" / label / entry["file"]
                 for entry in record["receipt"]["outputs"]}
        if receiver is not None:
            # Each projected source fills one quadrant and contains both witness bands.
            regions = [(first, second, column) for first, second in ((1, 17), (33, 49)) for column in (16, 48)]
        else:
            # Each atlas target spans the full height and an equal-width strip.
            regions = [(2, 34, int((index + 0.5) * 64 / len(tiles))) for index in range(len(tiles))]
        lower, upper = (fx.read_file(files[name]) for name in ("LowerBand", "UpperBand"))
        check(label + "_both_maps_match_the_material_regions", all(
            numpy.allclose((lower[first, column, 0], lower[second, column, 0],
                            upper[first, column, 0], upper[second, column, 0]), (0.25, 0, 0, 0.5), atol=0.01)
            for first, second, column in regions))
        check(label + "_recorded_both_main_thread_probes", timings["main_thread_samples"] > 0 and bool(wiring_ms))
        if hardware_gpu:
            check(label + "_main_thread_gap_within_existing_gui_budget",
                  timings["longest_main_thread_gap_s"] < qa_waits.machine_limit(0.5))
        measurements[label] = {"objects": len(geometry), "faces": sum(len(obj.data.polygons) for obj in geometry),
                               "material_slots_per_object": len(materials), **timings,
                               "wiring_checks": len(wiring_ms), "wiring_total_ms": sum(wiring_ms),
                               "wiring_max_ms": max(wiring_ms, default=0.0)}
    yield from measure_lighting_images(controller, workspace, check, measurements, review, approve, wait_for_job)


def measure_lighting_images(controller, workspace, check, measurements, review, approve, wait_for_job):
    from angelo_agent import bake_maps_extra, bake_maps_lifecycle
    from angelo_agent.bake_maps_steps import LIGHTS
    from bake_launch_fixtures import DIFFUSE, EMISSION, material

    label = "image-heavy-lighting"
    images = [bpy.data.images.new(f"Lighting workload image {i}", 16, 16) for i in range(4096)]
    target = fx.plane("Image-heavy lighting receiver")
    target.data.materials.append(material("Image-heavy lighting surface"))
    light_maps = [{"map": name, "passes": [part]}
                  for name, parts in (("DIFFUSE", ("COLOR", "DIRECT", "INDIRECT")),
                                      ("GLOSSY", ("COLOR", "DIRECT", "INDIRECT")),
                                      ("TRANSMISSION", ("COLOR",)), ("COMBINED", ("EMIT",)))
                  for part in parts]
    batches, invoke = [], bake_maps_lifecycle.invoke_step

    def count_passes(runner, margin):
        if runner.run.step.bake_type == LIGHTS:
            batches.append(len(runner.run.images))
        invoke(runner, margin)

    try:
        started = time.monotonic()
        print(f"ANGELO_BAKE_GUARD_WORKLOAD_BEGIN {label}", file=sys.stderr, flush=True)
        try:
            with patch.object(bake_maps_lifecycle, "invoke_step", count_passes):
                call, _executor, replies = review(controller, label, target, [], light_maps=light_maps,
                                                  format="OPEN_EXR")
                record = approve(controller, call, replies)
                timings = yield from timer_gaps(controller, record, replies, wait_for_job, started)
        finally:
            print(f"ANGELO_BAKE_GUARD_WORKLOAD_END {label}", file=sys.stderr, flush=True)
        assert record["status"] == "done", record
        files = {entry["map"]: workspace / "identity" / label / entry["file"]
                 for entry in record["receipt"]["outputs"]}
        light_channels = bake_maps_extra.light_channels(record["request"])
        lighting_files = {bake_maps_extra.file_name(channel) for channel in light_channels}
        check(label + "_ran_one_full_batch", batches == [bake_maps_extra.MAX_LIGHT_MAPS]
              and len(lighting_files & files.keys()) == bake_maps_extra.MAX_LIGHT_MAPS)
        check(label + "_published_matching_witness_pixels", all(
            numpy.allclose(fx.read_file(files[key])[32, 32, :3], expected, atol=0.02)
            for key, expected in (("DiffusePassColor", DIFFUSE), ("CombinedEmit", EMISSION))))
        check(label + "_recorded_responsiveness", timings["main_thread_samples"] > 0)
        if parallel_capability.current().gpu:
            check(label + "_main_thread_gap_within_existing_gui_budget",
                  timings["longest_main_thread_gap_s"] < qa_waits.machine_limit(0.5))
        measurements[label] = {"background_images": len(images), "batches": batches, **timings}
    finally:
        bpy.data.batch_remove(ids=images)
