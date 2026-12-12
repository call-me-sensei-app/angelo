# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Posing a rig through its own controls when its role bones are driven (doc/angelo/rigging.rst, "Rigs that drive
their own bones").

The rig check pairs roles with deforming bones. On a control rig those bones follow other bones through
constraints (a generated Rigify rig's DEF bones follow tweak and ORG bones, which follow its FK or IK controls), so a
key on the deforming bone is overwritten when the rig evaluates and nothing moves. For each such bone this module
finds the control that moves it, by layout and by trying, never by name:

* **Candidates**: bones that no constraint pins (no Copy Transforms, Copy Rotation or Child Of in force), not
  deforming, the ``CLOSEST`` nearest the bone's rest head within ``AROUND`` of the height.
* **The probe**: turning a candidate by ``PROBE`` radians about its own X must turn the bone by the same rotation
  (within ``MATCH`` radians) once the rig evaluates. Of the candidates that pass, one starting at the bone's joint
  (``NEAR`` of the height) that moves the most deforming bones (an FK control carries the limb below it; a tweak
  moves one bone); without one, the nearest that passes (Rigify's torso turns the pelvis bone from the belly).
* **Switches**: when no candidate passes, the custom properties that drivers read for the influence of the
  constraints on the bone's way up (its constraints' targets and its parents) are tried at their ends (their
  interface range, else 0 and 1); a value under which a candidate passes is kept, as an IK/FK switch is set to FK.

``write`` poses the controls parents first, letting the rig evaluate between levels so each control is placed from
its parent as the rig really puts it; constraints and drivers stay as they are. Without driven role bones nothing
here runs and the 2.1.0 path (``rig_pose_write``) is unchanged.

``seconds`` is the cost term checked before any work: the evaluations the probes and the writes make (one per
candidate tried; one per hierarchy level of the bones ``write`` poses, per frame, a driven bone's nearest candidate
standing in for the control probing will find) times the rig's own measured evaluation time. Once probing has found
the controls (switch retries included), ``write_seconds`` prices the writes exactly, from the levels of the bones
``write`` will pose. ``within_a_turn`` (before any probe) and ``priced`` (after probing, adding the probing time
measured) refuse agent code past ``wrapped_op_budget.TURN_BUDGET_S`` at either point, for retargeting (``too_long``)
and Pose Body (``pose_too_long``) alike; the person's own run always goes ahead.
"""

import bpy
from mathutils import Matrix

PINNING = ('COPY_TRANSFORMS', 'COPY_ROTATION', 'CHILD_OF')
DRIVING = PINNING + ('COPY_LOCATION', 'STRETCH_TO', 'DAMPED_TRACK', 'TRACK_TO', 'LOCKED_TRACK', 'IK', 'ARMATURE')
NEAR = 0.02         # of the rig's height: a control's rest head this near the bone's starts at the same joint
AROUND = 0.25       # of the rig's height: controls this near the bone's rest head are tried
CLOSEST = 12        # and at most this many, nearest first
PROBE = 0.2         # radians a candidate is turned by to see what it moves
MATCH = 0.01        # radians: the bone turned by the same rotation
MOVED = 1e-5        # armature units: a deforming bone this far off its matrix has moved


def evaluation_seconds(target, trials=3):
    """The rig's own evaluation time: the median of ``trials`` updates after tagging it."""
    import time
    spent = []
    for _ in range(trials):
        target.update_tag(refresh={'DATA'})
        started = time.perf_counter()
        _update()
        spent.append(time.perf_counter() - started)
    return sorted(spent)[len(spent) // 2]


def levels(target, posed):
    """The hierarchy levels ``write`` poses ``posed`` in, evaluating the rig after each one."""
    return len({len(target.data.bones[n].parent_recursive) for n in posed})


def seconds(target, names, frame_count, height, managed=(), evaluation=None, extra_updates=0):
    """The estimated seconds of probing and writing ``names`` over ``frame_count`` frames (0 when no role bone is
    driven: the plain path, whose own bound is ``bone_frames``). ``evaluation``: the rig's evaluation time, when
    measured already (``evaluation_seconds``). ``extra_updates``: explicit non-level updates (snap, read-back, restore)."""
    driven_names = [n for n in names if driven(target, n, managed) or _under_driven(target, n, managed)]
    if not driven_names:
        return 0.0
    near = {n: _candidates(target, n, height) for n in driven_names}
    probes = sum(len(c) for c in near.values())   # One evaluation per candidate.
    posed = [c[0][1] if c else n for n, c in near.items()] + [n for n in names if n not in near]
    return (probes + levels(target, posed) * frame_count + extra_updates) * (evaluation or evaluation_seconds(target))


def write_seconds(target, posed, frame_count, evaluation):
    """The writes' seconds once the controls are known: one evaluation per level of ``posed`` (the bones ``write``
    poses: each driven bone's control and the other role bones) per frame."""
    return levels(target, posed) * frame_count * evaluation


def within_a_turn(target, names, frame_count, height, managed, code, priced=None, extra_updates=0):
    """Agent code's work through a rig whose bones follow its controls is refused before any of it,
    ``RigError(code, seconds)``, when its cost term (``seconds``) is past one turn's budget; the person's own run always
    goes ahead. Returns the rig's evaluation time measured for it (None when not measured: the person's run);
    ``priced`` (a dict) receives the estimate as "cost"."""
    from . import grant_guard, wrapped_op_budget
    from .rig_edit import RigError
    if not grant_guard.script_running():
        return None
    evaluation = evaluation_seconds(target)
    cost = seconds(target, names, frame_count, height, managed, evaluation, extra_updates=extra_updates)
    if priced is not None:
        priced["cost"] = cost
    if cost > wrapped_op_budget.TURN_BUDGET_S:
        raise RigError(code, "%.0f" % cost)
    return evaluation


def priced(target, posed, frame_count, probing, evaluation, kept, code, extra_updates=0):
    """The work's seconds once its controls are known: the probing measured plus the writes (``write_seconds``) and
    any explicit ``extra_updates`` (snap, read-back, restore). With ``kept`` (agent code: every numeric custom property
    before probing, {(bone, key): value}), a cost past one turn is refused, ``RigError(code, seconds)``, those
    properties put back first (the switches probing set); the person's own run (``kept`` None) always goes ahead."""
    from . import wrapped_op_budget
    from .rig_edit import RigError
    cost = probing + write_seconds(target, posed, frame_count, evaluation) + extra_updates * evaluation
    if kept is not None and cost > wrapped_op_budget.TURN_BUDGET_S:
        put_back(target, kept)
        raise RigError(code, "%.0f" % cost)
    return cost


def set_property(target, owner, key, value):
    """Set a pose bone's custom property while probing. No tag: each probe's own pose edit re-evaluates the drivers
    that read it, and a write after probing does too (a tag here re-read an animated, copied rig mid-probe and moved
    its pose: test_blender_twist_limits, operators_disclose_what_they_read)."""
    target.pose.bones[owner][key] = value


def put_back(target, kept):
    """Every property in ``kept`` ({(bone, key): value}) set back after a refusal, and the rig tagged and evaluated
    so the drivers reading them evaluate as before (an ID property assigned from Python sends no update: nothing is
    written after a refusal, so the rig would otherwise keep evaluating as probed)."""
    for (owner, key), value in kept.items():
        if target.pose.bones[owner].get(key) != value:
            set_property(target, owner, key, value)
    target.update_tag(refresh={'DATA'})
    _update()


def kept_properties(target):
    """Every numeric custom property on ``target``'s pose bones, {(bone, key): value}: what ``priced`` puts back."""
    return {(pb.name, key): pb[key] for pb in target.pose.bones for key in pb.keys()
            if isinstance(pb[key], (int, float))}


def driven(target, name, managed=()):
    """Whether a constraint in force moves the bone ``name`` (a key on it alone would be overwritten); constraints in
    ``managed`` ((bone, constraint) names: Angelo's own IK controls, which retarget keys itself) don't count."""
    return any(c.type in DRIVING and c.enabled and c.influence > 1e-3 and (name, c.name) not in managed
               for c in target.pose.bones[name].constraints)


def _under_driven(target, name, managed):
    """Whether a bone above ``name`` is driven: its key would ride on a pose the rig makes (a Rigify DEF shoulder
    under the ORG bone its control drives), so a control is looked for, and the bone keyed itself without one."""
    return any(driven(target, parent.name, managed) for parent in target.pose.bones[name].parent_recursive)


def _pinned(pb):
    return any(c.type in PINNING and c.enabled and c.influence >= 0.5 for c in pb.constraints)


def _update():
    bpy.context.view_layer.update()


def _candidates(target, name, height):
    """The unpinned, non-deforming bones nearest the bone's rest head (within ``AROUND`` of the height, at most
    ``CLOSEST``), nearest first, with their distances."""
    head = target.data.bones[name].head_local
    near = sorted(((other.head_local - head).length, other.name) for other in target.data.bones
                  if other.name != name and not other.use_deform and not _pinned(target.pose.bones[other.name])
                  and (other.head_local - head).length <= AROUND * height)
    return near[:CLOSEST]


def _off(a, b):
    return max(abs(x - y) for row_a, row_b in zip(a, b) for x, y in zip(row_a, row_b)) > MOVED


def _base(target):
    """Every pose bone's evaluated matrix now: what each probe compares with (the rig evaluated first)."""
    _update()
    return {pb.name: pb.matrix.copy() for pb in target.pose.bones}


def _probe(target, control, name, deform, base):
    """(passes, deforming bones moved) of turning ``control``, against ``base`` (``_base``). The control is put back
    without an update: the next probe's update evaluates that and its own turn at once, so each candidate costs one
    evaluation, not two; whoever probes last settles the rig (``controls``). The control's own channels are put back
    exactly (``matrix_basis`` round-trips an Euler or axis-angle bone with float round-off: a refused pose would
    otherwise leave every probed control a hair off its value)."""
    pb, bone_pb = target.pose.bones[control], target.pose.bones[name]
    saved = pb.matrix_basis.copy()
    channels = (pb.location.copy(), pb.rotation_quaternion.copy(), pb.rotation_euler.copy(),
                tuple(pb.rotation_axis_angle), pb.scale.copy())
    before_c = base[control].to_3x3().normalized()
    try:
        pb.matrix_basis = saved @ Matrix.Rotation(PROBE, 4, 'X')
        _update()
        turn_c = pb.matrix.to_3x3().normalized() @ before_c.inverted()
        turn_b = bone_pb.matrix.to_3x3().normalized() @ base[name].to_3x3().normalized().inverted()
        same = turn_b.to_quaternion().rotation_difference(turn_c.to_quaternion()).angle < MATCH
        turned = turn_b.to_quaternion().angle > PROBE / 2
        moved = sum(1 for n in deform if _off(target.pose.bones[n].matrix, base[n]))
    finally:
        pb.location, pb.rotation_quaternion, pb.rotation_euler, pb.rotation_axis_angle, pb.scale = channels
    return same and turned, moved


def _best(target, name, height, deform, base, taken=()):
    """The control for ``name``: of the candidates whose turn turns it alike, one starting at its joint (``NEAR``)
    that moves the most deforming bones (an FK control carries the limb, a tweak one bone); else the nearest one
    (Rigify's torso turns its pelvis bone from the belly)."""
    passed = []
    for distance, control in _candidates(target, name, height):
        if control in taken:
            continue
        ok, moved = _probe(target, control, name, deform, base)
        if ok:
            passed.append((distance, moved, control))
    at_joint = [(moved, control) for distance, moved, control in passed if distance <= NEAR * height]
    if at_joint:
        return max(at_joint)[1]
    return min(passed, key=lambda p: (p[0], -p[1]))[2] if passed else None


def _switches(target, name, depth=12):
    """(pose bone, property) pairs that drivers read for the influence of constraints on ``name``'s way up."""
    drivers = target.animation_data.drivers if target.animation_data else ()
    by_path = {d.data_path: d for d in drivers}
    seen, stack, found = set(), [name], []
    while stack and len(seen) < 64:
        current = stack.pop()
        if current in seen or current not in target.pose.bones:
            continue
        seen.add(current)
        pb = target.pose.bones[current]
        if pb.parent:
            stack.append(pb.parent.name)
        for c in pb.constraints:
            if getattr(c, "is_twist_posing_limit", False):
                continue   # A range or its switch is never an IK/FK control to try or key.
            if getattr(c, "target", None) is target and getattr(c, "subtarget", ""):
                stack.append(c.subtarget)
            fc = by_path.get('pose.bones["%s"].constraints["%s"].influence' % (
                bpy.utils.escape_identifier(current), bpy.utils.escape_identifier(c.name)))
            for variable in (fc.driver.variables if fc else ()):
                t = variable.targets[0]
                if variable.type == 'SINGLE_PROP' and t.id is target and t.data_path.startswith('pose.bones["'):
                    owner = t.data_path.split('"')[1]
                    key = t.data_path.rsplit('["', 1)[-1].rstrip('"]')
                    if owner in target.pose.bones and key in target.pose.bones[owner].keys():
                        found.append((owner, key))
        if len(seen) > depth * 8:
            break
    return list(dict.fromkeys(found))


def _ends(pb, key):
    try:
        ui = pb.id_properties_ui(key).as_dict()
        return [ui.get("min", 0.0), ui.get("max", 1.0)]
    except (TypeError, KeyError, AttributeError):
        return [0.0, 1.0]


def controls(target, names, height, managed=(), snapped=False):
    """``_probe_controls``; if probing fails partway (an error in an evaluation or a probe), every switch it tried is
    put back and the rig evaluated as it was before the error is raised again (Mac 2 audit PB-04). ``snapped``: the
    caller poses Angelo's IK effectors and poles itself (Pose Body's IK/FK snap), so they are never a candidate;
    retargeting's bake keeps R1's discovery, which may write a wrist turn through the hand effector (Codex r23 MUST:
    excluding it there dropped the wrist turn)."""
    tried = {}
    try:
        return _probe_controls(target, names, height, managed, tried, snapped)
    except BaseException:
        put_back(target, tried)
        raise


def _probe_controls(target, names, height, managed, tried, snapped=False):
    """({role bone: control} for the driven ones that a control moves, {(bone, property): value} switches set,
    [bones no control moves]), ``names`` parents first; a control moves one role bone only. Switches are left set;
    nothing else changes. With ``snapped``, Angelo's own IK effectors and poles (``ik_controls.limbs``) are never a
    candidate: the caller's IK/FK snap poses them."""
    from . import ik_controls
    deform = [b.name for b in target.data.bones if b.use_deform]
    angelo = {limb[part] for limb in ik_controls.limbs(target) for part in ("effector", "pole") if limb[part]} \
        if snapped else set()
    base = _base(target)
    found, switched, unmoved = {}, {}, []
    for name in names:
        own = driven(target, name, managed)
        if not own and not _under_driven(target, name, managed):
            continue
        control = _best(target, name, height, deform, base, set(found.values()) | angelo)
        if control is None:
            for owner, key in _switches(target, name):
                pb = target.pose.bones[owner]
                kept = pb[key]
                for value in _ends(pb, key):
                    tried.setdefault((owner, key), kept)
                    set_property(target, owner, key, type(kept)(value) if isinstance(kept, (int, float)) else value)
                    base = _base(target)   # The switch moves the rig: probes compare with it as switched.
                    control = _best(target, name, height, deform, base, set(found.values()) | angelo)
                    if control is not None:
                        switched[(owner, key)] = pb[key]
                        break
                if control is not None:
                    break
                set_property(target, owner, key, kept)
                base = _base(target)
        if control is None:
            if own:   # Under a driven parent only: its own key still moves it.
                unmoved.append(name)
        else:
            found[name] = control
    _update()   # The last probe's control put back, evaluated.
    return found, switched, unmoved


def _keep_scale(pb, scale):
    """Give ``pb`` back its own local ``scale`` (magnitudes and signs) after Blender decomposed a matrix into it,
    folding any sign Blender moved into the rotation, so the pose is the one asked (Codex r15 MUST: a wrist mirrored
    by (-1, 1, 1) decomposes into a 180 degree turn and (-1, -1, -1); restoring the scale alone flipped it). A
    decomposition of the other handedness keeps Blender's values, as R1 did."""
    from mathutils import Matrix
    from .rig_pose_write import _set_rotation
    basis = pb.matrix_basis.to_3x3()
    flips = [(1.0 if a >= 0.0 else -1.0) * (1.0 if b >= 0.0 else -1.0) for a, b in zip(pb.scale, scale)]
    if flips[0] * flips[1] * flips[2] < 0.0:
        return
    turn = basis @ Matrix.Diagonal([f / (v if abs(v) > 1e-12 else 1e-12) for f, v in zip(flips, pb.scale)])
    _set_rotation(pb, turn.to_quaternion())
    pb.scale = scale


def write(target, desired, frame, keys, live=False, keep_scale=None):
    """Pose each control in ``desired`` ({control: armature-space Matrix, ("rotation", Matrix), ("whole", Matrix): set
    as its parent is when written, then its own scale kept (``live``), or ("squared", Matrix): squared in the
    control's own frame then, keeping its own scale and mirror, ``body_pose_turn.squared_for``}) parents first,
    the rig evaluated between levels, and record its keys at ``frame`` in ``keys`` (None: a pose, nothing keyed, as
    Pose Body writes one). Returns every bone's armature-space matrix. ``live`` (Pose Body's one edit of the pose the
    person sees): a turn keeps the bone's own local scale (a stretch they set) and an Euler bone takes the triple
    nearest the one it had. A bake (retargeting) writes exactly what each frame asks: its channels between frames are
    whatever the scene evaluated, never a reference (Codex r3 of a3bf41c6c0e)."""
    levels = {}
    for name in desired:
        levels.setdefault(len(target.data.bones[name].parent_recursive), []).append(name)
    for level in sorted(levels):
        for name in levels[level]:
            pb, entry = target.pose.bones[name], desired[name]
            scale, euler = pb.scale.copy(), pb.rotation_euler.copy()
            kind = entry[0] if isinstance(entry, tuple) else None
            bone_live = live and kind != "r1"
            if kind == "r1":   # Exact R1 entry inside a coherent parents-first pass (Codex r26 MUST 3).
                entry = entry[1]
                kind = entry[0] if isinstance(entry, tuple) else None
            if kind == "local":   # A control the bone copies Local to Local: converted now, against its parent as
                from .body_pose_turn import local_to_control   # written this level (Codex r22 MUST: a torso turned
                entry = (entry[3], local_to_control(target, entry[2], name, entry[1]))   # first moved the pelvis).
                kind = entry[0]
            if kind == "turned" and (keep_scale is None or name in keep_scale):   # Its turn in its own frame now, its
                from .body_pose_turn import squared_for                           # own scale kept, in its place.
                matrix = squared_for(target, name, entry[1])
                matrix.translation = pb.matrix.translation
                kind = "kept"
            elif kind == "turned":   # A dormant own scale (``keep_scale``): R1's turn-only write.
                kind = "rotation"
            if kind == "kept":
                pass
            elif kind == "squared":   # Squared in its frame as its parent is NOW (written before it, this level).
                from .body_pose_turn import squared_for
                matrix = squared_for(target, name, entry[1])
            elif kind == "rotation":   # A turn only: the bone keeps its place.
                matrix = entry[1].to_3x3().normalized().to_4x4()
                matrix.translation = pb.matrix.translation
            else:   # A whole matrix ("whole": Pose Body's hips or their control), as its parent is now.
                matrix = entry[1] if kind == "whole" else entry
            pb.matrix = matrix
            if bone_live and kind in ("rotation", "whole") and (keep_scale is None or name in keep_scale):   # Blender's
                _keep_scale(pb, scale)   # own rotation for it and its own scale (in effect: ``keep_scale``), never one
                # read back from a sheared matrix, with its signs (Codex r12-r16).
            if live and pb.rotation_mode not in ('QUATERNION', 'AXIS_ANGLE'):   # Nearest Euler winding for every live
                pb.rotation_euler = pb.rotation_euler.to_matrix().to_euler(pb.rotation_mode, euler)   # write, R1 too.
        _update()
    if keys is not None:
        for name in desired:
            keys.record(target.pose.bones[name], frame)
    return {pb.name: pb.matrix.copy() for pb in target.pose.bones}
