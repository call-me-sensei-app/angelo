# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A shared texture set of lighting maps from two high-to-low pairs, end to end in the running app
(doc/angelo/long_jobs.rst: "Lighting maps", "Coverage"; review r6: exercise the shared-set runner).

GUI, a stand-in conversation and no provider, account or network. Two low planes whose UVs fill the same square (so
the set reports their overlap), each with its own high plane: the first pair's red high plane covers all of its low
one, the second pair's blue one only its left half. ONE ``BAKE_MAPS`` job the agent's own ``angelo_job_start``
starts (``pairs``, ``atlas``, the default margin, a Diffuse Color lighting map) merges them through the job's own shared
set (``bake_maps_atlas_job.AtlasJob``) from their native multi-pass bakes. In the published file the second pair's
hits (left half) are blue, and everywhere its rays missed, including the misses its margin padded next to its hits,
the first pair's red stays. Both pairs lie in UDIM tile 1002 (a set whose tiles start past 1001). Writes
bake-light-atlas-job.json under ANGELO_QA_DIR.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import addon_utils
import bpy
import numpy

OUT = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo-bake-light-atlas-job-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WS = OUT / "workspace"
WS.mkdir(exist_ok=True)
from angelo_agent import ui  # noqa: E402  (bundled add-on path)
from angelo_agent import job_start_wait  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
from angelo_agent import bake_maps_steps, job_ui  # noqa: E402
from angelo_agent.bake_maps_spec import DEFAULT_MARGIN as MARGIN  # noqa: E402  (an agent's request takes no margin)
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from angelo_agent.scene_queries import object_handle  # noqa: E402

REPORT = OUT / "bake-light-atlas-job.json"
SIZE = 64
RED, BLUE = (0.8, 0.1, 0.1), (0.1, 0.1, 0.8)
state = {"phase": "boot", "success": False, "checks": {}, "measured": {},
         "fixture": "Real Cycles CPU high-to-low bakes at 64 px; stand-in conversation, no provider or account"}
ctx = {}
started = time.monotonic()
controller = SimpleNamespace(files=FileWorkspace(WS), state={"id": "suite-chat"},
                             executing_call=SimpleNamespace(id="call-1"))


def window():
    return bpy.context.window_manager.windows[0]


def executor():
    value = BlenderExecutor(window())
    value.studio_context = controller
    return value


def check(name, value):
    state["checks"][name] = bool(value)


def finish(error=None):
    if error:
        state.update(phase="failed", success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["failed_checks"] = [name for name, passed in state["checks"].items() if not passed]
    REPORT.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")
    print("ANGELO_BAKE_LIGHT_ATLAS_JOB", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def plane(name, location, xs=(-1.0, 1.0), z=0.0):
    mesh = bpy.data.meshes.new(name)
    mesh.from_pydata([(xs[0], -1, z), (xs[1], -1, z), (xs[1], 1, z), (xs[0], 1, z)], [], [(0, 1, 2, 3)])
    layer = mesh.uv_layers.new(name="UVMap")
    # In UDIM tile 1002, not 1001: a set whose tiles start past 1001 is made as any other (its scratch images' tiles
    # were refused by Blender's tile_add in the running app).
    for loop, uv in zip(layer.data, ((1, 0), (2, 0), (2, 1), (1, 1))):
        loop.uv = uv
    obj = bpy.data.objects.new(name, mesh)
    obj.location = location
    bpy.context.scene.collection.objects.link(obj)
    return obj


def diffuse(name, colour):
    material = bpy.data.materials.new(name)
    if material.node_tree is None:
        material.use_nodes = True
    nodes = material.node_tree.nodes
    for node in list(nodes):
        if node.bl_idname != "ShaderNodeOutputMaterial":
            nodes.remove(node)
    shader = nodes.new("ShaderNodeBsdfDiffuse")
    shader.inputs["Color"].default_value = (*colour, 1.0)
    material.node_tree.links.new(shader.outputs[0], nodes["Material Output"].inputs["Surface"])
    return material


def build_scene():
    """Two pairs 6 apart: low planes whose UVs fill the same square; the red high plane covers its low one, the blue
    one only its low one's left half (x < 0)."""
    pairs = []
    for index, (colour, xs) in enumerate(((RED, (-1.0, 1.0)), (BLUE, (-1.0, 0.0)))):
        low = plane("Pair%d_low" % index, (6.0 * index, 0.0, 0.0))
        low.data.materials.append(diffuse("Pair%dLowMat" % index, (0.5, 0.5, 0.5)))
        high = plane("Pair%d_high" % index, (6.0 * index, 0.0, 0.0), xs=xs, z=0.02)
        high.data.materials.append(diffuse("Pair%dHighMat" % index, colour))
        pairs.append((low, high))
    return pairs


def pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"   # The stored values, as a file reader sees them.
        values = numpy.empty(len(image.pixels), dtype=numpy.float32)
        image.pixels.foreach_get(values)
        return values.reshape(image.size[1], image.size[0], -1)
    finally:
        bpy.data.images.remove(image)


def linear(stored):
    return numpy.where(stored <= 0.04045, stored / 12.92, ((stored + 0.055) / 1.055) ** 2.4)


def step():
    phase = state["phase"]
    if time.monotonic() - started > 600:
        raise AssertionError("Suite timed out in phase %s" % phase)
    if phase == "boot":
        pairs = build_scene()
        # The second pair's own masks, to show its margin padded misses next to its hits in this very bake.
        read = bake_maps_steps.StepRun.read

        def keep(run):
            found = read(run)
            if run.step.bake_type == bake_maps_steps.LIGHTS and run.plan.target.name == "Pair1_low":
                ctx["padded"] = sum(int(numpy.count_nonzero(cover & ~hits)) for (_t, cover), (_u, hits)
                                    in zip(run.masks, run.hits))
            return found
        bake_maps_steps.StepRun.read = keep
        arguments = {"kind": "BAKE_MAPS", "output": "bakes/light-atlas", "resolution": [SIZE, SIZE], "atlas": True,
                     "material": False, "samples": 16,
                     "light_maps": [{"map": "DIFFUSE", "passes": ["COLOR"]}],
                     "pairs": [{"target": object_handle(low), "sources": [object_handle(high)]} for low, high in pairs]}
        executor().precondition("angelo_job_start", json.loads(json.dumps(arguments)))
        result = job_start_wait.started(executor().execute("angelo_job_start", json.loads(json.dumps(arguments))))
        ctx["job"] = result.get("job")
        check("the_job_starts", result.get("status") in {"queued", "starting", "running", "done"})
        state["phase"] = "running"
        return 0.05
    if phase == "running":
        record = job_ui.manager().record(ctx["job"])
        if record["status"] not in {"done", "failed", "cancelled", "interrupted"}:
            return 0.05
        state["measured"]["record"] = {key: record[key] for key in ("status", "reason", "receipt")}
        verify(record)
        finish()
        return None
    return 0.1


def verify(record):
    receipt = record["receipt"]
    check("the_job_is_done", record["status"] == "done")
    shared = receipt.get("atlas", {})
    check("one_shared_set_reporting_the_overlap", shared.get("targets") == ["Pair0_low", "Pair1_low"]
          and (shared.get("overlap") or {}).get("Pair1_low", 0) > 0.9)
    state["measured"]["padded_misses"] = ctx.get("padded")
    check("the_second_bake_padded_misses_next_to_its_hits", (ctx.get("padded") or 0) > 0)
    entry = next((e for e in receipt.get("outputs", []) if e["map"].startswith("DiffusePass")), None)
    check("the_set_is_in_tile_1002", entry is not None and entry.get("tile") == 1002)
    check("the_lighting_file_is_written", entry is not None)
    if entry is None:
        return
    values = linear(pixels(WS / "bakes/light-atlas" / entry["file"])[..., :3])
    u = (numpy.arange(SIZE) + 0.5) / SIZE
    columns = {"hits_of_the_second": (u > 0.05) & (u < 0.45), "missed_by_the_second": (u > 0.55) & (u < 0.95),
               "padded_misses_of_the_second": (u > 0.5 + 1 / SIZE) & (u < 0.5 + (MARGIN - 1) / SIZE)}
    for name, expected in (("hits_of_the_second", BLUE), ("missed_by_the_second", RED),
                           ("padded_misses_of_the_second", RED)):
        region = values[4:-4][:, columns[name]].reshape(-1, 3)
        error = float(numpy.abs(region - numpy.asarray(expected)).max())
        state["measured"][name + "_max_error"] = round(error, 4)
        check(name + "_hold_" + ("blue" if expected == BLUE else "red"), error <= 0.03)


def tick():
    try:
        return step()
    except Exception as error:
        finish(error)
        return None


bpy.app.timers.register(qa_boot.gated(tick), first_interval=1.0, persistent=True)
