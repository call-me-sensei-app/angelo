# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""How Pose Body writes what it solved so each bone can hold it (doc/angelo/rigging.rst, "Pose Body"): squared
in the frame the written bone's channels act in, keeping its own scale and mirror, so a shear a scaled parent passes
down stays the parent's; which bones' own scales the solved pose shows (``_in_effect``); and how a control copied in
Local space is placed, through both bones' evaluated frames (``_local_copy``). Split from body_pose (module size)."""

from mathutils import Matrix, Vector

from . import rig_pose_write


def _flat(m):
    """Whether the 3x3 ``m`` is singular whatever its size: an axis scaled to nothing, or two axes made one (its
    determinant against its axes' lengths; a uniformly tiny scale is not flat: Codex r8)."""
    lengths = [m.col[i].length for i in range(3)]
    return min(lengths) <= 1e-9 * max(lengths) or abs(m.determinant()) <= 1e-9 * lengths[0] * lengths[1] * lengths[2]


def _rigid(m):
    """Whether the 3x3 ``m`` is a rotation: unit axes, square to each other (to float32 noise in a scale)."""
    lengths = [m.col[i].length for i in range(3)]
    return (max(abs(length - 1.0) for length in lengths) <= 1e-5 and m.determinant() > 0.0
            and max(abs(m.col[a].dot(m.col[b])) for a, b in ((0, 1), (1, 2), (0, 2))) <= 1e-5)


def _channel_frame(obj, bone):
    """The 3x3 frame ``rig_pose_write.write`` decomposes ``bone``'s channels against: its parent's pose times its rest
    there."""
    pose = rig_pose_write.chain(obj, {})
    data = obj.data.bones[bone]
    return ((pose[data.parent.name] if data.parent else Matrix.Identity(4))
            @ rig_pose_write.rest_in_parent(data)).to_3x3()


def evaluated_frame(obj, bone):
    """The 4x4 frame Blender evaluates ``bone``'s channels in now: its parent as evaluated (a constraint's scale on it
    included) times its rest there, by Blender's own Local to Pose conversion (each Inherit mode as Blender counts it)."""
    return obj.convert_space(pose_bone=obj.pose.bones[bone], matrix=Matrix.Identity(4), from_space='LOCAL',
                             to_space='POSE')


def channel_frame4(obj, bone):
    """``_channel_frame`` as a 4x4: the frame ``rig_pose_write.write`` decomposes ``bone``'s channels against."""
    pose = rig_pose_write.chain(obj, {})
    data = obj.data.bones[bone]
    return (pose[data.parent.name] if data.parent else Matrix.Identity(4)) @ rig_pose_write.rest_in_parent(data)


def _turned_in_frame(frame, arm_turn, posed):
    """The armature-space 3x3 that turns ``bone`` (posed as ``posed``) by ``arm_turn`` with local values a bone can
    hold. The turn is taken in the frame the bone's own channels act in, the one ``rig_pose_write.write`` decomposes
    against (its parent's pose times its rest there): whatever the parent passes down (a scale, or the shear a scaled
    parent gives a turned child) stays the parent's, and the bone's own values stay a rotation times its own scale and
    mirror. Gram-Schmidt from Y in that frame keeps the bone's direction and roll plane following the turn exactly (the
    frame maps both back linearly); a turn that is a rotation in that frame (any frame of one scale) is applied as it
    is, and no turn leaves the bone as it was (Codex r9-r11: the turn was squared in the armature's space, so a scaled
    Root's shear on the hips was dropped and their local scale changed). ``frame``: ``_channel_frame``. None when it
    cannot be squared (``_squared``)."""
    return _squared(frame, arm_turn @ posed, posed)


def _squared(frame, exact, posed):
    """``exact`` (a turned armature-space 3x3) as a bone whose channels act in ``frame`` (3x3) can hold it: the turn
    squared there by Gram-Schmidt from Y, times the bone's own scale and mirror (read from ``posed``, its basis now).
    None when that cannot be done (a frame or own axes collapsed): the caller keeps ``exact``, R1's matrix."""
    from .retarget import _upright
    if _flat(frame):
        return None
    inverse = frame.inverted()
    own = inverse @ posed
    if _flat(own):   # Collapsed own axes (a zero scale) give Gram-Schmidt no Y to start from (Codex r12 SHOULD).
        return None
    size = Vector([own.col[i].length for i in range(3)])
    if own.determinant() < 0.0:   # A mirrored bone stays mirrored (on X, as Gram-Schmidt keeps Y and Z).
        size.x = -size.x
    return frame @ _upright(inverse @ exact) @ Matrix.Diagonal(size)


def squared_for(obj, name, exact):
    """``exact`` (an armature-space 4x4) for pose bone ``name`` of ``obj``, squared in the frame Blender writes that
    bone's channels in (``Object.convert_space`` POSE to LOCAL, so its parent as evaluated now and its inheritance
    settings count): the matrix to assign its ``matrix``. A control that drives the hips is written so (Codex r12
    MUST: the turn was squared in the deform bone's frame, and a control under a parent scaled (2, 1, 1) took on that
    parent's shear as a local X scale of 1.46). ``exact`` unchanged when it cannot be squared."""
    from .retarget import _upright
    pb = obj.pose.bones[name]
    local = obj.convert_space(pose_bone=pb, matrix=exact, from_space='POSE', to_space='LOCAL')
    own = pb.matrix_basis.to_3x3()
    if _flat(local.to_3x3()) or _flat(own):
        return exact
    size = Vector([own.col[i].length for i in range(3)])
    if own.determinant() < 0.0:
        size.x = -size.x
    basis = (_upright(local.to_3x3()) @ Matrix.Diagonal(size)).to_4x4()
    basis.translation = local.translation
    return obj.convert_space(pose_bone=pb, matrix=basis, from_space='LOCAL', to_space='POSE')


def _local_copy(obj, name, control):
    """For a bone that copies ``control`` in Local space (Copy Transforms, both spaces Local): the map from the bone's
    armature-space pose to the control's, through each one's own evaluated frame (the bone's Local value is the
    control's: Blender's convert_space both ways). None for any other link, placed by the rest offset as R1 does
    (Codex r14-r16: the rest offset alone missed when the rests' axes or the parents' evaluated frames differ)."""
    pb = obj.pose.bones[name]
    if not any(c.type == 'COPY_TRANSFORMS' and c.target is obj and c.subtarget == control and c.mix_mode == 'REPLACE'
               and c.owner_space == 'LOCAL' and c.target_space == 'LOCAL' and c.influence == 1.0 and not c.mute
               for c in pb.constraints):
        return None
    target = obj.pose.bones[control]

    def to_control(matrix):
        local = obj.convert_space(pose_bone=pb, matrix=matrix, from_space='POSE', to_space='LOCAL')
        return obj.convert_space(pose_bone=target, matrix=local, from_space='LOCAL', to_space='POSE')
    return to_control


def local_to_control(obj, bone, control, matrix):
    """The pose of ``control`` that a Local-to-Local copy turns into ``matrix`` (armature space) on ``bone``: the
    bone's Local value through its own evaluated frame, then the control's pose with that Local value under its parent
    as evaluated now (Blender's convert_space both ways), asked when the control is written."""
    pb = obj.pose.bones[bone]
    local = obj.convert_space(pose_bone=pb, matrix=matrix, from_space='POSE', to_space='LOCAL')
    return obj.convert_space(pose_bone=obj.pose.bones[control], matrix=local, from_space='LOCAL', to_space='POSE')


def _in_effect(obj, drive, lengths):
    """The bones (or controls) whose own scale the pose the solve measured shows, so the live writer keeps it: the
    length that bone had when solved equals the one its channels give under its parent as evaluated then (a control:
    through its rest offset). ``lengths`` is ``measured(obj)``. Otherwise the scale is dormant (an FK scale under
    active IK; a rig's inactive FK control) and the writer keeps Blender's decomposition, as R1 (Codex r16: a 1.2
    forearm moved an untargeted hand and a wrist). The parent is the evaluated one, never one built from channels: a
    parent a constraint sizes (Copy Transforms with Remove Target Shear) gives its children that size, which is in
    effect, and the writer must keep it (the R1 regression suite, 12-04: a hips lift shrank the arm 2%)."""
    seen, implied = lengths
    bones, kept = obj.data.bones, set()
    for name, axes in seen.items():
        control = drive.get(name, name)
        own = implied.get(control)
        if own is None:
            continue
        if control != name:
            own = own @ (bones[name].matrix_local.inverted() @ bones[control].matrix_local).inverted()
        # Every axis, not the length alone: a dormant width scale (1.2, 1, 1) on an inactive FK forearm is not the
        # pose the solve measured (Codex r17 MUST: an FK switch revived it).
        if all(abs(own.col[i].length - axes[i]) <= 1e-4 * max(axes[i], 1e-9) for i in range(3)):
            kept.add(control)
    return kept


def measured(obj, names):
    """What ``_in_effect`` compares, taken before anything is written or switched: ``names``' evaluated lengths, and
    every bone's matrix from its own channels under its parent as evaluated (Blender's own LOCAL to POSE conversion,
    so each Inherit Scale and Inherit Rotation mode counts as Blender counts it)."""
    bones = obj.pose.bones
    seen = {name: tuple(bones[name].matrix.col[i].length for i in range(3)) for name in names}
    implied = {pb.name: obj.convert_space(pose_bone=pb, matrix=pb.matrix_basis, from_space='LOCAL', to_space='POSE')
               for pb in bones}
    return seen, implied


def _moved_by(posed, exact, control, offset):
    """The pose of ``control`` (a pose bone) that moves the bone it drives from ``posed`` to ``exact`` (armature
    space): the control moved by that same change, ``exact @ posed^-1``, so whatever lies between them (a scaled parent,
    Remove Target Shear, a rest offset) stays as it was; a lift moves the control by the lift alone (the R1 regression
    suite, 12-04: a control set from the hips' pose by its rest offset changed its parent's scale, or the hips' size
    under Remove Target Shear). R1's rest-offset placement (``offset``) when ``posed`` has no inverse."""
    if _flat(posed.to_3x3()):
        return exact @ offset
    return exact @ posed.inverted() @ control.matrix


def chain_bones(obj, names):
    """``names`` and every ancestor of each in ``obj.data.bones`` (armature hierarchy, unmapped helpers included)."""
    bones = obj.data.bones
    return {b.name for n in names if n in bones for b in (bones[n], *bones[n].parent_recursive)}


def r1_scope(obj, names, drive, desired):
    """Role bones in ``desired`` along the chains of ``names`` and any shared deform or control ancestors (Codex r26
    MUST 3: R1 applies only to the affected chain(s) coherently through shared ancestors, leaving unrelated limbs)."""
    drive = drive or {}
    scope = chain_bones(obj, names)
    if drive:
        prev = -1
        while len(scope) != prev:
            prev = len(scope)
            controls = {drive[b] for b in scope if b in drive}
            ctrl_chain = chain_bones(obj, controls)
            scope |= ctrl_chain | {r for r in desired if drive.get(r, r) in ctrl_chain}
    return {r for r in desired if r in scope}


def plain_plan(obj, solved, asked, twist_bones=(), snapped=()):
    """``(plain_r1, skip)`` for the plain writer before anything is written:
    * ``plain_r1``: role bones taking R1 on the first pass, chosen per reached/pinned chain (``asked | twist_bones``)
      and independently for each untargeted snapped IK limb (only its own limb bones, reconciling only ancestors shared
      by chains that actually need R1; Codex r27 MUST 1). Unrelated branches and untargeted IK legs never trigger R1 on
      an unrelated FK wrist.
    * ``skip``: unrelated bones outside every asked/twist/snapped scope whose evaluated or planned pose disagrees with
      ``rig_pose_write``'s full-inheritance chain, omitted so their local channels stay intact."""
    desired = solved["desired"]
    r1_entries = {b: solved.get("r1", {}).get(b, e) for b, e in desired.items()}
    model, pose_bones = rig_pose_write.chain(obj, {}), obj.pose.bones
    ik_by_end = {limb["end"]: {limb[p] for p in ("upper", "lower", "end") if limb.get(p) in desired}
                 for limb in snapped}
    ik_bones = {b for lb in ik_by_end.values() for b in lb}
    plain_r1, scoped = set(), set(ik_bones)
    for end in set(asked) | set(twist_bones):
        chain = r1_scope(obj, {end}, {}, desired)
        scoped |= chain
        limb_bones = next((lb for lb in ik_by_end.values() if end in lb), set())
        non_ik = [b for b in chain if b not in ik_bones]
        if non_ik and (any(_differs(model[b], pose_bones[b].matrix) for b in non_ik)
                       or bool(_planned_mismatches(obj, desired, non_ik))):
            plain_r1 |= chain
        elif limb_bones and _planned_mismatches(obj, desired, limb_bones):
            plain_r1 |= chain
        elif limb_bones and any(_differs(model[b], pose_bones[b].matrix) for b in limb_bones):
            plain_r1 |= limb_bones
    for end, limb_bones in ik_by_end.items():
        if end not in asked and limb_bones and (
                any(_differs(model[b], pose_bones[b].matrix) for b in limb_bones)
                or bool(_planned_mismatches(obj, desired, limb_bones))):
            plain_r1 |= limb_bones
    outside = [bone for bone in desired if bone not in scoped]
    skip = {bone for bone in outside if _differs(model[bone], pose_bones[bone].matrix)}
    rest = [bone for bone in outside if bone not in skip]
    if rest:
        planned = {b: (r1_entries[b] if b in plain_r1 else desired[b]) for b in desired if b not in skip}
        skip |= _planned_mismatches(obj, planned, rest, plan_bones=set(planned))
    return plain_r1, skip


def _planned_mismatches(obj, desired, scope=None, plan_bones=None):
    """Bones in ``scope`` (default: all ``desired``) where Blender's bone inheritance disagrees with the plain writer's
    planned write over ``plan_bones`` (default: ``scope``). Uses ``hand_inherit.parent_transform`` (exact Blender
    composition) only when some bone in the checked chain has Inherit Scale != Full, Inherit Rotation off, or Local
    Location off."""
    import numpy as np
    from . import hand_inherit
    bones = obj.data.bones
    checked = list(desired) if scope is None else [b for b in scope if b in desired]
    chain = {b for bone in checked for b in (bones[bone], *bones[bone].parent_recursive)}
    if not any(b.parent is not None
               and (b.inherit_scale != 'FULL' or not b.use_inherit_rotation or not b.use_local_location)
               for b in chain):
        return set()
    plan = {b: desired[b] for b in (checked if plan_bones is None else plan_bones) if b in desired}
    planned = rig_pose_write.chain(obj, plan)
    pose_bones, actual = obj.pose.bones, {}
    for b in sorted(chain, key=lambda item: len(item.parent_recursive)):
        name, parent = b.name, b.parent
        rest = np.array(b.matrix_local, dtype=np.float64)
        parent_rest = np.array(parent.matrix_local, dtype=np.float64) if parent else None
        if name in plan:
            natural = (planned[parent.name] if parent else Matrix.Identity(4)) @ rig_pose_write.rest_in_parent(b)
            loc, rot, scale = (natural.inverted_safe() @ planned[name]).decompose()
            basis = np.array(Matrix.LocRotScale(loc, rot, scale), dtype=np.float64)
        else:
            basis = np.array(pose_bones[name].matrix_basis, dtype=np.float64)
        if b.use_connect:
            basis[:3, 3] = 0.0
        if parent is not None and b.use_inherit_rotation and b.inherit_scale == 'FULL' and b.use_local_location:
            actual[name] = actual[parent.name] @ (np.linalg.inv(parent_rest) @ rest) @ basis
        else:
            rotscale, loc_m, post = hand_inherit.parent_transform(
                rest, parent_rest, actual[parent.name] if parent else None,
                inherit_rotation=b.use_inherit_rotation, inherit_scale=b.inherit_scale,
                local_location=b.use_local_location)
            out = rotscale @ basis
            out[:3, 3] = (loc_m @ np.append(basis[:3, 3], 1.0))[:3]
            out[:3, :3] = out[:3, :3] * post
            actual[name] = out
    return {bone for bone in checked if _differs(planned[bone], actual[bone])}


def snapshot(obj, names=None):
    """Copy local channels of ``names`` (default: every pose bone) so a write can be compared with R1's cleanly."""
    bones = obj.pose.bones
    picked = (bones[n] for n in names if n in bones) if names is not None else bones
    return {pb.name: (pb.location.copy(), pb.rotation_quaternion.copy(), pb.rotation_euler.copy(),
                      tuple(pb.rotation_axis_angle), pb.scale.copy()) for pb in picked}


def restore(obj, saved):
    """Put back channels saved by ``snapshot`` and re-evaluate so ``pb.matrix`` is current."""
    import bpy
    bones = obj.pose.bones
    for name, (loc, quat, euler, axis_angle, scale) in saved.items():
        pb = bones[name]
        pb.location, pb.rotation_quaternion, pb.rotation_euler = loc.copy(), quat.copy(), euler.copy()
        pb.rotation_axis_angle, pb.scale = axis_angle, scale.copy()
    bpy.context.view_layer.update()


def target_errors(obj, solved, update=True):
    """``(errors, evaluated_rig)``: evaluated world distances from each targeted or pinned bone to where the solve
    placed it (``solved["ends"]``, respecting Range of Motion and Balance), plus the evaluated armature so ``apply``
    can reuse it without a second read-back evaluation."""
    import bpy
    from . import rig_twist
    if update:
        bpy.context.view_layer.update()
    rig = rig_twist.evaluated(obj)
    if rig is None:
        return {}, None
    world, ends = rig.matrix_world, solved.get("ends") or {}
    asked = {**solved.get("goals", {}), **solved.get("pins", {})}
    return ({name: (world @ rig.pose.bones[name].head - Vector(ends.get(name, at))).length
             for name, at in asked.items() if name in rig.pose.bones}, rig)


def driven_placed(obj, entries, drive, exact=None, sheared=(), r1_entries=None, r1_bones=None):
    """Build ``rig_drive.write``'s placement dict for ``entries`` (live semantics) and, when ``r1_bones`` is given,
    exact R1 entries (tagged ``"r1"`` so ``rig_drive.write`` writes them with ``live=False`` inside one coherent
    parents-first pass) for ``r1_bones`` only; bones outside ``entries`` and ``r1_bones`` are untouched."""
    bones, exact, r1_bones = obj.data.bones, exact or {}, set(r1_bones or ())
    placed = {}
    for name, entry in entries.items():
        if name in r1_bones:
            continue
        control = drive.get(name)
        whole = exact.get(name) if not isinstance(entry, tuple) else None
        if control is None:
            placed[name] = entry if whole is None else ("squared" if name in sheared else "whole", whole)
            continue
        offset = bones[name].matrix_local.inverted() @ bones[control].matrix_local
        local = _local_copy(obj, name, control)
        kind = "squared" if name in sheared else "whole"
        if whole is not None and local:
            placed[control] = ("local", whole, name, kind)
        elif whole is not None:
            placed[control] = (kind, _moved_by(obj.pose.bones[name].matrix, whole, obj.pose.bones[control], offset))
        else:
            matrix = entry[1] if isinstance(entry, tuple) else entry
            moved = matrix @ offset
            placed[control] = (entry[0], moved) if isinstance(entry, tuple) else moved
    for name in r1_bones:
        entry = (r1_entries or entries)[name]
        control = drive.get(name)
        if control is None:
            placed[name] = ("r1", entry)
            continue
        matrix = entry[1] if isinstance(entry, tuple) else entry
        moved = matrix @ (bones[name].matrix_local.inverted() @ bones[control].matrix_local)
        placed[control] = ("r1", ("rotation", moved) if isinstance(entry, tuple) else moved)
    return placed


def write_budget(asked_count, snapped=False, keyed=False):
    """``(passes, extra_updates)`` for worst-case driven Pose Body writes: ``passes`` hierarchy-level writes
    (2 for one target/pin: live + R1; 3 for multi-target/pin: live + R1 + hybrid) plus explicit non-level updates
    (per pass: 1 restore, plus 1 IK snap, 2 effector-placement, and 1 read-back when ``snapped``; plus 2 frame sets
    when ``keyed``; Codex r27 SHOULD 2)."""
    passes = 2 if asked_count <= 1 else 3
    extra = passes * (5 if snapped else 1) + (2 if keyed else 0)
    return passes, extra


def write_or_r1(obj, solved, write_once, allow_r1=True, touched=None, drive=None, updates_self=False):
    """Run ``write_once(None)``; if any targeted or pinned bone misses where the solve placed it beyond numerical
    noise, compare every goal and pin individually against R1 on the asked chains from the same pre-write channels,
    apply R1 only to the improved chain(s) (with coherent shared ancestors and unrelated limbs untouched), and verify
    the final pose against that per-goal/per-pin R1 floor (Codex r26 MUST 2, MUST 3). Returns ``(pose, keyed, rig)``."""
    from . import rig_twist
    before = snapshot(obj, touched) if allow_r1 and solved.get("r1") else None
    pose, keyed = write_once(None)
    if before is None:
        return pose, keyed, None
    ours_err, eval_rig = target_errors(obj, solved, update=not updates_self)
    noise = max(5e-5, 0.02 * solved.get("tolerance", 0.0))
    if not ours_err or all(e <= noise for e in ours_err.values()):
        return pose, keyed, eval_rig
    desired = solved["desired"]
    asked_r1 = r1_scope(obj, set(ours_err), drive, desired)
    if not asked_r1:
        return pose, keyed, eval_rig
    ours_snap = snapshot(obj, touched)
    restore(obj, before)
    r1_pose, r1_keyed = write_once(asked_r1)
    r1_err, r1_rig = target_errors(obj, solved, update=not updates_self)
    improved = {k for k in ours_err if k in r1_err and r1_err[k] + noise < ours_err[k]}
    regressed = {k for k in ours_err if k in r1_err and r1_err[k] > ours_err[k] + noise}
    if not improved:
        restore(obj, ours_snap)
        return pose, keyed, rig_twist.evaluated(obj)
    if not regressed and improved == set(ours_err):
        return r1_pose, r1_keyed, r1_rig
    subset = r1_scope(obj, improved, drive, desired)
    if regressed:
        subset -= r1_scope(obj, regressed, drive, desired)
    if subset and subset != asked_r1:
        r1_snap = snapshot(obj, touched) if not regressed else None
        restore(obj, before)
        hyb_pose, hyb_keyed = write_once(subset)
        hyb_err, hyb_rig = target_errors(obj, solved, update=not updates_self)
        if (hyb_err and all(hyb_err.get(k, float("inf")) <= min(ours_err[k], r1_err[k]) + noise for k in ours_err)
                and any(hyb_err.get(k, float("inf")) + noise < ours_err[k] for k in improved)):
            return hyb_pose, hyb_keyed, hyb_rig
        if r1_snap is not None:
            restore(obj, r1_snap)
            return r1_pose, r1_keyed, rig_twist.evaluated(obj)
        restore(obj, ours_snap)
        return pose, keyed, rig_twist.evaluated(obj)
    if not regressed:
        return r1_pose, r1_keyed, r1_rig
    restore(obj, ours_snap)
    return pose, keyed, rig_twist.evaluated(obj)


def _differs(model, evaluated):
    """Whether a bone's evaluated pose is not the one its channels give (``rig_pose_write.chain``)."""
    return any(abs(model[i][j] - evaluated[i][j]) > 1e-5 for i in range(3) for j in range(4))
