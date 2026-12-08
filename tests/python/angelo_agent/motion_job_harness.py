# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The MOTION job's rig stage and apply, run as the job runs them (a work scene, a copy of the rig, time slices) but
without the model: the clip is given. For background suites (test_blender_motion_control_rig)."""

import bpy


class _Runner:
    """What ``job_motion_apply.motion_apply_steps`` reads from a ``MotionRunner``."""


def generate_rigify(kind="human"):
    """A generated Rigify rig from one of Blender's bundled metarigs: (rig, metarig)."""
    import addon_utils
    module = next((m.__name__ for m in addon_utils.modules() if m.__name__.split(".")[-1] == "rigify"), None)
    if module is None:
        raise RuntimeError("Rigify is not bundled in this build")
    addon_utils.enable(module, default_set=True, persistent=False)   # Its rig types register only this way.
    before = set(bpy.data.objects)
    if kind == "basic":
        bpy.ops.object.armature_basic_human_metarig_add()
    else:
        bpy.ops.object.armature_human_metarig_add()
    meta = bpy.context.active_object
    bpy.ops.pose.rigify_generate()
    rig = next(o for o in bpy.data.objects if o.type == 'ARMATURE' and o not in before and o is not meta)
    meta.hide_set(True)
    return rig, meta


def stretched(meta, legs=1.2):
    """A new rig generated from the metarig with longer legs (everything below the hips ``legs`` times as tall, the
    rest lifted with it). (Re-generate into the same rig object fails in Blender 5.3's Rigify even without Angelo:
    ``__duplicate_rig`` iterates edit bones that are gone; so a fresh rig stands in.)"""
    meta.hide_set(False)
    for obj in bpy.data.objects:
        obj.select_set(False)
    meta.select_set(True)
    bpy.context.view_layer.objects.active = meta
    bpy.ops.object.mode_set(mode='EDIT')
    hips = min(b.head.z for b in meta.data.edit_bones if b.parent is None)

    def lift(z):
        return z * legs if z < hips else z + hips * (legs - 1.0)
    # Every height read before any is written: a connected child's head is its parent's tail, so lifting bone by
    # bone would lift a shared joint twice (and bend the spine down at the neck).
    rest = {bone.name: (bone.head.z, bone.tail.z) for bone in meta.data.edit_bones}
    for bone in meta.data.edit_bones:
        head, tail = rest[bone.name]
        bone.head.z, bone.tail.z = lift(head), lift(tail)
    bpy.ops.object.mode_set(mode='OBJECT')
    meta.data.rigify_target_rig = None
    before = set(bpy.data.objects)
    bpy.ops.pose.rigify_generate()
    meta.hide_set(True)
    return next(o for o in bpy.data.objects if o.type == 'ARMATURE' and o not in before)


def rig_stage(target, root="KEEP"):
    """The job's rig stage on a copy in a new work scene: (runner-like object, plan or None); raises the refusal."""
    from angelo_agent import job_motion, motion_workspace
    from angelo_agent.motion_steps import Slices
    r = _Runner()
    r.target, r.scene, r.name = target, bpy.context.scene, target.name
    r.request = {"segments": [{"text": "a person walks", "seconds": 3.5}], "root_motion": root, "seed": 1}
    r.path_object, r.reach_objects, r.start_frame = None, [], bpy.context.scene.frame_current
    r.work = motion_workspace.Workspace(r.scene)
    from angelo_agent import motion_revision
    r._copy_values = lambda: motion_workspace.rest_values(target)
    r._basis = lambda: job_motion.MotionRunner._basis(r)
    r._hand_over = lambda ready: job_motion.MotionRunner._hand_over(r, ready)
    r.copy_values, r.basis, r.ready = r._copy_values(), r._basis(), None
    r.pose_basis = motion_revision.pose_values(target)
    with r.work.override():
        r.copy = r.work.copy_rig(target, r.copy_values)
    slices = Slices(job_motion.MotionRunner._rig_steps(r), context=r.work.override).run_here()
    r.rig_stats = slices.stats()
    if slices.error is not None:
        r.work.close()
        raise slices.error
    r.plan = slices.result
    return r


def apply(r, clip, fail_at=None):
    """The job's apply in time slices with ``clip`` (``motion_clip.read`` given it), then its hand-over onto the rig
    as the job's finish does it (``job_motion_apply.hand_over_ready``); the work scene closed after. ``fail_at``:
    (module, attribute) made to raise, to prove the rollback. Returns (receipt or None, the ApplyFailed or None, the
    slices' stats)."""
    from angelo_agent import job_motion_apply, motion_clip, motion_job_safety
    from angelo_agent.motion_steps import Slices
    read = motion_clip.read
    motion_clip.read = lambda path: clip
    saved = None
    if fail_at is not None:
        module, name = fail_at
        saved = getattr(module, name)

        def boom(*args, **kwargs):
            raise RuntimeError("injected failure")
        setattr(module, name, boom)
    error = None
    try:
        slices = Slices(job_motion_apply.motion_apply_steps(r, {"clip": "given"}), context=r.work.override).run_here()
        r.apply_slices, error = slices, slices.error
        if error is None:
            try:
                job_motion_apply.hand_over_ready(r, lambda: {'FINISHED'})   # Background: no window to undo in.
            except motion_job_safety.ApplyFailed as failure:   # As the job's finish reports it.
                error = failure
            except Exception as failure:   # noqa: BLE001 - refused before anything changed.
                error = motion_job_safety.ApplyFailed(failure, r.rollback.undo() if r.rollback else [])
    finally:
        motion_clip.read = read
        if saved is not None:
            setattr(fail_at[0], fail_at[1], saved)
        if r.work is not None:   # The hand-over closes it itself.
            r.work.close()
    return (slices.result if error is None else None), error, slices.stats()
