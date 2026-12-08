# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Full-body posing on any humanoid, by role (doc/angelo/rigging.rst, "Full-body pose").

``pose_body(obj, targets, pin_feet)`` reads the armature's current pose by role (``skeleton_roles.map_roles``), solves
the whole body (``body_ik_solve``: hands, feet, head or hips to world targets, planted feet held) and turns the new
joint positions back into the bones' rotations, starting from the current pose so posing is incremental:

* a bone with one child on the role tree turns by the smallest rotation that points it at its child's new place;
  one with several (the hips, the chest) by the best-fitting rotation of all its children's offsets (Kabsch);
* the hips (the root of the role tree) also move;
* a pinned foot keeps its orientation; a reaching hand and the head turn with the bone they hang from;
* every other bone (fingers, toes, twist bones, controls) keeps its own values and follows its parent.

The result is armature-space matrices for ``rig_pose_write`` (the operator writes them, one Undo step) and the
solver's report: the distance left to each target and whether all were reached. Elbows and knees keep bending the
side they bend at rest (by the rig's facing for a straight limb).

By default the body also keeps to a human's range of motion and its balance (``body_ik_limits``):

* **Limits** by role (``RANGE``): typical active ranges of motion (the American Academy of Orthopaedic Surgeons'
  published values: elbow flexion 150, knee 135, hip flexion 120, neck 45 degrees; the clavicle about 30). Elbows
  and knees count from straight, less the bend they already have at rest; the rest from the rest direction.
* **Balance**: the centre of mass of the body's segments (``MASS``: de Leva 1996, "Adjustments to Zatsiorsky-
  Seluyanov's segment inertia parameters", fractions of the body's mass; a role the rig lacks hands its share to the
  nearest one above it) stays over the planted feet (with their toes), widened by half a foot's breadth (0.055 of
  the height, Winter's anthropometric table). Only when a foot is planted.
* **Twist** (``rig_twist``): every bone written is turned back within its twist range about its own length,
  keeping where it points, unless that would move a joint the solve placed (``_moves_solved``: a branch, whose turn
  its cone already bounds, a pinned foot, a bone with a body joint off its axis), in the pose asked for, before it is
  written (``rig_twist.clamp_desired``). ``apply`` reads the evaluated rig back, at the frame it keyed, and names in
  ``twist_left`` what is still past a range (a joint left as solved, or one the rig's own constraints pose).
"""

import numpy as np

import bpy
from mathutils import Matrix, Vector

from . import body_ik_solve, rig_pose_write, rig_twist, skeleton_profiles
from .body_pose_turn import (_channel_frame, _flat, _in_effect, _rigid, _turned_in_frame, channel_frame4,
                             driven_placed, evaluated_frame, measured, plain_plan, r1_scope, write_budget,
                             write_or_r1)
from .game_rig import role_map
from .rig_edit import RigError

TRUNK = ("Hips", "Spine", "Chest", "UpperChest", "Neck", "Head")
ENDS_CARRIED = ("LeftHand", "RightHand", "Head")
# Range of motion in degrees, by the role a link ends at. HINGES count from straight.
RANGE = {"Chest": 40.0, "UpperChest": 30.0, "Neck": 45.0, "Head": 45.0}
for _side in ("Left", "Right"):
    RANGE.update({_side + "Shoulder": 30.0, _side + "UpperArm": 30.0, _side + "LowerArm": 150.0,
                  _side + "Hand": 150.0, _side + "LowerLeg": 120.0, _side + "Foot": 135.0})
# The joints the solve places and reports on (targets, pins, balance's support): not fingers, eyes or the jaw.
SOLVED = frozenset(r for r in skeleton_profiles.ROLE_PARENT
                   if not any(part in r for part in ("Thumb", "Index", "Middle", "Ring", "Little", "Eye", "Jaw")))
HINGES = {side + end: side + mid for side in ("Left", "Right") for mid, end in (("LowerArm", "Hand"), ("LowerLeg", "Foot"))}
# Segment masses, fractions of the body (de Leva 1996), by (from role, to role); a role to itself is a point mass.
MASS = {("Hips", "Spine"): 0.112, ("Spine", "Chest"): 0.163, ("Chest", "UpperChest"): 0.080,
        ("UpperChest", "Neck"): 0.080, ("Head", "Head"): 0.069}
for _side in ("Left", "Right"):
    MASS.update({(_side + "UpperArm", _side + "LowerArm"): 0.027, (_side + "LowerArm", _side + "Hand"): 0.016,
                 (_side + "Hand", _side + "Hand"): 0.006, (_side + "UpperLeg", _side + "LowerLeg"): 0.142,
                 (_side + "LowerLeg", _side + "Foot"): 0.043, (_side + "Foot", _side + "Toes"): 0.014})
FOOT_BREADTH = 0.055   # Of the height.


def _limits(tree, joints):
    """{role: radians} for the roles the rig has: hinges less their rest bend (never below a degree)."""
    import math
    out = {}
    for role, degrees in RANGE.items():
        if role not in tree or tree.get(role) is None:
            continue
        if role in HINGES and HINGES[role] in tree and tree.get(HINGES[role]) is not None:
            mid, base = HINGES[role], tree[HINGES[role]]
            a = Vector(joints[mid]) - Vector(joints[base])
            b = Vector(joints[role]) - Vector(joints[mid])
            bent = math.degrees(a.angle(b)) if a.length > 1e-9 and b.length > 1e-9 else 0.0
            degrees = max(degrees - bent, 1.0)
        out[role] = math.radians(degrees)
    return out


def _segments(tree):
    """(a, b, mass) over the roles the rig has; a missing role's share goes to the nearest present one above it."""
    out = {}
    for (a, b), mass in MASS.items():
        a2, b2 = a, b
        while a2 is not None and a2 not in tree:
            a2 = skeleton_profiles.ROLE_PARENT.get(a2)
        while b2 is not None and b2 not in tree:
            b2 = skeleton_profiles.ROLE_PARENT.get(b2)
        if a2 is None or b2 is None:
            continue
        if b == b2 or b2 == a2:
            key = (a2, b2)
        else:   # The far end is missing: the segment ends where it starts (its mass at the near joint).
            key = (a2, a2)
        out[key] = out.get(key, 0.0) + mass
    return [(a, b, m) for (a, b), m in out.items()]


def _tree(roles):
    """{role: parent role} over the roles the rig has (each hung from its nearest present ancestor role)."""
    out = {}
    for role in roles:
        parent = skeleton_profiles.ROLE_PARENT.get(role)
        while parent is not None and parent not in roles:
            parent = skeleton_profiles.ROLE_PARENT.get(parent)
        out[role] = parent
    return out


def _best_rotation(before, after):
    """The rotation (3x3 Matrix) that best turns the offsets ``before`` onto ``after`` (Kabsch, by SVD)."""
    a, b = np.array([tuple(v) for v in before]), np.array([tuple(v) for v in after])
    u, _, vt = np.linalg.svd(a.T @ b)
    d = np.sign(np.linalg.det(vt.T @ u.T)) or 1.0
    r = vt.T @ np.diag((1.0, 1.0, d)) @ u.T
    return Matrix(r.tolist())


def pose_body(obj, targets, pin_feet=True, iterations=160, limits=True, balance=True, patience=8):
    """``targets``: {role: world (x, y, z)} for any of Hips, Head, LeftHand, RightHand, LeftFoot, RightFoot.

    Returns {"desired": {bone: matrix or ("rotation", matrix)}, "errors": {role: distance}, "reached": bool}."""
    bpy.context.view_layer.update()
    world = obj.matrix_world
    origin = world.translation.copy()
    rot_scale = world.to_3x3()
    if _flat(rot_scale):   # No pose maps back into it (Mac 2 audit PB-03); before roles, which read its height.
        raise RigError("scaled_flat")
    roles, mapping, _ = role_map(obj)
    unknown = [r for r in targets if r not in roles]
    if unknown:
        raise RigError("no_role", *unknown)
    current = {role: rot_scale @ obj.pose.bones[bone].head for role, bone in roles.items()}
    body = {r: b for r, b in roles.items() if r != "Root"}   # The root bone carries travel, not the body.
    tree = {r: p for r, p in _tree(body).items() if r in skeleton_profiles.ROLE_PARENT}
    joints = {r: tuple(current[r]) for r in tree}
    rest = {r: tuple(rot_scale @ obj.data.bones[roles[r]].head_local) for r in tree}   # Ranges count from rest.
    pinned = [r for r in ("LeftFoot", "RightFoot") if pin_feet and r in tree and r not in targets]
    forward = Vector(mapping.forward) if mapping.forward is not None else Vector((0.0, -1.0, 0.0))
    hinges = {}
    for side in ("Left", "Right"):
        for base, mid, end, sign in (("UpperLeg", "LowerLeg", "Foot", 1.0), ("UpperArm", "LowerArm", "Hand", -1.0)):
            names = [side + base, side + mid, side + end]
            if all(n in tree for n in names):
                axis = current[names[2]] - current[names[0]]
                hinges[names[1]] = (names[0], names[2], tuple(axis.cross(forward * sign)))
    height = max(obj.dimensions.z, 0.1)
    support = pinned + [side + "Toes" for side in ("Left", "Right") if side + "Foot" in pinned and side + "Toes" in tree]
    rel_targets = {r: (float(v[0]) - float(origin.x), float(v[1]) - float(origin.y), float(v[2]) - float(origin.z))
                   for r, v in targets.items()}
    out = body_ik_solve.solve(joints, tree, rel_targets, pinned, hinges, iterations,
                              tolerance=1e-3 * height, limits=_limits(tree, rest) if limits else None, rest=rest,
                              balance={"segments": _segments(tree), "support": support, "up": (0.0, 0.0, 1.0),
                                       "radius": FOOT_BREADTH * height / 2.0} if balance and pinned else None,
                              patience=patience)
    new = {r: Vector(p) for r, p in out["positions"].items()}
    children = {}
    for r, p in tree.items():
        children.setdefault(p, []).append(r)
    turn = {}
    for role in sorted(tree, key=lambda r: len(_chain(tree, r))):
        kids = children.get(role, [])
        if role in ENDS_CARRIED and tree.get(role) in turn:   # Fingers or eyes below don't steer a hand or head.
            turn[role] = turn[tree[role]]
        elif kids:
            before = [current[k] - current[role] for k in kids]
            after = [new[k] - new[role] for k in kids]
            turn[role] = (before[0].rotation_difference(after[0]).to_matrix() if len(kids) == 1
                          else _best_rotation(before, after))
        else:
            turn[role] = Matrix.Identity(3)
    to_arm_3x3 = rot_scale.inverted()
    desired, exact, flat, sheared, r1 = {}, {}, [], [], {}
    for role, rot in turn.items():
        bone = roles[role]
        posed = obj.pose.bones[bone].matrix.to_3x3()
        arm_turn = to_arm_3x3 @ rot @ rot_scale
        if tree.get(role) is None:   # The body's root is written whole: turned in its own channels' frame.
            whole = (arm_turn @ posed).to_4x4()   # R1's matrix: what rig_drive writes (squared only if sheared).
            whole.translation = to_arm_3x3 @ new[role]
            exact[bone] = whole
            if not _rigid(arm_turn):   # A turn an unevenly scaled armature shears: squared wherever it is written.
                sheared.append(bone)
            frame = _channel_frame(obj, bone)
            if _flat(frame):   # A parent scaled to nothing: written directly, nothing reaches it (refused in apply,
                flat.append(bone)   # once its controls are known: a control may write it instead; Codex r12 SHOULD).
            exact_frame = bone in sheared or obj.data.bones[bone].inherit_scale == 'FULL'   # Squared only with full
            # scale inheritance; else R1's matrix (Codex r16: a roll moved). Squared in the frame Blender evaluates
            # the channels in (a Root a Copy Scale sizes included: Codex r17 MUST), then handed to the plain writer,
            # which decomposes against its channel chain, as the same channels.
            seen_in = evaluated_frame(obj, bone)
            m = _turned_in_frame(seen_in.to_3x3(), arm_turn, posed) if exact_frame else None
            if m is None:
                m = whole.copy()
            else:
                m = m.to_4x4()
                m.translation = whole.translation
                m = channel_frame4(obj, bone) @ seen_in.inverted_safe() @ m
            desired[bone] = m
            r1[bone] = (to_arm_3x3.normalized() @ rot @ rot_scale.normalized() @ posed).to_4x4()   # R1's own.
            r1[bone].translation = whole.translation
            continue
        # Every other body bone: its posed basis turned ("turned"), squared in its own channel frame where it is
        # written (rig_pose_write.turned, rig_drive): its direction and roll plane follow the turn, its own scale and
        # mirror stay, and a scale or shear it inherits stays its parent's, so a turn of nothing leaves it as it was
        # (the R1 regression suite, 12-04: normalizing it in the armature dropped what a scaled parent passed down).
        # A control that drives it is turned the same way, in its own frame.
        desired[bone] = ("turned", (arm_turn @ posed).to_4x4())
        r1[bone] = ("rotation", ((to_arm_3x3.normalized() @ rot @ rot_scale.normalized()) @ posed).to_4x4())
    twist_held, prepared = [], None
    if limits:
        body_roles = {r: roles[r] for r in tree}
        prepared = rig_twist.Prepared(obj, body_roles, rig_twist.limits(obj, body_roles))
        keep = _moves_solved(obj, roles, tree, children, pinned)
        twist_held = rig_twist.clamp_desired(prepared, desired, keep=keep)
        rig_twist.clamp_desired(prepared, r1, keep=keep)   # R1's entries held alike (``_plain``).
    return {"desired": desired, "r1": r1, "errors": out["errors"], "reached": out["reached"], "iterations": out["iterations"],
            "limited": out.get("limited", []), "balance": out.get("balance"), "twist_held": twist_held,
            "twist": prepared, "goals": {roles[r]: tuple(v) for r, v in targets.items()}, "exact": exact,
            "flat": flat, "sheared": sheared,
            "goal_roles": {roles[r]: r for r in targets},
            "pins": {roles[r]: tuple(world @ obj.pose.bones[roles[r]].head) for r in pinned},
            "ends": {roles[r]: tuple(origin + new[r]) for r in tree},   # Where the solve put each joint (world).
            "tolerance": 1e-3 * height}


def _moves_solved(obj, roles, tree, children, pinned):
    """The roles whose twist would move a joint the solve placed, so Pose Body leaves them as solved: a branch (the
    chest, whose turn its cone already bounds), a pinned foot, and any bone with a body joint below it off its own
    axis (an imported rig's bone tail points anywhere). Fingers, eyes and the jaw are not the solve's: they turn with
    their hand or head."""
    keep = set(pinned)
    pose = obj.pose.bones
    for role in tree:
        kids = [k for k in children.get(role, []) if k in SOLVED]
        if len(kids) > 1 and tree.get(role) is not None:
            keep.add(role)
            continue
        bone = pose[roles[role]]
        axis, length = (bone.tail - bone.head), max(bone.length, 1e-9)
        for kid in kids:
            off = pose[roles[kid]].head - bone.head
            if (off - axis.normalized() * off.dot(axis.normalized())).length > 1e-3 * length:
                keep.add(role)
    return keep


def _chain(tree, role):
    out = []
    while role is not None:
        out.append(role)
        role = tree.get(role)
    return out


def _managed(obj, names=()):
    """(bone, constraint) names Pose Body does not probe through ``rig_drive``: Angelo's own IK controls (which it
    snaps itself), Angelo's posing twist limits, and constraints targeting external objects (world anchors)."""
    from . import ik_controls, rig_twist_pose
    managed = {(bone, c.name) for limb in ik_controls.limbs(obj)
               for bone, c in zip((limb["upper"], limb["lower"], limb["end"]), ik_controls.switches(obj, limb))}
    managed.update((pb.name, c.name) for pb, c in rig_twist_pose.owned(obj))
    for name in names:
        for c in obj.pose.bones[name].constraints:
            if c.type == 'ARMATURE':
                if not any(t.target is obj for t in c.targets):
                    managed.add((name, c.name))
            elif getattr(c, "target", None) is not obj:
                managed.add((name, c.name))
    return managed


def _own_driven(obj, names):
    """Role bones in ``names`` driven by the rig's own controls (internal constraints targeting ``obj`` or drivers
    other than Angelo's IK / twist limits; external world anchors stay on the direct path so read-back reports them)."""
    from . import ik_controls, rig_twist_pose
    ours = [c for _pb, c in rig_twist_pose.owned(obj)]
    own_paths = {c.path_from_id(prop) for c in ours for prop, _, _, _ in rig_twist_pose.DRIVEN}
    out = []
    for n in names:
        for c in obj.pose.bones[n].constraints:
            if c.name in ik_controls.OURS or any(c == o for o in ours):
                continue
            internal = (any(t.target is obj for t in c.targets) if c.type == 'ARMATURE'
                        else getattr(c, "target", None) is obj)
            if internal:
                out.append(n)
                break
    drivers = obj.animation_data.drivers if obj.animation_data else ()
    for fcurve in drivers:
        if fcurve.data_path in own_paths:
            continue
        out += [n for n in names if fcurve.data_path.startswith('pose.bones["%s"]' % n) and n not in out]
    return out


def _controls(obj, names, asked_count=1, snapped=False, keyed=False):
    """The rig's own controls for the role bones it drives: ({bone: control}, {(bone, property): (was, now)} switches
    set), or RigError("constrained") naming the bones no control moves, with every switch put back. Agent code's run
    is priced as retargeting's for worst-case write/retry passes plus explicit snap, read-back, and restore updates:
    before any probe (``rig_drive.within_a_turn``) and once the controls are known (``rig_drive.priced``), refused past
    one turn (``pose_too_long``) with every switch put back and re-evaluated (``rig_drive.put_back``)."""
    import time
    from . import rig_drive
    managed, height = _managed(obj, names), max(obj.dimensions.z, 0.1)
    passes, extra = write_budget(asked_count, snapped=snapped, keyed=keyed)
    evaluation = rig_drive.within_a_turn(obj, names, passes, height, managed, "pose_too_long", extra_updates=extra)
    before = rig_drive.kept_properties(obj)
    ordered = sorted(names, key=lambda name: len(obj.data.bones[name].parent_recursive))
    started = time.perf_counter()
    drive, switched, unmoved = rig_drive.controls(obj, ordered, height, managed, snapped=True)
    probing = time.perf_counter() - started
    if unmoved:
        rig_drive.put_back(obj, {key: before[key] for key in switched})
        raise RigError("constrained", *unmoved[:8])
    if drive and evaluation is not None:   # Agent code: probing measured plus worst-case writes/retries/snaps/restores.
        rig_drive.priced(obj, {drive.get(n, n) for n in names}, passes, probing, evaluation, before, "pose_too_long",
                         extra_updates=extra)
    return drive, {key: (before.get(key), value) for key, value in switched.items()}


def _apply_driven(obj, desired, drive, exact=None, sheared=(), lengths=None, r1_entries=None, r1_bones=None):
    """Each driven role bone's control placed so the bone gets its solved place (its rest offset from the bone, as
    retargeting places it), the rig evaluated between levels. When ``r1_bones`` is given, those bones take exact R1
    entries (``live=False``) inside the same parents-first pass while ``desired`` keeps live semantics and unrelated
    limbs outside both stay untouched. Returns ``(written, placed)``."""
    from . import rig_drive
    placed = driven_placed(obj, desired, drive, exact, sheared, r1_entries, r1_bones)
    kept = _in_effect(obj, drive, lengths or ({}, {}))
    return rig_drive.write(obj, placed, None, None, live=True, keep_scale=kept), placed


def _effectors_on_targets(obj, snapped, ends):
    """After the IK snap, the effector of each snapped limb the person targeted or pinned on the end joint where the
    SOLVE put it (world ``ends`` by end bone: within its range, reachable), its location only: the snap reads the FK
    end, which may differ from the solve's (Codex r15, r16: a planted foot's effector moved 9 cm; the raw goal undid
    Range of Motion; a rewritten rotation took the far Euler winding). Every other limb keeps the snap's result, as
    in R1: a foot follows the body it hangs from (Codex r20 MUST), and with a dormant FK scale never written
    (``_in_effect``) the FK end is the solve's."""
    bpy.context.view_layer.update()
    to_arm = obj.matrix_world.inverted()
    for limb in snapped:
        at, effector = ends.get(limb["end"]), limb.get("effector")
        if at is None or not effector:
            continue
        pb = obj.pose.bones[effector]
        kept = (pb.rotation_quaternion.copy(), pb.rotation_euler.copy(), tuple(pb.rotation_axis_angle), pb.scale.copy())
        m = pb.matrix.copy()
        m.translation = to_arm @ Vector(at)
        pb.matrix = m
        pb.rotation_quaternion, pb.rotation_euler, pb.rotation_axis_angle, pb.scale = kept   # Location only.
    bpy.context.view_layer.update()


def _key(obj, names, frame):
    """Key each bone's channels at ``frame`` with Blender's own keying, as ``rig_pose_write.write`` does: it makes
    the action and its slot when the rig has none, and maps the scene frame into an action being tweaked in the NLA."""
    for name in names:
        pb = obj.pose.bones[name]
        for path in ("location", rig_pose_write.ROTATION_PATH.get(pb.rotation_mode, "rotation_euler"), "scale"):
            pb.keyframe_insert(path, frame=frame, group=name)


def apply(obj, solved, frame=None):
    """Write the solved pose (and key it at ``frame``); only the role bones' values change, and the effectors and
    poles of limbs Angelo's IK drives (FK while written, then snapped back to IK). Role bones a rig's own controls
    drive are posed through those controls (``solved["switched"]`` names any switches set). The evaluated rig is read
    back afterwards into ``evaluated_errors``, ``evaluated_reached`` and ``twist_left``. A rig with both Angelo's IK
    and its own controls has both posed; an IK switch keeps the influence it had, live and keyed (with ``frame`` the
    effector and pole of each limb in IK now are keyed, never an influence)."""
    from . import ik_controls
    from .rig_edit import scene_time, set_time
    limbs = ik_controls.limbs(obj)
    drive = {}
    asked = set(solved.get("goals") or {}) | set(solved.get("pins") or {})   # Limbs the person placed or pinned.
    lengths = measured(obj, list(solved["desired"]))   # As the solve saw, before any write or switch.
    switched = [(limb, [(c, c.influence) for c in ik_controls.switches(obj, limb)]) for limb in limbs]
    switched = [(limb, saved) for limb, saved in switched if any(value > 0.0 for _, value in saved)]
    if _own_driven(obj, list(solved["desired"])):
        has_snapped = any(limb["end"] in asked for limb, _ in switched)
        drive, solved["switched"] = _controls(obj, list(solved["desired"]), len(asked), has_snapped, frame is not None)
    if not drive and solved.get("flat"):   # The plain writer would invert a frame with no inverse (rig_drive's
        raise RigError("scaled_flat")       # path writes through Blender's evaluated frame: Codex r15 SHOULD).
    # Limbs in IK now are suspended while written (FK keys against FK parents), then snapped back, with ``frame``
    # their effector and pole keyed at the posed hand or foot (R1's rule). Through the rig's own controls a limb no one
    # asked for stays in IK, its effector untouched (Codex r22 MUST: a hips lift took an IK hand off a prop).
    if drive:
        switched = [(limb, saved) for limb, saved in switched if limb["end"] in asked]
    snapped = [limb for limb, _ in switched]
    twist_bones = {solved["twist"].roles[r] for r in (solved.get("twist_held") or ())
                   if solved.get("twist") and r in solved["twist"].roles}
    plain_r1, plain_skip = (set(), set()) if drive else plain_plan(obj, solved, asked, twist_bones, snapped)
    asked_scope = r1_scope(obj, asked, drive, solved["desired"])
    r1_entries = {bone: solved.get("r1", {}).get(bone, entry) for bone, entry in solved["desired"].items()}
    touched = (set(solved["desired"]) | set(drive.values())
               | {limb[p] for limb in snapped for p in ("upper", "lower", "end", "effector", "pole") if limb.get(p)})

    def _write_once(r1_bones):
        for _limb, saved in switched:
            for constraint, _value in saved:
                constraint.influence = 0.0
        if drive:
            result, keyed = _apply_driven(obj, solved["desired"], drive, solved.get("exact"),
                                          set(solved.get("sheared") or ()), lengths,
                                          r1_entries if r1_bones is not None else None, r1_bones)
        else:
            use_r1 = plain_r1 if r1_bones is None else (plain_r1 | set(r1_bones))
            write_set = set(solved["desired"]) - plain_skip
            keyed = {b: (r1_entries[b] if b in use_r1 else solved["desired"][b]) for b in write_set}
            result = rig_pose_write.write(obj, keyed, None, keyed=write_set)
        if snapped:
            kept = [(c, c.influence) for limb in snapped for c in ik_controls.switches(obj, limb)]
            ik_controls.set_ik_fk(obj, 'IK', ends=[limb["end"] for limb in snapped], snap=True)
            _effectors_on_targets(obj, [limb for limb in snapped if limb["end"] in asked], solved.get("ends", {}))
            for constraint, value in kept:   # set_ik_fk turned them on to snap: back to what they were.
                constraint.influence = value
        for _limb, saved in switched:
            for constraint, value in saved:
                constraint.influence = value
        return result, keyed

    try:
        pose, keyed, eval_rig = write_or_r1(
            obj, solved, _write_once, allow_r1=bool(drive) or not (asked_scope <= plain_r1),
            touched=touched, drive=drive, updates_self=bool(drive) and not snapped)
        if frame is not None:
            _key(obj, keyed, frame)
            if drive:
                for owner, key in (solved.get("switched") or {}):
                    obj.pose.bones[owner].keyframe_insert('["%s"]' % bpy.utils.escape_identifier(key), frame=frame)
            if snapped:
                _key(obj, [limb[part] for limb in snapped for part in ("effector", "pole") if limb[part]], frame)
    finally:
        for _limb, saved in switched:   # The influence each switch had (a blend the person set stays one).
            for constraint, value in saved:
                if constraint.influence != value:
                    constraint.influence = value
    scene = bpy.context.scene
    back = scene_time(scene)
    try:   # Keyed: the animation evaluated at its key, even at the current frame (keying leaves the live values).
        if frame is not None:
            set_time(scene, frame)
            _read_back(obj, solved)
        elif eval_rig is not None:   # Reuse write_or_r1's final evaluated read-back (Codex r26 SHOULD 1).
            _read_back(obj, solved, rig=eval_rig)
        else:
            bpy.context.view_layer.update()
            _read_back(obj, solved)
    finally:
        if frame is not None:
            set_time(scene, back)
    return pose


def left(obj, targets):
    """{role: distance} from each target to where its role is now, on the evaluated pose (constraints included)."""
    roles, _mapping, _ = role_map(obj)
    bpy.context.view_layer.update()
    world = obj.matrix_world
    return {role: (world @ obj.pose.bones[roles[role]].head - Vector(target)).length
            for role, target in targets.items() if role in roles}


def _read_back(obj, solved, rig=None):
    """What the evaluated rig does, not what was asked (a bone the rig's own constraints pose stays where they put
    it), read from the working view layer's evaluation of ``obj``; when that does not evaluate it, ``unverified`` is
    True and nothing is claimed (``evaluated_reached`` None)."""
    rig = rig_twist.evaluated(obj) if rig is None else rig
    solved["unverified"] = rig is None
    solved["twist_left_degrees"], solved["twist_left"], solved["twist_unmeasured_bones"] = {}, [], []
    # What the read-back measured (rig_twist.Prepared.read_kind): "none" when nothing was read.
    solved["twist_read"] = "none" if rig is None or solved.get("twist") is None else solved["twist"].read_kind()
    if rig is None:
        solved["evaluated_errors"], solved["evaluated_reached"] = {}, None
        return
    world = rig.matrix_world
    placed = {**solved.get("goals", {}), **solved.get("pins", {})}
    solved["evaluated_errors"] = {name: (world @ rig.pose.bones[name].head - Vector(at)).length
                                  for name, at in placed.items()}
    solved["evaluated_reached"] = all(e <= solved.get("tolerance", 0.0) + 1e-6
                                      for e in solved["evaluated_errors"].values())
    if solved.get("twist") is not None:
        unmeasured = set()
        solved["twist_left_degrees"] = rig_twist.past(solved["twist"], rig=rig, unmeasured=unmeasured) or {}
        solved["twist_unmeasured_bones"] = sorted(solved["twist"].roles[r] for r in unmeasured)
        solved["twist_left"] = [r for r in solved["twist"].order if r in solved["twist_left_degrees"]]
