# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Background Pixel Art setup benchmark (doc/angelo/pixel_art.rst, Cost).

Arguments after --: OUT.json [TRIALS [SIZE ...]] [--matrix | --only CASE]. The sphere series varies triangle count.
The matrix varies texture area, palette size, connectivity, cutout opacity and material slot count. Each case has
one warm-up and reports all trials, median, nearest-rank p95, and cumulative process peak RSS where available.
Use --only in a fresh process for each case when comparing peak RSS.
"""

import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import argparse
import json
import math
import statistics
import time
from functools import partial

import bmesh
import bpy
from mathutils import Vector, noise

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../../scripts/addons_core"))
from angelo_agent import pixel_art, pixel_art_history  # noqa: E402

SIZES = (1280, 5120, 20480, 81920, 327680)
TEXTURE_DENSITIES = (32, 128, 512, 2048)
DEFAULT = {"density": 32.0, "colours": 32}


def with_noise(mesh):
    material = bpy.data.materials.new("Noise")
    tree = material.node_tree
    texture, ramp = tree.nodes.new("ShaderNodeTexNoise"), tree.nodes.new("ShaderNodeValToRGB")
    tree.links.new(texture.outputs["Fac"], ramp.inputs["Fac"])
    tree.links.new(ramp.outputs["Color"], tree.nodes["Principled BSDF"].inputs["Base Color"])
    mesh.materials.append(material)
    return mesh


def sphere(triangles):
    bm = bmesh.new()
    bmesh.ops.create_icosphere(bm, subdivisions=1 + int(round(math.log(triangles / 20, 4))), radius=1.0)
    for vert in bm.verts:
        vert.co *= 1.0 + 0.25 * noise.fractal(vert.co * 2.0 + Vector((1.7, 4.2, 0.3)), 0.6, 2.0, 4)
    mesh = bpy.data.meshes.new("Bench sphere")
    bm.to_mesh(mesh)
    bm.free()
    return with_noise(mesh)


def quad(cutout=False):
    mesh = bpy.data.meshes.new("Bench quad")
    mesh.from_pydata([(0, 0, 0), (1, 0, 0), (1, 1, 0), (0, 1, 0)], [], [(0, 1, 2, 3)])
    with_noise(mesh)
    if cutout:
        tree = mesh.materials[0].node_tree
        checker = tree.nodes.new("ShaderNodeTexChecker")
        tree.links.new(checker.outputs["Fac"], tree.nodes["Principled BSDF"].inputs["Alpha"])
    return mesh


def connected(width, fan, *, slots=1):
    mesh = bpy.data.meshes.new("Bench fan" if fan else "Bench grid")
    if fan:
        size = 2 * width ** 2
        coords = [(0, 0, 0)] + [(math.cos(angle * math.tau / size), math.sin(angle * math.tau / size), 0)
                                 for angle in range(size)]
        faces = [(0, i + 1, (i + 1) % size + 1) for i in range(size)]
    else:
        stride = width + 1
        coords = [(x / width, y / width, 0) for y in range(stride) for x in range(stride)]
        faces = []
        for y in range(width):
            for x in range(width):
                a = y * stride + x
                faces.extend(((a, a + 1, a + stride + 1), (a, a + stride + 1, a + stride)))
    mesh.from_pydata(coords, [], faces)
    with_noise(mesh)
    if slots > 1:
        material = mesh.materials[0]
        for _ in range(slots - 1):
            mesh.materials.append(material)
        mesh.polygons.foreach_set("material_index", [index % slots for index in range(len(faces))])
    return mesh


def trial(mesh, spec):
    scene = bpy.context.scene
    before = pixel_art_history.settings(scene)
    record = pixel_art_history._record(scene)
    data = mesh.copy()
    obj = bpy.data.objects.new("Bench", data)
    scene.collection.objects.link(obj)
    bpy.context.view_layer.objects.active = obj
    try:
        started = time.perf_counter()
        receipt = pixel_art.setup(obj, spec)
        return time.perf_counter() - started, receipt["layout_passes"], receipt["size"]
    finally:
        pixel_art_history.apply(scene, before)
        pixel_art_history._restore_record(scene, record)
        bpy.data.objects.remove(obj)
        bpy.data.meshes.remove(data)
        for collection in (bpy.data.materials, bpy.data.images, bpy.data.palettes):
            for block in [b for b in collection if b.users == 0]:
                collection.remove(block)


def peak_rss():
    try:
        import resource
    except ImportError:  # Windows.
        return None
    peak = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    return peak if sys.platform == "darwin" else 1024 * peak


def measure(mesh, spec, trials):
    trial(mesh, spec)
    samples = [trial(mesh, spec) for _ in range(trials)]
    seconds, passes, sizes = zip(*samples)
    ordered = sorted(seconds)
    return {"triangles": len(mesh.loop_triangles), "material_slots": len(mesh.materials),
            "spec": spec, "texture": sizes[-1],
            "seconds": list(seconds), "p95": ordered[math.ceil(0.95 * len(ordered)) - 1],
            "median": statistics.median(seconds), "layout_passes": list(passes), "process_peak_rss_bytes": peak_rss()}


def matrix():
    for density in TEXTURE_DENSITIES:
        yield "texture_%d" % density, quad, dict(DEFAULT, density=density)
    largest = TEXTURE_DENSITIES[-1]
    yield "texture_cutout_%d" % largest, partial(quad, cutout=True), dict(DEFAULT, density=largest)
    for colours in (8, 32, 128, 256):
        yield "palette_%d" % colours, lambda: sphere(1280), dict(DEFAULT, density=128, colours=colours)
    for width in (16, 32):
        for fan in (False, True):
            label = "fan" if fan else "grid"
            yield "%s_%d" % (label, 2 * width ** 2), partial(connected, width, fan), dict(DEFAULT)
    yield "grid_2048_slots_64", partial(connected, 32, False, slots=64), dict(DEFAULT)


def main():
    args = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    cases = list(matrix())
    parser = argparse.ArgumentParser(description="Benchmark Pixel Art Make in background Blender")
    parser.add_argument("out")
    parser.add_argument("trials", nargs="?", type=int, default=20)
    parser.add_argument("sizes", nargs="*", type=int)
    selection = parser.add_mutually_exclusive_group()
    selection.add_argument("--matrix", action="store_true", help="run the sphere series and full matrix")
    selection.add_argument("--only", choices=[name for name, _, _ in cases], help="run a single matrix case")
    options = parser.parse_intermixed_args(args)
    result = {"binary": bpy.app.binary_path, "trials": options.trials, "sizes": {}, "matrix": {}}

    def run_case(target, key, mesh, spec):
        try:
            found = target[key] = measure(mesh, spec, options.trials)
            print("PIXEL_BENCH", key, found["median"], found["p95"], found["texture"], flush=True)
        finally:
            bpy.data.meshes.remove(mesh)
            with open(options.out, "w", encoding="utf-8") as handle:
                json.dump(result, handle, indent=1)
        return found["p95"]

    if options.only is None:
        for size in options.sizes or SIZES:
            if run_case(result["sizes"], size, sphere(size), DEFAULT) > 10.0:
                break
    for name, build, spec in cases:
        if options.matrix or name == options.only:
            run_case(result["matrix"], name, build(), spec)


main()
