# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A MOTION job ended by the file changing under it, through Blender's own handlers (2.2.0 ai-motion v6 review r3 M3):
nothing of the job is left, and the person's rig is never changed without the job's Undo step.

Real default startup, the real job manager, the stand-in worker (motion_gui_jobs). The motion is made on a work copy
and goes on the rig only in the job's finish, in the step that pushes its Undo step; so:

* **failed load while it goes on the character**: the person picked another action for the character meanwhile; a
  File > Open of a file that can't be read runs ``load_pre`` (the job ends) and fails (the file stays): the job reads
  interrupted, the person's pick is still the active action (never put back over), and no work scene, timer or new
  action is left;
* **failed load once the motion is made but not yet handed over** (the manager's finish held off): the same, and the
  finished motion's action is gone;
* **Cancel once the motion is made but not yet handed over**: cancelled, nothing put on the character (r4 MUST 2);
* **another object in Edit Mode** when the motion is made: the hand-over waits (an Undo step pushed then would record
  that mesh, not the action), then lands once Edit Mode is left, and Undo takes it back and Redo returns it (r5 MUST 1);
* an action the person makes meanwhile (a shape key's, held by no object) survives every one of these (r4 MUST 3);
* **a load that succeeds** while it goes on the character: the new file is open with nothing of the job in it;
* **a Restore of a Sculpt (version 4) snapshot** while it goes on the character: the job ends before the Restore's
  safety capture, so the Restore completes (``restore_state`` complete) with nothing of the job left;
* **quit** with the motion made but not handed over: the quit's ``exit_pre`` handlers, then the session file written
  as the quit writes it (a copy): the character in it still plays the person's action.

Run through ``run_native_suites.py --gui --include test_blender_motion_file_change``; ``motion-file-change.json``.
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

import qa_boot  # noqa: E402
import qa_waits  # noqa: E402
from motion_gui_jobs import build_scene, stand_ins, submit  # noqa: E402
product_env.clear('DISABLE_DEFAULT_CHAT')
OUT = Path(os.environ.get("ANGELO_QA_DIR") or Path(tempfile.gettempdir(), "angelo-motion-file-change-qa"))
OUT.mkdir(parents=True, exist_ok=True)
REPORT = OUT / "motion-file-change.json"
DOCUMENT, BROKEN, QUIT = OUT / "file-change.blend", OUT / "broken.blend", OUT / "quit-copy.blend"
bpy.context.preferences.use_preferences_save = False
state = {"phase": "boot", "success": False, "checks": {}, "measured": {}}
checks, HOLD = state["checks"], {}
started = time.monotonic()


def finish(error=None):
    if error:
        state["error"] = "".join(traceback.format_exception(error)).replace("Traceback (most recent", "Trace (most")
    state["success"] = not error and state["phase"] == "complete" and bool(checks) and all(checks.values())
    state["failed_checks"] = [name for name, ok in checks.items() if not ok]
    REPORT.write_text(json.dumps(state, indent=2, default=str))
    print("ANGELO_MOTION_FILE_CHANGE", json.dumps({"success": state["success"], "phase": state["phase"],
                                                   "failed": state["failed_checks"]}), flush=True)
    bpy.ops.wm.quit_blender()


def window():
    return bpy.context.window_manager.windows[0]


def person_step(name):
    """The undo step a person's own edit pushes in the app (an operator run from the interface). The fixture edits by
    script, which pushes none: without it the step before the motion's own was the start-up file (no Hero), and one
    Undo after the hand-over went back there (2.2.0 freeze-head triage, 12-02: the stack was only 'Original' and
    'Motion from Words', on macOS and Linux alike)."""
    with bpy.context.temp_override(window=window()):
        result = bpy.ops.ed.undo_push(message=name)
    assert 'FINISHED' in result, "the fixture's undo step %r was not pushed (%s)" % (name, sorted(result))


def staging_left():
    """The job's work scenes and marked actions still in the file (an Undo to a step taken mid-job restores them
    until ``motion_workspace``'s undo_post sweep runs, on a timer right after)."""
    from angelo_agent import motion_workspace
    return [s.name for s in bpy.data.scenes if s.get(motion_workspace.MARK)] + \
        [a.name for a in bpy.data.actions if a.get(motion_workspace.MARK)]


def start_motion(seconds, hold=False):
    """A MOTION job on Hero; with ``hold``, the manager's finish (the hand-over) is held off once it is made."""
    from angelo_agent import job_ui
    from angelo_agent.scene_queries import object_handle
    identity = submit({"kind": "MOTION", "target": object_handle(bpy.data.objects["Hero"]),
                       "segments": [{"text": "a person walks forward", "seconds": seconds}]})["id"]
    runner = job_ui.manager().runners[identity]
    if hold:
        poll = runner.poll

        def held():
            slices = getattr(runner, "apply_slices", None)
            if slices is not None and slices.done and not getattr(runner, "stopping", False):
                return {"progress": 0.99}   # Made, not yet finished: the hand-over waits (a Cancel goes on).
            return poll()
        runner.poll = held
    HOLD.update(job=identity, runner=runner, actions=sorted(a.name for a in bpy.data.actions))
    return identity


def applying(made=False):
    """Whether the held job is putting the motion on the character (``made``: and has finished making it)."""
    runner = HOLD["runner"]
    slices = getattr(runner, "apply_slices", None)
    if getattr(runner, "stage", "") != "apply" or slices is None:
        return False
    if made:   # Made and staged for the hand-over (never a slice that failed).
        if slices.done and (slices.error is not None or getattr(runner, "ready", None) is None):
            raise AssertionError("the motion wasn't staged: %s" % slices.error)
        return slices.done
    return slices.ticks >= 3 and not slices.done


def left_behind():
    """What of the job is still in the file: work scenes, its timer, new actions (none expected)."""
    from angelo_agent import motion_workspace
    slices = getattr(HOLD["runner"], "apply_slices", None)
    timer = getattr(slices, "guarded_tick", None)
    return {"work_scenes": [s.name for s in bpy.data.scenes if s.get(motion_workspace.MARK)],
            "timer": bool(timer and bpy.app.timers.is_registered(timer)),
            "new_actions": sorted(set(a.name for a in bpy.data.actions) - set(HOLD["actions"]))}


def ended(label, expect_action):
    from angelo_agent import job_ui
    record = job_ui.manager().record(HOLD["job"])
    hero = bpy.data.objects.get("Hero")
    action = hero.animation_data.action.name if hero and hero.animation_data and hero.animation_data.action else None
    left = left_behind()
    state["measured"][label] = {"status": record and record["status"], "reason": record and record.get("reason"),
                                "action": action, "left": left}
    checks[label + "_job_interrupted"] = record is not None and record["status"] == "interrupted"
    checks[label + "_action_is_the_persons"] = action == expect_action
    checks[label + "_nothing_of_the_job_left"] = not left["work_scenes"] and not left["timer"] and \
        not [a for a in left["new_actions"] if a != expect_action and a not in HOLD.get("theirs", ())]
    theirs = HOLD.get("theirs", ())
    if theirs and bpy.data.objects.get("Prop") is not None:   # Same file still open: the person's action is kept.
        checks[label + "_the_persons_new_action_kept"] = all(bpy.data.actions.get(a) for a in theirs)


def persons_shape_key_action():
    """A mesh's shape key keyed by the person while the job works: an action its Key holds, no object."""
    with bpy.context.temp_override(window=window()):
        bpy.ops.mesh.primitive_cube_add()
    prop = bpy.context.active_object
    prop.name = "Prop"
    prop.shape_key_add(name="Basis")
    block = prop.shape_key_add(name="Squash")
    block.value = 0.0
    block.keyframe_insert("value", frame=1)
    action = prop.data.shape_keys.animation_data.action
    HOLD.setdefault("theirs", []).append(action.name)


def build_seam_rig():
    """A keyed control rig with >= 8 curves having exterior neighbours outside [12, 32] for live GUI seam Cancel/abandon."""
    import motion_job_harness as harness
    from angelo_agent import motion_clip
    from motion_clip_fixtures import real_walk
    from qa_control_rig import custom_ik_rig
    bpy.context.scene.render.fps, bpy.context.scene.render.fps_base = 30, 1.0
    with bpy.context.temp_override(window=window()):
        for obj in list(bpy.data.objects):
            if obj.mode not in ('OBJECT', 'POSE'):
                window().view_layer.objects.active = obj
                bpy.ops.object.mode_set(mode='OBJECT')
        rig = custom_ik_rig("SeamRig")
        bpy.ops.object.mode_set(mode='OBJECT')
    bpy.context.scene.frame_set(1)
    header, arrays = real_walk()
    clip = motion_clip.from_data(dict(header, frames=45), {k: v[:45].copy() for k, v in arrays.items()})
    r = harness.rig_stage(rig)
    receipt, err, _ = harness.apply(r, clip)
    assert err is None and receipt is not None, "SeamRig walk failed: %r" % (err,)
    rig.animation_data.action.name = "SeamWalk"
    return rig


def start_inbetween_at_seam(rig):
    """Submit a real In-between job on ``rig`` and hold it suspended inside ``played_steps`` (seam playback)."""
    from angelo_agent import edit_tool_hold, job_ui, motion_steps
    from angelo_agent.scene_queries import object_handle
    identity = submit({"kind": "MOTION", "target": object_handle(rig), "between": [12, 32]})["id"]
    runner = job_ui.manager().runners[identity]
    orig_start = runner._start_apply

    def paced_start(answer):
        orig_start(answer)
        slices = runner.apply_slices
        slices.budget = 0.0
        if bpy.app.timers.is_registered(slices.guarded_tick):
            bpy.app.timers.unregister(slices.guarded_tick)
        real_tick = slices.tick

        def held_tick():
            if not slices.done and "motion_between_seam.py:" in motion_steps._where(slices.steps):
                HOLD["in_seam_playback"] = True
                return 0.05
            return real_tick()

        slices.tick = held_tick
        slices.guarded_tick = edit_tool_hold.guarded(held_tick, waiting=True)
        bpy.app.timers.register(slices.guarded_tick, first_interval=0.0)

    runner._start_apply = paced_start
    HOLD.update(job=identity, runner=runner, actions=sorted(a.name for a in bpy.data.actions), in_seam_playback=False)
    return identity


def open_file(path):
    try:
        with bpy.context.temp_override(window=window()):
            return sorted(bpy.ops.wm.open_mainfile(filepath=str(path)))
    except RuntimeError as error:   # A read that fails reports an error.
        return ["FAILED", str(error)[:200]]


def tick():
    phase = state["phase"]
    # When each phase began (s since the start): a slow machine shows as even steps, a stall as one long one.
    state.setdefault("phase_started_s", {}).setdefault(phase, round(time.monotonic() - started, 1))
    try:
        # A hang guard for the whole run (its phases take seconds each: timed on the T4, 12-01).
        assert time.monotonic() - started < 420 * qa_waits.timeout_scale(), "Suite timed out in " + phase
        if phase == "boot":
            if not qa_boot.started():
                return .2
            stand_ins(OUT)
            hero, _ = build_scene()
            picked = hero.animation_data.action.copy()
            picked.name, picked.use_fake_user = "HeroPicked", True
            with bpy.context.temp_override(window=window()):
                bpy.ops.wm.save_as_mainfile(filepath=str(DOCUMENT))
            BROKEN.write_bytes(b"BLENDER-v405" + b"\0not a blend file" * 64)
            start_motion(10)
            state["phase"] = "load_fail"
            return .02
        if phase == "load_fail":
            if not applying():
                return .02
            bpy.data.objects["Hero"].animation_data.action = bpy.data.actions["HeroPicked"]   # The person picks.
            persons_shape_key_action()
            state["measured"]["load_fail_read"] = open_file(BROKEN)
            ended("failed_load_while_applying", "HeroPicked")
            start_motion(4, hold=True)
            state["phase"] = "made_not_handed"
            return .05
        if phase == "made_not_handed":
            if not applying(made=True):
                return .05
            state["measured"]["made_read"] = open_file(BROKEN)
            ended("failed_load_once_made", "HeroPicked")
            start_motion(4, hold=True)
            state["phase"] = "cancel_made"
            return .05
        if phase == "cancel_made":
            from angelo_agent import job_ui
            if not HOLD.get("cancelled"):
                if not applying(made=True):
                    return .05
                persons_shape_key_action()
                job_ui.manager().cancel(HOLD["job"], by="person")
                HOLD["cancelled"] = True
                return .2
            record = job_ui.manager().record(HOLD["job"])
            from angelo_agent.job_store import TERMINAL
            if record is None or record["status"] not in TERMINAL:
                return .2
            hero = bpy.data.objects["Hero"]
            left = left_behind()
            state["measured"]["cancel_made"] = {"status": record["status"], "action": hero.animation_data.action.name,
                                                "receipt": record.get("receipt"), "left": left}
            checks["cancel_once_made_is_cancelled"] = record["status"] == "cancelled"
            checks["cancel_once_made_puts_nothing_on_the_character"] = hero.animation_data.action.name == "HeroPicked"
            checks["cancel_once_made_leaves_nothing"] = not left["work_scenes"] and not left["timer"] and \
                not [a for a in left["new_actions"] if a not in HOLD.get("theirs", ())]
            checks["cancel_once_made_keeps_the_persons_new_action"] = all(bpy.data.actions.get(a)
                                                                          for a in HOLD.get("theirs", ()))
            HOLD["before_edit_mode"] = bpy.data.objects["Hero"].animation_data.action.name
            person_step("Person's edits")
            start_motion(4)
            state["phase"] = "edit_mode"
            return .02
        if phase == "edit_mode":
            from angelo_agent import job_ui
            from angelo_agent.job_store import TERMINAL
            record = job_ui.manager().record(HOLD["job"])
            if not HOLD.get("editing"):
                if not applying():
                    return .02
                # Its own mesh, made active (each earlier phase added a shape-key cube, the newest one active: the
                # Edit Mode toggle acts on the view layer's active object).
                target = bpy.data.objects.new("EditTarget", bpy.data.meshes.new("EditTarget"))
                bpy.context.scene.collection.objects.link(target)
                layer = window().view_layer
                for obj in layer.objects:   # Only it selected: the toggle also takes selected meshes (r12 MUST 6).
                    obj.select_set(False, view_layer=layer)
                target.select_set(True, view_layer=layer)
                layer.objects.active = target
                person_step("Add EditTarget")
                with bpy.context.temp_override(window=window()):
                    bpy.ops.object.mode_set('EXEC_DEFAULT', True, mode='EDIT')   # A person's toggle: its steps.
                HOLD["entered"] = {o.name: o.mode for o in bpy.data.objects if o.mode not in ('OBJECT', 'POSE')}
                HOLD["editing"] = time.monotonic()
                return .2
            if not HOLD.get("left_edit"):
                slices = HOLD["runner"].apply_slices
                if not slices.done or time.monotonic() - HOLD["editing"] < 2.0:
                    return .2
                checks["hand_over_waits_while_an_object_is_in_edit_mode"] = record["status"] not in TERMINAL and \
                    bpy.data.objects["Hero"].animation_data.action.name == HOLD["before_edit_mode"] and \
                    HOLD["entered"] == {"EditTarget": "EDIT"}
                window().view_layer.objects.active = bpy.data.objects["EditTarget"]
                with bpy.context.temp_override(window=window()):
                    HOLD["left_with"] = sorted(bpy.ops.object.mode_set('EXEC_DEFAULT', True, mode='OBJECT'))
                HOLD["left_edit"] = time.monotonic()
                return .2
            if record is None or record["status"] not in TERMINAL:
                if time.monotonic() - HOLD["left_edit"] > 60 * qa_waits.timeout_scale():   # Fail here, saying why.
                    state["measured"]["edit_mode_stall"] = {
                        "left_with": HOLD.get("left_with"), "status": record and record["status"],
                        "progress": record and record.get("progress"),
                        "modes": {o.name: o.mode for o in bpy.data.objects if o.mode not in ('OBJECT', 'POSE')}}
                    raise AssertionError("the hand-over didn't follow leaving Edit Mode within 60 s")
                return .2
            if not HOLD.get("undone_at"):   # Undo now; its cleanup is read on later ticks, before any Redo.
                HOLD["made"] = (record.get("receipt") or {}).get("action")
                HOLD["landed"] = bpy.data.objects["Hero"].animation_data.action.name
                with bpy.context.temp_override(window=window()):
                    bpy.ops.ed.undo()
                hero = bpy.data.objects.get("Hero")
                HOLD["undone"] = hero.animation_data.action.name if hero and hero.animation_data else None
                HOLD["kept_after_undo"] = "EditTarget" in bpy.data.objects   # The person's own edit before it.
                HOLD["undone_at"] = time.monotonic()
                return .1
            if staging_left() and time.monotonic() - HOLD["undone_at"] < 5.0 * qa_waits.timeout_scale():
                return .1   # The undo_post sweep runs on a timer: a bounded wait for it.
            after_undo = staging_left()
            with bpy.context.temp_override(window=window()):
                bpy.ops.ed.redo()
            redone = bpy.data.objects["Hero"].animation_data.action.name
            after_redo = staging_left()
            made, landed, undone = HOLD["made"], HOLD["landed"], HOLD["undone"]
            state["measured"]["edit_mode"] = {"status": record["status"], "landed": landed, "undo": [undone, redone],
                                              "staging": [after_undo, after_redo]}
            checks["after_edit_mode_it_lands_with_an_undo_step"] = record["status"] == "done" and landed == made and \
                undone == HOLD["before_edit_mode"] and redone == made and HOLD["kept_after_undo"] and \
                "EditTarget" in bpy.data.objects
            checks["no_staging_after_undo_and_redo"] = not after_undo and not after_redo
            start_motion(10)
            state["phase"] = "load_ok"
            return .02
        if phase == "load_ok":
            if not applying():
                return .02
            state["measured"]["load_ok_read"] = open_file(DOCUMENT)
            checks["the_load_succeeded"] = state["measured"]["load_ok_read"] == ["FINISHED"]
            ended("successful_load_while_applying", "HeroIdle")
            state["phase"] = "restore_setup"
            return .5
        if phase == "restore_setup":
            if not qa_boot.started():
                return .2
            from angelo_agent import ui
            from content_binding_fixtures import sculpt_target
            controller = ui.get_controller()
            with bpy.context.temp_override(window=window()):
                sculpt_target()
            record = ui.capture_checkpoint(controller)
            state["measured"]["snapshot_version"] = record.get("version")
            checks["the_snapshot_is_version_4"] = record.get("version") == 4
            controller.state["messages"].append({"role": "user", "text": "snapshot", "checkpoint": record["id"],
                                                 "checkpoint_scope": "before_request"})
            with bpy.context.temp_override(window=window()):
                bpy.ops.object.mode_set(mode="OBJECT")
            HOLD["snapshot"] = record["id"]
            start_motion(10)
            state["phase"] = "restore"
            return .02
        if phase == "restore":
            if not applying():
                return .02
            from angelo_agent import ui
            try:
                with bpy.context.temp_override(window=window()):
                    outcome = sorted(bpy.ops.angelo.restore_checkpoint(checkpoint_id=HOLD["snapshot"]))
            except RuntimeError as error:
                outcome = ["RAISED", str(error)[:300]]
            controller = ui.get_controller()
            notice = next((m for m in reversed(controller.state["messages"])
                           if m.get("restore_source_checkpoint") == HOLD["snapshot"]), {})
            state["measured"]["restore"] = {"outcome": outcome, "state": notice.get("restore_state"),
                                            "reason": notice.get("restore_reason")}
            checks["restore_with_a_motion_job_completes"] = outcome == ["FINISHED"] and \
                notice.get("restore_state") == "complete"
            ended("restore_while_applying", "HeroIdle")
            build_seam_rig()
            start_inbetween_at_seam(bpy.data.objects["SeamRig"])
            HOLD["seam_cancelled"] = False
            state["phase"] = "seam_cancel"
            return .05
        if phase == "seam_cancel":
            from angelo_agent import job_ui
            from angelo_agent.job_store import TERMINAL
            if not HOLD.get("seam_cancelled"):
                if not HOLD.get("in_seam_playback"):
                    return .02
                job_ui.manager().cancel(HOLD["job"], by="person")
                HOLD["seam_cancelled"] = True
                return .1
            record = job_ui.manager().record(HOLD["job"])
            if record is None or record["status"] not in TERMINAL:
                return .1
            seam_rig = bpy.data.objects["SeamRig"]
            left = left_behind()
            state["measured"]["seam_cancel"] = {"status": record["status"], "left": left,
                                                "action": seam_rig.animation_data.action.name}
            checks["gui_inbetween_cancel_during_seam_playback"] = (
                record["status"] == "cancelled" and seam_rig.animation_data.action.name == "SeamWalk"
                and not left["work_scenes"] and not left["timer"] and not left["new_actions"])
            start_inbetween_at_seam(seam_rig)
            state["phase"] = "seam_abandon"
            return .05
        if phase == "seam_abandon":
            from angelo_agent import job_ui
            if not HOLD.get("in_seam_playback"):
                return .02
            state["measured"]["seam_abandon_read"] = open_file(BROKEN)
            record = job_ui.manager().record(HOLD["job"])
            seam_rig = bpy.data.objects["SeamRig"]
            left = left_behind()
            state["measured"]["seam_abandon"] = {"status": record and record["status"], "left": left,
                                                 "action": seam_rig.animation_data.action.name}
            checks["gui_inbetween_abandon_during_seam_playback"] = (
                record is not None and record["status"] == "interrupted"
                and seam_rig.animation_data.action.name == "SeamWalk"
                and not left["work_scenes"] and not left["timer"] and not left["new_actions"])
            start_motion(4, hold=True)
            state["phase"] = "quit"
            return .05
        if phase == "quit":
            if not applying(made=True):
                return .05
            for handler in list(bpy.app.handlers.exit_pre):   # The quit's own handlers, as WM_exit runs them.
                handler(True)
            with bpy.context.temp_override(window=window()):   # As the session file is written then: a copy.
                bpy.ops.wm.save_as_mainfile(filepath=str(QUIT), copy=True)
            with bpy.data.libraries.load(str(QUIT), link=False) as (_, into):
                into.objects = ["Hero"]
            kept = into.objects[0]
            action = kept.animation_data.action.name if kept.animation_data and kept.animation_data.action else None
            state["measured"]["quit_file_action"] = action
            checks["the_quit_file_keeps_the_persons_action"] = action is not None and action.startswith("HeroIdle")
            state["phase"] = "complete"
            finish()
            return None
    except Exception as error:
        finish(error)
        return None
    return .2


bpy.app.timers.register(tick, first_interval=.5, persistent=True)   # It opens files: a load drops other timers.
