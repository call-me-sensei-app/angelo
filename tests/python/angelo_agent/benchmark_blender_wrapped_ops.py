# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Latency of a wrapped kind against the script route it replaces (doc/angelo/wrapped_ops.rst, "Measurements").

The same pose on the same procedural humanoid (``qa_humanoid``), two routes, as the agent's tools run them with the
model and the person's approval left out (both routes need one approval in Ask; only the script route needs one in
Auto):

* **script**: ``angelo_execute_python`` through ``BlenderExecutor.execute`` (as the person approved it:
  ``qa_person.reviewing``, which records that approval as their click does) with a script that calls
  ``bpy.ops.angelo.pose_body`` (what the agent wrote before the runner);
* **runner**: ``angelo_scene_program`` with one ``body_pose`` operation: ``tool_specs.validate_call``, the program's
  stage and run, then its commit (one Undo step), as Accept runs it.

One untimed warm-up of each, then ``--trials`` (default 20) timed pairs in alternating order (ABAB, then BABA), each
from the rest pose (Undo after each trial, untimed, checked). Every trial is kept and written to
``wrapped-ops-bench.json``, with the runner's own kernel time per runner trial (``runner_kernel``: what the
runner adds to the typed program pipeline every typed edit pays), the machine, the build and each series' median,
nearest-rank p95 and spread.
Run in a quiet slot: ``Angelo --background --factory-startup --disable-autoexec --enable-event-simulate --python
benchmark_blender_wrapped_ops.py -- [--trials N]``. No account, provider or network.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import platform
import statistics
import tempfile
import time
import traceback
from pathlib import Path

import addon_utils  # noqa: E402
import bpy  # noqa: E402

assert "--factory-startup" in sys.argv and bpy.app.background, "Use a disposable headless factory-startup instance"
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-wrapped-ops-bench"))
OUT.mkdir(parents=True, exist_ok=True)
os.environ.update(ANGELO_DISABLE_DEFAULT_CHAT="1", ANGELO_STATE_DIR=str(OUT / "state"),
                  ANGELO_CONNECTIONS_DIR=str(OUT / "accounts"), ANGELO_LIBRARY_DIR=str(OUT / "library"))
from angelo_agent import ui  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
bpy.context.preferences.use_preferences_save = False
from angelo_agent import native_programs as native, scene_queries as queries  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from angelo_agent.tool_specs import validate_call  # noqa: E402
from program_qa_helpers import commit_operator  # noqa: E402
from angelo_agent import wrapped_op_runner  # noqa: E402
from qa_person import reviewing  # noqa: E402

BlenderExecutor = reviewing(BlenderExecutor)   # Each script runs as one the person approved (qa_person).
from qa_humanoid import humanoid  # noqa: E402

ARGS = sys.argv[sys.argv.index("--") + 1:] if "--" in sys.argv else []
TRIALS = int(ARGS[ARGS.index("--trials") + 1]) if "--trials" in ARGS else 20
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head"] + [
    side + part for side in ("Left", "Right")
    for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg", "Foot", "Toes")]
window = bpy.context.window_manager.windows[0]
state = {"trials": {"script": [], "runner": []}, "order": [], "machine": platform.platform(),
         "processor": platform.processor(), "build": bpy.app.version_string, "binary": bpy.app.binary_path}
bpy.utils.register_class(commit_operator(state))


def rig():
    obj = humanoid("Live", {role: "Live_" + role for role in ROLES}, 1.8, 0, clavicles=True, root=False)
    bpy.context.view_layer.update()
    return obj


def rest_pose():
    obj = window.scene.objects["Live"]
    return [tuple(bone.matrix_basis.col[3]) + tuple(bone.rotation_quaternion) + tuple(bone.rotation_euler)
            for bone in obj.pose.bones]


def aim():
    obj = window.scene.objects["Live"]
    hand = obj.matrix_world @ obj.pose.bones["Live_RightHand"].head
    return [hand.x + 0.09, hand.y - 0.27, hand.z - 0.36]


def script_route(target):
    code = ("import bpy\nbpy.ops.angelo.pose_body(armature='Live', targets={'RIGHT_HAND'}, right_hand=%r)\n"
            "result = {'posed': True}\n" % (tuple(target),))
    result = BlenderExecutor(window).execute("angelo_execute_python", {"description": "Pose the right hand",
                                                                        "code": code})
    state["last_script"] = {key: result.get(key) for key in ("success", "error", "code", "status")}
    return bool(result.get("success"))


def runner_route(target):
    obj = window.scene.objects["Live"]
    arguments = validate_call("angelo_scene_program", {
        "mode": "APPLY", "read_set": [],
        "write_set": [{"handle": queries.object_handle(obj), "revision": queries.object_revision(window, obj)}],
        "operations": [{"kind": "body_pose", "target": queries.object_handle(obj),
                        "parameters": {"targets": ["RIGHT_HAND"], "right_hand": list(target)}}]})
    job = native.begin(window, "angelo_scene_program", arguments)
    for _ in range(400):
        result = job.poll()
        if result.get("final") or result.get("ready_to_commit"):
            break
    times = [row["wrapped"].get("time") or {} for row in getattr(job, "operation_results", None) or []
             if isinstance(row, dict) and "wrapped" in row]
    done = bpy.ops.angelo.program_qa_commit("EXEC_DEFAULT", True, program_id=job.id)
    state.setdefault("ratios", []).extend((parts.get("ran_ratio"), parts.get("margin")) for parts in times)
    return "FINISHED" in done and job.result.get("status") == "committed"


ROUTES = {"script": script_route, "runner": runner_route}
KERNEL = []   # The runner's own kernel time in the last runner trial (wrapped_op_runner.run), seconds.
_run = wrapped_op_runner.run


def _timed_run(*args, **kwargs):
    started = time.perf_counter()
    try:
        return _run(*args, **kwargs)
    finally:
        KERNEL.append(time.perf_counter() - started)


wrapped_op_runner.run = _timed_run   # The kernel dispatch reads the module attribute at each call.


def trial(name, target, rest, keep):
    started = time.perf_counter()
    ok = ROUTES[name](target)
    elapsed = time.perf_counter() - started
    posed = rest_pose() != rest
    bpy.ops.ed.undo()
    queries.invalidate()
    if not (ok and posed and rest_pose() == rest):
        raise AssertionError("%s did not pose and undo cleanly (ok=%s posed=%s; script %s)"
                             % (name, ok, posed, state.get("last_script")))
    if keep:
        state["trials"][name].append(elapsed)
        state["order"].append(name)
        if name == "runner":
            state.setdefault("runner_kernel", []).append(KERNEL[-1])
    KERNEL.clear()


def p95(samples):
    ordered = sorted(samples)
    return ordered[max(0, math.ceil(0.95 * len(ordered)) - 1)]


def main():
    try:
        rig()
        bpy.ops.ed.undo_push(message="Wrapped ops bench rest pose")
        queries.invalidate()
        rest, target = rest_pose(), aim()
        for name in ROUTES:
            trial(name, target, rest, keep=False)   # Untimed warm-up of each route.
        for index in range(TRIALS):
            order = ("script", "runner") if index % 2 == 0 else ("runner", "script")
            for name in order:
                trial(name, target, rest, keep=True)
        series = dict(state["trials"], runner_kernel=state.get("runner_kernel", []))
        state["summary"] = {name: {"median_s": statistics.median(samples), "p95_s": p95(samples),
                                   "min_s": min(samples), "max_s": max(samples), "trials": len(samples)}
                            for name, samples in series.items() if samples}
        # The model's honesty (r6 S3): every runner call ran within its margin times its prediction. The deadline's
        # slack keeps a user's call from being refused for a busy moment; this bench is where the prediction is held
        # to its margin.
        over = [(ratio, margin) for ratio, margin in state.get("ratios", []) if ratio is None or ratio > margin]
        state["ratios_over_margin"] = over
        if over or not state.get("ratios"):
            raise AssertionError("runner calls past their margin times their prediction: %r" % (over or "none read",))
        state["success"] = True
    except Exception:
        state["error"] = traceback.format_exc()
        state["success"] = False
    (OUT / "wrapped-ops-bench.json").write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_WRAPPED_OPS_BENCH", json.dumps({"success": state["success"], "summary": state.get("summary")}),
          flush=True)
    sys.exit(0 if state["success"] else 1)


main()
