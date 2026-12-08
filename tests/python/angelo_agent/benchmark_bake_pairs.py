# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What ``pairs`` and ``atlas`` return to the agent: the same two high-to-low pieces baked as two jobs, as one job of
pairs, and as one job of pairs into one texture set, interleaved over several rounds (doc/angelo/long_jobs.rst,
"Many pieces high to low", "One texture set for several objects").

GUI app, stand-in conversation, no provider. Every arm bakes the same maps (glTF packing, 256 px, a baked material
and its bake check) of the same scene through the agent's own ``angelo_job_start``; an arm's time runs from its first
start to its last job's end, and counts its approvals (one per job). Method (2.2.0 bake review, S7): one warm-up trial
of every arm first, recorded and left out of the summary by that rule alone (Cycles' first bake and the BVHs pay their
start-up there, not in whichever arm runs first); the measured distances' caches (``bake_cage_host``) cleared before
every trial, so no arm reuses another's measurement; then ``ROUNDS`` rounds, each arm once a round, the order
alternating. Every trial is kept; the summary gives n, the median, min and max. Writes bake-pairs-benchmark.json under
ANGELO_QA_DIR. Run with an isolated app: --factory-startup --python <this file>.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import statistics
import time
import traceback
from pathlib import Path
from types import SimpleNamespace

import addon_utils
import bpy

OUT = Path(os.environ.get("ANGELO_QA_DIR", "/tmp/angelo-bake-pairs-benchmark"))
OUT.mkdir(parents=True, exist_ok=True)
WS = OUT / "workspace"
WS.mkdir(exist_ok=True)
from angelo_agent import ui  # noqa: E402
from angelo_agent import job_start_wait  # noqa: E402

ui._authentication.start = lambda *args, **kwargs: None
ui.refresh_connected_models = lambda *args, **kwargs: None
addon_utils.enable("angelo_agent", default_set=False, persistent=False)
import qa_boot  # noqa: E402
from angelo_agent import job_ui  # noqa: E402
from angelo_agent.blender_tools import BlenderExecutor  # noqa: E402
from angelo_agent.files import FileWorkspace  # noqa: E402
from angelo_agent.scene_queries import object_handle  # noqa: E402
import bake_maps_fixtures as fx  # noqa: E402  (the two pieces the sets job suite bakes)

ROUNDS = int(os.environ.get("BAKE_PAIRS_ROUNDS", "7"))
ARMS = ("separate", "pairs", "pairs_atlas")
REPORT = OUT / "bake-pairs-benchmark.json"
controller = SimpleNamespace(files=FileWorkspace(WS), state={"id": "bench-chat"},
                             executing_call=SimpleNamespace(id="call-1"))
state = {"trials": [], "phase": "boot"}
ctx = {"queue": [(arm, "warmup") for arm in ARMS] + [
    (arm, round_) for round_ in range(ROUNDS) for arm in (ARMS if round_ % 2 == 0 else ARMS[::-1])], "count": 0}


def executor():
    value = BlenderExecutor(bpy.context.window_manager.windows[0])
    value.studio_context = controller
    return value


def requests(arm):
    pairs = [(bpy.data.objects["Crate_low"], bpy.data.objects["Crate_high"]),
             (bpy.data.objects["Ball_low"], bpy.data.objects["Ball_high"])]
    base = {"kind": "BAKE_MAPS", "for_engine": "GODOT", "material": True, "resolution": [256, 256]}
    ctx["count"] += 1
    if arm == "separate":
        return [dict(base, target=object_handle(low), sources=[object_handle(high)],
                     output="bench/%d-%s" % (ctx["count"], low.name)) for low, high in pairs]
    request = dict(base, output="bench/%d-set" % ctx["count"],
                   pairs=[{"target": object_handle(low), "sources": [object_handle(high)]} for low, high in pairs])
    if arm == "pairs_atlas":
        request["atlas"] = True
    return [request]


def start(request):
    executor().precondition("angelo_job_start", json.loads(json.dumps(request)))   # Its approval's admission.
    return job_start_wait.started(executor().execute("angelo_job_start", json.loads(json.dumps(request))))["job"]


def step():
    if state["phase"] == "boot":
        fx.pieces()
        state["phase"] = "next"
        return 0.2
    if state["phase"] == "next":
        if not ctx["queue"]:
            finish()
            return None
        arm, round_ = ctx["queue"].pop(0)
        from angelo_agent import bake_cage_host
        bake_cage_host._measured.clear()   # No arm reuses another's measured distances.
        bake_cage_host._by_target.clear()
        ctx["trial"] = {"arm": arm, "round": round_, "started": time.monotonic(), "jobs": [], "approvals": 0}
        ctx["pending"] = requests(arm)
        state["phase"] = "job"
        return 0.0
    if state["phase"] == "job":
        trial = ctx["trial"]
        if trial.get("current"):
            record = job_ui.manager().record(trial["current"])
            if record["status"] not in {"done", "failed", "cancelled", "interrupted"}:
                return 0.05
            trial["jobs"].append({"status": record["status"], "reason": record.get("reason"),
                                  "maps": (record.get("receipt") or {}).get("maps")})
            trial["current"] = None
        if ctx["pending"]:   # The agent's next start follows the job's end, as one turn waiting on each would.
            trial["current"] = start(ctx["pending"].pop(0))
            trial["approvals"] += 1
            return 0.05
        trial["seconds"] = round(time.monotonic() - trial.pop("started"), 3)
        state["trials"].append(trial)
        state["phase"] = "next"
        return 0.1
    return 0.1


def finish(error=None):
    summary = {}
    for arm in ARMS:
        times = [t["seconds"] for t in state["trials"] if t["arm"] == arm and t["round"] != "warmup"]
        summary[arm] = {"n": len(times), "median_s": statistics.median(times) if times else None,
                        "min_s": min(times) if times else None, "max_s": max(times) if times else None,
                        "approvals": sorted({t["approvals"] for t in state["trials"] if t["arm"] == arm}),
                        "all_done": all(job["status"] == "done" for t in state["trials"] if t["arm"] == arm
                                        for job in t["jobs"])}
    state["summary"] = summary
    if error:
        state["error"] = traceback.format_exc()
    REPORT.write_text(json.dumps(state, indent=1, default=str))
    print("ANGELO_BAKE_PAIRS_BENCHMARK", json.dumps(summary), flush=True)
    bpy.ops.wm.quit_blender()


def tick():
    try:
        return step()
    except Exception as error:
        finish(error)
        return None


bpy.app.timers.register(qa_boot.gated(tick), first_interval=1.0, persistent=True)
