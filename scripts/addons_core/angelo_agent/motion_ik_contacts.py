# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Plant Angelo IK on the job-owned action *after* the motion meets both keys.

Retargeting plants the generated clip. Fitting that clip to an existing action can move the
effector again through the root, object travel and the endpoint correction. Sample the actual
merged controls, solve in world space, then write through their animated parents. No rig edits.
"""

import bpy
import numpy as np
from mathutils import Quaternion, Vector

from . import ik_controls, motion_checks, motion_contact_plan, timer_jobs
from .retarget_feet import RAMP_SECONDS, _smoothstep

_SIDES = ("Left", "Right")


def _leg_controls(rig, roles):
    by_end = {limb["end"]: limb for limb in ik_controls.limbs(rig)}
    legs = [by_end.get(roles.get(s + "Foot")) for s in _SIDES]
    if not all(legs) or "Hips" not in roles:
        return None
    # Rig authors can remove or redirect individual constraints after adding Angelo IK.
    # Only solve through complete mechanisms that still follow their own controls.
    owned = ik_controls.own_constraints(rig)
    switches = []
    for leg in legs:
        chain = ik_controls.mechanism(rig, leg)
        if not chain:
            return None
        tip = rig.pose.bones[chain[-1]].constraints.get(ik_controls.IK_NAME)
        if tip not in owned:
            return None
        try:
            follow = ik_controls.switches(rig, leg)
        except KeyError:
            return None
        if len(follow) != 3 or any(c not in owned for c in follow):
            return None
        switches.extend([tip, *follow])
    names = [roles["Hips"]] + [leg["effector"] for leg in legs]
    names.extend(leg["pole"] for leg in legs if leg["pole"])
    if ik_controls.driven(rig, set(names)):
        return None
    for name in names:
        bone = rig.pose.bones[name]
        if bone.constraints or bone.bone.use_connect or bone.rotation_mode == 'AXIS_ANGLE':
            return None
    if any(rig.pose.bones[roles["Hips"]] in rig.pose.bones[leg["effector"]].parent_recursive for leg in legs):
        return None
    return legs, names, switches


def _pose(rig, name, world):
    bone = rig.pose.bones[name]
    matrix = world @ bone.matrix
    # World to this control's local inputs at this frame, including its rest axes.
    return matrix, bone.matrix_basis @ matrix.inverted()


def _floor_rotation(rotation, rest):
    """Face in the generated direction with the sole level in the rig's rest frame."""
    yaw = (rotation @ rest.inverted()).to_swing_twist('Z')[1]
    return Quaternion((0, 0, 1), yaw) @ rest


def _targets(track, rest, flags, reach, fps, short, preserve_elevation=False):
    """One rigid anchor per uninterrupted contact. Ease corrections only in swing intervals."""
    points = [m.translation.copy() for m, _ in track]
    turns = [m.to_quaternion() for m, _ in track]
    count = len(points)
    level = rest.translation.z
    runs = list(motion_checks._runs(flags))
    multi_elev = bool(preserve_elevation)
    if not multi_elev and len(runs) >= 2:
        run_zs = [sum(p.z for p in points[a:b]) / max(1, b - a) for a, b in runs]
        if (max(run_zs) - min(run_zs)) > 0.08:
            multi_elev = True
    locks = {}
    for start, stop in runs:
        if start == 0 and stop == count and (points[0] - points[-1]).length > reach * .015:
            # The two authored anchors disagree with a continuous plant. Don't drag one to the other.
            continue
        if start == 0 or stop == count:
            i = 0 if start == 0 else count - 1
            place, facing = points[i], turns[i]
        else:
            i = (start + stop - 1) // 2
            place = sum(points[start:stop], Vector()) / (stop - start)
            if not multi_elev:
                place.z = level
            facing = _floor_rotation(turns[i], rest.to_quaternion())
        for j in range(start, stop):
            locks[j] = (place, facing)
    # Endpoint controls win even if a label says otherwise.
    locks[0], locks[count - 1] = (points[0], turns[0]), (points[-1], turns[-1])
    result = list(zip(points, turns))
    ramp = max(2, round(RAMP_SECONDS * fps))
    for i, (p, q) in locks.items():
        result[i] = p.copy(), q.copy()
    ordered = sorted(locks)
    for a, b in zip(ordered, ordered[1:]):
        if b == a + 1:
            continue
        pa, qa = locks[a]
        pb, qb = locks[b]
        da, db = turns[a].rotation_difference(qa), turns[b].rotation_difference(qb)
        distance = (pb - pa).xy.length
        for j in range(a + 1, b):
            u = (j - a) / (b - a)
            t = _smoothstep(u)
            if short:
                p = pa.lerp(pb, t)
                q = qa.slerp(qb, t)
            else:
                # Preserve the model's arc. At each release/arrival the correction is maximal.
                wa = (1. - t) * _smoothstep(1. - (j - a) / ramp)
                wb = t * _smoothstep(1. - (b - j) / ramp)
                p = points[j] + (pa - points[a]) * wa + (pb - points[b]) * wb
                q = turns[j] @ Quaternion().slerp(da, wa) @ Quaternion().slerp(db, wb)
            result[j] = p, q
        if not short:
            positions, rotations = zip(*result[a:b + 1])
            xyz, turns_filtered = motion_contact_plan.smooth_swing(positions, rotations, fps)
            for j in range(a + 1, b):
                result[j] = Vector(xyz[j - a]), Quaternion(turns_filtered[j - a])
        for j in range(a + 1, b):
            p, _ = result[j]
            u = (j - a) / (b - a)
            lift = min(reach * .10, distance * .2) * (4. * u * (1. - u)) ** 2
            floor_ref = min(pa.z, pb.z) if multi_elev else level
            p.z = max(p.z, floor_ref + lift)
    return result, multi_elev


def _curves(control, prop, values, original, inside, defaults, first):
    path = control.path_from_id(prop)
    for axis, v in enumerate(original):
        series = [row[axis] for row in values]
        key = path, axis
        defaults[key] = v
        inside[key] = (control.name, list(enumerate(series[1:-1], first + 1)), series[0], series[-1])


def _solve(rig, roles, legs, rows, world, contacts, fps, first, preserve_elevation=False):
    rests = [world @ rig.data.bones[leg["end"]].matrix_local for leg in legs]
    reach = [sum((world.to_3x3() @ (rig.data.bones[leg[b]].head_local - rig.data.bones[leg[a]].head_local)).length
                 for a, b in (("upper", "lower"), ("lower", "end"))) for leg in legs]
    tracks = [[row[leg["effector"]] for row in rows] for leg in legs]
    if contacts is None:
        flags = motion_contact_plan.support(
            [np.array([tuple(m.translation) for m, _ in track]) for track in tracks],
            [rest.translation.z for rest in rests], reach)
        if not any(np.any(mask) for mask in flags):
            return {}, {}, {}
    else:
        empty = np.zeros(len(rows), dtype=bool)
        flags = [contacts.get(s + "Foot", empty) | contacts.get(s + "Toes", empty) for s in _SIDES]
    inside, defaults, spans, plants = {}, {}, [], {}
    for side, limb, track, rest, length, mask in zip(_SIDES, legs, tracks, rests, reach, flags):
        control = rig.pose.bones[limb["effector"]]
        goals, is_multi_elev = _targets(track, rest, mask, length, fps, contacts is None,
                                        preserve_elevation=preserve_elevation)
        toe = roles.get(side + "Toes")
        sole = []
        if toe:
            bone = rig.data.bones[toe]
            for point in (world @ bone.head_local, world @ bone.tail_local):
                sole.append((rest.inverted() @ point, point.z))
        rotations, locations = [], []
        for j, ((matrix, inverse), (p, q)) in enumerate(zip(track, goals)):
            if 0 < j < len(rows) - 1 and not is_multi_elev:
                p.z = max(p.z, rest.translation.z)
                for offset, z in sole:
                    p.z = max(p.z, z - (q @ (offset * matrix.to_scale())).z)
            locations.append(inverse @ p)
            turn = inverse.to_quaternion() @ q
            rotations.append(turn if control.rotation_mode == 'QUATERNION' else turn.to_euler(control.rotation_mode))
        _curves(control, "location", locations, control.location, inside, defaults, first)
        prop = "rotation_quaternion" if control.rotation_mode == 'QUATERNION' else "rotation_euler"
        _curves(control, prop, rotations, getattr(control, prop), inside, defaults, first)
        # A constant goal still needs to cancel the parent animation *between* frames.
        for j in range(len(goals) - 1):
            p, q = goals[j][0], goals[j + 1][0]
            if mask[j] and mask[j + 1] and (p - q).length < length * .001:
                plants.setdefault(first + j, []).append((control, p, q, locations[j], locations[j + 1]))
        spans.append((np.array([tuple(r[limb["upper"]]) for r in rows]),
                      np.array([tuple(p) for p, _ in goals]), length, mask))
    shifts = motion_contact_plan.pelvis_offset(spans, fps, soft_ratio=0.965, max_ratio=0.996)
    hips = rig.pose.bones[roles["Hips"]]
    if np.any(shifts):
        values = []
        for row, shift in zip(rows, shifts):
            matrix, inverse = row[hips.name]
            values.append(inverse @ (matrix.translation + Vector(shift)))
        _curves(hips, "location", values, hips.location, inside, defaults, first)
    if contacts is not None:
        for limb, (joint, ankle, _, _) in zip(legs, spans):
            pole = rig.pose.bones[limb["pole"]] if limb["pole"] else None
            if pole is None or pole.parent != hips:
                continue
            # Hips and their pole move together. Solve in the pre-shift parent frame.
            raw = np.array([tuple(row[pole.name][0].translation) for row in rows])
            aimed = motion_contact_plan.smooth_pole(joint, ankle - shifts, raw, fps)
            values = [row[pole.name][1] @ Vector(p) for row, p in zip(rows, aimed)]
            _curves(pole, "location", values, pole.location, inside, defaults, first)
    return inside, defaults, plants


def _plant_handles(scene, rig, plants):
    """Fit the two Bézier handles of each planted interval to the animated parent at thirds.

    Automatic spline tangents would borrow velocity from the swing and slide a planted
    foot even with correct integer samples. No fractional keyframes are needed.
    """
    handles = {}
    for frame, targets in plants.items():
        samples = []
        for t in (1. / 3., 2. / 3.):
            scene.frame_set(frame, subframe=t)
            world = rig.matrix_world.copy()
            samples.append([_pose(rig, ctrl.name, world)[1] @ p.lerp(q, t) for ctrl, p, q, _, _ in targets])
            yield
        for (ctrl, _, _, p, q), a, b in zip(targets, *samples):
            # Evaluate the cubic at 1/3 and 2/3, then invert the two linear equations.
            x, y = 27 * a - 8 * p - q, 27 * b - p - 8 * q
            right, left = (2 * x - y) / 18., (2 * y - x) / 18.
            for axis in range(3):
                key = ctrl.path_from_id("location"), axis
                handles.setdefault(key, []).append((frame, right[axis], left[axis]))
    return handles


def plant_steps(rig, roles, frames, contacts, fps, shifts=None, preserve_elevation=False):
    """Correct only this open interval on a staged action. Yield between dependency graph reads."""
    from .job_motion_between import _replace_inside_steps
    controls = _leg_controls(rig, roles)
    if not controls or len(frames) < 3:
        return
    legs, names, switches = controls
    scene = bpy.context.scene
    saved = scene.frame_current, scene.frame_subframe
    rows = []
    try:
        for f in frames:
            scene.frame_set(f)
            if any(c.mute or c.influence != 1 for c in switches):
                return
            world = rig.matrix_world.copy()
            if not rows:
                reference = world
            linear = world.to_3x3()
            scale = linear.to_scale()
            if (not linear.is_orthogonal_axis_vectors or min(scale) < 1.e-7 or
                    max(scale) - min(scale) > max(scale) * 1.e-5 or linear.is_negative):
                return
            if any(abs(rig.pose.bones[n].matrix.determinant()) < 1.e-9 for n in names):
                return
            row = {name: _pose(rig, name, world) for name in names}
            for leg in legs:
                row[leg["upper"]] = world @ rig.pose.bones[leg["upper"]].head
            rows.append(row)
            yield
        inside, defaults, plants = _solve(rig, roles, legs, rows, reference, contacts, fps, frames[0],
                                          preserve_elevation=preserve_elevation)
        if inside:
            handles = yield from _plant_handles(scene, rig, plants)
            yield from _replace_inside_steps(rig, inside, frames[0], frames[-1], defaults, fade=False,
                                             shifts=shifts, handles=handles)
            rig.update_tag(refresh={'OBJECT'})
    finally:
        if not timer_jobs.leaving():
            scene.frame_set(saved[0], subframe=saved[1])


def short_steps(rig, combo, times, fps):
    """Only new Flow connections shorter than the generator can fill. Inserting a key stays local."""
    from . import job_motion_spec
    from .game_rig import role_map
    from .skeleton_facts import FactsError
    if not ik_controls.limbs(rig):
        return
    try:
        roles = role_map(rig)[0]
    except FactsError:
        return
    for (_, first), (last, _), pose in zip(times, times[1:], combo["poses"][1:]):
        if pose["ease"] == "FLOW" and 2 <= last - first < job_motion_spec.BETWEEN_SECONDS[0] * fps:
            yield from plant_steps(rig, roles, range(first, last + 1), None, fps)
