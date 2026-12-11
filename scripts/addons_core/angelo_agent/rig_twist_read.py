# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Reading twist back from the evaluated rig (doc/angelo/rigging.rst, "Twist limits"), for ``rig_twist``: which bone
is read as each joint (``joint_bone``: on a Rigify-generated rig, the joint its controls turn), whether the working view
layer evaluated the rig (``evaluated``), and how far past its range each joint is (``past``). ``rig_twist`` re-exports
these.
"""

import math

from mathutils import Matrix

from . import twist_limits


FRAME_EPS = 1e-6   # Blender's native Swing Twist (Y) mode uses the same share (constraint.cc, TWIST_FRAME_EPS).
MIN_SIZE = 1.1754943508222875e-38   # The smallest normal float (FLT_MIN): a smaller basis cannot be rescaled.
HALF_TURN_EPS = 1e-10   # w^2 + y^2 of a local rotation below this: a half-turn swing, the twist undefined (native too).


def frame_q(matrix):
    """The rotation of a bone's frame anchored on its length, or None where it is undefined, by the native mode's own
    rule (constraint.cc ``twist_frame_y``): the basis rescaled by its largest absolute component (undefined when that
    is under the smallest normal float or not finite), then Y along its Y column, X its X column with the Y part taken
    out (or, where that vanishes, Y x Z), Z completing them; undefined where the Y column, or both X candidates, are
    shorter than ``FRAME_EPS`` (a uniformly small basis keeps its frame). A scaled or sheared basis keeps the axis the
    bone points along."""
    m = matrix.to_3x3()
    size = max(abs(m[i][j]) for i in range(3) for j in range(3))
    if not (MIN_SIZE <= size < math.inf):
        return None
    cols = [m.col[i] / size for i in range(3)]
    if not cols[1].length >= FRAME_EPS:
        return None
    y = cols[1].normalized()
    x = cols[0] - y * cols[0].dot(y)
    if not x.length >= FRAME_EPS:
        x = y.cross(cols[2])
        if not x.length >= FRAME_EPS:
            return None
    x.normalize()
    q = Matrix((x, y, x.cross(y))).transposed().to_quaternion()
    return (q.w, q.x, q.y, q.z)


def _q(matrix):
    """``frame_q``, or where that is undefined the nearest frame there is (the solver needs one)."""
    q = frame_q(matrix)
    if q is not None:
        return q
    m = matrix.to_3x3()
    y = m.col[1].normalized()
    x = m.col[0] - y * m.col[0].dot(y)
    if x.length < 1e-12:
        x = y.cross(m.col[2])
    x.normalize()
    q = Matrix((x, y, x.cross(y))).transposed().to_quaternion()
    return (q.w, q.x, q.y, q.z)


def reads_controls(obj):
    """Whether ``obj`` is a Rigify-generated rig (its armature carries the generator's ``rig_id``): its ``ORG-`` bones
    are the joint skeleton its FK and IK controls turn, while its ``DEF-`` bones spread a limb's turn over twist
    segments (measured on a generated Rigify human, FK upper arm, forearm and hand each turned 60: the ``ORG-`` chain
    reads 60, 60, 60, the ``DEF-`` chain 55, 92, 31)."""
    return bool(obj.data.get("rig_id"))


def joint_bones(obj, name):
    """(the bone read as role bone ``name``'s own joint, the bone read as the frame of the joints below it): on a
    Rigify-generated rig (``reads_controls``) a ``DEF-`` role bone with an ``ORG-`` original is read on that original,
    the joint its FK and IK controls turn (a tweak control's own roll of the deforming bones is not included); on
    any other rig, and for a bone with no original, the role bone itself. Decided by name and the generator's mark
    alone, never inferred from constraints or sampled poses."""
    org = "ORG-" + name[4:]
    if name.startswith("DEF-") and org in obj.data.bones and reads_controls(obj):
        return org, org
    return name, name


def joint_bone(obj, name):
    """The bone read as role bone ``name``'s own joint (``joint_bones``)."""
    return joint_bones(obj, name)[0]


def read_note(rig, read):
    """[the report line saying what a twist read-back of ``rig`` measured] when that needs saying: ``read`` is a
    receipt's ``twist_read`` (``Prepared.read_kind``), "controls" when at least one joint measured, or the joint it was
    measured against, was read on its Rigify original. Both stated limits are named, scoped to those originals
    (doc/angelo/rigging.rst, "Twist limits")."""
    from .rig_edit import Note
    from .ui_text import rpt_
    if read != "controls":
        return []
    return [Note(rpt_("{rig}'s twist was read on the joints its FK and IK controls turn, wherever a joint has a "
                      "Rigify original: on those, neither a tweak control's own roll nor a deforming bone edited to "
                      "turn apart from its original is included", rig=rig.name))]


def unmeasured_lines(bones):
    """[the report line naming ``bones``, whose twist the read-back could not measure] when there are any: a frame
    collapsed to nothing or a half-turn swing leaves the twist undefined (``past``), so it is never claimed held."""
    from .ui_text import list_join, rpt_
    if not bones:
        return []
    return [rpt_("Twist could not be measured on: {bones} (a bone scaled to nothing or swung a half turn)",
                 bones=list_join(sorted(bones)))]


def evaluated(obj):
    """``obj`` as the working view layer's depsgraph evaluated it now, or None when its pose there can't be taken as
    current: not in that depsgraph (only another scene or an excluded collection holds it), or not visible in the view
    layer, since the depsgraph skips evaluating what nothing visible needs. Called at each time read back (visibility
    can be animated)."""
    import bpy
    found = obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
    return found if found.is_evaluated and obj.visible_get() else None


def past(prepared, slack=math.radians(0.5), rig=None, unmeasured=None):
    """{role: degrees past its range} for the ``verify`` roles whose twist on the evaluated rig (each role's own joint
    bone against its role parent's frame bone, ``joint_bones``, as evaluated) is past it by more than ``slack``, any
    representation of the angle counting; None when the rig is not evaluated in the working view layer
    (``evaluated``). ``rig``: its evaluated object, when the caller verified it already. A role whose twist is
    undefined there (either frame undefined, ``frame_q``, or a half-turn swing), where the native mode holds nothing
    either, is never claimed within range: it is added to ``unmeasured`` (a set) when given."""
    rig = rig if rig is not None else evaluated(prepared.obj)
    if rig is None:
        return None
    own, frame, rest = prepared.reading()
    found = {}
    for role, (low, high) in prepared.ranges.items():
        p = prepared.parent.get(role)
        if role not in prepared.verify or p is None:
            continue
        parent_q, own_q = frame_q(rig.pose.bones[frame[p]].matrix), frame_q(rig.pose.bones[own[role]].matrix)
        local = None
        if parent_q is not None and own_q is not None:
            base = twist_limits.qmul(parent_q, rest[role])
            local = twist_limits.qmul(twist_limits.conj(base), own_q)
        if local is None or local[0] * local[0] + local[2] * local[2] < HALF_TURN_EPS:
            if unmeasured is not None:
                unmeasured.add(role)
            continue
        theta = twist_limits.twist_angle(local)
        rep = twist_limits.nearest(theta, low - slack, high + slack)
        if not low - slack <= rep <= high + slack:
            found[role] = math.degrees(max(low - rep, rep - high))
    return found


def outside(prepared, slack=math.radians(0.5)):
    """The roles ``past`` names, in walk order (none when nothing could be read back)."""
    found = past(prepared, slack) or {}
    return [r for r in prepared.order if r in found]


def named(degrees):
    """{bone: degrees past} as a report's list: "bone (12°)", the worst first."""
    return ["%s (%d°)" % (bone, max(1, round(d))) for bone, d in sorted(degrees.items(), key=lambda item: -item[1])]


def _thumb_side(roles, side, head, flat):
    """The palm's thumb side: from little/ring knuckle to index knuckle, when the thumb agrees."""
    thumb = roles.get(side + "ThumbMetacarpal") or roles.get(side + "ThumbProximal")
    index = roles.get(side + "IndexProximal")
    far = roles.get(side + "LittleProximal") or roles.get(side + "RingProximal")
    if not (thumb and index and far):
        return None
    line = flat(head(index) - head(far))
    if line.length < 1e-9 or line.dot(flat(head(thumb) - head(far))) <= 0.0:
        return None
    return line


def forearm_ranges(obj, roles, straight):
    """({role: (low, high)}, {roles to check}) for each side's pronating bones, symmetrizing the elbow-bend
    threshold across Left/Right pairs when both arms have nearly identical rest bend angles (symmetric T/A poses)."""
    bones = obj.data.bones
    mirrored = obj.matrix_world.to_3x3().determinant() < 0.0
    out, check = {}, set()

    def head(name):
        return bones[name].head_local

    info = {}
    for side in ("Left", "Right"):
        upper, lower, hand = (roles.get(side + part) for part in ("UpperArm", "LowerArm", "Hand"))
        parts = [side + part for part in twist_limits.FOREARM if roles.get(side + part)]
        distal = head(hand) - head(lower) if lower and hand else None
        if distal is None or distal.length < 1e-9:
            info[side] = None
            for role in parts:
                out[role] = twist_limits.unclear_range()
                check.add(role)
            continue
        axis = distal.normalized()

        def flat(v, axis=axis):
            return v - axis * v.dot(axis)

        back = flat(head(upper) - head(lower)) if upper else None
        u_len = (head(upper) - head(lower)).length if upper else 0.0
        bend = math.asin(min(1.0, back.length / u_len)) if (back is not None and u_len > 1e-9) else 0.0
        thumb_side = _thumb_side(roles, side, head, flat)
        sense = ("Right" if side == "Left" else "Left") if mirrored else side
        info[side] = (parts, distal, back, bend, thumb_side, sense)

    # Symmetrize straight-elbow decision across L/R when both arms share a symmetric rest bend (within 2.5 deg).
    bends = {s: info[s][3] for s in ("Left", "Right") if info.get(s) is not None}
    sym_bend = (0.5 * (bends["Left"] + bends["Right"])
                if len(bends) == 2 and abs(bends["Left"] - bends["Right"]) <= math.radians(2.5) else None)
    for side in ("Left", "Right"):
        entry = info.get(side)
        if entry is None:
            continue
        parts, distal, back, bend, thumb_side, sense = entry
        eff_bend = sym_bend if sym_bend is not None else bend
        bent = back is not None and eff_bend > straight
        rest = (twist_limits.rest_supination(sense, tuple(distal), tuple(back), tuple(thumb_side))
                if bent and thumb_side is not None else None)
        for role in parts:
            if rest is None:
                out[role] = twist_limits.unclear_range()
                check.add(role)
            else:
                bone_y = bones[roles[role]].matrix_local.to_3x3().col[1]
                out[role] = twist_limits.forearm_range(sense, rest, tuple(bone_y), tuple(distal))
    return out, check
