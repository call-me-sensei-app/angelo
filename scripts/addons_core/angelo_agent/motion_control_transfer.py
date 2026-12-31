# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The motion onto a control rig's controls, from what ``motion_control_rig.probe`` found (doc/angelo/ai_motion.rst,
"Control rigs"): retargeted and planted onto a temporary plain copy of the body's deforming bones, then each frame's
pose there written onto the controls in a new action, each limb in the mode it is in (an IK limb by its hand or foot
control and the control that turns its plane) by ``motion_control_bake``, which measures each frame as it keys it;
``matches_steps`` decides from that and checks that the keys play what was measured."""

import math
import re

import bpy

from . import rig_pose_write
from . import timer_jobs
from .game_rig import role_map
from .motion_control_bake import MATCH_M, bake_steps, frame_errors, within
from .motion_control_rig import BODY, MATCH_SHARE, Unsupported, _parent_role

_BONE = re.compile(r'^pose\.bones\["(?:[^"\\]|\\.)*"\]')


def _proxy_steps(rig, roles, carriers=None):
    """A plain armature of the body's deforming bones at their rest placement, each under its parent role's, in the
    current scene (a motion job's work scene, motion_workspace); removed again if anything fails. Steps: its bones
    made (one Edit Mode round trip), then its roles found."""
    from .motion_workspace import MARK
    from .rig_edit import edit_bones, new_bone
    data = bpy.data.armatures.new("Angelo motion proxy")
    proxy = bpy.data.objects.new("Angelo motion proxy", data)
    proxy[MARK] = data[MARK] = True
    proxy.matrix_world = rig.matrix_world.copy()
    bpy.context.scene.collection.objects.link(proxy)
    lengths = _chain_lengths(rig, roles, carriers)
    try:
        with edit_bones(proxy) as edit:
            for role in BODY:
                if role not in roles:
                    continue
                bone = rig.data.bones[roles[role]]
                new_bone(edit, bone.name, bone.matrix_local.copy(), lengths[role])
            for role, parent in _proxy_parents(rig, roles, carriers).items():
                edit[roles[role]].parent = edit[roles[parent]]
        yield
        found = {r: n for r, n in role_map(proxy)[0].items() if r in BODY}
    except BaseException:
        if not timer_jobs.leaving():   # A load or quit frees the proxy with the file: touch nothing then.
            _remove(proxy)
        raise
    if any(found.get(r) != n for r, n in roles.items()):
        _remove(proxy)
        raise Unsupported("proxy", sorted(r for r in roles if found.get(r) != roles[r]))
    return proxy


def _proxy_parents(rig, roles, carriers=None):
    """{role: parent role}: a torso role under the role that carries it on the rig (``carriers``, found by the
    probe); any other under the nearest body bone above it in the rig's hierarchy, else under its parent role."""
    by_name = {n: r for r, n in roles.items()}
    out = {}
    for role, name in roles.items():
        above = rig.data.bones[name].parent
        while above is not None and above.name not in by_name:
            above = above.parent
        parent = by_name[above.name] if above is not None else _parent_role(role, roles)
        if carriers and role in carriers:
            parent = carriers[role]
        if parent is not None and parent != role:
            out[role] = parent
    return out


def _chain_lengths(rig, roles, carriers=None):
    """{role: length} for the copy's bones: a bone reaches the head of the body bone that continues it (its child
    role lying along it), so a limb made of several deforming segments (Rigify's DEF-thigh is the thigh's first half)
    is one bone from hip to knee, and IK planting it bends at the knee."""
    out, parents = {}, _proxy_parents(rig, roles, carriers)
    for role, name in roles.items():
        bone = rig.data.bones[name]
        out[role] = bone.length
        axis = bone.matrix_local.to_3x3().col[1].normalized()
        for child, parent in parents.items():
            if parent != role:
                continue
            reach = rig.data.bones[roles[child]].head_local - bone.head_local
            if reach.length > 1e-6 and reach.normalized().dot(axis) > math.cos(math.radians(10.0)):
                out[role] = max(out[role], reach.length) if out[role] == bone.length else min(out[role], reach.length)
    return out


def check_proxy_steps(rig, roles, carriers=None):
    """At the probe, before anything is generated: the temporary copy of the body finds the same roles (else
    ``Unsupported``). Steps (motion_steps)."""
    _remove((yield from _proxy_steps(rig, roles, carriers)))


def _remove(obj):
    actions = set()
    ad = obj.animation_data
    if ad is not None and ad.action is not None:
        actions.add(ad.action)
    data = obj.data
    bpy.data.objects.remove(obj)
    bpy.data.armatures.remove(data)
    for action in actions:
        if action.users == 0:
            bpy.data.actions.remove(action)


def retarget_onto(plan, source, root_motion, plant, *, surface=None, preserve_elevation=False, world_space=False):
    """``retarget_onto_steps`` run to its end."""
    from .motion_steps import drain
    return drain(retarget_onto_steps(plan, source, root_motion, plant,
                                     surface=surface, preserve_elevation=preserve_elevation,
                                     world_space=world_space))


def retarget_onto_steps(plan, source, root_motion, plant, seam=None, underlay=None,
                        surface=None, preserve_elevation=False, world_space=False):
    """The motion of ``source`` on the control rig's handles, keyed in a new action (or onto ``underlay``'s active
    bake layer for an In-between), each limb in the mode it is in (no switch is touched, so the rig's other actions
    play exactly as before); a receipt like ``retarget.retarget``'s, with ``desired`` ({frame: {bone: matrix}}) for
    ``matches``: the planted poses, or what ``seam`` makes of them (an In-between's, met to the person's poses at its
    ends). Steps (motion_steps): one frame at a time."""
    from . import motion_plant
    from .rig_edit import use_action
    rig = plan.rig
    proxy = yield from _proxy_steps(rig, plan.roles, getattr(plan, "proxy_parents", None))
    yield
    try:
        result = yield from motion_plant.retarget_planted_steps(
            source, proxy, root_motion, plant,
            surface=surface, preserve_elevation=preserve_elevation, world_space=world_space,
        )
        first, last = (int(round(f)) for f in result["action"].frame_range)
        frames = list(range(first, last + 1))
        read, desired = rig_pose_write.PlainPoses(proxy), {}
        for frame in frames:
            desired[frame] = read(frame)
            yield
        if seam is not None:
            desired = seam(desired)
    finally:
        if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
            _remove(proxy)
    if underlay is not None:
        action = underlay
        baked = yield from bake_steps(plan, desired, frames, scale=False, active_layer=True)
    else:
        action = bpy.data.actions.new("%s_motion" % rig.name)
        use_action(rig, action)
        baked = yield from bake_steps(plan, desired, frames, scale=(seam is None))
    notes = list(result["notes"]) + ["written to the rig's own controls (%s), each limb in the mode it was in" %
                                     ", ".join(plan.order)]
    return dict(result, action=action, frames=frames, notes=notes, desired=desired, controls=dict(plan.handles),
                baked=baked)


def measure(plan, desired, frames):
    """``measure_steps`` run to its end."""
    from .motion_steps import drain
    return drain(measure_steps(plan, desired, frames))


def measure_steps(plan, desired, frames):
    """(worst turn in degrees, worst head distance as a share of the height, and in the world in metres at each
    frame: ``motion_control_bake.world``) of the rig's evaluated deforming bones,
    played from its keys at every keyed frame, against the planted pose (``frame_errors``); steps: one frame each.
    The bake measured each frame's candidate at the work scene's current time; this plays the finished action at
    each frame's own time, so whatever on the rig depends on time (a driver on the frame, an animated constraint)
    is measured as the person will see it (2.2.0 v6 review M1: a sample of at most 300 frames left the others
    unplayed)."""
    scene, current = bpy.context.scene, bpy.context.scene.frame_current
    worst = [0.0, 0.0, 0.0]
    try:
        for frame in frames:
            scene.frame_set(frame)
            evaluated = plan.rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
            worst = [max(w, m) for w, m in zip(worst, frame_errors(plan, evaluated, desired[frame], frame))]
            yield
    finally:
        if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
            scene.frame_set(current)
    return tuple(worst)


def matches_steps(plan, desired, frames, baked):
    """Whether every keyed frame is within the match (``baked``: the bake's measurement of each frame as it keyed it)
    and the keys play what was measured; (ok, {turn_deg, point_share, point_m, limit_share, limit_m,
    frames_measured, frames_played, refined, evaluations})."""
    played = yield from measure_steps(plan, desired, frames)
    turn, share, metres = (max(p, baked[k]) for p, k in zip(played, ("turn_deg", "point_share", "point_m")))
    return within(turn, share, metres), {
        "turn_deg": round(turn, 3), "point_share": round(share, 5), "point_m": round(metres, 5),
        "limit_share": MATCH_SHARE, "limit_m": MATCH_M, "frames_measured": baked["frames"],
        "frames_played": len(frames), "refined": len(baked["refined"]), "evaluations": baked["evaluations"]}
