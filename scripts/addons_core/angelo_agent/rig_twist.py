# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Twist limits on a rig (doc/angelo/rigging.rst, "Twist limits"); the ranges and the clamp are ``twist_limits``.

A range is measured from the joint's role parent (``twist_limits``), which is not the frame Blender's own IK limits
use (the bone's immediate parent, on the bones an IK chain solves), so Angelo keeps its ranges in its own properties on
the role's pose bone (``KEYS``: the role, the switch, the two ends, and whether the rest showed its neutral). The
person edits them in the armature's Twist Limits panel (``rig_twist_ui``) or as the bone's custom properties; Undo and
saving are Blender's. Nothing is evaluated during playback: Retarget clamps each frame it asks for, Pose Body the pose
it asks for, and both read the evaluated rig back and say what is still past.

* ``write(obj)`` gives every role bone its role's range (``twist_limits.ranges``; a forearm's shifted by the rest's
  supination where the bent elbow shows neutral, the whole arc and a mark to check where a straight one does not), and
  puts every bone's properties back if a write fails.
* ``limits(obj, roles)`` is what posing respects: a marked bone's range when its switch is on, nothing when the person
  switched it off, a refusal (``RigError("twist_range")``) when the set is incomplete or unusable; on an unmarked
  bone, Blender's own IK Y limit where it is on and the bone hangs from its role parent's bone itself (the frames
  agree); else the role's range, so a rig nobody set limits on still keeps a body's twist (as the swing cones do).
* ``Prepared`` reads a rig once per bake; ``clamp_desired`` shapes the pose asked for: each role turned back within
  its range against its role parent as the request stands, each hold checked, before anything is written. What the
  rig's own constraints or controls then make of it is not assumed: ``outside`` reads the evaluated rig and names the
  roles past their range and by how much (``past``), and callers report only that.
"""

import math

from mathutils import Matrix, Vector

from . import rig_pose_write, skeleton_profiles, twist_limits
from .rig_twist_read import (_q, evaluated, joint_bone, joint_bones, named, outside, past,  # noqa: F401
                             read_note, reads_controls, unmeasured_lines)

ROLE_KEY, ON_KEY, MIN_KEY, MAX_KEY = "angelo_twist_role", "angelo_twist_on", "angelo_twist_min", "angelo_twist_max"
CHECK_KEY = "angelo_twist_check"   # The rest showed no neutral (a straight elbow): the range is the whole arc.
KEYS = (ROLE_KEY, ON_KEY, MIN_KEY, MAX_KEY, CHECK_KEY)
STRAIGHT = math.radians(10.0)    # An elbow bent less than this at rest shows no flexion plane.
FULL = 2.0 * math.pi - math.radians(1.0)   # A stored range spans less than a full turn (its two ends stay apart).





def tree(roles):
    """(order, parent): the body roles parents first, each with its nearest present role above."""
    order = [r for r in skeleton_profiles.ROLE_PARENT if r in roles and r != "Root"]
    parent = {}
    for role in order:
        p = skeleton_profiles.ROLE_PARENT.get(role)
        while p is not None and (p not in roles or p == "Root"):
            p = skeleton_profiles.ROLE_PARENT.get(p)
        parent[role] = p
    return order, parent


def _thumb_side(roles, side, head, flat):
    """The palm's thumb side: from the little (or ring) finger's knuckle to the index finger's, when the thumb is on
    that side of them; None when the hand shows no thumb or disagrees with itself."""
    thumb = roles.get(side + "ThumbMetacarpal") or roles.get(side + "ThumbProximal")
    index = roles.get(side + "IndexProximal")
    far = roles.get(side + "LittleProximal") or roles.get(side + "RingProximal")
    if not (thumb and index and far):
        return None
    line = flat(head(index) - head(far))
    if line.length < 1e-9 or line.dot(flat(head(thumb) - head(far))) <= 0.0:
        return None
    return line


def _forearm(obj, roles):
    """({role: (low, high)}, {roles to check}) for each side's pronating bones, read in the armature's own frame (the
    object's scale cannot bend the angles; where its transform mirrors, a left arm is a right one there). A bent elbow
    (``STRAIGHT`` or more) shows neutral in its flexion plane, and with the hand's thumb side gives the rest's
    supination: the range shifts by it. A straight elbow, a hand that shows no thumb side, or no forearm to read gives
    no neutral (the hand's turn at rest could be the forearm's or the upper arm's roll, in any split), so the range is
    the provisional whole arc (``twist_limits.unclear_range``) and the bones are marked for the person to set."""
    bones = obj.data.bones
    mirrored = obj.matrix_world.to_3x3().determinant() < 0.0
    out, check = {}, set()

    def head(name):
        return bones[name].head_local
    for side in ("Left", "Right"):
        upper, lower, hand = (roles.get(side + part) for part in ("UpperArm", "LowerArm", "Hand"))
        parts = [side + part for part in twist_limits.FOREARM if roles.get(side + part)]
        distal = head(hand) - head(lower) if lower and hand else None
        if distal is None or distal.length < 1e-9:   # No forearm to read: whatever pronates has no neutral either.
            for role in parts:
                out[role] = twist_limits.unclear_range()
                check.add(role)
            continue
        axis = distal.normalized()

        def flat(v, axis=axis):
            return v - axis * v.dot(axis)
        back = flat(head(upper) - head(lower)) if upper else None   # Bending further brings it toward the upper arm.
        bent = back is not None and back.length > math.sin(STRAIGHT) * (head(upper) - head(lower)).length
        thumb_side = _thumb_side(roles, side, head, flat)
        sense = ("Right" if side == "Left" else "Left") if mirrored else side
        rest = twist_limits.rest_supination(sense, tuple(distal), tuple(back), tuple(thumb_side)) \
            if bent and thumb_side is not None else None
        for role in parts:
            if rest is None:
                out[role] = twist_limits.unclear_range()
                check.add(role)
            else:
                bone_y = bones[roles[role]].matrix_local.to_3x3().col[1]
                out[role] = twist_limits.forearm_range(sense, rest, tuple(bone_y), tuple(distal))
    return out, check


def defaults(obj, roles):
    """({role: (low, high)}, {roles to check}): the role ranges for this rig (the forearm's from its rest)."""
    forearm, check = _forearm(obj, roles)
    return twist_limits.ranges(roles, forearm=forearm), check


def _native(obj, name, parent_name):
    """Blender's own IK Y limit as a role range, where its frame is the role's: the bone hangs from its role parent's
    bone itself."""
    pb = obj.pose.bones.get(name)
    bone = obj.data.bones.get(name)
    if pb is None or not pb.use_ik_limit_y or bone is None or bone.parent is None or bone.parent.name != parent_name:
        return None
    return (pb.ik_min_y, pb.ik_max_y)


def _number(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)


def _stored_range(pb, name, role):
    """A marked bone's (low, high) when its switch is on, None when off. Refuses (``RigError("twist_range", bone)``)
    a set the bone's Custom Properties editor left incomplete or unusable: the role missing or another's, the switch
    not a switch, an end missing or not a finite number, the rest outside the range, a full turn or more."""
    from .rig_edit import RigError
    on, low, high = pb.get(ON_KEY), pb.get(MIN_KEY), pb.get(MAX_KEY)
    if pb.get(ROLE_KEY) != role or not isinstance(on, (bool, int)) or isinstance(on, float):
        raise RigError("twist_range", name)
    if not (_number(low) and _number(high)) or not low <= 0.0 <= high or high - low >= FULL:
        raise RigError("twist_range", name)
    return (float(low), float(high)) if on else None


def measurable(roles, ranges):
    """The roles of ``ranges`` a read-back can measure: those with a role parent to measure against (``tree``). One
    rule for what is sampled, counted and reported (Retarget, Pose Body, ``Prepared.read_kind``)."""
    parent = tree(roles)[1]
    return {role for role in ranges if parent.get(role) is not None}


def limits(obj, roles):
    """{role: (low, high)}: the person's where marked (none when switched off), Blender's own IK Y limit where its
    frame agrees, else the role's. Checked before any caller changes anything (``_stored_range``): a bone with any of
    ``KEYS`` is marked, and must hold a whole, usable set."""
    out, _ = defaults(obj, roles)
    _, parent = tree(roles)
    for role, name in roles.items():
        pb = obj.pose.bones.get(name)
        if pb is None or role not in parent:
            continue
        if any(key in pb.keys() for key in KEYS):
            own = _stored_range(pb, name, role)
            if own is None:
                out.pop(role, None)
            else:
                out[role] = own
            continue
        native = _native(obj, name, roles.get(parent[role])) if parent[role] else None
        if native is not None:
            out[role] = twist_limits.ranges([role], stored={role: native})[role]
    return out


HOLDER = "_angelo_twist_restore"   # A temporary group on a pose bone (with a free suffix): a failed write's copy.


def _hold(pb, ledger):
    """Copy the bone's twist keys, losslessly (Blender's own group merge: values, types, UI data and flags), into a new
    temporary group on the bone under a name no property has, recorded in ``ledger`` ({bone: name}) the moment it
    exists, so cleanup removes only what this write made."""
    group = pb.id_properties_ensure()
    if not any(key in group for key in KEYS):
        return
    name, n = HOLDER, 0
    while name in group:
        n += 1
        name = "%s_%d" % (HOLDER, n)
    group[name] = {}
    ledger[pb.name] = name
    _copy_into(group[name], group)


def _copy_into(holder, group):
    """Copy ``group``'s twist keys into ``holder``: every member through the group merge, then all but the keys
    removed."""
    holder.update(group)
    for key in [k for k in holder.keys() if k not in KEYS]:
        del holder[key]


def _put_back(pb, ledger):
    """Put the bone's twist keys back from its snapshot (none taken: it had none, so none stay)."""
    group = pb.id_properties_ensure()
    for key in KEYS:
        if key in group:
            del group[key]
    name = ledger.get(pb.name)
    if name is not None and name in group:
        group.update(group[name])
        del group[name]


def _angle(pb, key, value, low, high):
    pb[key] = value
    pb.id_properties_ui(key).update(subtype='ANGLE', min=low, max=high, soft_min=low, soft_max=high)


def write(obj, roles=None):
    """Give ``obj``'s role bones their role ranges, switched on, replacing whatever was there (a broken set included),
    and clear every other bone's twist keys (a stale set from a role the bone no longer plays would block posing).
    Returns ({role: (low, high)}, {roles to check}, the number of other bones cleared); when the role scan fails (no
    bones, or more than it reads) nothing is written or cleared and nothing is returned. An armature linked from another
    file or overridden from a library is refused (``RigError("twist_not_local")``); everything is read before the first
    write, and a write that fails puts every touched bone's keys back exactly as they were."""
    from .rig_edit import RigError
    if obj.library is not None or obj.override_library is not None:
        raise RigError("twist_not_local", obj.name)
    if roles is None:
        from .game_rig import role_map
        from .skeleton_facts import FactsError
        try:
            roles, _, _ = role_map(obj)
        except FactsError:   # No roles could be read (no bones, or more than are read): nothing is touched, since
            return {}, set(), 0   # a stale set can be told from a saved one only by a scan that succeeded (audit #304).
    roles = {r: n for r, n in roles.items() if r != "Root" and n in obj.pose.bones}
    ranges, check = defaults(obj, roles)
    writing = {roles[role]: role for role in ranges}
    touched = [pb for pb in obj.pose.bones if pb.name in writing or any(key in pb.keys() for key in KEYS)]
    cleared = sum(1 for pb in touched if pb.name not in writing)
    ledger = {}
    try:   # Snapshots first: a failure here removes only the scratch groups this write made, nothing of the person's.
        for pb in touched:
            _hold(pb, ledger)
    except Exception:
        for name, key in ledger.items():
            if key in obj.pose.bones[name].keys():
                del obj.pose.bones[name][key]
        raise
    try:   # Every snapshot complete: a failure from here puts every touched bone back from its own.
        for pb in touched:
            for key in KEYS:   # A broken or stale set goes whole.
                if key in pb.keys():
                    del pb[key]
            role = writing.get(pb.name)
            if role is None:
                continue
            low, high = ranges[role]
            pb[ROLE_KEY] = role
            _angle(pb, MIN_KEY, max(low, -FULL), -FULL, 0.0)
            _angle(pb, MAX_KEY, min(high, FULL), 0.0, FULL)
            pb[CHECK_KEY] = role in check
            pb[ON_KEY] = True
    except Exception:
        for pb in touched:
            _put_back(pb, ledger)
        raise
    for name, key in ledger.items():
        del obj.pose.bones[name][key]
    return ranges, check, cleared


def marked(obj):
    """[(bone name, role)] of the bones Set Twist Limits marked, in the armature's order."""
    return [(b.name, obj.pose.bones[b.name][ROLE_KEY]) for b in obj.data.bones
            if b.name in obj.pose.bones and isinstance(obj.pose.bones[b.name].get(ROLE_KEY), str)]


SOLVING = ('IK', 'SPLINE_IK')   # Constraints that pose the bones of their chain, not only their owner.


class Prepared:
    """What clamping and reading back need of a rig, read once for a whole bake or pose: the role tree, each role's
    rest turn from its role parent, the ranges, ``write`` (the roles this caller writes; any other keeps its own values
    and moves with its parent), ``verify`` (the roles read back: by default the written ones) and the twist each role
    read on the frame before (``previous``, a bake's continuity through the half-turn seam); ``reading`` gives the
    bones read back."""

    def __init__(self, obj, roles, ranges, write=None, verify=None):
        self.obj, self.roles, self.ranges = obj, roles, dict(ranges)
        self.order, self.parent = tree(roles)
        self.write = set(roles) if write is None else set(write)
        self.verify = set(self.write) if verify is None else set(verify)
        bones = obj.data.bones
        self.rest_rel = {role: _q(bones[roles[p]].matrix_local.inverted() @ bones[roles[role]].matrix_local)
                         for role, p in self.parent.items() if p is not None}
        self._rest_pairs = {}
        self.previous = {}

    def reading(self):
        """({role: the bone read as its own joint}, {role: the bone read as the frame of the joints below it},
        {role: its rest turn from its role parent's frame bone}) (``joint_bones``: from the armature's data and names
        alone; on a Rigify-generated rig the joints its controls turn, else the role bones), the rest turns kept per
        pair of bones."""
        bones = self.obj.data.bones
        own, frame = {}, {}
        for role in self.order:
            own[role], frame[role] = joint_bones(self.obj, self.roles[role])
        rest = {}
        for role, p in self.parent.items():
            if p is None:
                continue
            pair = (frame[p], own[role])
            if pair not in self._rest_pairs:
                self._rest_pairs[pair] = _q(bones[pair[0]].matrix_local.inverted() @ bones[pair[1]].matrix_local)
            rest[role] = self._rest_pairs[pair]
        return own, frame, rest

    def read_kind(self):
        """What a read-back of this request measures: "none" when no joint is (no range on a ``verify`` role with a
        parent), "controls" when some measured joint or its reference is read on a Rigify original (``joint_bones``),
        else "bones"."""
        measured = self.verify & measurable(self.roles, self.ranges)
        if not measured:
            return "none"
        own, frame, _ = self.reading()
        through = any(own[r] != self.roles[r] or frame[self.parent[r]] != self.roles[self.parent[r]] for r in measured)
        return "controls" if through else "bones"


def _rolled(entry, angle):
    """A request entry turned by ``angle`` about its own length (its Y column): where it points, its position and its
    scale stay."""
    old = entry[1] if isinstance(entry, tuple) else entry
    axis = old.to_3x3() @ Vector((0.0, 1.0, 0.0))
    new = (Matrix.Rotation(angle, 3, axis.normalized()) @ old.to_3x3()).to_4x4()
    new.translation = old.translation
    return (entry[0], new) if isinstance(entry, tuple) else new   # Its kind ("rotation", "turned") kept.


def clamp_desired(prepared, desired, keep=(), left=None):
    """Turn the role bones of the requested pose ``desired`` ({bone: armature-space Matrix or ("rotation", Matrix)}, as
    ``rig_pose_write.write`` takes) back within the prepared ranges, in place. A written role's twist is measured
    against its role parent as the request stands (a role this caller does not write keeps its own values and stands
    where the armature's own hierarchy puts it, ``rig_pose_write.chain``), so its reference moves only with the one
    written role, if any, that is the nearest written bone at or above its reference bone (``_depends``): the roles form
    trees hanging from fixed references or from cycles of references. Each cycle is settled first, passes over its roles
    until a pass moves nothing, and kept only when it so settles with every role of it within range; otherwise all of it
    goes back as asked (what the rig then still turns past a range is reported by the read-back, ``past``). A cycle of n
    roles costs at most ``CYCLE_PASSES`` * n passes of n holds, each one walk of the armature
    (``rig_pose_write.chain``); cycles are rare (a clavicle hanging below an arm). Every other role is then held once,
    after the role its reference moves with, against that final reference: rolled back within range about its own length
    (where it points, its position and its scale stay as asked), which always stands. A role's twist is read continuing
    from the frame before (``previous``: the request's own twist against its final reference, never the held value, so a
    turn that winds past the seam stays continuous). ``keep`` roles are only checked. This shapes the pose asked for:
    what a rig's own constraints or controls then make of it is read back (``past``), never assumed. Returns the roles
    whose entry was changed and stands within range; ``left`` receives the roles still past their range in the request
    as it ends."""
    if not prepared.ranges:
        return []
    obj, roles, parent, ranges = prepared.obj, prepared.roles, prepared.parent, prepared.ranges
    keep = set(keep)
    written = {r for r in prepared.order if r in prepared.write and roles[r] in desired}
    holdable = [r for r in prepared.order
                if r in written and r not in keep and r in ranges and parent.get(r) is not None]
    asked = {r: desired[roles[r]] for r in holdable}
    pose = [None]

    def rotation_of(role, entry=None):
        if entry is None:
            entry = desired.get(roles[role])
        if role in written:
            return _q(entry[1] if isinstance(entry, tuple) else entry)
        if pose[0] is None:
            pose[0] = rig_pose_write.chain(obj, desired)
        return _q(pose[0][roles[role]])

    def twist_of(role, entry=None):
        base = twist_limits.qmul(rotation_of(parent[role]), prepared.rest_rel[role])
        return twist_limits.twist_angle(twist_limits.qmul(twist_limits.conj(base), rotation_of(role, entry)))

    def put(role, entry):
        if not _same(entry, desired[roles[role]]):
            desired[roles[role]] = entry
            pose[0] = None
            return True
        return False

    def hold(role):
        low, high = ranges[role]
        rep, wanted = twist_limits.hold(twist_of(role, asked[role]), low, high, prepared.previous.get(role))
        return put(role, _rolled(asked[role], wanted - rep) if abs(wanted - rep) > 1e-9 else asked[role])

    depends = _depends(obj, roles, parent, holdable, desired)
    cycles, order = _cycles(holdable, depends)
    stuck, cycle_of = set(), {r: c for c in cycles for r in c}
    for cycle in cycles:
        settled = False
        for _ in range(CYCLE_PASSES * len(cycle)):
            if not any([hold(role) for role in cycle]):
                settled = True
                break
        if not settled or any(not twist_limits.inside(twist_of(r), ranges[r][0] - 1e-4, ranges[r][1] + 1e-4)
                              for r in cycle):
            stuck.update(cycle)   # No settled state within range: restored as asked; the read-back reports the rest.
    while True:
        for role in cycle_of:
            if role in stuck:
                put(role, asked[role])
        for role in order:   # Each after the role its reference moves with: against its final reference.
            if role in stuck:
                put(role, asked[role])
            else:
                hold(role)
        still = _past_in(prepared, desired, written)
        failed = [r for r in holdable if r in still and r not in stuck and not _same(desired[roles[r]], asked[r])]
        if not failed:   # A hold against a final reference stands; anything else goes back as asked (a cycle whole)
            break        # and the roles after it are held again around it.
        for role in failed:
            stuck.update(cycle_of.get(role, [role]))
    for role in prepared.order:   # The next frame reads each request on from its twist against the final reference.
        if role in ranges and parent.get(role) is not None:
            prepared.previous[role] = twist_limits.hold(twist_of(role, asked.get(role)), *ranges[role],
                                                        prepared.previous.get(role))[0]
    if left is not None:
        left[:] = [r for r in prepared.order if r in still]
    return [r for r in holdable if r not in still and not _same(desired[roles[r]], asked[r])]


CYCLE_PASSES = 4   # Passes per role of a cycle of references before it counts as not settling.


def _depends(obj, roles, parent, holdable, desired):
    """{role: the held role its reference moves with, or None}: the nearest bone at or above the role parent's bone
    that the request writes (``rig_pose_write.chain`` places every other bone from its parent), when that bone is a
    held role's; a reference below no written bone, or below one this caller holds fixed, does not move."""
    by_bone = {roles[r]: r for r in holdable}
    bones, out = obj.data.bones, {}
    for role in holdable:
        bone = bones[roles[parent[role]]]
        while bone is not None and bone.name not in desired:
            bone = bone.parent
        out[role] = by_bone.get(bone.name) if bone is not None else None
    return out


def _cycles(holdable, depends):
    """([cycles of references, each a list in walk order], every other held role after the role it depends on)."""
    state, cycles = {}, []
    for start in holdable:
        path, role = [], start
        while role is not None and role not in state:
            state[role] = "open"
            path.append(role)
            role = depends[role]
        if role is not None and state.get(role) == "open":
            members = set(path[path.index(role):])
            cycles.append([r for r in holdable if r in members])
        for r in path:
            state[r] = "done"
    in_cycle = {r for c in cycles for r in c}
    order, placed = [], set()

    def place(role):
        if role in placed or role in in_cycle:
            return
        if depends[role] is not None:
            place(depends[role])
        placed.add(role)
        order.append(role)
    for role in holdable:
        place(role)
    return cycles, order


def _same(a, b, tol=1e-9):
    """Whether two request entries are the same matrix (and kind)."""
    if isinstance(a, tuple) != isinstance(b, tuple):
        return False
    ma, mb = (a[1], b[1]) if isinstance(a, tuple) else (a, b)
    return all(abs(x - y) <= tol for ra, rb in zip(ma, mb) for x, y in zip(ra, rb))


def _past_in(prepared, desired, written, slack=1e-4):
    """The roles past their range in the request ``desired`` as it stands: written roles as asked, the others where the
    hierarchy puts them."""
    obj, roles = prepared.obj, prepared.roles
    pose = rig_pose_write.chain(obj, desired)
    rotation = {}
    for role in prepared.order:
        entry = desired.get(roles[role])
        rotation[role] = _q((entry[1] if isinstance(entry, tuple) else entry) if role in written else pose[roles[role]])
    ranges = {r: (low - slack, high + slack) for r, (low, high) in prepared.ranges.items()}
    found = []
    twist_limits.clamp(prepared.order, prepared.parent, prepared.rest_rel, rotation, ranges,
                       keep=set(prepared.order), left=found)
    return set(found)
