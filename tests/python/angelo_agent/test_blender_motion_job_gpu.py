# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MOTION job in the running app on an NVIDIA GPU with the real model (doc/angelo/ai_motion.rst, "Measurement").

Real default startup, the real job manager, the real capability check (nvidia-smi on this machine), Angelo's private
runtime, Kimodo and its text encoder (LLM2Vec on Meta Llama 3, wherever the capability check puts it) through Angelo's
own worker (``motion_worker/kimodo_worker.py``): nothing is a stand-in. Needs ``ANGELO_MOTION_DIR`` with the kimodo
pack and its runtime installed (motion_install, from the mirror), so it runs on the GPU machines that have them, never
in the default suite run.

"Walk to the door, then wave with the right hand" on a turned 1.4 m character away from the origin, twice (seeds 0
and 1), then once with the LEFT hand: each job ends ``done``, the hips are at the door when the walk ends
(``checks.reach``), every number is finite, and in the waving part the hand the words name is the raised one: its
highest point is above the other hand's by at least ``RAISED_SHARE`` of the character's height (so the words are
read: the left/right swap changes which hand). Each hand's height relative to its shoulder is recorded, not judged
(a wave may stay at shoulder height). The turn's wall time (admission to done) and the worker's own timing (text encoding apart) are
recorded per trial; the receipt's own foot_slide and ground checks pass (the contact columns found by name).

Run through ``run_native_suites.py --gui --include test_blender_motion_job_gpu``; ``motion-job-gpu.json`` has
``success`` and the timings.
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

HERE = Path(__file__).resolve().parent
import qa_boot  # noqa: E402
import qa_waits  # noqa: E402
from qa_humanoid import humanoid, walk  # noqa: E402
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-job-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "motion-job-gpu.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "measured": {}}
checks = state["checks"]
started = time.monotonic()
ROLES = ["Hips", "Spine", "Chest", "Neck", "Head", "Root"] + [
    side + part for side in ("Left", "Right") for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg",
                                                           "LowerLeg", "Foot", "Toes")]
NAMES = {role: "Hero_" + role for role in ROLES}


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_JOB_GPU", json.dumps({"success": state["success"], "phase": state["phase"],
                                           "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


WALK_S, WAVE_S = 4, 2
HANDS = ("right", "right", "left")   # Per trial: the hand the words name (seed = trial number).
HEIGHT = 1.4
RAISED_SHARE = 0.1


def require_install():
    """The kimodo pack and its runtime, installed from the mirror (nothing here installs or stands in)."""
    from angelo_agent import motion_install, motion_runtime
    base = motion_install.root()
    assert base is not None and motion_runtime.installed(base, "kimodo"), "set ANGELO_MOTION_DIR to an installed runtime"
    assert motion_install.installed(base, "kimodo"), "the kimodo pack isn't installed in ANGELO_MOTION_DIR"


def hand_peaks(hero, start, end):
    """Per side, over scene frames start..end: the hand's highest point above its shoulder (meters, world), and the
    frame of each side's peak."""
    scene = bpy.context.scene
    keep = scene.frame_current
    peaks, at = {"left": -1e9, "right": -1e9}, {"left": start, "right": start}
    for frame in range(start, end + 1):
        scene.frame_set(frame)
        for side in peaks:
            pose = hero.pose.bones
            hand = hero.matrix_world @ pose[NAMES[side.title() + "Hand"]].head
            shoulder = hero.matrix_world @ pose[NAMES[side.title() + "UpperArm"]].head
            if hand.z - shoulder.z > peaks[side]:
                peaks[side], at[side] = hand.z - shoulder.z, frame
    scene.frame_set(keep)
    return {side: round(v, 3) for side, v in peaks.items()}, at


def capture(hero, frame, name):
    """The default window at ``frame`` with the 3D view framed on the character, for looking at the result."""
    scene = bpy.context.scene
    keep = scene.frame_current
    scene.frame_set(frame)
    window = bpy.context.window_manager.windows[0]
    area = next((a for a in window.screen.areas if a.type == 'VIEW_3D'), None)
    if area is not None:
        region = next(r for r in area.regions if r.type == 'WINDOW')
        for obj in scene.objects:
            obj.select_set(obj == hero)
        bpy.context.view_layer.objects.active = hero
        with bpy.context.temp_override(window=window, area=area, region=region):
            bpy.ops.view3d.view_selected()
    path = OUT / ("motion-gpu-%s.png" % name)
    with bpy.context.temp_override(window=window):
        bpy.ops.wm.redraw_timer(type='DRAW_WIN_SWAP', iterations=2)
        bpy.ops.screen.screenshot(filepath=str(path))
    scene.frame_set(keep)
    return path.name


def build_scene():
    scene = bpy.context.scene
    hero = humanoid("Hero", NAMES, HEIGHT, 40, clavicles=True, root=False)
    hero.matrix_world = Matrix.Translation((2.0, 1.0, 0.0)) @ Matrix.Rotation(math.pi / 2, 4, 'Z')   # Faces +X.
    walk(hero, NAMES)
    hero.animation_data.action.name = "HeroIdle"
    door = bpy.data.objects.new("Door", None)
    scene.collection.objects.link(door)
    door.location = (6.0, 2.5, 0.0)
    bpy.context.view_layer.update()
    return hero, door


def submit(arguments):
    from angelo_agent import job_host, job_spec, job_ui, ui
    request = job_spec.validate_job("angelo_job_start", dict(arguments))
    checks["request_validates"] = request["kind"] == "MOTION"
    controller = ui.get_controller()
    window = bpy.context.window_manager.windows[0]
    request, runner = job_host._admit(controller, window, arguments, person=True)
    return job_ui.manager().submit(controller.state["id"], "", request, runner)


def tick():
    from angelo_agent import job_ui
    from angelo_agent.job_store import TERMINAL
    from angelo_agent.scene_queries import object_handle
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 900 * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            if not qa_boot.started():
                return .2
            require_install()
            hero, door = build_scene()
            state["handles"] = (object_handle(hero), object_handle(door))
            state["trials"], state["phase"] = [], "submit"
            return .2
        if phase == "submit":
            hero_handle, door_handle = state["handles"]
            hand = HANDS[len(state["trials"])]
            state["t0"], state["start"] = time.monotonic(), bpy.context.scene.frame_current
            state["job"] = submit({"kind": "MOTION", "target": hero_handle, "seed": len(state["trials"]),
                                   "segments": [{"text": "a person walks to the door", "seconds": WALK_S},
                                                {"text": "a person waves with the %s hand" % hand,
                                                 "seconds": WAVE_S}],
                                   "reach": [{"segment": 0, "to": door_handle}]})["id"]
            state["phase"] = "running"
            return .2
        if phase == "running":
            record = job_ui.manager().record(state["job"])
            if record is None or record["status"] not in TERMINAL:
                return .2
            receipt = record.get("receipt") or {}
            from angelo_agent import motion_checks
            hand, peaks, shot = HANDS[len(state["trials"])], None, None
            if record["status"] == "done":
                scene = bpy.context.scene
                fps = scene.render.fps / scene.render.fps_base
                wave_from = state["start"] + int(round(WALK_S * fps))
                hero = bpy.data.objects["Hero"]
                peaks, at = hand_peaks(hero, wave_from, state["start"] + receipt["frames"] - 1)
                shot = capture(hero, at[hand], "trial%d-%s-hand" % (len(state["trials"]), hand))
            state["trials"].append({"status": record["status"], "reason": record.get("reason"), "hand": hand,
                                    "hand_peaks": peaks, "capture": shot,
                                    "wall_s": round(time.monotonic() - state["t0"], 2), "timing": receipt.get("timing"),
                                    "reach": (receipt.get("checks") or {}).get("reach"),
                                    "foot_slide": (receipt.get("checks") or {}).get("foot_slide"),
                                    "ground": (receipt.get("checks") or {}).get("ground"),
                                    "finite": bool(receipt.get("checks")) and motion_checks.finite(receipt["checks"])})
            if len(state["trials"]) < len(HANDS):
                state["phase"] = "submit"
                return .2
            trials = state["trials"]
            checks["every_job_done"] = all(t["status"] == "done" for t in trials)
            checks["arrives_at_the_door_every_time"] = all(t["reach"] and t["reach"][0]["ok"] for t in trials)
            checks["checks_finite"] = all(t["finite"] for t in trials)
            checks["feet_planted_every_time"] = all(t["foot_slide"] and t["foot_slide"]["ok"] for t in trials)
            checks["on_the_ground_every_time"] = all(t["ground"] and t["ground"]["ok"] for t in trials)
            other = {"left": "right", "right": "left"}
            checks["the_named_hand_is_raised_every_time"] = all(
                t["hand_peaks"] and t["hand_peaks"][t["hand"]] - t["hand_peaks"][other[t["hand"]]]
                >= RAISED_SHARE * HEIGHT for t in trials)
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
