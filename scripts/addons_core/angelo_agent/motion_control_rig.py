# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Generated motion onto a control rig: a rig whose deforming bones follow controls of its own through constraints,
as a generated Rigify rig's do (doc/angelo/ai_motion.rst, "Control rigs"; 2.2.0 break-it M1).

Nothing here knows a rig by its bone names; everything is found by evaluating the rig.

* **Switches.** Every custom property a driver of a constraint's influence reads (Rigify's ``IK_FK``) is set to the
  value that leaves no active IK in any body bone's dependency (its parent and active constraint targets; a full Copy
  Transforms replaces what comes before it). The motion keys each switch at that value in its own action only.
* **Handles.** For each body role, its deforming bone follows one control rigidly: the unconstrained bone with a
  custom shape that, swung, swings the deforming bone with it and moves the fewest body bones (Rigify:
  torso, spine_fk..., neck, head, shoulder, upper_arm_fk, forearm_fk, hand_fk, thigh_fk, shin_fk, foot_fk, toe_fk).
  The root role's handle also carries the travel: the deepest control whose move moves every body role alike.
* **Follows.** Each control's parent (often a mechanism bone) takes its turn from one earlier control and its place
  from one (or nothing moves it), checked by moving all of them at once, so control values are computed without
  evaluating the rig; a parent that is a blend of several (Rigify's neck and shoulders) is placed relative to the
  deepest control that moves it, by a relation learned again whenever the transfer evaluates a frame.
* **Transfer** (``motion_control_transfer``): the motion is retargeted and planted onto a temporary plain copy of the
  body's deforming bones (motion_plant's FK path), then each frame's pose there becomes the handles' keys in a new
  action; the copy is removed, and the rig is evaluated and compared with the copy's pose.

``probe`` raises ``Unsupported`` (code, bones) when a body role has no handle or a handle's parent follows no single
earlier handle; the job refuses such a rig before generating.
"""

import math
import re

import bpy
from mathutils import Matrix, Quaternion, Vector

from .game_rig import role_map
from . import timer_jobs
from .ui_text import n_

SIDES = ("Left", "Right")
BODY = ("Hips", "Spine", "Chest", "UpperChest", "Neck", "Head") + tuple(
    side + part for side in SIDES for part in ("Shoulder", "UpperArm", "LowerArm", "Hand", "UpperLeg", "LowerLeg",
                                               "Foot", "Toes"))
PARENTS = {"Spine": ("Hips",), "Chest": ("Spine", "Hips"), "UpperChest": ("Chest", "Spine"),
           "Neck": ("UpperChest", "Chest", "Spine"), "Head": ("Neck", "UpperChest", "Chest"),
           "Shoulder": ("UpperChest", "Chest", "Spine"), "UpperArm": ("Shoulder", "UpperChest", "Chest"),
           "LowerArm": ("UpperArm",), "Hand": ("LowerArm",), "UpperLeg": ("Hips",), "LowerLeg": ("UpperLeg",),
           "Foot": ("LowerLeg",), "Toes": ("Foot",)}
OPTIONAL = {"UpperChest", "Neck", "LeftShoulder", "RightShoulder", "LeftToes", "RightToes"}
PROBE_DEG, RIGID_DEG = 12.0, 0.3        # The probe's turn; how far from rigid a follow may be.
TWIST_DEG = 30.0                        # The twist probe: a spine that spreads part of a twist is caught.
STILL_DEG, POINT_SHARE = 0.05, 0.001    # A bone that didn't move; a point's tolerance as a share of the height.
MATCH_DEG, MATCH_SHARE = 1.0, 0.006     # measure: each role within 1 degree and 0.6% of the height (1 cm at 1.7 m).
_PROP = re.compile(r'^pose\.bones\[(["\'])((?:(?!\1)[^\\]|\\.)*)\1\]\[(["\'])((?:(?!\3)[^\\]|\\.)*)\3\]$')


POLE_ON = n_("{name}'s IK limbs follow their pole controls ({bones}), which Angelo can't animate yet: turn the limbs' "
             "pole off for these frames (Rigify: IK Pole Vector off in the rig's properties), or bake its controls into "
             "its bones first")


class Unsupported(Exception):
    def __init__(self, code, bones=()):
        super().__init__("%s: %s" % (code, ", ".join(bones)))
        self.code, self.bones = code, tuple(bones)


def is_control_rig(rig):
    """Whether keys on some body bone of ``rig`` wouldn't show (``keys_not_shown``)."""
    from .motion_steps import drain
    return bool(drain(keys_not_shown_steps(rig))[0])


def _own_driven(rig, name):
    """Whether a bone has an active constraint or a driver on its own transform (else its keys show, relative to its
    parent, by construction)."""
    from .ik_controls import own_constraints
    pb = rig.pose.bones[name]
    # Angelo's own IK (Rig > Add IK Controls) is the person's controls for this rig: retargeting keys it directly.
    # Recognized by where and how it was installed, never by name alone (r13 MUST 1).
    ours = list(own_constraints(rig))   # Compared by RNA equality, never by address (motion identity rule).
    if any(c.enabled and c.influence > 0.0 and not any(c == own for own in ours) for c in pb.constraints):
        return True
    return _driven_transform(rig, name)


def keys_not_shown_steps(rig, roles=None):
    """(the body roles whose deforming bone does not follow its own keys, the roles whose bone has a controller but
    still follows them). Decided by evaluation, never by what a constraint is called: each bone that has a constraint
    or driver of its own is turned a little both ways about two axes; it follows its keys when on each axis one of
    the turns shows on the evaluated bone exactly (a Limit Rotation that clamps one way, or a locked axis on a hinge,
    still lets the keys show). Steps (motion_steps): one evaluation each."""
    if roles is None:
        roles = {r: n for r, n in role_map(rig)[0].items() if r in BODY}
    driven, own = [], []
    names = {r: n for r, n in roles.items() if _own_driven(rig, n)}
    if not names:
        return driven, own
    height = _height(rig, roles)
    for role, name in names.items():
        probe_ = _Perturb(rig, {name})
        yield
        axes_shown = 0
        for axis in (Vector((1, 0, 0)), Vector((0, 0, 1))):
            shown = False
            for sign in (1.0, -1.0):
                change = Quaternion(axis, math.radians(sign * PROBE_DEG)).to_matrix().to_4x4()
                moved = probe_.move(name, change)
                yield
                expected = probe_.base[name] @ change
                if _turn(moved[name], expected) < RIGID_DEG and (
                        moved[name].translation - expected.translation).length < POINT_SHARE * height:
                    shown = True
                    break
            axes_shown += shown
        (own if axes_shown else driven).append(role)
    return driven, own


def _parent_role(role, roles):
    base = role[4:] if role.startswith("Left") else role[5:] if role.startswith("Right") else role
    side = role[:len(role) - len(base)]
    for candidate in PARENTS.get(base, ()):
        name = (side + candidate) if (side + candidate) in roles else candidate
        if name in roles:
            return name
    return None


def _evaluate(rig):
    rig.update_tag()   # A custom property set from Python tags nothing by itself: its drivers must re-run.
    bpy.context.view_layer.update()
    return rig.evaluated_get(bpy.context.evaluated_depsgraph_get())


def _deps(pb):
    """The bones an evaluated pose bone's placement depends on, and whether an active IK constraint is among them."""
    out, ik = ([pb.parent.name] if pb.parent else []), False
    owner = getattr(pb.id_data, "original", pb.id_data)
    for c in pb.constraints:
        if not c.enabled or c.influence <= 0.0:
            continue
        c_target = getattr(c, "target", None)
        sub = getattr(c, "subtarget", "")
        valid = c_target is not None and (not sub or getattr(c_target, "type", None) != 'ARMATURE'
                                          or sub in c_target.pose.bones)
        if c.type == 'COPY_TRANSFORMS' and c.influence >= 1.0 and getattr(c, "mix_mode", 'REPLACE') == 'REPLACE' and valid:
            # Replaces earlier constraints; connected children and local owner spaces still depend on pb.parent.
            keep_parent = pb.parent is not None and (
                getattr(pb.bone, "use_connect", False)
                or getattr(c, "owner_space", 'WORLD') not in ('WORLD', 'POSE', 'CUSTOM'))
            out, ik = ([pb.parent.name] if keep_parent else []), False
        if c_target is not None and getattr(c_target, "original", c_target) == owner and sub:
            out.append(sub)
        for obj_attr, bone_attr in (("pole_target", "pole_subtarget"), ("space_object", "space_subtarget")):
            t_obj, t_sub = getattr(c, obj_attr, None), getattr(c, bone_attr, "")
            if (t_obj is not None and t_sub and getattr(t_obj, "original", t_obj) == owner
                    and (obj_attr != "space_object" or 'CUSTOM' in (getattr(c, "owner_space", ""),
                                                                    getattr(c, "target_space", "")))):
                out.append(t_sub)
        for target in getattr(c, "targets", ()):   # An Armature constraint skips weight <= 0 (constraint.cc:3198).
            t_obj = getattr(target, "target", None)
            if (getattr(target, "weight", 1.0) > 0.0 and t_obj is not None
                    and getattr(t_obj, "original", t_obj) == owner and getattr(target, "subtarget", "")):
                out.append(target.subtarget)
        ik = ik or c.type in ('IK', 'SPLINE_IK')
    return out, ik


def _poled(evaluated, names):
    """Whether an active IK in ``names``' dependencies has a pole target: the limb's plane follows its pole's place,
    which the probe doesn't drive yet (Rigify's IK with Pole Vector on: the pole IK enabled, the plain one muted)."""
    for name in names:
        for bone, _ in [(name, 0)] + _closure(evaluated, name)[0]:
            if any(c.type == 'IK' and c.enabled and c.influence > 0.5 and c.pole_target is not None
                   for c in evaluated.pose.bones[bone].constraints):
                return True
    return False


def _closure(evaluated, name):
    """[(bone, distance)] the bone depends on, nearest first, and how many active IK constraints are among them."""
    seen, order, todo, iks = {name}, [], [(name, 0)], 0
    while todo:
        bone, distance = todo.pop(0)
        deps, ik = _deps(evaluated.pose.bones[bone])
        iks += ik
        for other in deps:
            if other not in seen and other in evaluated.pose.bones:
                seen.add(other)
                order.append((other, distance + 1))
                todo.append((other, distance + 1))
    return order, iks


def _unescape(text):
    return re.sub(r"\\(.)", r"\1", text)


def _switches(rig):
    """[(bone, property)] of the custom properties a driver of a constraint's influence reads (either quote)."""
    found = []
    for driver in (rig.animation_data.drivers if rig.animation_data else ()):
        if ".constraints[" not in driver.data_path or not driver.data_path.endswith(".influence"):
            continue
        for variable in driver.driver.variables:
            target = variable.targets[0] if len(variable.targets) else None
            match = _PROP.match(target.data_path) if target is not None and target.id == rig else None
            if variable.type == 'SINGLE_PROP' and match and _unescape(match.group(2)) in rig.pose.bones:
                key = (_unescape(match.group(2)), _unescape(match.group(4)))
                if key not in found and key[1] in rig.pose.bones[key[0]]:
                    found.append(key)
    return found


def _modes(rig):
    """{(bone, property): value} of every switch (a custom property a driver of a constraint's influence reads, as
    Rigify's ``IK_FK``): the rig is worked out, and the motion written, in the modes it is in."""
    return {(bone, prop): rig.pose.bones[bone][prop] for bone, prop in _switches(rig)
            if isinstance(rig.pose.bones[bone][prop], (int, float))}


def _ik_targets(evaluated, names):
    """The bones active IK constraints in ``names``' dependencies reach for (an IK limb's target)."""
    targets = set()
    for name in names:
        for bone, _ in [(name, 0)] + _closure(evaluated, name)[0]:
            for c in evaluated.pose.bones[bone].constraints:
                if c.type == 'IK' and c.enabled and c.influence > 0.5 and getattr(c, "subtarget", ""):
                    targets.add(c.subtarget)
    return targets


class _Perturb:
    """One control moved from its basis at a time; matrices of the bones asked for after each move."""

    def __init__(self, rig, watch):
        self.rig, self.watch = rig, list(watch)
        self.base = self.read()

    def read(self):
        evaluated = _evaluate(self.rig)
        return {n: evaluated.pose.bones[n].matrix.copy() for n in self.watch}

    def move(self, bone, change):
        pb = self.rig.pose.bones[bone]
        before = pb.matrix_basis.copy()
        pb.matrix_basis = before @ change
        try:
            return self.read()
        finally:
            pb.matrix_basis = before


def _rotation(axis):
    return Quaternion(axis, math.radians(PROBE_DEG)).to_matrix().to_4x4()


def _angle(q):
    """A quaternion's turn in degrees, the short way round (q and -q are one turn: a 348 is a 12)."""
    return math.degrees(min(q.angle, 2.0 * math.pi - q.angle))


def _turn(a, b):
    return _angle(a.to_quaternion().rotation_difference(b.to_quaternion()))


def _swing(a, b):
    """The angle between two bones' directions (their Y axes), degrees."""
    return math.degrees(a.to_3x3().col[1].angle(b.to_3x3().col[1], 0.0))


def _rigid(base, moved, handle, bone, height):
    """Whether ``bone`` moved exactly as ``handle`` did (same turn, carried as a point fastened to it)."""
    carry = moved[handle] @ base[handle].inverted()
    turn_bone = moved[bone].to_quaternion() @ base[bone].to_quaternion().inverted()
    return (_angle(turn_bone) > 1.0 and _angle(turn_bone.rotation_difference(carry.to_quaternion())) < RIGID_DEG and
            ((carry @ base[bone]).translation - moved[bone].translation).length < POINT_SHARE * height)


def _height(rig, roles):
    zs = [(rig.data.bones[n].head_local.z, rig.data.bones[n].tail_local.z) for n in roles.values()]
    return max(max(z) for z in zs) - min(min(z) for z in zs) or 1.0


def _driven_transform(rig, bone):
    from . import rig_twist_pose
    prefix = 'pose.bones["%s"].' % bpy.utils.escape_identifier(bone)
    return any(d.data_path.startswith(prefix) and not rig_twist_pose.is_ours(rig, data_path=d.data_path)
               for d in (rig.animation_data.drivers if rig.animation_data else ()))


def _ancestors(rig, bone):
    out, b = [], rig.data.bones[bone].parent
    while b is not None:
        out.append(b.name)
        b = b.parent
    return out


class Plan:
    """What ``probe`` found: roles, handles {role: control}, the travel control, ``order`` (every control, each after
    those that carry it), ``follows`` {control: Follow}, ``offsets`` {role: the role's
    bone in its handle's space}, ``static`` {control: its basis}, ``swing_only`` (roles whose bone takes its handle's swing, not its twist: compared
    by direction), ``chains`` (IK limbs: their plane control), ``modes`` (the switches' values), the rig's height."""

    def __init__(self, rig, roles, handles, travel, modes, height):
        self.rig, self.roles, self.handles, self.travel = rig, roles, handles, travel
        self.modes, self.height = modes, height
        self.chains = {}          # {(upper role, lower role, end role): plane control} of the limbs IK places.
        self.positioned = set()   # Their end controls (IK targets): placed where the hand or foot goes, not only turned.
        self.role_of = {h: r for r, h in handles.items()}
        self.order, self.follows, self.offsets, self.static = [], {}, {}, {}
        self.swing_only = set()   # Roles whose bone swings with its handle but doesn't twist with it.
        self.twist_elsewhere = set()   # Roles the transfer found take their twist from another control.


def probe(rig):
    """The rig's ``Plan`` (cached until its bones or constraints change); raises ``Unsupported``."""
    from .motion_steps import drain
    return drain(probe_steps(rig))


def probe_steps(rig, driven=None):
    """``probe`` as steps (motion_steps): it yields after every evaluation of the rig (about 5 ms each for a generated
    Rigify rig), so it never holds Angelo still. Never cached: a job probes the rig as it is (a motion job works on
    a copy of it in its own scene, motion_workspace, while the model generates), so a re-generated rig, an edited
    rest pose or a changed switch is always seen. ``driven``: ``keys_not_shown``'s first list, when known."""
    roles = {r: n for r, n in role_map(rig)[0].items() if r in BODY}
    missing = [r for r in BODY if r not in roles and r not in OPTIONAL and not r.endswith("UpperChest")]
    if "Hips" not in roles or missing:
        raise Unsupported("roles", missing or ["Hips"])
    if driven is None:
        driven, _ = yield from keys_not_shown_steps(rig, roles)
    saved = {pb.name: pb.matrix_basis.copy() for pb in rig.pose.bones}
    try:
        plan = yield from _find(rig, roles, _modes(rig), set(driven))
    finally:
        if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
            for pb in rig.pose.bones:
                pb.matrix_basis = saved[pb.name]
            _evaluate(rig)
    return plan


def _moved(base, moved, bone, height):
    return _turn(moved[bone], base[bone]) > STILL_DEG or (
        moved[bone].translation - base[bone].translation).length > POINT_SHARE * height


def _find(rig, roles, modes, driven):
    from .motion_control_limbs import auto_follow, free_control, plane_control_steps
    height = _height(rig, roles)
    deform = set(roles.values())
    evaluated = _evaluate(rig)
    handles, unsupported, travel = {}, [], None
    # Limbs an active IK places (in the mode the rig is in now): their upper and lower bones follow the IK, placed
    # by the end's control (which moves the IK target) and the control that turns the limb's plane.
    ik_limbs, end_targets = [], {}
    for side in SIDES:
        for parts in (("UpperArm", "LowerArm", "Hand"), ("UpperLeg", "LowerLeg", "Foot")):
            upper, lower, end = (side + part for part in parts)
            if all(r in roles for r in (upper, lower, end)):
                targets = _ik_targets(evaluated, [roles[lower]])
                if targets:
                    ik_limbs.append((upper, lower, end))
                    end_targets[end] = targets
    in_chain = {r for limb in ik_limbs for r in limb[:2]}
    for role in BODY:
        if role not in roles:
            continue
        if role in in_chain:
            unsupported.append(role)   # Placed by IK: the chain step below gives it its plane control.
            continue
        bone, parent_role = roles[role], _parent_role(role, roles)
        if role in OPTIONAL and auto_follow(rig, bone):
            continue
        closure = [(n, d) for n, d in _closure(evaluated, bone)[0]
                   if n not in deform and free_control(rig, n, _driven_transform)]
        if role not in driven:   # A deforming bone that follows its own keys is its own control.
            closure.insert(0, (bone, 0))
        targets = end_targets.get(role, set())   # An IK limb's hand or foot: its handle moves the IK target.
        probe_ = _Perturb(rig, {n for n, _ in closure} | deform | targets)
        yield
        found = []
        for candidate, distance in closure:
            moves = None
            for axis in (Vector((1, 0, 0)), Vector((0, 0, 1))):
                moved = probe_.move(candidate, _rotation(axis))
                yield
                if not _rigid(probe_.base, moved, candidate, bone, height):
                    moves = None
                    break
                if moves is None:
                    moves = sum(_moved(probe_.base, moved, n, height) for n in deform)
            if moves is not None:
                chain = parent_role in handles and handles[parent_role] in _ancestors(rig, candidate)
                reaches = not targets or any(_moved(probe_.base, moved, t, height) for t in targets)
                # A control of the rig's own before the deforming bone itself (the last resort, ``own_keys``).
                found.append((not reaches, not chain, candidate == bone, moves, distance, candidate))
        # The most local control the bone follows (it moves the fewest body bones), in the parent role's FK chain
        # when there is one, not taken by another role.
        pick = next((c for *_, c in sorted(found) if c not in handles.values()), None)
        if pick is not None:
            handles[role] = pick
        elif role not in OPTIONAL:
            unsupported.append(role)
    # The travel: the deepest control whose move carries every body role alike (an IK hand or foot target included,
    # so in IK mode it is the rig's root, in FK mode the torso).
    common = None   # Only a control every body bone depends on can carry them all.
    for name in deform:
        deps = {n for n, _ in _closure(evaluated, name)[0] if free_control(rig, n, _driven_transform)}
        common = deps if common is None else common & deps
    candidates = sorted(common or ())
    probe_ = _Perturb(rig, set(candidates) | deform)
    yield
    whole = []
    for candidate in candidates:
        moved = probe_.move(candidate, Matrix.Translation((0.0, 0.05 * height, 0.0)))
        yield
        carry = moved[candidate] @ probe_.base[candidate].inverted()
        if _angle(carry.to_quaternion()) < 1e-4 and (carry.translation.length > 0.01 * height) and all(
                ((carry @ probe_.base[n]).translation - moved[n].translation).length < POINT_SHARE * height
                for n in deform):
            whole.append(candidate)
    deepest = [c for c in whole if not any(c in _ancestors(rig, o) for o in whole if o != c)]
    travel = deepest[0] if deepest else None
    if travel is None:
        unsupported.append("Hips (travel)")
    chains, positioned = {}, set()
    for upper, lower, end in ik_limbs:   # Its plane control; the end's control is placed, not only turned.
        if end in handles:
            plane = yield from plane_control_steps(rig, roles, (upper, lower, end), handles, travel, height)
            if plane is not None:
                chains[(upper, lower, end)] = plane
                positioned.add(handles[end])
                unsupported = [r for r in unsupported if r not in (upper, lower)]
    if unsupported:   # A limb its pole places: said as such, with what to do (ai-motion review r1b MUST 5).
        names = [roles.get(r, r) for r in unsupported]
        raise Unsupported("pole_on" if _poled(evaluated, [n for n in names if n in rig.pose.bones]) else "no_control",
                          names)
    plan = Plan(rig, roles, handles, travel, modes, height)
    plan.chains, plan.positioned = chains, positioned
    for role, handle in handles.items():   # Does the bone also twist with it? (Rigify keeps an upper arm's first
        bone = roles[role]                 # segment untwisted: the twist goes on down the limb.)
        probe_ = _Perturb(rig, {handle, bone})
        yield
        axis = probe_.base[handle].to_3x3().inverted() @ probe_.base[bone].to_3x3().col[1]   # The bone's own axis.
        moved = probe_.move(handle, Quaternion(axis.normalized(), math.radians(TWIST_DEG)).to_matrix().to_4x4())
        yield
        if not _rigid(probe_.base, moved, handle, bone, height):
            plan.swing_only.add(role)
    evaluated = _evaluate(rig)
    plan.offsets = {r: evaluated.pose.bones[h].matrix.inverted() @ evaluated.pose.bones[roles[r]].matrix
                    for r, h in handles.items()}
    from .motion_control_follow import follows_steps
    plan.order, plan.follows = yield from follows_steps(
        rig, list(dict.fromkeys([travel] + list(handles.values()) + list(chains.values()))), height)
    plan.static = {h: rig.pose.bones[h].matrix_basis.copy() for h in plan.order}
    plan.proxy_parents = yield from _carriers(rig, roles, handles, height)
    from . import motion_control_transfer
    yield
    yield from motion_control_transfer.check_proxy_steps(rig, roles, plan.proxy_parents)   # Its copy's roles.
    yield
    return plan


TORSO = {"Spine", "Chest", "UpperChest", "Neck", "Head", "LeftShoulder", "RightShoulder"}


def _carriers(rig, roles, handles, height):
    """{torso role: the body role that carries it on this rig}: each torso role's handle turned, the deforming bones
    it moves watched; a role goes under the role whose handle moves it, that it doesn't move back, and that moves
    the fewest bones (the most local). The temporary copy of the body is built that way (a rig whose shoulders ride
    on its upper spine moves them with it, whatever its bones' parents say); limbs keep their own chain."""
    deform = set(roles.values())
    probe_ = _Perturb(rig, deform)
    yield
    carried = {}
    for role, handle in handles.items():
        moved = probe_.move(handle, _rotation(Vector((1, 0, 0))))
        yield
        carried[role] = {n for n in deform if _moved(probe_.base, moved, n, height)}
    out = {}
    for role in TORSO & set(roles):
        options = [(len(carried[p]), p) for p in carried if p != role and roles[role] in carried[p]
                   and (role not in carried or roles[p] not in carried[role])]
        if options:
            out[role] = min(options)[1]
    return out


def _about(axis, pivot, a, b):
    """The signed angle (degrees) about ``axis`` through ``pivot`` from point ``a`` to point ``b``."""
    u, v = a - pivot, b - pivot
    u, v = u - axis * u.dot(axis), v - axis * v.dot(axis)
    if u.length < 1e-9 or v.length < 1e-9:
        return 0.0
    return math.degrees(math.atan2(axis.dot(u.cross(v)), u.dot(v)))


def switch_path(bone, prop):
    return 'pose.bones["%s"]["%s"]' % (bpy.utils.escape_identifier(bone), bpy.utils.escape_identifier(prop))
