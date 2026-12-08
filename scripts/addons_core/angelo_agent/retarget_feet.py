# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Foot and toe planting for retargeting (doc/angelo/rigging.rst, "Retargeting").

Each source foot contact stretch holds the target foot effector at one place on the world floor (in the travelling
frame when the clip plays in place). Where the source's toes stand still on the floor while its ankle doesn't (heel
lifting off or coming down toes first), each toe-only stretch is anchored to the played toe contact at its hand-off
with an ankle-planted stretch (or bridged smoothly between two) and projected onto the world floor so an unapplied
armature tilt never shifts the foot vertically.
"""

from mathutils import Vector

CONTACT_HEIGHT, CONTACT_SPEED = 0.03, 0.006   # Fractions of the source's height (per frame for the speed).


def contacts(positions, height, floor, frame_list):
    """Frames where a source foot joint (its world ``positions`` per frame) is on the floor and still, as runs of at
    least two frames."""
    low = min(p.z for p in positions.values())
    on = set()   # A set: a long motion's frames are looked up once each (a list made this quadratic).
    for prev, frame in zip(frame_list, frame_list[1:]):
        step = (positions[frame] - positions[prev]).xy.length
        if positions[frame].z <= low + CONTACT_HEIGHT * height and step <= CONTACT_SPEED * height:
            on.update((prev, frame))
    runs, run = [], []
    for frame in frame_list:
        if frame in on:
            run.append(frame)
        elif run:
            runs.append(run)
            run = []
    if run:
        runs.append(run)
    return [r for r in runs if len(r) >= 2]


def _shift_on_floor(at, frame, delta_w, t_inv3):
    """Move effector ``at[frame]`` horizontally in world space (``delta_w.z`` zeroed before mapping to armature)."""
    flat = Vector((delta_w.x, delta_w.y, 0.0))
    m = at[frame].copy()
    m.translation += t_inv3 @ flat
    at[frame] = m


def plant_steps(foot_at, s_roles, s_height, s_floor, frame_list, feet, controls, effector_at, removed, target,
                t_roles=None):
    """Hold each foot effector at one world-floor place per source contact stretch, then hold each toe-only roll
    stretch anchored to its hand-off (``plant_toes``); returns the stretches planted (steps)."""
    t_world = target.matrix_world
    t_inv3 = t_world.inverted().to_3x3()
    planted = 0
    for limb in controls:
        side = feet.get(limb["end"])
        if side is None or ("%sFoot" % side) not in s_roles:
            continue
        at = effector_at[limb["effector"]]
        ankle_runs = contacts(foot_at[s_roles[side + "Foot"]], s_height, s_floor, frame_list)
        for run in ankle_runs:
            # In the world travelling frame (the clip played in place) the planted foot moves back with the floor.
            at_w = {f: t_world @ at[f].translation + removed[f] for f in run}
            held_w = sum(at_w.values(), Vector()) / len(run)
            for f in run:
                _shift_on_floor(at, f, held_w - at_w[f], t_inv3)
            planted += 1
            yield
        toes = t_roles.get(side + "Toes") if t_roles else None
        if toes and (side + "Toes") in s_roles and toes in target.data.bones:
            toe_runs = contacts(foot_at[s_roles[side + "Toes"]], s_height, s_floor, frame_list)
            planted += plant_toes(at, target, limb["end"], toes, removed, t_inv3, ankle_runs, toe_runs)
            yield
    return planted


def plant_toes(at, target, end, toes, removed, t_inv3, ankle_runs, toe_runs):
    """For each stretch the source's toes stand still on the floor (``toe_runs``): hold each contiguous toe-only
    sub-stretch (frames not in ``ankle_runs``) on the world floor, anchored to the played toe contact at the adjacent
    ankle-planted hand-off (heel-off or toe-first landing; bridged linearly when bounded on both sides; mean only when
    no ankle frame is held in the stretch). Returns the stretches held."""
    bones = target.data.bones
    t_world = target.matrix_world
    offset = bones[end].matrix_local.inverted() @ bones[toes].head_local   # The ball, in the foot's own space.
    held_frames = {f for run in ankle_runs for f in run}
    count = 0
    for run in toe_runs:
        if all(f in held_frames for f in run):
            continue
        ball_w = {f: t_world @ (at[f] @ offset) + removed[f] for f in run}
        i = 0
        while i < len(run):
            if run[i] in held_frames:
                i += 1
                continue
            j = i
            while j < len(run) and run[j] not in held_frames:
                j += 1
            sub = run[i:j]
            left = run[i - 1] if i > 0 else None
            right = run[j] if j < len(run) else None
            if left is not None and right is not None:
                span = float(right - left)
                for f in sub:
                    w = (f - left) / span if span else 0.5
                    _shift_on_floor(at, f, ball_w[left].lerp(ball_w[right], w) - ball_w[f], t_inv3)
            elif left is not None:
                for f in sub:
                    _shift_on_floor(at, f, ball_w[left] - ball_w[f], t_inv3)
            elif right is not None:
                for f in sub:
                    _shift_on_floor(at, f, ball_w[right] - ball_w[f], t_inv3)
            else:
                held_w = sum((ball_w[f] for f in sub), Vector()) / len(sub)
                for f in sub:
                    _shift_on_floor(at, f, held_w - ball_w[f], t_inv3)
            i = j
        count += 1
    return count
