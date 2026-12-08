# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The Detail Kit's work limits, timed at their sizes (doc/angelo/detail_kit.rst, "Limits"; the rule in
``wrapped_op_budget``): what one call costs the agent's turn, build plus first evaluation, per size up to each limit.

Background, no account or network. Per size: one untimed warm-up, then ``--trials`` timed calls (20 by default), each
on a fresh object in a cleared scene (objects and their data removed; the session's templates kept, so a call is a
warm turn's: Main is never reloaded). Timed, each at its worst: ``panels`` (every panel greebled, each face split twice
into sixteen panels, so the quadtree's levels are paid too); ``panels_raised`` (the same with every panel raised and
chamfered: the most faces a panel makes); ``panels_cold`` (the first call of a session: the template removed first,
so its build is paid); cables at the most points per run and per span; pipe couplings at ``detail_spec.MAX_COUPLINGS``;
the kit's six groups built cold. For these operation kinds, a size whose p95 is over twice the budget ends that
kind's larger sizes (recorded as skipped, never extrapolated).

    blender --background --factory-startup --python benchmark_blender_detail_bounds.py -- --platform mac1 [--trials N]

Writes detail-bounds-<platform>.json under ANGELO_QA_DIR: ``{"platform", "trials", "timings": {kind: {size:
[seconds]}}, "skipped": {kind: [sizes]}, "machine"}``, the shape ``wrapped_op_budget.bound_from_timings`` reads per
kind. The frame kinds time one update with 16, 200 or 2,000 paneled objects. ``frame_unrelated`` moves one unrelated
object, ``frame_bulk_unrelated`` moves enough unrelated objects to exceed the former cutoff at all three sizes,
and ``frame_moving`` moves and turns every paneled object. Their "made" lists the same update without the handler
(the order alternates per trial). "frame_overhead_seconds" reports median and spread of the paired differences.
The handler is taken off and put back on the update lists only, so its caches stay warm in both orders, and the
unrelated objects' Geometry Nodes group passes its geometry through (a valid group, no warning per evaluation).
``--python-walk`` times the same updates with the handler walking ``Depsgraph.updates`` in Python, as before the
native query (``_bpy._angelo_updates``), for an A/B on one binary; the report records which ran.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import argparse
import json
import math
import platform
import statistics
import tempfile
import time
from pathlib import Path

import bpy

from angelo_agent import detail_kit, detail_spec, detail_ui, wrapped_op_budget  # noqa: E402

PANELS = (25_000, 50_000, 100_000, 200_000, 400_000)          # Panels (the estimate's measure).
COLD = (100_000,)
CABLE_SPANS = (1, 3, 6, 12)                                   # Spans of 64 cables at 255 points: 0.13M to 1.57M faces.
COUPLINGS = (5_000, 10_000, 20_000)
HOLDERS = (16, 200, 2_000)
# The v11 review's cutoff, retained here solely to size benchmark and regression workloads.
V11_WALK_PER_HOLDER = 6
V11_WALK_FLOOR = 32
BULK_UNRELATED_OBJECTS = V11_WALK_PER_HOLDER * max(HOLDERS) + V11_WALK_FLOOR + 1


def arguments():
    argv = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
    parser = argparse.ArgumentParser()
    parser.add_argument("--platform", required=True)
    parser.add_argument("--trials", type=int, default=wrapped_op_budget.MIN_TRIALS)
    parser.add_argument("--commit", default="", help="the checkout's commit, recorded in the report")
    parser.add_argument("--kinds", default=",".join(KINDS))
    parser.add_argument("--python-walk", action="store_true", help="time the handler's Python update walk")
    return parser.parse_args(argv)


def fresh(cold=False):
    """An empty scene in the same session: every object and the data it left removed; the session templates stay
    unless ``cold`` (then the next call builds its template, as a session's first call does)."""
    from angelo_agent import detail_templates
    if not hasattr(bpy.types, "ANGELO_OT_detail_panels"):
        detail_ui.register()
    for obj in list(bpy.data.objects):
        bpy.data.objects.remove(obj)
    for kind, collection in (("mesh", bpy.data.meshes), ("group", bpy.data.node_groups)):
        for block in list(collection):
            if cold and kind == "group":
                collection.remove(block)   # The kit's asset groups (fake users) and the templates too.
            elif block.users == 0 and not block.get(detail_templates.PROPERTY):
                collection.remove(block)


def panels_call(size, seed, raised=False):
    """``size`` panels: size / 16 square faces of 14 panel squares each, so each splits twice into exactly 4 x 4
    panels (no face sits on a threshold), every one greebled (``raised``: and raised and chamfered)."""
    cuts = round(math.sqrt(size / 16.0))
    bpy.ops.mesh.primitive_grid_add(x_subdivisions=cuts, y_subdivisions=cuts, size=0.4 * cuts)
    obj = bpy.context.active_object
    start = time.perf_counter()
    params = {"panel_size": 0.4 / math.sqrt(14.0), "variation": 0.0, "greeble_chance": 1.0, "seed": seed}
    if raised:
        params.update(raise_chance=1.0, recess_chance=0.0, bevel=0.25)
    receipt = detail_ui.apply_panels(bpy.context, obj, params)
    return time.perf_counter() - start, receipt["panels"]


def _posts(count, spacing):
    names = []
    for i in range(count):
        empty = bpy.data.objects.new("Post %d" % i, None)
        bpy.context.scene.collection.objects.link(empty)
        empty.location = (spacing * i, 0.0, 3.0)
        names.append(empty.name)
    return names


def cables_call(spans, seed):
    names = _posts(spans + 1, 20.0)
    start = time.perf_counter()
    receipt = detail_ui.apply_cables(bpy.context, names, [], {"count": detail_spec.MAX_CABLES, "resolution": 255,
                                                              "seed": seed})
    return time.perf_counter() - start, receipt["faces"]


def couplings_call(couplings, seed):
    names = _posts(2, 100.0)
    per_run = couplings / detail_spec.MAX_CABLES
    start = time.perf_counter()
    receipt = detail_ui.apply_cables(bpy.context, names, [], {
        "style": "PIPE", "count": detail_spec.MAX_CABLES, "radius": 0.01,
        "coupling_spacing": 100.0 / (per_run - 1), "seed": seed})
    return time.perf_counter() - start, receipt["couplings"]


def kit_call(_size, _seed):
    start = time.perf_counter()
    added = detail_kit.add_kit()["added"]
    return time.perf_counter() - start, len(added)


def passthrough_group(name):
    """A Geometry Nodes group that returns its input geometry: a stack the handler must look through that
    evaluates without a warning."""
    group = bpy.data.node_groups.new(name, "GeometryNodeTree")
    group.interface.new_socket("Geometry", in_out="INPUT", socket_type="NodeSocketGeometry")
    group.interface.new_socket("Geometry", in_out="OUTPUT", socket_type="NodeSocketGeometry")
    entry, exit_ = group.nodes.new("NodeGroupInput"), group.nodes.new("NodeGroupOutput")
    group.links.new(entry.outputs[0], exit_.inputs[0])
    return group


def frame_call(count, seed, workload):
    """Time the same update with and without the frame handler, alternating the order per trial."""
    from angelo_agent import detail_frame, detail_frame_life
    scene = bpy.context.scene
    if seed == 0 and count:   # The untimed warm-up builds the scene once per size and kind.
        bpy.ops.mesh.primitive_plane_add(size=2.0)
        first = bpy.context.active_object
        detail_ui.apply_panels(bpy.context, first, {"panel_size": 0.5})
        for i in range(1, count):   # Data-API copies (the operator path is slow at this count), each with its own
            obj = first.copy()      # group copy, as each Add makes: the most groups the handler can face.
            obj.data = first.data.copy()
            for mod in detail_frame.frame_mods(obj):
                mod.node_group = mod.node_group.copy()
            obj.location = (3.0 * (i % 50), 3.0 * (i // 50), 0.0)
            scene.collection.objects.link(obj)
    if seed == 0:
        if workload == "bulk":   # Meshes with a modifier stack the handler must look through (an untagged Geometry
            mesh = bpy.data.meshes.new("Unrelated")   # Nodes modifier among them), sharing one mesh.
            mesh.from_pydata([(0, 0, 0), (1, 0, 0), (0, 1, 0)], [], [(0, 1, 2)])
            other_group = passthrough_group("Unrelated nodes")
            for i in range(BULK_UNRELATED_OBJECTS):
                obj = bpy.data.objects.new("Unrelated", mesh)
                scene.collection.objects.link(obj)
                obj.location = (-5.0 - i % 100, -5.0 - i // 100, 0.0)
                obj.modifiers.new("Bevel", "BEVEL")
                obj.modifiers.new("Nodes", "NODES").node_group = other_group
        else:
            bpy.ops.mesh.primitive_cube_add(size=1.0, location=(-5.0, -5.0, 0.0))
            bpy.context.active_object.name = "Unrelated"
        bpy.context.view_layer.update()
    if workload == "moving":
        moving = [obj for obj in scene.objects if obj.name != "Unrelated"]
    elif workload == "bulk":
        moving = [obj for obj in scene.objects if obj.name.startswith("Unrelated")]
    else:
        moving = [scene.objects["Unrelated"]]
    from angelo_agent import scene_changes
    times = {}
    for registered in ((True, False) if seed % 2 else (False, True)):
        (scene_changes.watch if registered else scene_changes.unwatch)(detail_frame_life.on_update)   # Caches stay warm.
        for obj in moving:
            obj.location.x += 0.001
            if workload == "moving":
                obj.rotation_euler.z += 0.001
        start = time.perf_counter()
        bpy.context.view_layer.update()
        times[registered] = time.perf_counter() - start
    scene_changes.watch(detail_frame_life.on_update)
    return times[True], round(times[False], 6)


def frame_overhead(samples, baseline):
    differences = [with_handler - without_handler for with_handler, without_handler in zip(samples, baseline)]
    median = statistics.median(differences)
    quartiles = statistics.quantiles(differences, method="inclusive") if len(differences) > 1 else [median] * 3
    return {"median": median, "p25": quartiles[0], "p75": quartiles[2],
            "min": min(differences), "max": max(differences)}


KINDS = {"panels": (panels_call, PANELS), "panels_raised": (lambda size, seed: panels_call(size, seed, True), PANELS),
         "panels_cold": (panels_call, COLD), "cables": (cables_call, CABLE_SPANS),
         "couplings": (couplings_call, COUPLINGS), "kit": (kit_call, (6,)),
         "frame_unrelated": (lambda n, s: frame_call(n, s, "single"), HOLDERS),
         "frame_bulk_unrelated": (lambda n, s: frame_call(n, s, "bulk"), (0,) + HOLDERS),   # 0: a file without the kit.
         "frame_moving": (lambda n, s: frame_call(n, s, "moving"), HOLDERS)}


def main():
    args = arguments()
    from angelo_agent import detail_evidence
    if args.python_walk:
        detail_evidence.python_walk[0] = True   # The Python walk of Depsgraph.updates, as before the native query.
    # Measured past the shipped limits (nothing is extrapolated): the estimate's refusal and the node's cap are lifted
    # for this process before any template is built, and the report records the limits it ran with.
    detail_spec.MAX_PANELS, shipped = max(PANELS) + 1, detail_spec.MAX_PANELS
    out = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-detail-bounds"))
    out.mkdir(parents=True, exist_ok=True)
    report = {"platform": args.platform, "commit": args.commit, "trials": args.trials, "timings": {}, "made": {},
              "skipped": {}, "frame_overhead_seconds": {}, "bulk_unrelated_objects": BULK_UNRELATED_OBJECTS,
              "update_walk": "python" if args.python_walk else (
                  "native" if detail_evidence.native_objects() else "python (no native query in this binary)"),
              "budget_s": wrapped_op_budget.TURN_BUDGET_S, "shipped_max_panels": shipped,
              "machine": {"cpu": platform.processor() or platform.machine(), "system": platform.platform(),
                          "cores": os.cpu_count()}}
    path = out / ("detail-bounds-%s.json" % args.platform)
    for kind in args.kinds.split(","):
        call, sizes = KINDS[kind]
        frame_kind = kind.startswith("frame_")
        report["timings"][kind], report["made"][kind] = {}, {}
        for index, size in enumerate(sizes):
            fresh()
            call(size, 0)   # Untimed warm-up: the session template and caches, as a turn after the first pays.
            samples, made_each = [], []
            for trial in range(args.trials):
                if not frame_kind:   # The frame scene is built once per size (seed 0), moved each trial.
                    fresh(cold=kind in {"panels_cold", "kit"})
                seconds, made = call(size, trial + 1)
                samples.append(round(seconds, 6))   # Microseconds: the frame kinds' differences are small.
                made_each.append(made)
            report["timings"][kind][str(size)] = samples
            report["made"][kind][str(size)] = made_each if frame_kind else made
            if frame_kind:
                overhead = frame_overhead(samples, made_each)
                report["frame_overhead_seconds"].setdefault(kind, {})[str(size)] = overhead
                print("ANGELO_DETAIL_FRAME_OVERHEAD %s %s median %.3f ms, p25 to p75 %.3f to %.3f ms" % (
                    kind, size, overhead["median"] * 1000, overhead["p25"] * 1000, overhead["p75"] * 1000), flush=True)
            path.write_text(json.dumps(report, indent=1), encoding="utf-8")
            p95 = wrapped_op_budget.p95(samples)
            print("ANGELO_DETAIL_BOUNDS %s %s p95 %.3f s made %s" % (kind, size, p95, made), flush=True)
            if not frame_kind and p95 > 2.0 * wrapped_op_budget.TURN_BUDGET_S:
                report["skipped"][kind] = [str(s) for s in sizes[index + 1:]]
                break
    path.write_text(json.dumps(report, indent=1), encoding="utf-8")
    print("ANGELO_DETAIL_BOUNDS DONE", path, flush=True)


if __name__ == "__main__":
    main()
