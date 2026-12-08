# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Checks of a control-rig motion that the job's own measure can't vouch for, for test_blender_motion_control_rig
(2.2.0 v6 review M1, M2, S2):

* ``world_check``: every key the action the person's rig now plays publishes (its exact key times, ``key_times``:
  none rounded or filtered away), each controlled role measured against the planted pose from world matrices,
  independently of ``motion_control_bake.frame_errors``: its head distance in world metres, its full turn (its
  direction only where the job compares by direction, its twist coming from another control), and each IK limb's
  plane, the turn of its middle joint about its root-to-end line: a scale, unit, twist or plane mistake shared by the
  job's measure shows here.
* ``time_dependent``: the rig's head bone copying a hand control's rotation only at frame 2 (a Copy Rotation inside
  the rig whose influence a driver on the frame sets, by Blender's simple expression evaluator), invisible at the frame
  the job works at: the playback at every keyed frame must refuse it, and the rig must be left as it was.
"""

import math

import bpy


def key_times(rig):
    """Every key time (exact, as stored) of the rig's action, sorted."""
    from angelo_agent import anim_channels
    bag = anim_channels.channelbag(rig)
    return sorted({k.co.x for c in (bag.fcurves if bag is not None else ()) for k in c.keyframe_points})


def keyed_frames(rig):
    """The whole frames the rig's action keys, when every key time is a whole frame; else raises (a key between frames
    would be one the job never measured)."""
    times = key_times(rig)
    off = [t for t in times if abs(t - round(t)) > 1e-4]
    assert not off, "keys between frames: %s" % off[:5]
    return [int(round(t)) for t in times]


def shortest_deg(a, b):
    """The turn between two orientations the short way round (a quaternion and its negative are one turn), degrees."""
    return math.degrees(2.0 * math.acos(min(1.0, abs(a.normalized().dot(b.normalized())))))


def _rotation(matrix):
    m = matrix.to_3x3()
    return m.normalized().to_quaternion()


def _plane_deg(world, got, want, chain, roles, straight):
    """An IK limb's middle joint turned about its root-to-end line, measured in the world (degrees); 0 for a limb
    whose middle joint lies within ``straight`` (metres, world) of that line, where there is no plane to compare (a
    hair's offset turns any number of degrees)."""
    upper, lower, end = (roles[r] for r in chain)
    root, tip = world @ got[upper].translation, world @ got[end].translation
    axis = tip - root
    if axis.length < 1e-9:
        return 0.0
    axis.normalize()
    off = []
    for pose in (got, want):
        v = (world @ pose[lower].translation) - root
        off.append(v - axis * v.dot(axis))
    if min(v.length for v in off) < straight:   # Straight: no plane.
        return 0.0
    return math.degrees(off[0].angle(off[1], 0.0))


def world_check(rig, plan, desired):
    """{"frames", "worst_m", "worst_deg", "worst_plane_deg"} over every key the rig's action publishes."""
    scene = bpy.context.scene
    unit = scene.unit_settings.scale_length or 1.0
    current = scene.frame_current
    left = {pb.name: pb.matrix_basis.copy() for pb in rig.pose.bones}   # Playing writes the pose: put back after.
    worst_m = worst_deg = worst_plane = 0.0
    frames = keyed_frames(rig)
    missing = [f for f in frames if f not in desired]
    for frame in frames:
        if frame in missing:
            continue
        scene.frame_set(frame)
        world = rig.matrix_world.copy()   # This frame's: an animated object transform counts.
        bones = rig.evaluated_get(bpy.context.evaluated_depsgraph_get()).pose.bones
        got = {pb.name: pb.matrix.copy() for pb in bones}
        want = desired[frame]
        for role in plan.handles:
            name = plan.roles[role]
            worst_m = max(worst_m, ((world @ got[name].translation) - (world @ want[name].translation)).length * unit)
            if role in plan.swing_only:   # Its twist from another control: compared by direction, as the job does.
                along = [(world.to_3x3() @ m.to_3x3().col[1]).normalized() for m in (got[name], want[name])]
                worst_deg = max(worst_deg, math.degrees(along[0].angle(along[1], 0.0)))
            else:
                turn = [_rotation(world @ m) for m in (got[name], want[name])]
                worst_deg = max(worst_deg, shortest_deg(turn[0], turn[1]))
        straight = 0.01 * plan.height * max(abs(v) for v in world.to_scale())   # 1% of the height, in the world.
        for chain in plan.chains:
            worst_plane = max(worst_plane, _plane_deg(world, got, want, chain, plan.roles, straight))
    scene.frame_set(current)
    for pb in rig.pose.bones:
        pb.matrix_basis = left[pb.name]
    return {"frames": len(frames), "missing": missing, "worst_m": worst_m, "worst_deg": worst_deg,
            "worst_plane_deg": worst_plane}


def job_measure(rig, caught):
    """The job's own measure (``frame_errors``) at every frame the job measured (``caught``: what
    ``transfer.matches_steps`` was given), on the rig playing its new action; the pose put back after."""
    from angelo_agent.motion_control_bake import MATCH_M, frame_errors, within
    from angelo_agent.motion_control_rig import MATCH_SHARE
    plan, desired, scene = caught["plan"], caught["desired"], bpy.context.scene
    worst = [0.0, 0.0, 0.0]
    current, left = scene.frame_current, {pb.name: pb.matrix_basis.copy() for pb in rig.pose.bones}
    for frame in caught["frames"]:
        scene.frame_set(frame)
        measured = frame_errors(plan, rig.evaluated_get(bpy.context.evaluated_depsgraph_get()), desired[frame], frame)
        worst = [max(w, m) for w, m in zip(worst, measured)]
    scene.frame_set(current)
    for pb in rig.pose.bones:
        pb.matrix_basis = left[pb.name]
    return {"turn_deg": round(worst[0], 3), "point_share": round(worst[1], 5), "point_m": round(worst[2], 5),
            "limit_share": MATCH_SHARE, "limit_m": MATCH_M, "within": within(*worst),
            "frames": len(caught["frames"])}


def time_dependent(rig, head_bone, other_control, run):
    """``run()`` (the job on ``rig``: (receipt, error)) with ``head_bone`` copying ``other_control``'s rotation at
    frame 2 only (a Copy Rotation inside the rig, its influence a driver on the frame). Returns (receipt, error, the
    rig's action before and after) and takes the constraint away again."""
    pb = rig.pose.bones[head_bone]
    constraint = pb.constraints.new('COPY_ROTATION')
    constraint.target, constraint.subtarget = rig, other_control
    curve = constraint.driver_add("influence")
    curve.driver.type = 'SCRIPTED'
    curve.driver.expression = "1 if frame == 2 else 0"   # Simple expression: no Python, no auto-run needed.
    before = rig.animation_data.action.name if rig.animation_data and rig.animation_data.action else None
    try:
        receipt, error = run()
    finally:
        constraint.driver_remove("influence")
        pb.constraints.remove(constraint)
    after = rig.animation_data.action.name if rig.animation_data and rig.animation_data.action else None
    return receipt, error, before, after


def abandoned(harness, rig, clip, ticks=3):
    """A job abandoned part-way through putting the motion on ``rig``, as a file load abandons it at load_pre (the
    read may then fail and keep the file: 2.2.0 v6 review M3): the apply's slices on their timer, a few ticks run as
    the timer would, then ``MotionRunner.abandon``. Returns what must hold: the timer gone, no work scene left, the
    rig's action as before."""
    from angelo_agent import job_motion, job_motion_apply, motion_clip, motion_workspace
    from angelo_agent.motion_steps import Slices
    before = rig.animation_data.action.name if rig.animation_data and rig.animation_data.action else None
    runner = harness.rig_stage(rig)
    runner.staging = None   # What the job manager's Runner.abandon reads.
    read = motion_clip.read
    motion_clip.read = lambda path: clip
    try:
        slices = Slices(job_motion_apply.motion_apply_steps(runner, {"clip": "given"}), context=runner.work.override)
        runner.apply_slices, runner.stage = slices, "apply"
        slices.start()
        for _ in range(ticks):
            if slices.guarded_tick() is None:
                break
        job_motion.MotionRunner.abandon(runner)
    finally:
        motion_clip.read = read
    after = rig.animation_data.action.name if rig.animation_data and rig.animation_data.action else None
    return {"timer_left": bpy.app.timers.is_registered(slices.guarded_tick), "done": slices.done,
            "work_scenes_left": [s.name for s in bpy.data.scenes if s.get(motion_workspace.MARK)],
            "action": [before, after]}


def cancelled_keeping_theirs(harness, rig, clip, ticks=3):
    """A time-sliced apply Cancelled part-way, after the person keyed an unrelated shape key meanwhile (an action
    its Key holds, no object), through the job's own finish (``job_motion_apply.finish_apply``, stopped): the
    person's action and its owner survive, the job's are gone (2.2.0 audit #294 P1, v6 review r4 MUST 3)."""
    from angelo_agent import job_motion_apply, motion_clip, motion_workspace
    from angelo_agent.motion_steps import Slices
    before = rig.animation_data.action.name if rig.animation_data and rig.animation_data.action else None
    runner = harness.rig_stage(rig)
    runner.base, runner.stage = None, "apply"
    read = motion_clip.read
    motion_clip.read = lambda path: clip
    try:
        slices = Slices(job_motion_apply.motion_apply_steps(runner, {"clip": "given"}), context=runner.work.override)
        runner.apply_slices = slices
        slices.start()
        for _ in range(ticks):
            if slices.guarded_tick() is None:
                break
        mesh = bpy.data.meshes.new("PersonsProp")
        prop = bpy.data.objects.new("PersonsProp", mesh)
        bpy.context.scene.collection.objects.link(prop)
        prop.shape_key_add(name="Basis")
        block = prop.shape_key_add(name="Squash")
        block.keyframe_insert("value", frame=1)
        theirs = prop.data.shape_keys.animation_data.action
        name = theirs.name
        slices.cancel()   # As MotionRunner.stop does.
        runner.cancelled_in = "apply_slices"
        outcome = job_motion_apply.finish_apply(runner, True)
    finally:
        motion_clip.read = read
        if runner.work is not None:
            runner.work.close()
    kept = bpy.data.actions.get(name)
    owner = bpy.data.objects["PersonsProp"].data.shape_keys
    after = rig.animation_data.action.name if rig.animation_data and rig.animation_data.action else None
    jobs = [a.name for a in bpy.data.actions if a.get(motion_workspace.MARK)]
    result = {"status": outcome[0] if outcome else None, "theirs_kept": kept is not None,
              "owner_keeps_it": bool(owner and owner.animation_data and owner.animation_data.action == kept),
              "action": [before, after], "job_actions_left": jobs,
              "scene_changed": (outcome[2] or {}).get("scene_changed") if outcome else None}
    bpy.data.objects.remove(bpy.data.objects["PersonsProp"])
    return result


def closed_at_quit(harness, rig, clip):
    """Slices running when Angelo quits (timer_jobs.close_all, as at exit_pre): closed, and read as closed, never as
    finished."""
    from angelo_agent import job_motion_apply, motion_clip, timer_jobs
    from angelo_agent.motion_steps import Slices
    runner = harness.rig_stage(rig)
    read = motion_clip.read
    motion_clip.read = lambda path: clip
    try:
        slices = Slices(job_motion_apply.motion_apply_steps(runner, {"clip": "given"}), context=runner.work.override)
        slices.start()
        slices.guarded_tick()
        timer_jobs.close_all(leaving=False)   # The file stays (as unregister): its cleanups may tidy it.
        next_interval = slices.guarded_tick()
    finally:
        motion_clip.read = read
        if bpy.app.timers.is_registered(slices.guarded_tick):
            bpy.app.timers.unregister(slices.guarded_tick)
        if runner.work is not None:
            runner.work.close()
    return {"stopped": next_interval is None and slices.done and slices.error is not None and slices.result is None}
