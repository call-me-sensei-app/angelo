# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MOTION job in the running app, end to end, with a stand-in for the model (doc/angelo/ai_motion.rst, "The job").

Real default startup and the real job manager; the motion worker is ``motion_stand_in_worker.py`` (the worker's own
protocol, a synthetic walk that honours a waypoint as the model is asked to), started as a separate process exactly
as the real worker is. The machine's capability and the installed models are stood in for (this suite proves the
job, not the download: test_native_motion_install, nor the model: the T4 suites).

"Walk to the door, then wave" on a character that isn't at the origin, faces +X and is 1.4 m tall:
* the request validates and the person's admission (``job_host._admit``) accepts it; one job runs and ends ``done``;
* the receipt names the new action, which is the character's active action; the previous action is kept (fake user)
  and named; the temporary source armature, its action and collection are gone;
* ``checks.reach``: the hips are at the door (within the bound) when the first segment ends, though the model only
  saw the door in its own frame, scaled and turned: the placement round trip through retargeting;
* every check number is finite; a stopped job leaves the character's action as it was;
* the motion starts at the frame the playhead was on when the job was admitted, frame 0 here, though the playhead is
  moved while the model works (2.2.0 break-it S3); one Undo after the job takes the motion back to the person's last
  step and Redo brings it back (the job pushes its own undo step, S2);
* it goes on the character in time slices on a timer (motion_steps): more than one, none longer than ``GAP_S`` (the
  maintainer's target for the longest main-thread gap), measured by the job and in its receipt's timing;
* stopped while it goes on the character (a 10 s motion, cancelled once its apply has started): ``cancelled``, the
  character's action, bones and pose values exactly as before, no temporary object, collection or action left.

Run through ``run_native_suites.py --gui --include test_blender_motion_job``; ``motion-job.json`` has ``success``.
"""

import os, sys  # noqa: E401  The suite's own folder, for its first import:
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import suite_isolation  # noqa: E402,F401  First: no real provider login (provider_isolation.py).

import json
import tempfile
import time
import traceback
from pathlib import Path

import bpy

from angelo_agent import product_env  # noqa: E402  (bundled add-on path)

GAP_S = 0.1
import qa_boot  # noqa: E402
import qa_waits  # noqa: E402
from motion_gui_jobs import build_scene, stand_ins, submit as _submit  # noqa: E402
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-job-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "motion-job.json"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "measured": {}}
checks = state["checks"]
HELD = {}
started = time.monotonic()
def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_JOB", json.dumps({"success": state["success"], "phase": state["phase"],
                                           "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def submit(arguments):
    return _submit(arguments, checks)


def tick():
    from angelo_agent import job_ui
    from angelo_agent.job_store import TERMINAL
    phase = state["phase"]
    try:
        assert time.monotonic() - started < 240 * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            if not qa_boot.started():
                return .2
            stand_ins(OUT)
            from angelo_agent.scene_queries import object_handle
            hero, door = build_scene()
            scene = bpy.context.scene
            scene.frame_start = 0
            scene.frame_set(0)   # Admitted at frame 0 (falsy), then scrubbed while the model works (S3).
            with bpy.context.temp_override(window=bpy.context.window_manager.windows[0]):
                bpy.ops.ed.undo_push(message="The person's last step")
            state["objects_before"] = sorted(o.name for o in bpy.data.objects)
            arguments = {"kind": "MOTION", "target": object_handle(hero),
                         "segments": [{"text": "a person walks to the door", "seconds": 4},
                                      {"text": "a person waves with the right hand", "seconds": 2}],
                         "reach": [{"segment": 0, "to": object_handle(door)}]}
            state["job"] = submit(arguments)["id"]
            bpy.context.scene.frame_set(40)
            state["phase"] = "running"
            return .2
        if phase == "running":
            record = job_ui.manager().record(state["job"])
            if record is None or record["status"] not in TERMINAL:
                return .2
            state["record"] = {k: record.get(k) for k in ("status", "reason", "receipt", "detail")}
            hero = bpy.data.objects["Hero"]
            receipt = record.get("receipt") or {}
            checks["job_done"] = record["status"] == "done"
            action = hero.animation_data.action if hero.animation_data else None
            checks["new_action_is_active"] = action is not None and action.name == receipt.get("action")
            idle = bpy.data.actions.get("HeroIdle")
            checks["previous_action_kept"] = bool(idle and idle.use_fake_user) and any(
                "HeroIdle" in note for note in receipt.get("notes", []))
            checks["source_removed"] = sorted(o.name for o in bpy.data.objects) == state["objects_before"] and \
                not any(c.name.startswith("Angelo motion source") for c in bpy.data.collections) and \
                not any(a.name.startswith("MotionSource") for a in bpy.data.actions)
            reach = (receipt.get("checks") or {}).get("reach") or []
            state["measured"]["reach"] = reach
            checks["arrives_at_the_door"] = len(reach) == 1 and reach[0]["ok"]
            from angelo_agent import motion_checks
            checks["checks_finite"] = bool(receipt.get("checks")) and motion_checks.finite(receipt["checks"])
            checks["starts_at_the_admitted_frame_0"] = action is not None and int(round(action.frame_range[0])) == 0
            timing = receipt.get("timing") or {}
            state["measured"]["apply_timing"] = timing
            checks["applied_in_slices_none_over_the_gap"] = timing.get("ticks", 0) > 1 and \
                timing.get("longest_tick_s", 1.0) <= GAP_S
            state["measured"]["action_range"] = list(action.frame_range) if action is not None else None
            made = receipt.get("action")
            window = bpy.context.window_manager.windows[0]
            with bpy.context.temp_override(window=window):
                bpy.ops.ed.undo()
            # Undo and Redo replace every datablock: read names at once, never hold one across them.
            action = bpy.data.objects["Hero"].animation_data.action
            undone = action.name if action is not None else None
            with bpy.context.temp_override(window=window):
                bpy.ops.ed.redo()
            action = bpy.data.objects["Hero"].animation_data.action
            redone = action.name if action is not None else None
            checks["undo_takes_the_motion_back_and_redo_returns_it"] = undone == "HeroIdle" and redone == made
            state["measured"]["undo"] = [undone, redone]
            hero = bpy.data.objects["Hero"]
            # A stopped job changes nothing.
            state["before_stop"] = hero.animation_data.action.name
            from angelo_agent.scene_queries import object_handle
            state["stop_job"] = submit({"kind": "MOTION", "target": object_handle(hero), "segments": [
                {"text": "a person jumps", "seconds": 2}]})["id"]
            job_ui.manager().cancel(state["stop_job"], by="person")
            state["phase"] = "stopping"
            return .2
        if phase == "stopping":
            record = job_ui.manager().record(state["stop_job"])
            if record is None or record["status"] not in TERMINAL:
                return .2
            hero = bpy.data.objects["Hero"]
            checks["stopped_job_changes_nothing"] = record["status"] == "cancelled" and \
                hero.animation_data.action.name == state["before_stop"]
            state["measured"]["stopped"] = {"status": record["status"], "action": hero.animation_data.action.name,
                                            "receipt": record.get("receipt")}
            # Stopped while it goes on the character: everything put back.
            from angelo_agent import motion_job_safety
            from angelo_agent.scene_queries import object_handle
            state["apply_before"] = {"action": hero.animation_data.action.name,
                                     "bones": sorted(b.name for b in hero.data.bones),
                                     "objects": sorted(o.name for o in bpy.data.objects),
                                     "collections": sorted(c.name for c in bpy.data.collections),
                                     "actions": sorted(a.name for a in bpy.data.actions)}
            HELD["values"] = motion_job_safety.snapshot(hero)   # Tuple keys: kept out of the JSON report.
            state["apply_job"] = submit({"kind": "MOTION", "target": object_handle(hero), "segments": [
                {"text": "a person walks forward", "seconds": 10}]})["id"]
            state["phase"] = "apply_cancel"
            return .02
        if phase == "apply_cancel":
            manager = job_ui.manager()
            runner = manager.runners.get(state["apply_job"])
            record = manager.record(state["apply_job"])
            if record is not None and record["status"] in TERMINAL:
                state["measured"]["apply_cancel"] = "ended before its apply could be stopped: %s" % record["status"]
                checks["stopped_while_applying_puts_everything_back"] = False
                state["phase"] = "complete"
                finish()
                return None
            slices = getattr(runner, "apply_slices", None)
            if getattr(runner, "stage", "") != "apply" or slices is None or slices.ticks < 3:
                return .02
            state["measured"]["apply_cancel_at"] = {"ticks": slices.ticks, "progress": round(slices.progress, 3)}
            manager.cancel(state["apply_job"], by="person")
            state["phase"] = "apply_cancelled"
            return .2
        if phase == "apply_cancelled":
            record = job_ui.manager().record(state["apply_job"])
            if record is None or record["status"] not in TERMINAL:
                return .2
            from angelo_agent import motion_job_safety
            hero, before = bpy.data.objects["Hero"], state["apply_before"]
            values = motion_job_safety.snapshot(hero)
            worst = max(abs(values[k] - v) for k, v in HELD["values"].items()) if values.keys() == \
                HELD["values"].keys() else 1.0
            after = {"action": hero.animation_data.action.name, "bones": sorted(b.name for b in hero.data.bones),
                     "objects": sorted(o.name for o in bpy.data.objects),
                     "collections": sorted(c.name for c in bpy.data.collections),
                     "actions": sorted(a.name for a in bpy.data.actions)}
            state["measured"]["apply_cancelled"] = {"status": record["status"], "worst_value": worst,
                                                    "receipt": record.get("receipt"),
                                                    "differs": {k: [sorted(set(before[k]) - set(after[k])),
                                                                    sorted(set(after[k]) - set(before[k]))]
                                                                for k in after if after[k] != before[k]}}
            checks["stopped_while_applying_puts_everything_back"] = record["status"] == "cancelled" and \
                worst <= 1e-6 and all(after[k] == before[k] for k in after) and \
                (record.get("receipt") or {}).get("scene_changed") is False
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5)
