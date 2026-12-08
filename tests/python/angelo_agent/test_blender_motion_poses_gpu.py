# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The person's own poses steering motion from words, in the running app with the real model on an NVIDIA GPU
(doc/angelo/ai_motion.rst, "Paths and targets"; ``job_motion_spec`` ``poses``).

On a turned 1.4 m character away from the origin, through admission, Angelo's runtime and worker:

1. "a person walks forward" (4 s), then "a person waves with the left hand" (2 s): the character's own animation,
   from which the poses are taken (whatever the model made, measured after it).
2. "a person walks forward" (6 s) with ``poses`` [{frame: mid-walk, keep: body}]: at that frame every deforming
   bone's head is within ``BOUND_SHARE`` of the character's height of where the first job had it (control bones that
   retargeting adds, unkeyed here, are not the body).
3. "a person walks forward" (6 s) with ``poses`` [{frame: the wave's highest left hand, keep: left_hand}] (the words
   alone keep the hands low): at that frame the left hand is within ``BOUND_SHARE`` of the height of where it was.

The bounds were set before any run. A pose outside the motion's span is refused at admission. Each job's wall time
and the worker's timing are recorded. Needs ``ANGELO_MOTION_DIR`` with the kimodo pack and its runtime installed
(motion_install), so it runs on the GPU machines that have them, never in the default suite run.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import math
import tempfile
import time
import traceback
from pathlib import Path

import bpy
from mathutils import Matrix

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

import qa_boot  # noqa: E402
import qa_waits  # noqa: E402
from qa_humanoid import humanoid, walk  # noqa: E402
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-poses-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "motion-poses-gpu.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "measured": {}, "jobs": []}
checks = state["checks"]
started = time.monotonic()
HEIGHT, BOUND_SHARE = 1.4, 0.05
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]
NAMES = {role: "Hero_" + role for role in ROLES}
START = 1


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_POSES_GPU", json.dumps({"success": state["success"], "phase": state["phase"],
                                               "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def hero():
    return bpy.data.objects["Hero"]


def heads(frame):
    scene = bpy.context.scene
    keep = scene.frame_current
    scene.frame_set(frame)
    deforming = {b.name for b in hero().data.bones if b.use_deform}   # The body, not control bones retargeting adds.
    out = {b.name: tuple(hero().matrix_world @ b.head) for b in hero().pose.bones if b.name in deforming}
    scene.frame_set(keep)
    return out


def submit(arguments):
    from angelo_agent import job_host, job_spec, job_ui, ui
    from angelo_agent.scene_queries import object_handle
    arguments = dict(arguments, kind="MOTION", target=object_handle(hero()))
    job_spec.validate_job("angelo_job_start", dict(arguments))
    controller = ui.get_controller()
    window = bpy.context.window_manager.windows[0]
    request, runner = job_host._admit(controller, window, arguments, person=True)
    return job_ui.manager().submit(controller.state["id"], "", request, runner)["id"]


def left_hand_peak(first, last):
    """The frame in first..last where the left hand is highest above its shoulder."""
    best, at = -1e9, first
    for frame in range(first, last + 1):
        h = heads(frame)
        lift = h[NAMES["LeftHand"]][2] - h[NAMES["LeftUpperArm"]][2]
        if lift > best:
            best, at = lift, frame
    return at, best


JOBS = [   # (label, segments, poses(state) -> list)
    ("base", [{"text": "a person walks forward", "seconds": 4}, {"text": "a person waves with the left hand",
                                                                 "seconds": 2}], None),
    ("hold_body", [{"text": "a person walks forward", "seconds": 6}],
     lambda s: [{"frame": s["body_frame"], "keep": "body"}]),
    ("reach_left_hand", [{"text": "a person walks forward", "seconds": 6}],
     lambda s: [{"frame": s["hand_frame"], "keep": "left_hand"}]),
]


def tick():
    from angelo_agent import job_ui
    from angelo_agent.job_store import TERMINAL
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 900 * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            if not qa_boot.started():
                return .2
            rig = humanoid("Hero", NAMES, HEIGHT, 40, clavicles=True, root=False)
            rig.matrix_world = Matrix.Translation((2.0, 1.0, 0.0)) @ Matrix.Rotation(math.pi / 2, 4, 'Z')
            walk(rig, NAMES)
            rig.animation_data.action.name = "HeroIdle"
            scene = bpy.context.scene
            scene.render.fps, scene.render.fps_base = 24, 1.0
            scene.frame_set(START)
            # Refused at admission: a pose after the motion's end.
            try:
                submit({"segments": [{"text": "a person walks forward", "seconds": 2}], "poses": [{"frame": 200}]})
                checks["a_pose_outside_the_motion_is_refused"] = False
            except Exception as error:   # noqa: BLE001 - the refusal is the expected outcome.
                checks["a_pose_outside_the_motion_is_refused"] = "outside the motion" in str(error)
            state["phase"] = "submit"
            return .2
        if phase == "submit":
            label, segments, poses = JOBS[len(state["jobs"])]
            arguments = {"segments": segments, "seed": len(state["jobs"])}
            if poses is not None:
                hero().animation_data.action = bpy.data.actions[state["base_action"]]   # Poses from job 1.
                arguments["poses"] = poses(state)
            bpy.context.scene.frame_set(START)
            state["t0"] = time.monotonic()
            state["job"] = submit(arguments)
            state["phase"] = "running"
            return .2
        if phase == "running":
            record = job_ui.manager().record(state["job"])
            if record is None or record["status"] not in TERMINAL:
                return .2
            label = JOBS[len(state["jobs"])][0]
            receipt = record.get("receipt") or {}
            job = {"label": label, "status": record["status"], "reason": record.get("reason"),
                   "wall_s": round(time.monotonic() - state["t0"], 2), "timing": receipt.get("timing")}
            if record["status"] == "done" and label == "base":
                state["base_action"] = receipt["action"]
                fps = 24.0
                state["body_frame"] = START + int(2.5 * fps)
                walk_end = START + int(4 * fps)
                state["hand_frame"], lift = left_hand_peak(walk_end, START + int(6 * fps) - 1)
                job["left_hand_lift_m"] = round(lift, 3)
                state["body_heads"] = heads(state["body_frame"])
                state["hand_head"] = heads(state["hand_frame"])[NAMES["LeftHand"]]
            elif record["status"] == "done" and label == "hold_body":
                now = heads(state["body_frame"])
                gaps = {n: math.dist(now[n], state["body_heads"][n]) for n in now}
                worst = max(gaps, key=gaps.get)
                job["body_worst_m"], job["body_worst_bone"] = round(gaps[worst], 4), worst
                job["hips_m"] = round(gaps[NAMES["Hips"]], 4)
                job["hips_now"] = [round(v, 3) for v in now[NAMES["Hips"]]]
                job["hips_asked"] = [round(v, 3) for v in state["body_heads"][NAMES["Hips"]]]
            elif record["status"] == "done" and label == "reach_left_hand":
                now = heads(state["hand_frame"])[NAMES["LeftHand"]]
                job["left_hand_m"] = round(math.dist(now, state["hand_head"]), 4)
            state["jobs"].append(job)
            if record["status"] != "done":
                state["phase"] = "complete"
            elif len(state["jobs"]) < len(JOBS):
                state["phase"] = "submit"
                return .2
            jobs = {j["label"]: j for j in state["jobs"]}
            bound = BOUND_SHARE * HEIGHT
            checks["every_job_done"] = all(j["status"] == "done" for j in state["jobs"]) and len(jobs) == len(JOBS)
            checks["the_body_pose_is_held"] = jobs.get("hold_body", {}).get("body_worst_m", 9) <= bound
            checks["the_left_hand_reaches_its_place"] = jobs.get("reach_left_hand", {}).get("left_hand_m", 9) <= bound
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
