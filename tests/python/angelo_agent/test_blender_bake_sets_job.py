# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Several high-to-low pieces into one texture set with every mesh map, end to end in the running app
(doc/angelo/long_jobs.rst: "Texture sets", "One texture set for several objects", "Mesh maps").

GUI, a stand-in conversation and no provider, account or network. Two pieces, a crate and a ball, each a low mesh with
its UVs in its own half of the texture and a high mesh of its own with a material of its own, are paired by their
names (``bake_maps_names.pair_by_name``, as the Bake Maps card pairs them) and baked by ONE ``BAKE_MAPS`` job the
agent's own ``angelo_job_start`` starts: ``pairs``, ``atlas`` and every ``mesh_maps``, for Godot (glTF's packing).
The job ends done with one set of files (one stem), each pair's own measured distances, no overlap, one baked
material for both and a bake check per piece; the material ID file holds each high mesh's listed colour in its
piece's half; the crate's curvature rises on its bevelled edges and stays flat mid-face; the person's settings,
materials and data are as they were; Angelo's own main-thread work never took half a second, and on a
hardware GPU the main thread never stalled half a second. Run with ``--log angelo.bake.guard --log-level info`` to
log guarded bake lock holds. Writes bake-sets-job.json under ANGELO_QA_DIR.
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

OUT = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo-bake-sets-job-qa"))
OUT.mkdir(parents=True, exist_ok=True)
WS = OUT / "workspace"
WS.mkdir(exist_ok=True)
from angelo_agent import ui  # noqa: E402  (bundled add-on path)
from angelo_agent import job_start_wait  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
import qa_boot  # noqa: E402  (Angelo's start-up is over: the shared boot gate)
from angelo_agent import bake_maps_names, bake_maps_spec, job_ui  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from angelo_agent.scene_queries import object_handle  # noqa: E402

REPORT = OUT / "bake-sets-job.json"
RUNNER_TIMES = {}   # Each runner step's longest main-thread time, so a stall names the step that held it.


def time_runner():
    """Wrap the texture-set runner's main-thread steps to record each one's longest call (the report's
    ``runner_main_thread_s``)."""
    from angelo_agent import job_bake_maps
    cls = job_bake_maps.TextureSetRunner
    for name in ("admit", "_start", "_next", "_complete_step", "_check_step", "_poll_bakes", "_publish_set",
                 "_materials", "_finish"):
        original = getattr(cls, name)

        def timed(self, *args, _original=original, _name=name, **kwargs):
            began = time.perf_counter()
            try:
                return _original(self, *args, **kwargs)
            finally:
                spent = time.perf_counter() - began
                RUNNER_TIMES[_name] = round(max(RUNNER_TIMES.get(_name, 0.0), spent), 4)
        setattr(cls, name, timed)
SIZE = 256
SAME_LOOK_DELTA_E = 8.0   # Mean CIE76 a 256 px bake of these flat-coloured pieces stays within (2: just noticeable).
state = {"phase": "boot", "success": False, "checks": {}, "measured": {},
         "fixture": "Real Cycles CPU high-to-low bakes at 256 px; stand-in conversation, no provider or account"}
ctx = {}
started = time.monotonic()
ticks = {"last": None, "longest": 0.0}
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


def save():
    REPORT.write_text(json.dumps(state, indent=1, default=str), encoding="utf-8")


def finish(error=None):
    if error:
        state.update(phase="failed", success=False, error=str(error), traceback=traceback.format_exc())
    else:
        state.update(phase="complete", success=bool(state["checks"]) and all(state["checks"].values()))
    state["failed_checks"] = [name for name, passed in state["checks"].items() if not passed]
    save()
    print("ANGELO_BAKE_SETS_JOB", json.dumps({"success": state["success"], "phase": state["phase"]}), flush=True)
    bpy.ops.wm.quit_blender()


def build_scene():
    import bake_maps_fixtures as fx
    return fx.pieces()


def ids():
    return {kind: sorted(block.name for block in getattr(bpy.data, kind))
            for kind in ("scenes", "objects", "cameras", "lights", "worlds", "meshes")}


def step():
    phase = state["phase"]
    now = time.monotonic()
    if ticks["last"] is not None and phase == "running" and now - ticks["last"] > ticks["longest"]:
        ticks["longest"] = now - ticks["last"]
        from angelo_agent import bake_check_host
        record = job_ui.manager().record(ctx["job"]) if ctx.get("job") else None
        # What ran across the longest gap, so a stall is placed (a bake's start, the check's picture, the writing).
        ticks["at"] = {"progress": round((record or {}).get("progress", 0.0), 3),
                       "bake_running": bpy.app.is_job_running("OBJECT_BAKE"),
                       "render_running": bpy.app.is_job_running("RENDER"),
                       "check_scene": bake_check_host.SCENE_NAME in bpy.data.scenes,
                       "seconds_in": round(now - ctx.get("started_at", now), 2)}
    ticks["last"] = now
    if now - started > 840:
        raise AssertionError("Suite timed out in phase %s" % phase)
    if phase == "boot":
        time_runner()
        objects = build_scene()
        names = [obj.name for obj in objects]
        pairs = bake_maps_names.pair_by_name(names)
        check("names_pair_as_the_card_pairs_them", pairs == [("Crate_low", ["Crate_high"]), ("Ball_low", ["Ball_high"])])
        ctx["ids"] = ids()
        ctx["materials"] = {obj.name: [slot.material.name for slot in obj.material_slots] for obj in objects}
        arguments = {"kind": "BAKE_MAPS", "output": "bakes/pieces", "for_engine": "GODOT", "material": True,
                     "resolution": [SIZE, SIZE], "atlas": True, "mesh_maps": list(bake_maps_spec.MESH_CHANNELS),
                     "pack_files": ["Mask:METALLIC,CURVATURE,0,1-ROUGHNESS"],
                     "pairs": [{"target": object_handle(bpy.data.objects[low]),
                                "sources": [object_handle(bpy.data.objects[high]) for high in highs]}
                               for low, highs in pairs or ()]}
        # Each call gets its own arguments, as the conversation decodes them from the model's JSON each time.
        executor().precondition("angelo_job_start", json.loads(json.dumps(arguments)))
        result = job_start_wait.started(executor().execute("angelo_job_start", json.loads(json.dumps(arguments))))
        ctx["job"] = result.get("job")
        check("the_job_starts", result.get("status") in {"queued", "starting", "running", "done"})
        state["phase"] = "running"
        ctx["started_at"] = time.monotonic()
        return 0.05
    if phase == "running":
        record = job_ui.manager().record(ctx["job"])
        if record["status"] not in {"done", "failed", "cancelled", "interrupted"}:
            return 0.05
        state["measured"]["job_seconds"] = round(time.monotonic() - ctx["started_at"], 2)
        state["measured"]["longest_main_thread_gap_s"] = round(ticks["longest"], 3)
        state["measured"]["longest_gap_at"] = ticks.get("at")
        state["measured"]["runner_main_thread_s"] = dict(RUNNER_TIMES)
        state["measured"]["record"] = {key: record[key] for key in ("status", "reason", "receipt")}
        state["measured"]["approval_facts"] = record["detail"]
        verify(record)
        finish()
        return None
    return 0.1


def pixels(path):
    image = bpy.data.images.load(str(path), check_existing=False)
    try:
        image.colorspace_settings.name = "Non-Color"   # The stored values, as a file reader sees them.
        values = numpy.empty(len(image.pixels), dtype=numpy.float32)
        image.pixels.foreach_get(values)
        return values.reshape(image.size[1], image.size[0], -1)
    finally:
        bpy.data.images.remove(image)


def verify(record):
    receipt = record["receipt"]
    check("the_job_is_done", record["status"] == "done")
    outputs = receipt.get("outputs", [])
    maps = sorted(entry["map"] for entry in outputs)
    state["measured"]["maps"] = maps
    check("one_set_of_files", len({entry["file"].split("_", 1)[0] for entry in outputs}) == 1
          and all(entry.get("targets") == ["Crate_low", "Ball_low"] for entry in outputs))
    check("godot_packing_and_every_mesh_map", {"BaseColor", "OcclusionRoughnessMetallic", "Normal", "MaterialID",
                                               "Curvature", "Thickness", "ObjectNormal", "Mask"} <= set(maps))
    facts = receipt.get("facts", {})
    check("each_pair_measured", all(facts.get(name, {}).get("measured_distances", {}).get("covered_share", 0) >= 0.99
                                    for name in ("Crate_low", "Ball_low")))
    state["measured"]["extrusions"] = {name: facts.get(name, {}).get("extrusion") for name in ("Crate_low", "Ball_low")}
    check("pairs_measured_apart", len(set(state["measured"]["extrusions"].values())) == 2)
    shared = receipt.get("atlas", {})
    check("shared_set_without_overlap", shared.get("targets") == ["Crate_low", "Ball_low"] and not shared.get("overlap"))
    palette = receipt.get("material_ids", [])
    colours = {entry["material"]: entry["color"] for entry in palette}
    check("material_ids_listed", {entry["material"]: entry["material_uid"] for entry in palette}
          == {name: bpy.data.materials[name].session_uid for name in ("Paint", "Rubber")})
    made = receipt.get("materials", [])
    check("one_baked_material_for_both", len(made) == 2 and isinstance(made[0], str) and made[0] == made[1])
    checks = {name: facts.get(name, {}).get("bake_check", {}) for name in ("Crate_low", "Ball_low")}
    state["measured"]["bake_check"] = checks
    check("bake_check_per_piece", all(c.get("delta_e_mean", 99.0) <= SAME_LOOK_DELTA_E for c in checks.values()))
    folder = WS / "bakes/pieces"
    files = {entry["map"]: entry["file"] for entry in outputs}
    check("files_written", outputs and all((folder / name).is_file() for name in files.values()))
    ids_image = pixels(folder / files["MaterialID"])
    for name, half in (("Paint", slice(int(SIZE * 0.1), int(SIZE * 0.4))),
                       ("Rubber", slice(int(SIZE * 0.6), int(SIZE * 0.9)))):
        expected = numpy.asarray([int(colours.get(name, "#000000")[i:i + 2], 16) / 255 for i in (1, 3, 5)])
        region = ids_image[:, half, :3].reshape(-1, 3)
        close = numpy.abs(region - expected).max(axis=1) <= 2 / 255
        state["measured"]["id_share_%s" % name] = round(float(close.mean()), 3)
        check("material_id_%s_in_its_half" % name.lower(), close.mean() >= 0.5)
    curvature = pixels(folder / files["Curvature"])[..., 0]
    mask, orm = pixels(folder / files["Mask"]), pixels(folder / files["OcclusionRoughnessMetallic"])
    # The custom file holds what it names: metallic (ORM's B), curvature, black, smoothness (1 - ORM's G).
    state["measured"]["mask_channels"] = int(mask.shape[-1])
    check("custom_packed_file_holds_its_channels", mask.shape[-1] == 4
          and float(abs(mask[..., 0] - orm[..., 2]).max()) <= 2 / 255
          and float(abs(mask[..., 1] - curvature).max()) <= 2 / 255 and float(mask[..., 2].max()) <= 1 / 255
          and float(abs(mask[..., 3] - (1.0 - orm[..., 1])).max()) <= 2 / 255)
    crate = curvature[:, :SIZE // 2]
    crate = crate[numpy.abs(crate - 0.5) > 1e-4] if numpy.any(numpy.abs(crate - 0.5) > 1e-4) else crate.ravel()
    state["measured"]["crate_curvature"] = {"p50": round(float(numpy.percentile(crate, 50)), 3),
                                            "p99": round(float(numpy.percentile(crate, 99)), 3)}
    check("crate_edges_read_convex", float(numpy.percentile(crate, 99)) >= 0.62)
    check("crate_faces_read_flat", 0.45 <= float(numpy.percentile(crate, 50)) <= 0.56)
    objects = [bpy.data.objects[name] for name in ctx["materials"]]
    check("persons_materials_unchanged",
          {obj.name: [slot.material.name for slot in obj.material_slots] for obj in objects} == ctx["materials"])
    bake = bpy.context.scene.render.bake
    check("persons_bake_settings_unchanged", bake.cage_extrusion == 0.0 and bake.max_ray_distance == 0.0)
    check("nothing_left", ids() == ctx["ids"])
    # Angelo's own work on the main thread, on any machine: each runner step's longest call (admission included).
    check("angelo_main_thread_work_under_half_a_second", max(RUNNER_TIMES.values(), default=0.0) < 0.5)
    # The wall clock between two ticks also holds Blender's drawing: bounded only where the app draws on a hardware
    # GPU (parallel_capability, the one capability check). On a GPU-less VM Mesa's software Vulkan drew for 0.5 s
    # there while Angelo's own steps took 0.13 s (2026-11-27); GPU-less machines are out of scope.
    from angelo_agent import parallel_capability
    machine = parallel_capability.current()
    state["measured"]["renderer"] = {"hardware_gpu": machine.gpu, "name": machine.gpu_name}
    if machine.gpu:
        check("main_thread_never_stalled_half_a_second", ticks["longest"] < 0.5)


def tick():
    try:
        return step()
    except Exception as error:
        finish(error)
        return None


bpy.app.timers.register(qa_boot.gated(tick), first_interval=1.0, persistent=True)
