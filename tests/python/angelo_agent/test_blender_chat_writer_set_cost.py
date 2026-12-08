# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Measure writer input stores and a call that edits many distinct inputs.

Use the same checkout's run_native_suites.py --include test_blender_chat_writer_set_cost
with each binary, one at a time on a quiet machine.
Each sample has a million vertex sets or 50,000 alternating sets of one render setting. A filepath set includes
its existing path check, and resolution_x includes its RNA update. Input allocation, compilation, approval and
region entry/exit are outside those timed loops. The distinct-input sample also times guarded allocations and
frees while the call is active, and reports median and p95 for each phase and the whole call. The receipt checks
the effective stores and scratch cleanup. Timing comparisons use the unconfined samples as controls.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login.

import json
import math
import statistics
import tempfile
import traceback
import uuid
from pathlib import Path
from time import perf_counter_ns

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-chat-writer-set-cost"))
OUT.mkdir(parents=True, exist_ok=True)
STATE = OUT / "state"
os.environ["ANGELO_STATE_DIR"] = str(STATE)
os.environ["ANGELO_CONNECTIONS_DIR"] = str(OUT / "connections")

VERTEX_COUNT = 1_000_000
DECLARED_COUNT = 50_000
DISTINCT_COUNT = 10_000
SCRATCH_MESH_COUNT = 4_096
SCRATCH_VERTICES = 256
DISTINCT_WARMUPS = 2
DISTINCT_REPEATS = 24
VERTEX_SOURCE = """
from time import perf_counter_ns
start = perf_counter_ns()
for vertex in vertices:
    vertex.co = coordinate
elapsed = perf_counter_ns() - start
"""
DECLARED_SOURCE = """
from time import perf_counter_ns
start = perf_counter_ns()
for value in values:
    render.{property} = value
elapsed = perf_counter_ns() - start
"""
DISTINCT_SOURCE = """
from time import perf_counter_ns
start = perf_counter_ns()
for obj, name in zip(objects, names):
    obj.name = name
renamed = perf_counter_ns()
scratch = []
for index in range(scratch_count):
    mesh = bpy.data.meshes.new(f"Timing Scratch {index:05d}")
    mesh.vertices.add(vertex_count)
    scratch.append(mesh)
vertices_added = len(scratch[-1].vertices)
bpy.data.batch_remove(ids=scratch)
finished = perf_counter_ns()
rename_ns = renamed - start
allocation_ns = finished - renamed
"""
REPORT = {"success": False, "checks": {}, "build": bpy.app.build_hash.decode()}


def distinct_input_sample(run_confined):
    """Keep the ID pools fixed. Each call changes every name in its arm to a fresh value."""
    from _bpy import _angelo_guard

    arms = ("unconfined", "confined")
    pools = {
        arm: tuple(bpy.data.objects.new(f"Timing {arm} Initial {index:05d}", None)
                   for index in range(DISTINCT_COUNT))
        for arm in arms
    }
    phases = ("rename", "allocation", "call")
    samples = {arm: {phase: [] for phase in phases} for arm in arms}
    verified = []
    initial_mesh_count = len(bpy.data.meshes)

    for repeat in range(DISTINCT_WARMUPS + DISTINCT_REPEATS):
        order = arms if repeat % 2 == 0 else tuple(reversed(arms))
        for arm in order:
            objects = pools[arm]
            names = tuple(f"Timing {arm} {repeat:02d} {index:05d}" for index in range(DISTINCT_COUNT))
            namespace = {"__name__": "__angelo_script__", "bpy": bpy, "objects": objects, "names": names,
                         "scratch_count": SCRATCH_MESH_COUNT, "vertex_count": SCRATCH_VERTICES}
            if arm == "confined":
                call_ns = run_confined(DISTINCT_SOURCE, namespace, f"timing-distinct-{repeat}")
            else:
                start = perf_counter_ns()
                exec(compile(DISTINCT_SOURCE, "<unconfined timing>", "exec"), namespace)
                call_ns = perf_counter_ns() - start
            verified.append(tuple(obj.name for obj in objects) == names
                            and namespace["vertices_added"] == SCRATCH_VERTICES
                            and len(bpy.data.meshes) == initial_mesh_count)
            if repeat >= DISTINCT_WARMUPS:
                for phase, nanos in zip(phases, (namespace["rename_ns"], namespace["allocation_ns"], call_ns)):
                    samples[arm][phase].append(nanos / 1_000_000)

    def summarize(values):
        return {"samples_ms": values, "median_ms": statistics.median(values),
                "p95_ms": sorted(values)[math.ceil(0.95 * len(values)) - 1]}

    REPORT["checks"]["distinct_inputs_renamed_and_scratch_meshes_freed"] = all(verified)
    REPORT["checks"]["distinct_inputs_recorded_only_in_confinement"] = all(
        _angelo_guard.script_set(obj, "ID", "name") == (arm == "confined")
        for arm, objects in pools.items() for obj in (objects[0], objects[-1])
    )
    return {
        "renames_per_call": DISTINCT_COUNT,
        "scratch_meshes_per_call": SCRATCH_MESH_COUNT,
        "vertices_per_scratch_mesh": SCRATCH_VERTICES,
        "warmups_per_arm": DISTINCT_WARMUPS,
        "samples_per_arm": DISTINCT_REPEATS,
        **{arm: {phase: summarize(values) for phase, values in samples[arm].items()} for arm in arms},
        "confined_minus_unconfined": {
            phase: summarize([confined - unconfined for confined, unconfined in
                              zip(samples["confined"][phase], samples["unconfined"][phase])])
            for phase in phases
        },
    }


def main():
    addon_utils.enable("angelo_agent", default_set=False, persistent=False)
    from angelo_agent import grant_authority, script_confinement
    from confinement_attacks_admit import admit

    identity = str(uuid.uuid4())
    try:
        from angelo_agent import chat_workspace
    except ImportError:
        workspace = OUT / "workspace"
        workspace.mkdir(parents=True, exist_ok=True)
    else:
        workspace = chat_workspace.ensure(STATE, identity)

    def run_confined(source, namespace, call):
        key = grant_authority.call_key(identity, call)
        admit(key, source)
        start = perf_counter_ns()
        script_confinement.run_confined(source, namespace, None, key)
        return perf_counter_ns() - start

    def measure(label, source, count, sample):
        unconfined = compile(source, "<unconfined timing>", "exec")
        samples = {"confined": [], "unconfined": []}
        verified = []
        for repeat in range(3):
            order = ("unconfined", "confined") if repeat % 2 == 0 else ("confined", "unconfined")
            for arm in order:
                namespace, verify = sample(repeat, arm)
                namespace["__name__"] = "__angelo_script__"
                if arm == "confined":
                    run_confined(source, namespace, f"timing-{label}-{repeat}")
                else:
                    exec(unconfined, namespace)
                samples[arm].append(namespace["elapsed"] / count)
                verified.append(verify())
        REPORT["checks"][label + "_read_back_expected_values"] = all(verified)
        return {"sets_per_sample": count, "samples_ns_per_set": samples,
                "median_ns_per_set": {arm: statistics.median(values) for arm, values in samples.items()}}

    mesh = bpy.data.meshes.new("Writer timing vertices")
    mesh.vertices.add(VERTEX_COUNT)

    def vertex_sample(repeat, arm):
        coordinate = (repeat + 1.0, float(arm == "confined"), 3.0)
        return {"vertices": mesh.vertices, "coordinate": coordinate}, lambda: (
            len(mesh.vertices) == VERTEX_COUNT and tuple(mesh.vertices[0].co) == tuple(mesh.vertices[-1].co) == coordinate)

    REPORT.update(measure("vertex_co", VERTEX_SOURCE, VERTEX_COUNT, vertex_sample))
    scene = bpy.context.scene
    render = scene.render
    declared = {}
    for attribute, pair in (
        ("filepath", lambda index: (str(workspace / "preview.png"), str(workspace / f"frame-{index}.png"))),
        ("resolution_x", lambda index: (640, 641 + index)),
    ):
        def render_sample(repeat, arm, attribute=attribute, pair=pair):
            first, last = pair(2 * repeat + int(arm == "confined"))
            values = (first, last) * (DECLARED_COUNT // 2)
            return {"render": render, "values": values}, lambda: getattr(render, attribute) == last

        declared[attribute] = measure(attribute, DECLARED_SOURCE.format(property=attribute),
                                      DECLARED_COUNT, render_sample)
    REPORT["declared_inputs"] = declared
    REPORT["distinct_inputs"] = distinct_input_sample(run_confined)

    from _bpy import _angelo_guard
    REPORT["checks"]["vertex_sets_still_reach_owner_diagnostics"] = _angelo_guard.script_set(mesh, "MeshVertex", "co")
    REPORT["checks"]["declared_inputs_reach_owner_diagnostics"] = all(
        _angelo_guard.script_set(scene, "RenderSettings", attribute) for attribute in declared)
    REPORT["success"] = all(REPORT["checks"].values())


try:
    main()
except Exception:  # noqa: BLE001 - the receipt carries the failure.
    REPORT["error"] = traceback.format_exc()
(OUT / "chat-writer-set-cost.json").write_text(json.dumps(REPORT, indent=2))
sys.exit(0 if REPORT["success"] else 1)
