# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Twist limits while posing. On for new Rig from Markers rigs, opt-in for other rigs.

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


def _rigify_control(obj, def_bone):
    """Resolve the aligned animator-facing FK control bone for a Rigify ``DEF-*`` bone, or None."""
    if not def_bone.startswith("DEF-") or not rig_twist.reads_controls(obj):
        return None
    org = "ORG-" + def_bone[4:]
    pb_org = obj.pose.bones.get(org)
    cand = None
    if pb_org is not None:
        for con in pb_org.constraints:
            sub = getattr(con, "subtarget", "")
            if con.type in ('COPY_TRANSFORMS', 'COPY_ROTATION') and sub and sub in obj.pose.bones:
                if not sub.startswith(("tweak_", "MCH-", "ORG-", "DEF-")) and "_ik" not in sub:
                    cand = sub
                    break
    if cand is None and org.startswith("ORG-spine"):
        suffix = org[len("ORG-spine"):]
        for guess in ("spine_fk" + suffix, "neck" if suffix == ".004" else ""):
            if guess and guess in obj.pose.bones:
                cand = guess
                break
    if cand is None or cand not in obj.data.bones:
        return None
    b_ref = obj.data.bones.get(org) or obj.data.bones[def_bone]
    b_fk = obj.data.bones[cand]
    if not b_fk.use_inherit_rotation:
        return None
    # Ensure local Y axes agree with the ORG joint read back by rig_twist so [min_y, max_y] matches.
    dy = b_ref.matrix_local.to_3x3().col[1].normalized()
    fy = b_fk.matrix_local.to_3x3().col[1].normalized()
    if dy.dot(fy) < 0.99:
        return None
    return cand


def _eligible_pairs(obj):
    """Resolve direct bones, Rigify FK controls or new auto-rig limb joints after the IK/FK blend.
    Each entry is (target, property source, role). Also return the skipped bones."""
    from .game_rig import role_map
    from .rig_auto_limits import LIMB, SWITCH
    marked = rig_twist.marked(obj)
    if not marked:
        return [], []
    roles = {r: n for r, n in role_map(obj)[0].items() if r != "Root" and n in obj.pose.bones}
    _, parent = rig_twist.tree(roles)
    ok, skipped = [], []
    is_rigify = rig_twist.reads_controls(obj)
    for bone, role in marked:
        rig_twist._stored_range(obj.pose.bones[bone], bone, role)
        p = parent.get(role)
        if roles.get(role) != bone or p is None:
            continue
        if is_rigify and bone.startswith("DEF-"):
            ctrl = _rigify_control(obj, bone)
            # For new auto-rigs use the joint after Rigify blends FK and IK. Its Y axis is
            # the exact one read back for twist. Older and third-party rigs keep FK only.
            org = "ORG-" + bone[4:]
            if SWITCH in obj.keys() and bone[4:].rsplit(".", 1)[0] in LIMB and org in obj.pose.bones:
                ctrl = org
            if ctrl is not None:
                ok.append((ctrl, bone, role))
            else:
                skipped.append(bone)
            continue
        data = obj.data.bones[bone]
        same = (rig_twist.joint_bones(obj, bone)[0] == bone
                and rig_twist.joint_bones(obj, roles[p])[1] == roles[p])
        if data.parent is not None and data.parent.name == roles[p] and data.use_inherit_rotation and same:
            ok.append((bone, bone, role))
        else:
            skipped.append(bone)
    return ok, skipped


def eligible(obj):
    """([(bone, role)] the posing limit can go on, [bones skipped]): a marked bone qualifies when its parent is its
    role parent's bone in the armature's whole role map and it inherits rotation, or on a Rigify-generated rig when
    its aligned FK control bone is resolved from its ``ORG-`` joint. Refuses (``RigError("twist_range", bone)``) a
    marked bone whose stored range is unusable."""
    pairs, skipped = _eligible_pairs(obj)
    return [(target, role) for target, _src, role in pairs], skipped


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
    from . import rig_auto_limits
    have = {f.data_path for f in (obj.animation_data.drivers if obj.animation_data else ())}
    for prop, key, expression, fallback in DRIVEN:
        if c.path_from_id(prop) in have:
            continue
        driver = c.driver_add(prop).driver
        driver.type, driver.expression = 'SCRIPTED', expression   # Simple expressions: no Python.
        _variable(driver, obj, bone, "v", key, fallback)
        for name, guard_key, guard_fallback in GUARDS.get(prop, ()):
            _variable(driver, obj, bone, name, guard_key, guard_fallback)
        if prop == "influence" and rig_auto_limits.SWITCH in obj.keys():
            rig_auto_limits.variable(driver, obj)
            driver.expression = "active and " + expression


def _make(obj, bone, source=None):
    pb = obj.pose.bones[bone]
    c = pb.constraints.new('LIMIT_ROTATION')
    c.name = NAME
    c.is_twist_posing_limit = True
    c.owner_space = 'LOCAL'
    c.use_swing_twist_y = True
    c.use_limit_y = True
    _drive(obj, source or bone, c)
    _before_ik(pb, c)


def add(obj):
    """Bring the posing limits to the bones eligible now, in place: a bone that keeps one keeps it where it is in its
    stack (its name, settings and any extra drivers too, its own drivers restored if gone), a bone that gains one
    gets it before Angelo's IK, a bone no longer eligible loses it; nothing changes unless some bone qualifies.
    Returns ([bones limited], [bones skipped]). Refuses an unusable stored range before any change."""
    pairs, skipped = _eligible_pairs(obj)
    if not pairs:
        return [], skipped
    sources = {target: src for target, src, _ in pairs}
    kept = set()
    for pb, c in owned(obj):
        if pb.name in sources and pb.name not in kept:
            kept.add(pb.name)
            _drive(obj, sources[pb.name], c)
        else:
            _drop(pb, c)
    for target, src, _ in pairs:
        if target not in kept:
            _make(obj, target, source=src)
    return [target for target, _, _ in pairs], skipped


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
