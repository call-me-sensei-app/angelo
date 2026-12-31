# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generated motion onto the person's rig with its feet planted, leaving the rig as it was (doc/angelo/ai_motion.rst,
"The job"). Planting holds a foot in one place on the floor while the model says it touches it; retargeting does it
with IK (``retarget(plant_feet=True)``).

* A rig with Angelo IK on its legs plants through it (its own controls, made for animating it).
* A rig without: temporary IK controls plant the feet, the planted legs are baked into the legs' own FK keys frame by
  frame, then the controls, their constraints and every curve of theirs are removed. Nothing is added to the rig, and
  the person's other actions play as before (2.2.0 break-it M1: kept walks played with both feet pinned, because the
  switches stayed on in actions that never keyed them).
* A rig without feet, or a clip without contact labels: no planting.

* A control rig (its deforming bones follow controls of its own, as a generated Rigify rig's do): the motion goes on
  its controls (``motion_control_rig``, ``motion_control_transfer``), planted the same way on a temporary plain copy
  of its body bones, then measured on the rig; a control rig Angelo can't work out is refused before generating.
"""

import re

import bpy

from . import anim_channels, ik_controls, retarget, rig_pose_write
from . import timer_jobs
from .game_rig import role_map

_BONE = re.compile(r'^pose\.bones\["((?:[^"\\]|\\.)*)"\]')


def retarget_planted(source, target, root_motion, plant, *, surface=None, preserve_elevation=False, world_space=False):
    """``retarget.retarget``'s receipt, with the feet planted when ``plant`` and the rig has feet; the rig itself
    unchanged unless it already had Angelo IK on its legs."""
    from .motion_steps import drain
    return drain(retarget_planted_steps(source, target, root_motion, plant,
                                        surface=surface, preserve_elevation=preserve_elevation,
                                        world_space=world_space))


def retarget_planted_steps(source, target, root_motion, plant, plan=None, control=None, rest=None, seam=None,
                           underlay=None, surface=None, preserve_elevation=False, world_space=False):
    """``retarget_planted`` as steps (motion_steps). ``plan``: a control rig's probe, when the caller probed it;
    ``control``: whether the caller already found it a control rig (else worked out here); ``rest``: (values,
    frame), channels to key constant (``motion_workspace.key_constant``) on a control rig before its playback is
    measured, so the measure plays the action exactly as it lands (2.2.0 v6 review r3 M1); the count is
    ``result["rested"]``; ``seam``: on a control rig, a function given the planted poses ({frame: {bone: matrix}})
    that returns the poses to bake instead (an In-between's, met to the person's at its ends: motion_between_seam);
    ``underlay``: job-owned layered Action playing the person's take beneath the active bake layer."""
    from . import motion_control_rig
    if control is None:
        control = plan is not None or motion_control_rig.is_control_rig(target)
    if control:
        if plan is None:
            plan = yield from motion_control_rig.probe_steps(target)
        result = yield from _onto_controls(plan, source, root_motion, plant, rest, seam, underlay=underlay,
                                           surface=surface, preserve_elevation=preserve_elevation,
                                           world_space=world_space)
        return result
    roles = role_map(target)[0]
    feet = {roles[side + "Foot"] for side in ("Left", "Right") if side + "Foot" in roles}
    has_ik = bool(ik_controls.limbs(target))
    if not plant or not feet or has_ik:
        result = yield from retarget.retarget_steps(source, target, root_motion=root_motion,
                                                    limbs='IK' if has_ik else 'FK', plant_feet=bool(plant and feet),
                                                    surface=surface, preserve_elevation=preserve_elevation,
                                                    world_space=world_space)
        return result
    before = {b.name for b in target.data.bones}
    result = yield from retarget.retarget_steps(source, target, root_motion=root_motion, limbs='FK', plant_feet=True,
                                                surface=surface, preserve_elevation=preserve_elevation,
                                                world_space=world_space)
    legs = [limb for limb in ik_controls.limbs(target) if limb["end"] in feet]
    yield from _bake_legs(target, result["action"], legs)
    added = {b.name for b in target.data.bones} - before
    ik_controls._remove(target)
    _drop_curves(target, added)
    result["notes"] = [n for n in result["notes"] if "IK controls" not in n] + [
        "feet planted, baked into the legs' own keys (no IK left on the rig)"]
    return result


def _onto_controls(plan, source, root_motion, plant, rest=None, seam=None, underlay=None,
                   surface=None, preserve_elevation=False, world_space=False):
    """The motion on a control rig's controls, measured there: every body role's deforming bone, on every keyed frame,
    within the match (``motion_control_bake.within``) of the planted pose, else an error (the job rolls back).
    ``result["match"]``: what was measured (the receipt carries it)."""
    from . import motion_control_transfer as transfer
    from .motion_workspace import key_constant
    result = yield from transfer.retarget_onto_steps(plan, source, root_motion, plant, seam, underlay=underlay,
                                                     surface=surface, preserve_elevation=preserve_elevation,
                                                     world_space=world_space)
    desired = result["desired"]   # Kept for the job's checks: the rig was measured to match it on every frame.
    result["rested"] = key_constant(plan.rig, *rest) if rest else 0   # Before the playback: it plays them too.
    frames = result.pop("frames", None) or sorted(desired)
    ok, worst = yield from transfer.matches_steps(plan, desired, frames, result.pop("baked"))
    result["match"] = worst
    if not ok:
        raise RuntimeError("the control rig didn't follow its controls as probed (worst %.2f deg, %.4f of its "
                           "height, %.1f mm in the world)" % (worst["turn_deg"], worst["point_share"],
                                                              worst["point_m"] * 1000.0))
    if plan.twist_elsewhere:
        result["notes"].append("compared by direction: %s (their twist comes from another control of the rig)"
                               % ", ".join(sorted(plan.twist_elsewhere)))
    return result


def _bake_legs(target, action, legs):
    """Each planted leg's evaluated pose written into its upper, lower and foot bones' keys on every keyed frame
    (steps: one frame each)."""
    names = [n for limb in legs for n in (limb["upper"], limb["lower"], limb["end"])]
    first, last = (int(round(f)) for f in action.frame_range)
    scene, current, sub = bpy.context.scene, bpy.context.scene.frame_current, bpy.context.scene.frame_subframe
    keys = rig_pose_write.Keys(target)
    try:
        for frame in range(first, last + 1):
            scene.frame_set(frame)
            visual = {pb.name: pb.matrix.copy() for pb in target.pose.bones}
            desired = {n: visual[n] for n in names}
            for limb in legs:
                parent = target.data.bones[limb["upper"]].parent
                if parent is not None:
                    desired.setdefault(parent.name, visual[parent.name])
            rig_pose_write.write(target, desired, frame, keyed=names, keys=keys)
            yield
        yield from keys.flush_steps()
    finally:
        if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
            scene.frame_set(current, subframe=sub)


def _drop_curves(target, added):
    """Remove the new action's curves of the removed bones and of Angelo's IK constraints."""
    bag = anim_channels.channelbag(target)
    if bag is None:
        return
    for curve in list(bag.fcurves):
        match = _BONE.match(curve.data_path)
        if match and (match.group(1) in added or any('constraints["%s"]' % name in curve.data_path
                                                    for name in ik_controls.OURS)):
            bag.fcurves.remove(curve)
