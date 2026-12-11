# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Each frame of a planted motion written onto a control rig's controls and measured on the evaluated rig as it is
keyed (doc/angelo/ai_motion.rst, "Control rigs"; 2.2.0 break-it v5 M1, S1): ``bake_steps``.

A frame is placed from what was learned on the last frame the rig was refined on (each role's offset from its handle,
each blended parent's place relative to its anchor, each IK plane's turn), then the rig is evaluated and every role
measured against the planted pose. A frame within ``CARRY`` of the match is keyed; any other frame is refined (placed
again from what the evaluation shows, up to ``REFINE_PASSES`` times) and learned from, so nothing is predicted: every
keyed frame has been measured, whatever the motion does between frames (a cut, a ramp, a blend, a repeat).
"""

import math

import bpy
from mathutils import Matrix, Quaternion, Vector

from . import rig_pose_write
from . import timer_jobs
from .motion_control_rig import MATCH_DEG, MATCH_SHARE, _swing, _turn

MATCH_M = 0.01                   # The match's distance never exceeds 1 cm in the world, however tall or scaled the
                                 # character, at every key (metres: ``motion_world``).
REFINE_DEG, REFINE_PASSES = 0.2, 3
CARRY = 0.5                      # A carried frame is kept within half the match (``within``); else
                                 # refined (a margin for what the playback check, at each frame's own time, adds).
VERIFY_FIRST, VERIFY_EVERY = 8, 8   # Refined: the first frames, then at most every 8th while the blended parents hold
                                    # still (each refine pass costs a whole rig evaluation: 5 ms for a generated
                                    # Rigify rig on a cloud vCPU), the last frame, and every frame measured off.
RELATION_STEADY = 0.1               # A blended parent's learned place moved less than this (degrees, or hundredths of
                                    # the height) since the last refine: the interval may grow.
PLANE_PASSES, PLANE_DEG_LEFT = 3, 0.1   # Blender's IK without a pole follows a plane turn closely, not exactly.
PLANE_PASSES_MAX = 8   # More passes only while a plane is still beyond the carry: a near-straight limb, or a plane
                       # control that carries the whole chain, follows a turn less than one for one (2.3.0: a hand-built
                       # IK rig's knee 2.25 degrees off after three passes on one frame).
STRAIGHT = 0.01                  # A limb whose middle joint is nearer its own root-to-end line than this share of the
                                 # height has an ill-conditioned plane and falls back to positional verification.
PLANE_TURN_MIN = 0.001           # Below this share of height (~1.7 mm) a middle-joint offset is noise, not turned.


def world(plan):
    """The rig's ``motion_world.World``: the one the job read from the person's rig over the motion's frames
    (``plan.world``), else the rig as it stands now (a caller with no person's rig to read: tests, a probe)."""
    found = getattr(plan, "world", None)
    if found is None:
        from . import motion_world
        found = motion_world.static(plan.rig.matrix_world, bpy.context.scene.unit_settings.scale_length or 1.0)
    return found


def within(turn, share, metres, part=1.0):
    """Whether a measurement is within ``part`` of the match: the turn, the distance as a share of the height, and
    that distance in the world (never more than ``MATCH_M``, however tall or scaled the character: 2.2.0 v6 review M2,
    r3 M2)."""
    return turn <= part * MATCH_DEG and share <= part * MATCH_SHARE and metres <= part * MATCH_M


def frame_errors(plan, evaluated, wanted_bones, frame=None):
    """(worst turn in degrees, worst head distance as a share of the height, worst head distance in the world in
    metres at ``frame``: ``world(plan)``) of the evaluated rig's body roles against one frame's planted pose: each
    handle's bone (by direction when its twist comes from elsewhere), and each IK limb's root, plane, and positional
    fallback when ill-conditioned (``chain_errors``)."""
    turn = point = metres = 0.0
    bones = evaluated.pose.bones
    reach = world(plan)
    at = bpy.context.scene.frame_current if frame is None else frame
    for role in plan.handles:
        name = plan.roles[role]
        got, want = bones[name].matrix, wanted_bones[name]
        turn = max(turn, _swing(got, want) if role in plan.swing_only else _turn(got, want))
        d = got.translation - want.translation
        point = max(point, d.length / plan.height)
        metres = max(metres, reach.metres(d, at))
    for chain in plan.chains:
        ct, cs, cm = chain_errors(plan, evaluated, wanted_bones, chain, at)
        turn, point, metres = max(turn, ct), max(point, cs), max(metres, cm)
    return turn, point, metres


def chain_geometry(plan, bones, wanted_bones, chain):
    """(evaluated limb unit axis, evaluated middle perpendicular offset, wanted middle perpendicular offset parallel-
    transported onto the evaluated axis) of an IK limb, each offset measured from its own root-to-end line; None when
    either limb axis is degenerate."""
    upper, lower, end = (plan.roles[r] for r in chain)
    gr, gm, gt = (bones[n].matrix.translation for n in (upper, lower, end))
    wr, wm, wt = (wanted_bones[n].translation for n in (upper, lower, end))
    g_line, w_line = gt - gr, wt - wr
    if g_line.length < 1e-9 or w_line.length < 1e-9:
        return None
    ga, wa = g_line.normalized(), w_line.normalized()
    u = (gm - gr) - ga * (gm - gr).dot(ga)
    w_off = (wm - wr) - wa * (wm - wr).dot(wa)
    return ga, u, wa.rotation_difference(ga) @ w_off


def _plane_angle(axis, u, v):
    """Signed angle (degrees) about unit ``axis`` turning perpendicular offset ``u`` onto ``v``."""
    return math.degrees(math.atan2(axis.dot(u.cross(v)), u.dot(v)))


def _ill_conditioned_fallback(u, v):
    """Armature-space displacement of an ill-conditioned IK middle joint: full ``u - v`` across the line when on
    opposite sides or perpendicular/zero; lateral distance off each other's ray when on the same side so pure rig
    stretch along the bend direction is preserved."""
    if u.dot(v) <= 0.0:
        return u - v
    vh, uh = v.normalized(), u.normalized()
    u_lat = u - vh * u.dot(vh)
    v_lat = v - uh * v.dot(uh)
    return u_lat if u_lat.length >= v_lat.length else v_lat


def _soft_ik_stretch(plan, evaluated, wanted_bones, chain, ga, u):
    """Perpendicular middle-joint offset explained purely by soft-IK bone stretch (e.g. Rigify's IK_Stretch) when
    the wanted limb is straight and the evaluated limb bends along its own anatomical rest-bend direction."""
    upper, lower, end = (plan.roles[r] for r in chain)
    bones = evaluated.pose.bones
    data = evaluated.data.bones
    ru, rl, re = (data[n].head_local for n in (upper, lower, end))
    r_line = re - ru
    if r_line.length < 1e-9 or u.length < 1e-9:
        return 0.0
    ra = r_line.normalized()
    r_off = (rl - ru) - ra * (rl - ru).dot(ra)
    if r_off.length < 1e-6:
        return 0.0
    rot_u = bones[upper].matrix.to_3x3() @ data[upper].matrix_local.to_3x3().inverted()
    nat = (rot_u @ r_off) - ga * (rot_u @ r_off).dot(ga)
    if nat.length < 1e-6 or u.dot(nat) <= 0.0:
        return 0.0
    gu, gm, gt = (bones[n].matrix.translation for n in (upper, lower, end))
    wu, wm, wt = (wanted_bones[n].translation for n in (upper, lower, end))
    l1_g, l2_g = (gm - gu).length, (gt - gm).length
    l_g = l1_g + l2_g
    l_w = (wm - wu).length + (wt - wm).length
    if l_w < 1e-9 or l_g <= l_w or (l_g - l_w) > 0.015 * l_w:
        return 0.0
    reach = min((wt - wu).length, l_g - 1e-9)
    if reach < 1e-9:
        return 0.0
    x = (l1_g * l1_g - l2_g * l2_g + reach * reach) / (2.0 * reach)
    return math.sqrt(max(l1_g * l1_g - x * x, 0.0))


def chain_errors(plan, evaluated, wanted_bones, chain, frame=None):
    """(plane turn degrees, position share, world metres) for an IK limb: checks the limb root against the reference,
    the signed plane about each limb's own axis when both offsets clear ``STRAIGHT``, and the positional fallback
    (``_ill_conditioned_fallback``) when the plane is ill-conditioned."""
    bones = evaluated.pose.bones
    reach = world(plan)
    at = bpy.context.scene.frame_current if frame is None else frame
    upper, lower, _ = (plan.roles[r] for r in chain)
    d_root = bones[upper].matrix.translation - wanted_bones[upper].translation
    turn, share, metres = 0.0, d_root.length / plan.height, reach.metres(d_root, at)
    geom = chain_geometry(plan, bones, wanted_bones, chain)
    if geom is None:
        d_fb = bones[lower].matrix.translation - wanted_bones[lower].translation
        return turn, max(share, d_fb.length / plan.height), max(metres, reach.metres(d_fb, at))
    ga, u, v = geom
    straight = STRAIGHT * plan.height
    if u.length >= straight and v.length >= straight:
        return abs(_plane_angle(ga, u, v)), share, metres
    if v.length < PLANE_TURN_MIN * plan.height:
        h_stretch = _soft_ik_stretch(plan, evaluated, wanted_bones, chain, ga, u)
        if h_stretch > 0.0:
            u = u - u.normalized() * min(u.length, h_stretch)
    d_fb = _ill_conditioned_fallback(u, v)
    return turn, max(share, d_fb.length / plan.height), max(metres, reach.metres(d_fb, at))


def chain_plane(plan, evaluated, wanted_bones, chain):
    """Signed plane magnitude (degrees) about each limb's own axis when both offsets clear ``STRAIGHT``, else 0."""
    geom = chain_geometry(plan, evaluated.pose.bones, wanted_bones, chain)
    if geom is None:
        return 0.0
    ga, u, v = geom
    if min(u.length, v.length) < STRAIGHT * plan.height:
        return 0.0
    return abs(_plane_angle(ga, u, v))


def bake_steps(plan, desired, frames, scale=True, active_layer=False):
    """Each frame placed (``_place``), its IK planes turned, the rig evaluated and the frame measured
    (``frame_errors``); refined when it is a frame to refine on or measured more than ``CARRY`` of the match off: a
    role whose bone also turns a little with another control takes the offset it actually has and the frame is placed
    again, at most ``REFINE_PASSES`` times, keeping the best pass (and its plane turns); a role whose error a
    correction doesn't reach takes its twist from another control and is compared by direction. ``scale=True`` keys
    control scales for replacement takes (Motion from Words); ``scale=False`` omits them for In-between so authored
    scale curves stay intact. Returns {frames, evaluations, refined, turn_deg, point_share, point_m}. Steps."""
    rig = plan.rig
    keys = rig_pose_write.Keys(rig, scale=scale, active_layer=active_layer)
    rests = {}   # {control: (its bone, its parent's rest matrix or None)}, for Bone.convert_local_to_pose.
    for c in plan.order:
        bone = rig.data.bones[c]
        rests[c] = (bone, bone.parent.matrix_local.copy() if bone.parent else None)
    pbs = {c: rig.pose.bones[c] for c in plan.order}
    offsets, tried, planes = dict(plan.offsets), {}, {}
    stats = {"frames": len(frames), "evaluations": 0, "refined": [], "turn_deg": 0.0, "point_share": 0.0,
             "point_m": 0.0}
    current, sub = bpy.context.scene.frame_current, bpy.context.scene.frame_subframe
    try:
        anchors = {c: f.anchor for c, f in plan.follows.items() if f.evaluate}
        relations = {c: f.relation for c, f in plan.follows.items() if f.evaluate}
        ext_anchors = {}
        if active_layer and plan.order:
            from .motion_control_follow import dynamic_follows
            if frames:
                bpy.context.scene.frame_set(frames[0])
            all_anchors, relations = dynamic_follows(plan, _evaluated(rig))
            ext_anchors = {c: a for c, a in all_anchors.items() if c not in anchors}
            anchors = all_anchors
        plan._dynamic_anchors = anchors
        yield from _frames_steps(plan, desired, frames, keys, rests, pbs, offsets, tried, planes, relations,
                                 stats, ext_anchors)
    finally:   # The scene found again (never held across a yield: a slice runs in the job's work scene).
        if not timer_jobs.leaving():   # A load or quit: touch nothing.
            if hasattr(plan, "_dynamic_anchors"):
                delattr(plan, "_dynamic_anchors")
            if bpy.context.scene is not None:
                bpy.context.scene.frame_set(current, subframe=sub)
    yield from keys.flush_steps()
    return stats


def _seed_rotation(pb, prev):
    mode = pb.rotation_mode
    if mode == 'QUATERNION':
        pb.rotation_quaternion = prev
    elif mode == 'AXIS_ANGLE':
        pb.rotation_axis_angle = prev
    else:
        pb.rotation_euler = prev


def _frames_steps(plan, desired, frames, keys, rests, pbs, offsets, tried, planes, relations, stats, ext_anchors=None):
    """``bake_steps``' frames, each placed and measured at its own time: whatever else on the rig plays (an In-between
    puts the person's own action under the bake, so a heel roll they keyed moves the foot; a driver on the frame) is
    where it will be when the action plays (2.3.0: a bake held at one time missed a heel roll by its full 20
    degrees). Carries each control's rotation branch from the previous baked frame rather than the underlay at
    ``frame``, so a Constant sign change or ``2*pi`` jump in the underlay never flips baked keys."""
    rig = plan.rig
    anchors = getattr(plan, "_dynamic_anchors", None) or {}
    ext_anchors = ext_anchors or {}
    since, every = 0, 1
    prev_rot = {}
    for index, frame in enumerate(frames):
        scene = bpy.context.scene
        if scene.frame_current != frame or scene.frame_subframe:
            scene.frame_set(frame)
        for c, prev in prev_rot.items():   # Carry continuous branch from prior baked frame, not underlay jump.
            _seed_rotation(pbs[c], prev)
        wanted = desired[frame]
        since += 1
        if index >= VERIFY_FIRST and since < every and index < len(frames) - 1:   # Carried: kept if it measures in.
            _place(plan, wanted, offsets, rests, pbs, relations)
            left, evaluated = yield from _turn_planes(plan, wanted, pbs, planes, stats, frame)
            if evaluated is None or left >= PLANE_DEG_LEFT:   # No IK limb, or a plane turned after its evaluation.
                yield
                evaluated = _evaluated(rig, stats)
            measured = frame_errors(plan, evaluated, wanted, frame)
            if within(*measured, part=CARRY):
                for c in plan.order:
                    keys.record(pbs[c], frame)
                    prev_rot[c] = rig_pose_write.continuous_rotation(pbs[c], prev_rot.get(c))
                _worst(stats, measured)
                yield
                continue
            stats["refined"].append(frame)
            every = 1
        since = 0
        best = None
        ext_frame_drift = 0.0
        for _ in range(REFINE_PASSES):
            for c, prev in prev_rot.items():
                _seed_rotation(pbs[c], prev)
            actual = _place(plan, wanted, offsets, rests, pbs, relations)
            if (yield from _turn_planes(plan, wanted, pbs, planes, stats, frame))[1] is not None:
                actual = {c: m for c, m in actual.items() if c not in plan.chains.values()}
            yield
            evaluated = _evaluated(rig, stats)
            drift = ext_drift = 0.0
            for c, relation in list(relations.items()):   # A blended/underlay-driven parent's place, read live.
                follow = plan.follows[c]
                anchor = anchors.get(c, follow.anchor)
                now = evaluated.pose.bones[anchor].matrix.inverted() @ evaluated.pose.bones[follow.parent].matrix
                step_d = max(_turn(now, relation), (now.translation - relation.translation).length / plan.height * 100.0)
                drift = max(drift, step_d)
                if c in ext_anchors:
                    ext_drift = max(ext_drift, step_d)
                relations[c] = now
            ext_frame_drift = max(ext_frame_drift, ext_drift)
            # Steady relations: refine less often (up to every VERIFY_EVERY frames); moving ones: every frame.
            if not ext_anchors:
                every = min(VERIFY_EVERY, every * 2) if drift < RELATION_STEADY else 1
            errors = {}
            for role, handle in plan.handles.items():
                got, want = evaluated.pose.bones[plan.roles[role]].matrix, wanted[plan.roles[role]]
                errors[role] = _swing(got, want) if role in plan.swing_only else _turn(got, want)
            for chain in plan.chains:   # IK places these: what the end and the plane decide (``chain_plane``).
                errors[chain[1]] = chain_plane(plan, evaluated, wanted, chain)
            left = max(e for r, e in errors.items() if r not in plan.twist_elsewhere) if errors else 0.0
            measured = frame_errors(plan, evaluated, wanted, frame)
            # Ranked by every tolerance (2.2.0 v6 review S1): a pass within the match (``within``) beats any that
            # isn't; then any correctable turn left above REFINE_DEG; then the smaller distance in the world.
            rank = (not within(*measured), max(left, REFINE_DEG), measured[2], left)
            if best is None or rank < best[0]:
                best = (rank, measured, dict(planes),
                        {c: (pbs[c].location.copy(), pbs[c].rotation_quaternion.copy(), pbs[c].rotation_euler.copy(),
                             tuple(pbs[c].rotation_axis_angle)) for c in plan.order})
            # Done once every correctable role is in, underlay relations held steady, AND the frame measures in carry.
            if ext_drift < RELATION_STEADY and left <= REFINE_DEG and within(*measured, part=CARRY):
                break
            for role, error in errors.items():
                if error <= REFINE_DEG or role in plan.swing_only or role not in plan.handles:
                    continue
                got, want = evaluated.pose.bones[plan.roles[role]].matrix, wanted[plan.roles[role]]
                if role in tried and error > 0.9 * tried[role] and _swing(got, want) <= REFINE_DEG:
                    # Its handle's correction didn't reach it: the bone's twist comes from another control (Rigify
                    # takes the lower spine's twist from the pelvis). Compared by direction from now on.
                    plan.swing_only.add(role)
                    plan.twist_elsewhere.add(role)
                    continue
                tried[role] = error
                handle = evaluated.pose.bones[plan.handles[role]].matrix
                offsets[role] = handle.inverted() @ got
        if ext_anchors:
            every = min(VERIFY_EVERY, every * 2) if ext_frame_drift < RELATION_STEADY else 1
        _, measured, kept_planes, pose = best
        planes.clear()
        planes.update(kept_planes)   # The next frame starts from the turns this one is keyed with.
        for c, (location, quaternion, euler, axis_angle) in pose.items():
            pbs[c].location, pbs[c].rotation_quaternion, pbs[c].rotation_euler = location, quaternion, euler
            pbs[c].rotation_axis_angle = axis_angle
            keys.record(pbs[c], frame)
            prev_rot[c] = rig_pose_write.continuous_rotation(pbs[c], prev_rot.get(c))
        _worst(stats, measured)
        tried.clear()
        yield


def _worst(stats, measured):
    turn, share, metres = measured
    stats["turn_deg"] = max(stats["turn_deg"], turn)
    stats["point_share"] = max(stats["point_share"], share)
    stats["point_m"] = max(stats["point_m"], metres)


def _place(plan, wanted_bones, offsets, rests, pbs, relations):
    """A frame's controls: each one's turn in carry order (its parent placed by its follow, or read from the rig),
    the role's bone in its handle's space giving the turn; an IK limb's end control (``plan.positioned``) placed
    where the hand or foot goes too; then the travel control moved so the hips stand where the motion puts them
    (every body bone rides on it rigidly, so nothing else changes). The travel's shift is found first, so the
    placed ends land where the motion puts them after it."""
    shift = _pass(plan, wanted_bones, offsets, rests, pbs, relations, None)[1]
    actual, _ = _pass(plan, wanted_bones, offsets, rests, pbs, relations, shift)
    return actual


def _pass(plan, wanted_bones, offsets, rests, pbs, relations, shift):
    """``rests``: {control: (bone, its parent's rest matrix or None)}. Pose and basis are converted by Blender's own
    ``Bone.convert_local_to_pose`` (Local Location, Inherit Rotation and Scale as the bone has them), with the
    parent's pose as predicted here."""
    actual, frame_bases = {}, {}
    anchors = getattr(plan, "_dynamic_anchors", None) or {}
    back = Matrix.Translation(-shift) if shift is not None else None
    for c in plan.order:
        follow = plan.follows[c]
        if c in relations:   # Blended or underlay-driven parent: its place relative to its anchor, as last read.
            parent_now = actual[anchors.get(c, follow.anchor)] @ relations[c]
        else:
            parent_now = follow.place(actual)
        bone, parent_rest = rests[c]

        def to_pose(basis, invert=False, bone=bone, parent_rest=parent_rest, parent_now=parent_now):
            if parent_rest is None:
                return bone.convert_local_to_pose(basis, bone.matrix_local, invert=invert)
            return bone.convert_local_to_pose(basis, bone.matrix_local, parent_matrix=parent_now,
                                              parent_matrix_local=parent_rest, invert=invert)
        loc0, rot0, _ = plan.static[c].decompose()
        scale0 = pbs[c].scale.copy()   # Keep whatever scale plays on the control at this frame.
        role = plan.role_of.get(c)
        location, rotation = loc0, rot0
        if role is not None:
            wanted = wanted_bones[plan.roles[role]] @ offsets[role].inverted()
            if back is not None and c in plan.positioned:   # Before the travel's shift, which carries it after.
                location, rotation, _ = to_pose(back @ wanted, invert=True).decompose()
            else:
                rotation = to_pose(wanted, invert=True).to_quaternion()
        basis = Matrix.LocRotScale(location, rotation, scale0)
        frame_bases[c] = (to_pose, location, rotation, scale0)
        actual[c] = to_pose(basis)
        pbs[c].location = location
        rig_pose_write._set_rotation(pbs[c], rotation.normalized())
    hips = plan.handles["Hips"]
    got = actual[hips] @ offsets["Hips"]
    found = wanted_bones[plan.roles["Hips"]].translation - got.translation
    # The travel's location for that shift: how a unit step along each of its location axes moves it (the bone's
    # Local Location setting decides), inverted.
    to_pose, location, rotation, scale = frame_bases[plan.travel]
    at = to_pose(Matrix.LocRotScale(location, rotation, scale)).translation
    columns = []
    for k in range(3):
        step = location.copy()
        step[k] += 1.0
        columns.append(to_pose(Matrix.LocRotScale(step, rotation, scale)).translation - at)
    axes = Matrix(columns).transposed()
    travel = pbs[plan.travel]
    travel.location = location + axes.inverted_safe() @ found
    for c in actual:   # Everything rides on the travel control: the same shift.
        actual[c] = Matrix.Translation(found) @ actual[c]
    return actual, found


def _plane_frame(evaluated, pbs, plane):
    """Pre-IK orientation of ``plane`` when it is solved by an IK chain (e.g. Rigify's ``thigh_ik`` / ``upper_arm_ik``)
    so rotating about the limb axis stays a pure axial twist instead of injecting the IK bend into ``matrix_basis``."""
    pb = evaluated.pose.bones[plane]
    is_ik = any(c.type == 'IK' and c.influence > 0.0 for c in pb.constraints) or any(
        c.type == 'IK' and c.influence > 0.0 for ch in pb.children for c in ch.constraints)
    if not is_ik:
        return pb.matrix.to_3x3()
    bone = evaluated.data.bones[plane]
    parent = bone.parent
    if parent is not None:
        p_mat = evaluated.pose.bones[parent.name].matrix
        pre = bone.convert_local_to_pose(pbs[plane].matrix_basis, bone.matrix_local,
                                         parent_matrix=p_mat, parent_matrix_local=parent.matrix_local)
    else:
        pre = bone.convert_local_to_pose(pbs[plane].matrix_basis, bone.matrix_local)
    return pre.to_3x3()


def _turn_planes(plan, wanted_bones, pbs, carried, stats, frame=None):
    """Each IK limb's plane control turned about the limb's root-to-end axis so its middle joint (elbow, knee) comes
    where the motion puts it, including near-straight limbs whose offsets clear ``PLANE_TURN_MIN`` so an opposite-side
    knee below ``STRAIGHT`` is corrected before ``frame_errors`` judges it. Returns (the worst turned plane angle on
    the last evaluation, that evaluation), or (0.0, None) with no IK limb (steps, motion_steps)."""
    if not plan.chains:
        return 0.0, None
    reach = world(plan)
    at = bpy.context.scene.frame_current if frame is None else frame
    straight = STRAIGHT * plan.height
    turn_min = PLANE_TURN_MIN * plan.height
    placed = {}
    for plane in plan.chains.values():
        placed[plane] = pbs[plane].matrix_basis.to_quaternion()
        if plane in carried:
            rig_pose_write._set_rotation(pbs[plane], (placed[plane] @ carried[plane]).normalized())
    for done in range(1, PLANE_PASSES_MAX + 1):
        yield   # Each pass is one evaluation of the rig: a step of its own.
        evaluated = _evaluated(plan.rig, stats)
        worst, beyond_carry = 0.0, False
        for chain, plane in plan.chains.items():
            bones = evaluated.pose.bones
            geom = chain_geometry(plan, bones, wanted_bones, chain)
            if geom is None:
                continue
            axis, u, v = geom
            if min(u.length, v.length) < turn_min:
                continue
            angle = _plane_angle(axis, u, v)
            if min(u.length, v.length) >= straight:
                needs = abs(angle) >= PLANE_DEG_LEFT
                beyond = abs(angle) > CARRY * MATCH_DEG
            else:
                d_fb = _ill_conditioned_fallback(u, v)
                fb_share, fb_m = d_fb.length / plan.height, reach.metres(d_fb, at)
                needs = abs(angle) >= PLANE_DEG_LEFT and not within(0.0, fb_share, fb_m, part=0.1)
                beyond = not within(0.0, fb_share, fb_m, part=CARRY)
            beyond_carry = beyond_carry or beyond
            if not needs:
                continue   # Already in: the evaluation stays exactly what is keyed.
            worst = max(worst, abs(angle))
            local = (_plane_frame(evaluated, pbs, plane).inverted() @ axis).normalized()
            turned = pbs[plane].matrix_basis.to_quaternion() @ Quaternion(local, math.radians(angle))
            rig_pose_write._set_rotation(pbs[plane], turned.normalized())
        if worst < PLANE_DEG_LEFT or (done >= PLANE_PASSES and not beyond_carry):
            break
    for plane, start in placed.items():
        carried[plane] = start.inverted() @ pbs[plane].matrix_basis.to_quaternion()
    return worst, evaluated


def _evaluated(rig, stats=None):
    if stats is not None:
        stats["evaluations"] += 1
    rig.update_tag()
    bpy.context.view_layer.update()
    return rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
