# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The planted motion met to the person's own poses at both ends of an In-between on a control rig, as poses, before
the bake (doc/angelo/ai_motion.rst, "In-between on a control rig").

The model's motion, retargeted and planted, doesn't land exactly on the person's poses at the gap's two frames: on a
generated Rigify rig 2.3.0 measured the chest 30 degrees and the shoulders 10 cm from the person's, the feet 2 to 5 cm.
An FK rig takes that difference away channel by channel (each bone's own keys, ``job_motion_between._replace_inside``);
a control rig can't: its controls are redundant (a spine twist and the shoulders that undo it place the same chest)
and its IK limbs answer a 2 cm move of the foot's target near full reach with a 7 degree swing of the thigh, so a
difference faded in the controls' numbers plays a pose neither end shows (lane VM, the first real Rigify run).

So the difference is taken away in the poses, before the bake: ``seamed`` corrects each body bone of the planted motion
relative to its parent in the planted poses' own hierarchy (``motion_control_transfer._proxy_parents``: the rig's own
parenting can hang a deforming bone off a mechanism bone) by its two ends' differences from the person's (place and
scale faded, turn slerped in the bone's own frame, so a twist stays a twist), composed from the root down through each
parent's rigid frame (a deforming bone's own stretch is its own), so the poses stay one skeleton and are exactly the
person's at both frames. ``planted_ends`` then
fades each IK limb's hand or foot by how far it travels, not by time, so a planted foot holds still. The bake puts that
on the controls with the person's own action playing under it (``person_under``: a heel roll they keyed moves the foot
as it will), measuring each frame (``motion_control_bake``); the merge takes the baked keys as they are; and the
In-between's own measure plays the merged action against what the bake played (``played_steps``).
"""

import math

import bpy
from mathutils import Matrix, Vector


def own_ends(reader, frames, work):
    """{frame: {bone: matrix}} of the rig playing the person's own action at the gap's two frames (``reader``, in the
    job's work scene, which is put back where it was)."""
    scene = work.scene
    current, sub = scene.frame_current, scene.frame_subframe
    out = {}
    try:
        for frame in frames:
            scene.frame_set(int(frame))
            evaluated = reader.evaluated_get(bpy.context.evaluated_depsgraph_get())
            out[frame] = {pb.name: pb.matrix.copy() for pb in evaluated.pose.bones}
    finally:
        scene.frame_set(current, subframe=sub)
    return out


def person_under(copy, action, slot, first=None, last=None):
    """A job-owned layered Action on ``copy`` playing the person's ``action`` (their ``slot``) through Blender's direct
    Action evaluation path (never NLA: preserves multi-layer playing-layer semantics when an empty or muted upper layer
    is active, preserves unkeyed components of partially keyed quaternions, and ignores manual Action range limits),
    with a top Replace layer made active for the bake's keys. Returns the job-owned Action."""
    from .motion_job_safety import own_copy
    underlay = own_copy(action)
    underlay.name = "Angelo: person under bake"
    layers = list(underlay.layers)
    soloed = any(getattr(layer, "solo", False) and not getattr(layer, "mute", False) for layer in layers)
    under_slot = next((s for s in underlay.slots if s.handle == slot.handle), None) if slot is not None else None
    for layer in list(underlay.layers):
        plays = (not getattr(layer, "mute", False) and getattr(layer, "influence", 1.0) > 0.0
                 and (getattr(layer, "solo", False) or not soloed))
        has_curves = under_slot is not None and any(
            (bag := strip.channelbag(under_slot)) is not None and len(bag.fcurves) for strip in layer.strips)
        if not plays or not has_curves:
            underlay.layers.remove(layer)
    for layer in underlay.layers:
        if getattr(layer, "solo", False):
            layer.solo = False
    bake_layer = underlay.layers.new("Angelo bake")
    bake_layer.mix_mode = 'REPLACE'
    bake_layer.influence = 1.0
    bake_layer.mute = False
    bake_layer.solo = False
    bake_layer.strips.new(type='KEYFRAME')
    underlay.layers.active = bake_layer
    ad = copy.animation_data_create()
    ad.use_nla = False
    ad.action = underlay
    if under_slot is not None:
        ad.action_slot = under_slot
    if ad.action_slot is None:
        ad.action_slot = underlay.slots.new('OBJECT', copy.name)
    return underlay


def _chain(parents, names):
    """{bone: its nearest ancestor among ``names``, or None} and ``names`` ordered parents first."""
    nearest = {}
    for name in names:
        up = parents.get(name)
        while up is not None and up not in names:
            up = parents.get(up)
        nearest[name] = up

    def depth(name):
        d, up = 0, nearest[name]
        while up is not None:
            d, up = d + 1, nearest[up]
        return d
    return nearest, sorted(names, key=depth)


def _rigid(matrix):
    """``matrix`` without its scale: where a bone is and how it is turned. A deforming bone's scale (Rigify stretches
    its limbs' bones a little) is its own, not a frame its children sit in."""
    place, turn, _ = matrix.decompose()
    return Matrix.LocRotScale(place, turn, None)


def _smooth(u):
    u = 0.0 if u <= 0.0 else (1.0 if u >= 1.0 else u)
    return u * u * (3.0 - 2.0 * u)


def _local(bones, name, nearest):
    up = nearest[name]
    return bones[name] if up is None else _rigid(bones[up]).inverted() @ bones[name]


def seamed(desired, first, last, own, parents):
    """``desired`` ({frame: {bone: matrix}}) met to ``own`` (the person's, {frame: {bone: matrix}}) at ``first`` and
    ``last``: each bone's place and turn relative to its nearest planted ancestor (``parents``: {bone: parent name or
    None}, the rig's hierarchy) corrected by its two ends' differences from the person's, faded across the gap (a
    straight fade of the place, a slerp of the turn), and the pose recomposed from the root down, so it stays one
    skeleton (each bone where its parent carries it) and is exactly the person's at both ends. A bone ``own``
    doesn't have keeps its planted place relative to its parent; frames outside the gap stay as planted."""
    span = float(max(last - first, 1))
    names = set(desired[first]) & set(desired[last])
    nearest, order = _chain(parents, names)
    corrections = {}
    for name in order:
        if name not in own[first] or name not in own[last] or (
                nearest[name] is not None and (nearest[name] not in own[first] or nearest[name] not in own[last])):
            continue
        moves, turns, scales = [], [], []
        for frame in (first, last):
            planted = _local(desired[frame], name, nearest).decompose()
            mine = _local(own[frame], name, nearest).decompose()
            moves.append(mine[0] - planted[0])
            # In the bone's own frame: a difference of twist about its own length stays one inside the gap (taken in
            # its parent's frame, it was a turn about where the bone pointed at that end, and slerped between the two
            # ends it swung the bone: a hand-built IK rig's thigh 30 degrees off, its knee behind the leg).
            turns.append(planted[1].inverted() @ mine[1])
            scales.append(Vector([m / p if abs(p) > 1e-9 else 1.0 for m, p in zip(mine[2], planted[2])]))
        if turns[0].dot(turns[1]) < 0.0:
            turns[1].negate()
        corrections[name] = (moves, turns, scales)
    out = {}
    for frame, bones in desired.items():
        if not first <= frame <= last:
            out[frame] = bones
            continue
        w = (frame - first) / span
        row = dict(bones)
        for name in order:
            if frame in (first, last) and name in corrections:
                row[name] = own[frame][name].copy()   # Pin exact authored endpoint matrix (preserves shear).
                continue
            local = _local(bones, name, nearest)
            if name in corrections:
                (move0, move1), (turn0, turn1), (scale0, scale1) = corrections[name]
                place, turn, scale = local.decompose()
                ratio = scale0 * (1.0 - w) + scale1 * w   # A rig's own stretch (Rigify's limbs) met too.
                local = Matrix.LocRotScale(place + move0 * (1.0 - w) + move1 * w, turn @ turn0.slerp(turn1, w),
                                           Vector([a * b for a, b in zip(scale, ratio)]))
            up = nearest[name]
            row[name] = local if up is None else _rigid(row[up]) @ local
        out[frame] = row
    return out


def played_steps(rig, times, work):
    """{time: {bone: matrix}} of ``rig`` as it plays at each of ``times`` (whole or fractional frames) in the job's
    work scene (put back where it was). Steps: one evaluation a time."""
    scene = work.scene
    current, sub = scene.frame_current, scene.frame_subframe
    out = {}
    try:
        for time in times:
            whole = int(math.floor(time))
            work.scene.frame_set(whole, subframe=float(time) - whole)
            evaluated = rig.evaluated_get(bpy.context.evaluated_depsgraph_get())
            out[float(time)] = {pb.name: pb.matrix.copy() for pb in evaluated.pose.bones}
            yield
    finally:
        from . import timer_jobs
        if not timer_jobs.leaving():
            if work.scene is not None:
                work.scene.frame_set(current, subframe=sub)
    return out


def planted_ends(seamed_poses, planted, own, first, last, ends, parents):
    """``seamed_poses`` with each IK limb's end (``ends``: bone names, a hand or a foot) met to the person's at both
    frames by its travel, not by time: its difference from the person's at each end (place and turn, in the armature's
    space) is faded by how far that end has moved in the ``planted`` motion so far, out of all it moves in the gap. A
    planted foot doesn't move, so its correction holds still while it stands and changes only while it swings: a
    fade over time slid a planted Rigify foot 6 cm (2.3.0 lane VM). An end that doesn't move at all in the gap fades
    over time. Its children (``parents``: the planted poses' hierarchy; a toe) keep their place on it."""
    span = float(max(last - first, 1))
    frames = [f for f in sorted(planted) if first <= f <= last]
    out = {f: dict(bones) for f, bones in seamed_poses.items()}
    for end in ends:
        if any(end not in planted[f] for f in frames) or end not in own[first] or end not in own[last]:
            continue
        travel, total = {first: 0.0}, 0.0
        for a, b in zip(frames, frames[1:]):
            total += (planted[b][end].translation - planted[a][end].translation).length
            travel[b] = total
        moves, turns = [], []
        for frame in (first, last):
            place, turn, _ = planted[frame][end].decompose()
            mine_place, mine_turn, _ = own[frame][end].decompose()
            moves.append(mine_place - place)
            turns.append(turn.inverted() @ mine_turn)   # In the end's own frame (see ``seamed``).
        if turns[0].dot(turns[1]) < 0.0:
            turns[1].negate()
        children = [n for n in out[first] if _above(parents, n, end)]
        for frame in frames:
            if frame in (first, last):
                moved = own[frame][end].copy()   # Pin exact authored endpoint matrix (preserves shear).
                for child in children:
                    if child in own[frame]:
                        out[frame][child] = own[frame][child].copy()
                    else:
                        out[frame][child] = _rigid(moved) @ (_rigid(out[frame][end]).inverted() @ out[frame][child])
                out[frame][end] = moved
                continue
            w = travel[frame] / total if total > 1e-4 else (frame - first) / span
            place, turn, _ = planted[frame][end].decompose()
            _, _, scale = out[frame][end].decompose()
            moved = Matrix.LocRotScale(place + moves[0] * (1.0 - w) + moves[1] * w,
                                       turn @ turns[0].slerp(turns[1], w), scale)
            for child in children:   # Where the seam put it relative to the end, on the end's new place.
                out[frame][child] = _rigid(moved) @ (_rigid(out[frame][end]).inverted() @ out[frame][child])
            out[frame][end] = moved
    return out


def _above(parents, name, end):
    """Whether ``end`` is an ancestor of ``name`` in ``parents``."""
    up = parents.get(name)
    while up is not None:
        if up == end:
            return True
        up = parents.get(up)
    return False


def fk_seam_steps(copy, reader, first, last, work):
    """Pose-space seaming + travel-weighted foot grounding for plain FK rigs in Motion In-Between: meets ``reader``'s
    authored poses at ``first`` and ``last`` with C1 smoothstep, holds planted feet stationary via ``planted_ends``,
    solves leg IK cleanly onto the grounded foot targets, and bakes back into FK keys leaving no IK behind. Steps."""
    from . import ik_controls, motion_plant, rig_pose_write
    from .game_rig import role_map
    if ik_controls.limbs(copy) or any(pb.constraints for pb in copy.pose.bones):
        return False
    roles = role_map(copy)[0]
    ends = [roles[side + "Foot"] for side in ("Left", "Right") if side + "Foot" in roles]
    action = copy.animation_data.action if copy.animation_data else None
    if not ends or action is None:
        return False
    frames = list(range(first, last + 1))
    if rig_pose_write.PlainPoses.plain(copy):
        read = rig_pose_write.PlainPoses(copy)
        planted = {}
        for f in frames:
            planted[f] = read(f)
            yield
    else:
        raw = yield from played_steps(copy, frames, work)
        planted = {int(f): bones for f, bones in raw.items()}
    own = own_ends(reader, (first, last), work)
    parents = {b.name: b.parent.name for b in copy.data.bones if b.parent}
    grounded = planted_ends(seamed(planted, first, last, own, parents), planted, own, first, last, ends, parents)
    keyed = [b.name for b in copy.data.bones if b.name in grounded[first]]
    keys = rig_pose_write.Keys(copy)
    for f in frames:
        rig_pose_write.write(copy, grounded[f], f, keyed=keyed, keys=keys)
        yield
    yield from keys.flush_steps()
    before = {b.name for b in copy.data.bones}
    try:
        ik_controls.add_ik_controls(copy)
    except Exception:
        return True
    legs = [limb for limb in ik_controls.limbs(copy) if limb["end"] in ends]
    if legs:
        pole_rest = {
            l["pole"]: copy.data.bones[l["upper"]].matrix_local.to_3x3().inverted() @ (
                copy.data.bones[l["pole"]].head_local - copy.data.bones[l["lower"]].head_local)
            for l in legs if l["pole"]
        }
        anchors = {copy.data.bones[l[k]].parent.name for l in legs for k in ("effector", "pole")
                   if l[k] and copy.data.bones[l[k]].parent}
        for limb in ik_controls.limbs(copy):
            inf = 1.0 if limb["end"] in ends else 0.0
            for c in ik_controls.switches(copy, limb):
                c.influence = inf
                c.keyframe_insert("influence", frame=first)
        ik_keys = rig_pose_write.Keys(copy)
        for limb in legs:
            ctrls = [limb["effector"]] + ([limb["pole"]] if limb["pole"] else [])
            for f in frames:
                pose = grounded[f]
                des = {limb["effector"]: pose[limb["end"]]}
                if limb["pole"]:
                    fb = pose[limb["upper"]].to_3x3() @ pole_rest[limb["pole"]]
                    des[limb["pole"]] = ik_controls.pole_place(limb, pose, pose[limb["lower"]], fb)
                for n in anchors:
                    if n in pose:
                        des[n] = pose[n]
                rig_pose_write.write(copy, des, f, keyed=ctrls, keys=ik_keys)
                yield
        yield from ik_keys.flush_steps()
        yield from motion_plant._bake_legs(copy, action, legs)
    added = {b.name for b in copy.data.bones} - before
    ik_controls._remove(copy)
    motion_plant._drop_curves(copy, added)
    return True
