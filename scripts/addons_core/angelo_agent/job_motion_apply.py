# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Putting a generated motion on the character, as steps (motion_steps) the MOTION job runs in time slices on a
timer, so Angelo keeps redrawing and taking input while a long motion goes on (doc/angelo/ai_motion.rst, "The job";
the maintainer's target: no single main-thread gap over about 100 ms).

``motion_apply_steps(runner, answer)`` yields progress (0 to 1) and returns the job's receipt; any failure is raised as
``motion_job_safety.ApplyFailed`` with the job's new actions removed. Closed early (Cancel), its ``finally`` blocks
remove the temporary source and the caller removes the rest with ``runner.rollback``.

Nothing here changes the person's rig: the motion is made, keyed and measured on the work copy, and left in
``runner.ready``. The job's finish puts it on the rig (``hand_over_ready``) in the same main-thread step as its Undo
step, so nothing (a file load, a quit, a Restore) can come between them, and an abandoned job never touches the rig
nor overwrites an action the person chose meanwhile (2.2.0 v6 review r3 M3).
"""

import bpy

from . import job_motion_spec as spec
from . import motion_job_safety as safety
from . import timer_jobs


def motion_apply_steps(runner, answer):
    from . import motion_clip
    runner.rollback = None
    try:
        clip = motion_clip.read(answer["clip"])
        settled = motion_clip.settle_on_floor(clip)   # Its standing level on the floor (no hovering)...
        lifted = motion_clip.keep_on_floor(clip)      # ...and a foot it dipped into the floor, lifted out.
        runner.rollback = safety.Rollback(runner.target, pose=False, assign=False, owned=runner.work.removable_actions)
        runner.ready = None
        yield 0.0
        yield from refresh_copy(runner)
        receipt = yield from _clip_steps(runner, clip, settled, lifted)
        return receipt
    except Exception as error:   # noqa: BLE001 - every change undone before the failure is reported.
        raise safety.ApplyFailed(error, runner.rollback.undo() if runner.rollback is not None else []) from error


def stale(runner):
    """Whether what the motion was made from changed since the copy was made (``runner._basis``: the rig's record,
    ``motion_revision.rig_print``, and what of its action the job reads). Each scan's main-thread time is kept for the
    receipt (``revision_s``: r5 SHOULD, a long baked action is read whole)."""
    return measured_basis(runner) != runner.basis


def measured_basis(runner):
    import time
    start = time.perf_counter()
    try:
        return runner._basis()
    finally:
        took = time.perf_counter() - start
        runner.revision_s = max(getattr(runner, "revision_s", 0.0), took)


def runner_frames(runner):
    """Scene frame bounds ``(start, end)`` the runner's motion request covers, or None when unavailable."""
    import math
    req = getattr(runner, "request", None) or {}
    between = req.get("between")
    if between and len(between) == 2:
        return (between[0], between[1])
    segments = req.get("segments")
    scene = getattr(runner, "scene", None)
    if not segments or scene is None:
        return None
    start = getattr(runner, "start_frame", scene.frame_current)
    work = getattr(runner, "work", None)
    fps = work.fps if work is not None else (scene.render.fps / scene.render.fps_base)
    total = sum(max(2, int(round(s["seconds"] * 30.0))) for s in segments)
    return (start, start + int(math.ceil((total - 1) * fps / 30.0)))


def refresh_copy(runner):
    """The copy made again (and the rig worked out again) when the person changed the rig or its action while the
    model ran, so the motion is made for the rig as it is now (steps). A job whose model worked from the rig's own
    poses (``runner.pinned``: an in-between) is refused instead: its result belongs to the action it read. What a copy
    can't be made again for (the frame rate, Time Stretching, Rest Position: ``motion_conditions``) is refused."""
    from . import motion_conditions
    motion_conditions.hold(runner)
    if not stale(runner):
        return
    if getattr(runner, "pinned", False):
        raise ValueError("the character's action changed while the model worked from it; nothing changed: run it "
                         "again")
    from . import motion_revision
    work, old = runner.work, runner.copy
    runner.copy_values, runner.basis = runner._copy_values(), measured_basis(runner)
    runner.pose_basis = motion_revision.pose_values(runner.target)
    runner.copy = work.copy_rig(runner.target, runner.copy_values)
    work.made.remove(old)
    work.made.remove(old.data)
    data = old.data
    bpy.data.objects.remove(old)
    bpy.data.armatures.remove(data)
    runner.rig_slices = None
    driven = []
    from . import motion_control_rig as control
    driven, _ = yield from control.keys_not_shown_steps(runner.copy)
    try:
        runner.plan = (yield from control.probe_steps(runner.copy, driven)) if driven else None
    except control.Unsupported as error:   # Its translated words, POLE_ON's remedy too (hardening r1 SHOULD).
        from .job_motion import control_refusal
        raise control_refusal(runner.target, error) from None
    if runner.plan is not None:
        from .job_motion import refuse_scaling
        replacing = getattr(runner, "replaces_action", not getattr(runner, "pinned", False))
        refuse_scaling(runner.target, runner.plan, replacing=replacing, frames=runner_frames(runner),
                       scene=runner.scene)


def undo_blocked():
    """Why the job's Undo step couldn't record the hand-over now, or None. An object in Edit Mode (or a sculpt or
    paint mode) has its own undo system: a step pushed then records that object's edit data, not the action's swap
    (2.2.0 ai-motion v6 review r5 MUST 1), so the hand-over waits until it is left. Undo turned off: never."""
    edit = bpy.context.preferences.edit
    if not edit.use_global_undo or edit.undo_steps < 1:
        return "Undo is off (Preferences > System > Undo Steps)"
    return mode_blocked()


def hand_over_waits(slices):
    """Whether a made motion waits for its hand-over: only a result that passed every check, with Undo on, while an
    object's mode keeps its Undo step from recording the swap. A failed check or Undo turned off ends it at once (r7
    SHOULD)."""
    edit = bpy.context.preferences.edit
    return slices.error is None and edit.use_global_undo and edit.undo_steps >= 1 and mode_blocked() is not None


def mode_blocked():
    """The object whose mode (Edit, Sculpt, Paint) keeps the hand-over waiting, as text, or None: the only reason a
    made motion waits; Undo turned off refuses at once (``_check_ready``), never holding the queue (r6 SHOULD)."""
    for obj in bpy.data.objects:
        if obj.mode not in ('OBJECT', 'POSE'):
            return "%s is in %s mode" % (obj.name, obj.mode.replace("_", " ").title())
    return None


def _check_ready(runner):
    """ValueError naming what no longer holds for the finished motion, else None (``hand_over_ready``)."""
    from . import motion_conditions
    motion_conditions.hold(runner)   # The frame rate, Time Stretching, Rest Position as the job started.
    from . import motion_revision, motion_world
    if runner.ready is None:
        raise ValueError("there is no finished motion to put on the character")
    if stale(runner):
        raise ValueError("the character or its action changed while the motion was being made; nothing changed on "
                         "it: run it again")
    slot_arg = runner.ready["slot"] if "slot" in runner.ready else motion_revision._UNSET
    moved = motion_revision.unkeyed_changed(runner.pose_basis, runner.target, runner.ready["action"], slot_arg)
    if moved:
        raise ValueError("controls the motion doesn't key were moved meanwhile (%s); nothing changed on the character: "
                         "run it again" % ", ".join(moved[:4]))
    plan = runner.plan
    if plan is not None and getattr(plan, "world", None) is not None:   # Its size as the match was measured at.
        replacing = runner.ready["replacing"]
        now = motion_world.of(runner.target, runner.ready["frames"], runner.scene, replacing=replacing,
                              bones=motion_world.plan_bones(runner.target, plan, replacing=replacing))
        if now != plan.world:
            raise ValueError("the character's size or placement changed meanwhile; nothing changed on it: run it again")
    blocked = undo_blocked()
    if blocked:
        raise ValueError("%s: a motion goes on a character only with its own Undo step" % blocked)


class _Live:
    """The rig's animation assignment just before the hand-over (whether it had animation data, its action and slot,
    the fake users the hand-over sets): put back exactly if any part of the hand-over or its Undo step fails, so the
    hand-over is all or nothing (2.2.0 ai-motion v6 review r4 MUST 1, r5)."""

    def __init__(self, target, made):
        ad = target.animation_data
        self.target, self.made, self.had = target, made, ad is not None
        self.action = ad.action if ad is not None else None
        self.slot = ad.action_slot if ad is not None else None
        self.fake = {a: a.use_fake_user for a in (self.action, made) if a is not None}

    def restore(self):
        """Put it back; returns what couldn't be (empty when all was)."""
        failed = []
        try:
            if not self.had:
                self.target.animation_data_clear()
            else:
                ad = self.target.animation_data_create()
                ad.action = self.action
                if ad.action_slot != self.slot:   # Assigning an action can pick a slot: the one it had, or none.
                    ad.action_slot = self.slot
        except (ReferenceError, RuntimeError, TypeError, AttributeError) as error:
            failed.append("action: %s" % error)
        from .motion_job_safety import set_fake
        for action, fake in self.fake.items():
            try:
                set_fake(action, fake)   # Never on linked data.
            except ReferenceError as error:
                failed.append("fake user: %s" % error)
        try:
            if self.made.users == 0:   # Its work scene is gone already: nothing else holds it.
                bpy.data.actions.remove(self.made)
        except ReferenceError:
            pass
        return failed


def hand_over_ready(runner, push_undo):
    """The finished motion (``runner.ready``) onto the person's rig, in the job's finish, with ``push_undo`` (the
    job's Undo step) in the same main-thread step: refused (ValueError, nothing changed) when anything the motion was
    made and measured for no longer holds (``_check_ready``: the rig's record, the channels it doesn't key, its size
    in the world, an Undo step that can record it). The work scene and everything the job staged are removed before
    the Undo step, so neither Redo nor a session file written at quit holds them (r5 MUST 10). All or nothing
    (``_Live``): if the assignment or the Undo step fails, the assignment is put back (``ApplyFailed`` names what
    couldn't be)."""
    _check_ready(runner)
    ready = runner.ready
    live = _Live(runner.target, ready["action"])
    shot = getattr(runner, "shot", None)
    try:
        runner.work.release(ready["action"])   # The person's now: no rollback or sweep may remove it.
        runner._hand_over(ready)
        runner.work.close()
        runner.work = None
        if shot is not None:
            runner.apply_slices.result["shot"] = shot.publish(runner.scene, runner.target)
        if 'FINISHED' not in push_undo():
            raise RuntimeError("the Undo step wasn't pushed")
    except BaseException as error:
        if runner.work is not None:   # Not handed over: the job's again, removed when its work scene closes (r6 M5).
            runner.work.own_again(ready["action"])
        unrestored = shot.rollback() if shot is not None else []
        raise safety.ApplyFailed(error, unrestored + live.restore()) from error
    runner.ready = None


def finish_apply(runner, stopped):
    """A job's finish once it reached its apply: (status, reason, receipt), or None before then. Stopped (``stopped``,
    or its slices cancelled) at any point before the hand-over, even once the motion is made, nothing goes on the
    character (2.2.0 ai-motion v6 review r4 MUST 2); else the hand-over and its Undo step (``hand_over_ready``)."""
    import time
    from .job_runners import CANCELLED_NOTHING
    if getattr(runner, "cancelled_in", "") == "apply_slices" or (stopped and getattr(runner, "stage", "") == "apply"):
        # Stopped while going on the character, or once made but before the hand-over: nothing goes on it.
        unrestored = runner.rollback.undo() if getattr(runner, "rollback", None) is not None else []
        receipt = {"note": CANCELLED_NOTHING}
        if unrestored:
            receipt.update(partial_changes_possible=True, unrestored=[safety.path_free(u, runner.base)
                                                                      for u in unrestored])
        else:
            receipt["scene_changed"] = False
        return "cancelled", "", receipt
    if getattr(runner, "stage", "") == "apply":
        slices = runner.apply_slices
        if slices.error is not None:
            error = slices.error
            return runner._apply_failed(error if isinstance(error, safety.ApplyFailed) else
                                        safety.ApplyFailed(error, []))

        def push_undo():   # A timer's change pushes no undo step: the job's own, with the hand-over.
            with bpy.context.temp_override(window=runner.window):
                return bpy.ops.ed.undo_push(message=runner.UNDO_STEP)
        try:   # Onto the person's rig here, in the step that pushes the Undo step: nothing comes between them.
            hand_over_ready(runner, push_undo)
        except safety.ApplyFailed as error:   # The hand-over began: its assignment was put back (or says what wasn't).
            return runner._apply_failed(error)
        except Exception as error:   # noqa: BLE001 - refused before anything changed; the job's actions go.
            return runner._apply_failed(safety.ApplyFailed(error, runner.rollback.undo() if runner.rollback else []))
        receipt = slices.result
        receipt["timing"] = dict(runner.applying.get("timing") or {},
                                 apply_s=round(time.monotonic() - runner.applied_from, 3), **slices.stats(),
                                 revision_s=round(getattr(runner, "revision_s", 0.0), 4))   # The longest scan.
        return "done", "", receipt
    return None


def hand_over(target, action, slot):
    """A new motion's action onto the person's rig: one assignment (its slot named for the rig); the action it
    replaces is kept (``motion_job_safety.keep``) and named in the receipt's notes. Returns that note, or None."""
    ad = target.animation_data_create()
    previous = ad.action
    ad.action = action
    ad.action_slot = slot
    try:
        slot.name_display = target.name
    except (AttributeError, TypeError, RuntimeError):
        pass
    if previous is None:
        return None
    from .motion_job_safety import keep
    return keep(previous, action)   # Kept: the person can switch back to it (linked data never written).


def _clip_steps(runner, clip, settled, lifted):
    from . import motion_checks, motion_clip, motion_plant, motion_workspace, motion_world
    from .game_rig import role_map
    from .motion_steps import scaled
    scene, target, copy = runner.work.scene, runner.target, runner.copy
    collection = runner.work.own(bpy.data.collections.new("Angelo motion source"))
    scene.collection.children.link(collection)
    source, source_roles = None, {}
    start = runner.start_frame
    end = motion_clip.end_frame(clip, scene, start)
    frames = list(range(start, end + 1))
    if runner.plan is not None:   # Its match held in the world at each key, as the rig will play the new action.
        runner.plan.world = motion_world.of(target, frames, runner.scene, replacing=True,
                                            bones=motion_world.plan_bones(target, runner.plan, replacing=True))
    # Every channel the previous action keyed and this one doesn't: a constant at the rig's rest, so the copy (which
    # started there) and the rig play the same; on a control rig keyed before its playback is measured.
    rest = (runner.copy_values, start)   # The rest values the copy was made with (``_copy_values``).
    try:
        source = yield from scaled(motion_clip.build_source_steps(clip, "MotionSource", collection, scene,
                                                                  start_frame=start), 0.0, 0.15, clip.frames + 8)
        yield
        if clip.contacts is not None:   # Which clip joint plays each foot role, to read its contact column.
            source_roles = role_map(source)[0]
            yield
        # Each frame is visited by retargeting, the planted legs' bake or a control rig's transfer and its check.
        result = yield from scaled(motion_plant.retarget_planted_steps(
            source, copy, runner.request["root_motion"], plant=clip.contacts is not None,
            plan=runner.plan, control=runner.plan is not None, rest=rest), 0.15, 0.85, 4 * len(frames))
    finally:   # The source and anything else made in its collection, even when stopped while it was built.
        if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
            from .motion_workspace import remove_collection
            remove_collection(collection)
    action = result["action"]
    action.name = _action_name(target, runner.request["segments"])
    rested = result.pop("rested") if "rested" in result else motion_workspace.key_constant(copy, *rest)
    roles, _, _ = role_map(copy)
    desired = result.pop("desired", None)
    knee_tracks = []
    if desired is not None:   # A control rig, measured to follow these on every frame (motion_control_bake).
        hips, feet = yield from _from_desired_steps(copy, roles, desired, frames)
    else:
        hips, feet = yield from scaled(motion_checks.sample_steps(copy, roles, frames, knee_tracks=knee_tracks), 0.85, 1.0, len(frames))
    floor, height = motion_checks.rest_floor_and_height(copy)
    contacts = {}
    from .motion_workspace import scene_fps
    fps = scene_fps(scene)   # The job's own rate in its work scene (r10 MUST 3).
    if clip.contacts is not None:
        for role, column in motion_checks.contact_columns(source_roles, clip.contact_joints, feet).items():
            contacts[role] = motion_checks.contacts_on_frames(clip.contacts[:, column], clip.fps, fps, len(frames))
    clearance = motion_checks.rest_clearance(copy, roles, floor)
    world_path = _curve_points(runner.path_object) if runner.path_object is not None else None
    checks = motion_checks.measure(feet, contacts, hips, height, floor, fps, path=world_path, clearance=clearance,
                                   knee_tracks=knee_tracks or None)
    checks["ground"].update(settled=round(settled, 4), lifted=round(lifted, 4))
    if runner.reach_objects:   # Each place, where its segment ends (model frames to scene frames).
        ends = spec.segment_frames(runner.request["segments"], clip.fps)
        at = [int(round(ends[entry["segment"]] * fps / clip.fps)) for entry in runner.request["reach"]]
        points = [tuple(obj.matrix_world.translation)[:2] for obj in runner.reach_objects]
        checks["reach"] = motion_checks.reached(hips, at, points, height)
    if not motion_checks.finite(checks):
        raise ValueError("the result's measurements aren't finite numbers; the rig may be broken")
    notes = list(result.get("notes") or [])
    if getattr(runner, "retried", False):
        notes.append("the text encoder ran out of graphics memory; made with it on the processor instead")
    if rested:
        notes.append("%d channels the previous action keyed held at the rig's rest" % rested)
    runner.ready = {"action": action, "slot": copy.animation_data.action_slot, "frames": frames, "replacing": True}
    engine = getattr(runner, "active_engine", "kimodo")
    backend = getattr(runner, "encoder_on", "cpu") or "cpu"
    model_label = getattr(runner, "model_label", None) or (
        "Kimodo-GGML (%s)" % backend.upper() if engine == "kimodo_ggml" else "Kimodo-SOMA-RP-v1.2")
    receipt = spec.receipt(action.name, len(frames), round(len(frames) / fps, 2), checks, {},
                           runner.request["seed"], model_label, notes)
    receipt["engine"] = engine
    receipt["backend"] = backend
    if result.get("match"):
        receipt["match"] = result["match"]
    return receipt


def _from_desired_steps(rig, roles, desired, frames, per_step=120):
    """(hips [T, 3], {foot/toe role: [T, 3]}) world positions from the planted pose the control rig was measured to
    follow on every frame (no evaluation); steps of ``per_step`` frames."""
    import numpy as np
    world = rig.matrix_world
    names = {role: roles[role] for role in ("LeftFoot", "RightFoot", "LeftToes", "RightToes") if role in roles}
    low, high = min(desired), max(desired)
    hips, feet = [], {role: [] for role in names}
    for count, f in enumerate(frames, 1):
        pose = desired[min(max(f, low), high)]   # Past the keys the action holds its last pose.
        hips.append(tuple(world @ pose[roles["Hips"]].translation))
        for role, bone in names.items():
            feet[role].append(tuple(world @ pose[bone].translation))
        if count % per_step == 0:
            yield
    return np.array(hips), {role: np.array(points) for role, points in feet.items()}


def _action_name(target, segments):
    words = " ".join(segments[0]["text"].split()[:4])
    return ("%s motion: %s" % (target.name, words))[:63]


def _curve_points(obj, samples_per_segment=12):
    """A curve object's path as world (x, y) points, evaluated (modifiers and bevels don't change a path)."""
    from mathutils import Vector
    points = []
    world = obj.matrix_world
    for spline in obj.data.splines:
        if spline.type == 'BEZIER':
            pts = list(spline.bezier_points)
            from mathutils.geometry import interpolate_bezier
            for a, b in zip(pts, pts[1:] + ([pts[0]] if spline.use_cyclic_u else [])):
                for p in interpolate_bezier(a.co, a.handle_right, b.handle_left, b.co, samples_per_segment)[:-1]:
                    points.append((world @ p).to_2d())
            if pts:
                points.append((world @ pts[-1].co).to_2d())
        else:
            for p in spline.points:
                points.append((world @ Vector(p.co[:3])).to_2d())
        break   # The first spline is the path.
    return [tuple(p) for p in points]
