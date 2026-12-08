# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Twist limits while the person poses by hand (doc/angelo/rigging.rst, "Twist limits"), opt-in.

Each marked bone (``rig_twist.marked``) whose parent is its role parent's bone (from the armature's whole role map,
hips and clavicles included) and that inherits its parent's rotation gets a Limit Rotation in its Swing Twist (Y) mode
(``use_swing_twist_y``: the twist about the bone's own length taken apart from the swing, so it holds when the joint
bends past a right angle, where an Euler Y limit flips half a turn), in local space, which is then exactly the frame
the ranges are measured in. It sits before Angelo's IK follow constraints, so it limits the bone's own (FK) turn and IK
still places what it solves. Its range and switch are driven from the bone's own twist properties by simple-expression
drivers, which Blender evaluates natively (no Python while posing), so an edit in the Twist Limits panel holds at once.
A constraint is this feature's when it carries the feature's mark (``is_twist_posing_limit``, ``owned``), whatever it is
named or however edited; every copy of constraints alone (without the drivers) drops the mark, so it is the person's
own; a copy of the whole armature keeps it. The limit does not stop the Rotate tool itself (Affect Transform does not apply in this mode): the evaluated
pose holds it. A bone whose parent is another bone (a twist segment, a helper), that does not inherit
rotation, or that Angelo's read-back measures through another bone (an ``ORG-`` stand-in or a segment, on either side)
is measured in another frame: it is skipped and named.
"""

import math

import bpy

from . import rig_twist

NAME = "Angelo Twist Limit"
# The switch drives the influence, and the influence also reads both endpoints (``GUARDS``): a deleted switch or
# endpoint switches the limit off through its variable's fallback, so no stand-in angle ever reaches the range.
_MISSING = 1e9   # A fallback no stored endpoint can be (a usable range is within a full turn of zero).
DRIVEN = (("min_y", rig_twist.MIN_KEY, "v", -math.pi), ("max_y", rig_twist.MAX_KEY, "v", math.pi),
          ("influence", rig_twist.ON_KEY, "v != 0 and lo > -500000000 and hi < 500000000", 0.0))
GUARDS = {"influence": (("lo", rig_twist.MIN_KEY, -_MISSING), ("hi", rig_twist.MAX_KEY, _MISSING))}


def _path(bone, key):
    return 'pose.bones["%s"]["%s"]' % (bpy.utils.escape_identifier(bone), bpy.utils.escape_identifier(key))


def eligible(obj):
    """([(bone, role)] the posing limit can go on, [bones skipped]): a marked bone qualifies when its parent is its
    role parent's bone in the armature's whole role map, it inherits that parent's rotation, and Angelo's read-back
    reads that very pair (``rig_twist.joint_bones``: the bone as its own joint, the parent as its own frame), so the
    native limit and the read-back measure the same thing. Refuses
    (``RigError("twist_range", bone)``) a marked bone whose stored range is unusable; a rig whose roles cannot be read
    (more bones than are read) raises ``skeleton_facts.FactsError``, so nothing is decided from a failed scan."""
    from .game_rig import role_map
    marked = rig_twist.marked(obj)
    if not marked:
        return [], []
    roles = {r: n for r, n in role_map(obj)[0].items() if r != "Root" and n in obj.pose.bones}
    _, parent = rig_twist.tree(roles)
    ok, skipped = [], []
    for bone, role in marked:
        rig_twist._stored_range(obj.pose.bones[bone], bone, role)
        p = parent.get(role)
        data = obj.data.bones[bone]
        same = (p is not None and rig_twist.joint_bones(obj, bone)[0] == bone
                and rig_twist.joint_bones(obj, roles[p])[1] == roles[p])
        if roles.get(role) == bone and p is not None and data.parent is not None and data.parent.name == roles[p] \
                and data.use_inherit_rotation and same:
            ok.append((bone, role))
        elif roles.get(role) == bone and p is not None:
            skipped.append(bone)
    return ok, skipped


def owned(obj):
    """[(pose bone, constraint)] this feature made on ``obj``: Limit Rotations carrying its mark, whatever is edited or
    removed of them (its drivers included: Reset gives back the ones missing). Every copy of a constraint alone
    (Duplicate, Copy to Selected, Copy Constraints to Selected Bones, Link Constraints, an Edit Mode duplicate) drops
    the mark, so such a copy is the person's own; a copy of the whole armature keeps it, with its drivers."""
    return [(pb, c) for pb in obj.pose.bones for c in pb.constraints
            if c.type == 'LIMIT_ROTATION' and getattr(c, "is_twist_posing_limit", False)]


def enabled(obj):
    """Whether any bone of ``obj`` carries the posing limit (``owned``)."""
    return bool(owned(obj))


def is_ours(obj, constraint=None, data_path=""):
    """Whether a constraint, or a driver's data path, is the posing limit's (``owned``), not a rig's own control."""
    for _pb, c in owned(obj):
        if constraint is not None and c == constraint:
            return True
        if data_path and any(data_path == c.path_from_id(prop) for prop, _, _, _ in DRIVEN):
            return True
    return False


def _drop(pb, c):
    for prop, _, _, _ in DRIVEN:
        c.driver_remove(prop)
    pb.constraints.remove(c)


def remove(obj):
    """Remove every posing limit (``owned``) and its drivers from ``obj``; returns how many."""
    found = owned(obj)
    for pb, c in found:
        _drop(pb, c)
    return len(found)


def _before_ik(pb, c):
    """Move ``c`` before Angelo's IK follow constraints on its bone: it limits the bone's own turn, IK places last."""
    from .ik_controls import OURS
    first = next((i for i, other in enumerate(pb.constraints) if other.name in OURS), None)
    at = list(pb.constraints).index(c)
    if first is not None and first < at:
        pb.constraints.move(at, first)


def _variable(driver, obj, bone, name, key, fallback):
    var = driver.variables.new()
    var.name, var.type = name, 'SINGLE_PROP'
    target = var.targets[0]
    target.id_type, target.id = 'OBJECT', obj
    target.data_path = _path(bone, key)
    target.use_fallback_value, target.fallback_value = True, fallback


def _drive(obj, bone, c):
    """Give ``c`` each of this feature's drivers it lacks: one it has, however made or edited, is the person's to keep
    and is never rewritten (no released version made other bindings: the feature is new in 2.2.0)."""
    have = {f.data_path for f in (obj.animation_data.drivers if obj.animation_data else ())}
    for prop, key, expression, fallback in DRIVEN:
        if c.path_from_id(prop) in have:
            continue
        driver = c.driver_add(prop).driver
        driver.type, driver.expression = 'SCRIPTED', expression   # Simple expressions: no Python.
        _variable(driver, obj, bone, "v", key, fallback)
        for name, guard_key, guard_fallback in GUARDS.get(prop, ()):
            _variable(driver, obj, bone, name, guard_key, guard_fallback)


def _make(obj, bone):
    pb = obj.pose.bones[bone]
    c = pb.constraints.new('LIMIT_ROTATION')
    c.name = NAME
    c.is_twist_posing_limit = True
    c.owner_space = 'LOCAL'
    c.use_swing_twist_y = True
    c.use_limit_y = True
    _drive(obj, bone, c)
    _before_ik(pb, c)


def add(obj):
    """Bring the posing limits to the bones eligible now, in place: a bone that keeps one keeps it where it is in its
    stack (its name, settings and any extra drivers too, its own drivers restored if gone), a bone that gains one
    gets it before Angelo's IK, a bone no longer eligible loses it; nothing changes unless some bone qualifies.
    Returns ([bones limited], [bones skipped]). Refuses an unusable stored range before any change."""
    ok, skipped = eligible(obj)
    if not ok:
        return [], skipped
    want, kept = {bone for bone, _ in ok}, set()
    for pb, c in owned(obj):
        if pb.name in want and pb.name not in kept:
            kept.add(pb.name)
            _drive(obj, pb.name, c)
        else:
            _drop(pb, c)
    for bone, _ in ok:
        if bone not in kept:
            _make(obj, bone)
    return [bone for bone, _ in ok], skipped


def sync(obj):
    """After the ranges were rewritten: the posing limits follow the bones marked now, in place (all removed when
    none is). A rig whose roles cannot be read keeps what it has: a failed scan is not an empty one."""
    from .skeleton_facts import FactsError
    if enabled(obj):
        try:
            limited = add(obj)[0]
        except FactsError:
            return
        if not limited:
            remove(obj)
