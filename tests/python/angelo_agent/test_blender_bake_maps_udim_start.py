# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A texture set of an object whose UDIM tiles start past 1001, end to end in the running app (doc/angelo/long_jobs.rst:
"Texture sets", UDIM).

GUI, a stand-in conversation and no provider, account or network. One plane whose UVs lie in tiles 1002 and 1003 (no
face in 1001), a base colour of its own per tile, baked by ONE ``BAKE_MAPS`` job the agent's own ``angelo_job_start``
starts. The job ends done with a Base Color file for tile 1002 and one for 1003 (none for 1001), each holding its
tile's colour. Before 2.2.0 the job's scratch images could not be made in the running app for such a set (Blender's
tile_add refused them: bake_maps_steps.scratch_image), so the bake failed. Writes bake-maps-udim-start.json under
ANGELO_QA_DIR.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo-bake-maps-udim-start-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WS = OUT / "workspace"
WS.mkdir(exist_ok=True)
from angelo_agent import ui  # noqa: E402  (bundled add-on path)
from angelo_agent import job_start_wait  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
from angelo_agent import job_ui  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from angelo_agent.scene_queries import object_handle  # noqa: E402

REPORT = OUT / "bake-maps-udim-start.json"
SIZE = 64
COLOURS = {1002: (0.8, 0.2, 0.1), 1003: (0.1, 0.3, 0.8)}
state = {"phase": "boot", "success": False, "checks": {}, "measured": {},
         "fixture": "Real Cycles CPU bakes at 64 px; stand-in conversation, no provider or account"}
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
    print("ANGELO_BAKE_MAPS_UDIM_START", json.dumps({"success": state["success"], "phase": state["phase"]}),
          flush=True)
    bpy.ops.wm.quit_blender()


def material(name, colour):
    made = bpy.data.materials.new(name)
    if made.node_tree is None:
        made.use_nodes = True
    shader = made.node_tree.nodes.get("Principled BSDF")
    shader.inputs["Base Color"].default_value = (*colour, 1.0)
    return made


def build_scene():
    """Two quads side by side, the left one's UVs in tile 1002, the right one's in 1003, a material each."""
    mesh = bpy.data.meshes.new("Tiled")
    mesh.from_pydata([(-1, -1, 0), (0, -1, 0), (0, 1, 0), (-1, 1, 0), (1, -1, 0), (1, 1, 0)], [],
                     [(0, 1, 2, 3), (1, 4, 5, 2)])
    layer = mesh.uv_layers.new(name="UVMap")
    for loop, uv in zip(layer.data, ((1, 0), (2, 0), (2, 1), (1, 1), (2, 0), (3, 0), (3, 1), (2, 1))):
        loop.uv = uv
    mesh.polygons[1].material_index = 1
    obj = bpy.data.objects.new("Tiled", mesh)
    bpy.context.scene.collection.objects.link(obj)
    for tile, colour in COLOURS.items():
        obj.data.materials.append(material("Tile%d" % tile, colour))
    return obj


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
    if time.monotonic() - started > 500:
        raise AssertionError("Suite timed out in phase %s" % phase)
    if phase == "boot":
        target = build_scene()
        arguments = {"kind": "BAKE_MAPS", "output": "bakes/udim-start", "resolution": [SIZE, SIZE],
                     "material": False, "target": object_handle(target)}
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
    check("the_job_is_done", record["status"] == "done")
    outputs = record.get("receipt", {}).get("outputs", [])
    colour_files = {entry.get("tile"): entry["file"] for entry in outputs if entry["map"] == "BaseColor"}
    state["measured"]["base_colour_tiles"] = sorted(t for t in colour_files if t is not None)
    check("a_base_colour_file_per_tile_and_none_for_1001", sorted(t for t in colour_files if t) == [1002, 1003])
    for tile, colour in COLOURS.items():
        if tile not in colour_files:
            continue
        values = linear(pixels(WS / "bakes/udim-start" / colour_files[tile])[4:-4, 4:-4, :3]).reshape(-1, 3)
        error = float(numpy.abs(values - numpy.asarray(colour)).max())
        state["measured"]["tile_%d_max_error" % tile] = round(error, 4)
        check("tile_%d_holds_its_colour" % tile, error <= 0.02)


def tick():
    try:
        return step()
    except Exception as error:
        finish(error)
        return None


bpy.app.timers.register(qa_boot.gated(tick), first_interval=1.0, persistent=True)
