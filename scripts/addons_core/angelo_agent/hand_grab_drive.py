# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Hand Grab on a rig whose finger bones follow its own controls (a generated Rigify rig, any control rig).

The deforming finger bones of a control rig follow other bones through constraints, so a rotation written on them
is overwritten when the rig evaluates. Hand Grab solves on the deforming chain as Blender shows it and writes the
controls that move it, found the way Pose Body finds them (``rig_drive``: by layout and by trying, never by name):

1. ``follow_evaluated`` gives the bones under the hand the bases that reproduce their evaluated matrices, so the
   solver's forward model starts from what Blender shows (the rig's skinning check then compares like with like).
2. ``controls_for`` finds, for each deforming joint the grab writes, the control whose turn turns it alike
   (``rig_drive.controls``); a joint no control moves is refused by name, with any switch put back.
3. ``write`` places each control so its bone gets the solved orientation (the bone's rest offset to the control,
   as retargeting places it), parents first with the rig evaluated between levels (``rig_drive.write``).
4. ``landed`` reads the evaluated deforming bones back: how far each is from its solved orientation. The caller then
   measures the evaluated skin against the prop, so the result reports what the rig really shows.
"""

import math

import numpy as np

from . import hand_inherit as I
from .refusal_codes import RefusalError

LANDED_DEGREES = 1.0     # a deforming bone this near its solved orientation landed where the solve put it


def follow_evaluated(skel, root):
    """Rewrite ``skel.basis`` below ``root`` so the forward model reproduces ``skel.posed`` (the evaluated pose)."""
    below = set(skel.subtree(root)) - {root}
    for i in skel.order:
        if i not in below:
            continue
        p = skel.parents[i]
        parent = skel.posed[p] if p >= 0 else None
        if p >= 0 and skel.plain[i]:
            skel.basis[i] = np.linalg.inv(parent @ skel.offsets[i]) @ skel.posed[i]
            continue
        basis = _full_basis(skel, i, parent)
        if basis is not None:
            skel.basis[i] = basis
            continue
        rel = I.relative(skel, i, skel.posed[i], skel.posed)
        basis = np.eye(4)
        basis[:3, :3] = I.basis_for(skel, i, rel, parent)
        if not skel.connect[i]:
            # The location channel maps linearly to the posed head: solve it from three unit probes.
            base = I.pose_matrix(skel, i, parent, basis)[:3, 3]
            columns = []
            for axis in range(3):
                probe = basis.copy()
                probe[axis, 3] = 1.0
                columns.append(I.pose_matrix(skel, i, parent, probe)[:3, 3] - base)
            m = np.stack(columns, axis=1)
            if abs(np.linalg.det(m)) > 1e-12:
                basis[:3, 3] = np.linalg.solve(m, skel.posed[i][:3, 3] - base)
        skel.basis[i] = basis


def _full_basis(skel, i, parent):
    """The basis (rotation, scale and location) that ``hand_inherit.pose_matrix`` turns into the evaluated matrix
    under ``parent``, undoing the inheritance transform it applies; None when that does not reproduce it."""
    p = skel.parents[i]
    rotscale, loc, post = I.parent_transform(skel.rest[i], skel.rest[p] if p >= 0 else None, parent,
                                             **I.settings(skel, i))
    try:
        basis = np.eye(4)
        basis[:3, :3] = np.linalg.inv(rotscale[:3, :3]) @ (skel.posed[i][:3, :3] / post)
        if not skel.connect[i]:
            basis[:3, 3] = np.linalg.solve(loc[:3, :3], skel.posed[i][:3, 3] - loc[:3, 3])
    except (np.linalg.LinAlgError, FloatingPointError, ZeroDivisionError):
        return None
    if not np.all(np.isfinite(basis)) or not np.allclose(I.pose_matrix(skel, i, parent, basis), skel.posed[i],
                                                         atol=1e-6):
        return None
    return basis


def prepare(rig, hand_skin):
    """Follow the evaluated pose for this hand and redo its skinning check against Blender's mesh."""
    follow_evaluated(rig.skeleton, hand_skin.hand.bone)
    name = hand_skin.hand.name[:64]
    rig.checks = [c for c in rig.checks if c["hand"] != name] + [rig._skinning_check(hand_skin)]


def hand_scale(hand):
    """The length ``rig_drive`` measures distances by for this hand's joints: twice the wrist-to-middle-fingertip
    length, so controls are looked for within half a hand of a joint and count as starting at it within 4% of the
    hand (a body-height scale calls a whole hand one joint: the palm's control won over the thumb's own)."""
    middle = next((f for f in hand.fingers if f.role == "middle"), hand.fingers[len(hand.fingers) // 2])
    return 2.0 * float(np.linalg.norm(hand.tip(middle) - hand.wrist))


def controls_for(armature, names, priced, scale, frames=1, hands=1, reads=0):
    """{deforming joint: control} for the joints in ``names``, distances judged at the hand's ``scale``
    (``hand_scale``). ``priced`` (agent work, typed or scripted): the probing and the writes over ``frames`` frames are
    priced first and refused past one turn (``reads``: the skin evaluations each frame's displayed check adds, two
    when the stack builds vertices and the parts are written and removed). Refused: a joint no control moves, and a rig whose fingers follow their
    controls only with a switch set (an IK/FK property): the grab writes rotations, so it never leaves a switch
    changed; the refusal names the switch. Every property the probing set is put back."""
    import bpy
    from . import rig_drive, wrapped_op_budget
    height = max(float(scale), 1e-4)
    ordered = sorted(names, key=lambda n: len(armature.data.bones[n].parent_recursive))
    kept = {(pb.name, key): pb[key] for pb in armature.pose.bones for key in pb.keys()
            if isinstance(pb[key], (int, float))}
    # Probing turns candidates and puts back their matrices; a matrix put back can decompose into other channel
    # values (two negative scales read back as a rotation), so every bone's stored channels are restored exactly.
    channels = {pb.name: (pb.rotation_mode, tuple(pb.rotation_quaternion), tuple(pb.rotation_euler),
                          tuple(pb.rotation_axis_angle), tuple(pb.location), tuple(pb.scale))
                for pb in armature.pose.bones}
    full = rig_drive.evaluation_seconds(armature) if priced else 0.0   # the writes evaluate the skin too
    with _skin_held(armature):
        if priced:
            held = rig_drive.evaluation_seconds(armature)
            cost = (rig_drive.seconds(armature, ordered, 0, height, (), held) + rig_drive.levels(
                armature, ordered) * max(1, int(frames)) * 2 * full) * max(1, int(hands)) + (   # writes + frame check
                max(1, int(frames)) * max(0, int(reads)) * full)   # the displayed read, once per frame
            if cost > wrapped_op_budget.TURN_BUDGET_S:
                raise RefusalError(
                    "Posing this rig's fingers through its controls is estimated at %.0f s, past one turn; "  # i18n: model-facing tool result
                    "run Hand Grab from its card instead" % cost, code="LIMIT_EXCEEDED")
        try:
            drive, switched, unmoved = rig_drive.controls(armature, ordered, height)
        finally:
            for (owner, key), value in kept.items():
                pb = armature.pose.bones.get(owner)
                if pb is not None and key in pb.keys() and pb[key] != value:
                    pb[key] = value
            for name, (mode, quat, euler, axis_angle, location, scale) in channels.items():
                pb = armature.pose.bones.get(name)
                if pb is not None:
                    pb.rotation_mode = mode
                    pb.rotation_quaternion, pb.rotation_euler, pb.rotation_axis_angle = quat, euler, axis_angle
                    pb.location, pb.scale = location, scale
    bpy.context.view_layer.update()
    missing = [n for n in ordered if n not in drive and n not in unmoved and rig_drive.driven(armature, n)]
    if unmoved or missing:
        bones = (unmoved + missing)[:8]
        raise RefusalError(
            "Finger bones %s follow constraints, and no control of this rig turns them alike; pose the bones "  # i18n: model-facing tool result
            "that drive them" % ", ".join(b[:64] for b in bones),
            code="UNSUPPORTED", details={"grab_status": "uncontrolled", "bones": bones})
    if switched:
        names = ["%s[\"%s\"] = %s" % (owner[:64], key[:64], value) for (owner, key), value in switched.items()]
        raise RefusalError(
            "This rig's fingers follow their controls only with %s set; set it and run the grab again"  # i18n: model-facing tool result
            % ", ".join(names[:4]), code="UNSUPPORTED", details={"grab_status": "switch", "switches": names[:4]})
    return drive


class _skin_held:
    """While probing, the modifier stacks of the meshes ``armature`` deforms are off, so each probe evaluates the
    rig's bones only: the probes read pose-bone matrices, and re-evaluating the skin for each made a grab on a
    generated rig take 43 s (169 evaluations at 0.24 s on a 10.5k-vertex multires body; 6 ms with its stack off; the
    Armature modifier alone off still re-evaluated the Multires after it). Restored on exit, whatever happens."""

    def __init__(self, armature):
        import bpy
        skinned = [obj for obj in bpy.context.view_layer.objects if obj.type == "MESH" and any(
            m.type == "ARMATURE" and m.object == armature for m in obj.modifiers)]
        self.held = [m for obj in skinned for m in obj.modifiers if m.show_viewport]

    def __enter__(self):
        for m in self.held:
            m.show_viewport = False
        return self

    def __exit__(self, *exc):
        import bpy
        for m in self.held:
            m.show_viewport = True
        if self.held:
            bpy.context.view_layer.update()
        return False


def write(armature, skel, posed, joints, drive):
    """Place the controls of ``joints`` (bone indices) so each bone gets its solved orientation; returns
    {written pose bone: rotation channel} (the controls, and any joint no constraint drives, written directly)."""
    import bpy
    from mathutils import Matrix
    from . import hand_grab_keys as K, rig_drive
    bones = armature.data.bones
    placed = {}
    for j in joints:
        name = skel.names[j]
        desired = Matrix(posed.posed[j].tolist())
        control = drive.get(name)
        if control is None:
            placed[name] = ("rotation", desired)
            continue
        placed[control] = ("rotation", desired @ (bones[name].matrix_local.inverted() @ bones[control].matrix_local))
    # rig_drive.write places whole matrices; the grab writes rotations only, so each control keeps its location and
    # scale (a scaled control would lose its scale otherwise).
    pbs = armature.pose.bones
    kept = {name: (tuple(pbs[name].location), tuple(pbs[name].scale)) for name in placed}
    rig_drive.write(armature, placed, None, None)
    for name, (location, scale) in kept.items():
        armature.pose.bones[name].location, armature.pose.bones[name].scale = location, scale
    bpy.context.view_layer.update()
    return {name: K.ROTATION_PATH.get(armature.pose.bones[name].rotation_mode, "rotation_euler") for name in placed}


def landed(armature, skel, posed, joints):
    """{bone: degrees} each joint's evaluated orientation is from its solved one (the rig evaluated already)."""
    out = {}
    for j in joints:
        name = skel.names[j]
        now = np.array(armature.pose.bones[name].matrix, dtype=np.float64)[:3, :3]
        want = posed.posed[j][:3, :3]
        now = now / np.linalg.norm(now, axis=0)
        want = want / np.linalg.norm(want, axis=0)
        cos = (float(np.trace(now.T @ want)) - 1.0) / 2.0
        out[name] = math.degrees(math.acos(max(-1.0, min(1.0, cos))))
    return out


def refuse_read_only(rig, hand_skin):
    """The read-only solve returns bone_set operations, which a control rig's own controls would override: name what
    does pose it."""
    driven = rig.driven.get(hand_skin.hand.name)
    if driven:
        raise RefusalError(
            "Bones of hand %r follow this rig's controls (%s), so bone_set operations would be overridden. Run "  # i18n: model-facing tool result
            "hand_grab_prop instead: it solves on these bones and poses the rig through the controls that drive them"
            % (hand_skin.hand.name[:64], ", ".join(b[:64] for b in driven[:6])), code="UNSUPPORTED")


FOLLOW_LIMIT = 64   # objects a prop's dependencies are walked through before the answer reads "it may follow"


def _follows(obj, armature):
    """Whether ``obj`` may move or change with ``armature``'s pose: the armature is reached for its pose (its shape)
    by anything that places or shapes ``obj`` (``object_dependencies.walk``: a bone or Armature parent, constraint
    targets with a bone, every Object a modifier, a Geometry Nodes group's nodes and inputs or a driver points at,
    through every object in between). A walk cut short counts as following: nothing is offered it cannot rule out.
    The walk reads every Object a prop points at for its shape, its parent among them, so a prop parented to the
    armature object counts too (withheld, never offered unchecked; hand_grab_prop checks it on the pose shown)."""
    from .object_dependencies import PLACEMENT, SHAPE, _key, walk
    found = walk(obj, FOLLOW_LIMIT, roles=(PLACEMENT, SHAPE))
    return not found.complete or _key(armature) in found.shaped


def read_only_withheld(rig, hands, has_self, props=()):
    """[RefusalError] for a read-only solve whose operations nothing would check once applied (hand_grab_prop checks
    the evaluated pose; the operations alone don't): an Armature modifier setting the forward model does not reproduce
    away from the current pose (``armature_unpredicted``: off in the viewport, envelopes, preserve volume, a mask,
    multi-modifier), a modifier that changes the vertex count (no evaluated positions to compare), two hands grabbing the body itself (each solved against the
    body as it was), or a prop that moves with the rig's pose (solved where it stood)."""
    from .rig_read import _armature_modifier
    mod = _armature_modifier(rig.mesh, rig.armature)
    reasons = []
    from .hand_grab_displayed import armature_unpredicted, blocker, unpredicted
    off = armature_unpredicted(mod)
    if off:
        reasons.append("the Armature modifier %s" % off)
    moved_by = unpredicted(rig.mesh, mod)
    if rig.blender_positions is None or moved_by is not None:
        reasons.append("modifier %r changes the positions or vertex groups the Armature deforms, or moves the vertices "
                       "after it, in a way the solve does not predict (only hand_grab_prop checks what Blender shows)"
                       % (moved_by.name[:64] if moved_by else "?"))
    found = blocker(rig.mesh, deform_only=has_self)
    if found is not None:
        reasons.append("%s %r keeps the shown mesh from being checked at all" % found)
    if has_self and hands > 1:
        reasons.append("two hands grab the body itself")
    moving = [obj.name[:64] for obj in props if obj is not rig.mesh and _follows(obj, rig.armature)]
    if moving:
        reasons.append("the prop %s moves with the rig's pose" % ", ".join(moving[:3]))
    return [RefusalError(
        "These operations would not be checked once applied: %s. Run hand_grab_prop instead, which checks the pose "  # i18n: model-facing tool result
        "Blender shows and poses nothing it cannot keep clear" % "; ".join(reasons), code="CHECK_FAILED",
        details={"grab_status": "unverifiable"})] if reasons else []


def keys_requested(params):
    """Whether a grab writes keys (one frame keyed, or a bake)."""
    return bool(params.get("keyframe") or params.get("frame_start") is not None)


def live_scenes():
    """The scenes a staged grab stands for: the window's, else every scene that is not a private stage."""
    import bpy
    window = getattr(bpy.context, "window", None)
    if window is not None and window.scene is not None:
        return [window.scene]
    return [sc for sc in bpy.data.scenes if not sc.name.startswith("__angelo_stage_")]


def live_unit_scale():
    """The Unit Scale of the scene a staged grab stands for (the private stage keeps Blender's default 1.0), so its
    millimetres are the person's. Refused when the candidate scenes disagree."""
    scales = {round(float(sc.unit_settings.scale_length), 12) for sc in live_scenes()}
    if len(scales) != 1:
        raise RefusalError("Hand grab cannot tell which scene's Unit Scale its millimetres are in (%s); run it from "  # i18n: model-facing tool result
                           "the Hand Grab card" % ", ".join("%g" % s for s in sorted(scales)[:4]), code="UNSUPPORTED")
    return scales.pop()


def staged_preflight(context, params, mesh_obj, props, keys_module):
    """What a staged grab needs of the scene it stands for, refused by name before anything is solved: keys play and
    a measured grab's props stand at their frames there (Time Stretching, checked again at commit); a measured grab evaluates subdivided geometry as
    the scene does (Simplify, checked again at commit); no stateful modifier (``require_replayable``: a simulation
    cache, a Geometry Nodes simulation zone or Bake node) on the skin, a prop or what they are built from, which the
    staged copy would evaluate from nothing."""
    from . import stage_time_map
    if keys_requested(params) or params["mode"] != "RELEASE":
        # Keys play, and a measured grab's animated props (a Wave, a keyed prop) stand, at the destination's frames
        # only while it maps time one to one; the private stage always does.
        check_live_time_map(keys_module)
        stage_time_map.require(context.extras)
    if params["mode"] == "RELEASE":
        return
    for scene in live_scenes():
        stage_time_map.require_evaluation(context.extras, context.scene, scene)
    if params.get("frame_start") is None:   # a bake: on each of its sampled frames instead (execute_grab)
        require_replayable(mesh_obj, props)


def require_replayable(mesh_obj, props, frame=None):
    """Refuse a staged grab (by the modifier's name) when the skin, a prop or anything their geometry is built from
    shows a stateful modifier (``hand_grab_displayed.stateful``) now: checked at staging and on every sampled frame
    of a bake (a modifier enabled on one frame)."""
    from . import hand_grab_displayed as HDS, hand_grab_verify as HV
    cached = HDS.staged_blocker([mesh_obj, *props])
    if cached is None:
        return
    obj, modifier = cached
    if modifier is HDS.RIGID_BODY:
        raise HV._unverifiable(HDS.Unverifiable("%r is a rigid body, whose shown placement comes from the scene's "
                                                "simulation, which the staged copy cannot replay" % obj.name[:64],
                                                "simulation", obj.name), frame)
    if modifier is None:
        raise HV._unverifiable(HDS.Unverifiable("what %r is built from goes deeper than Hand Grab follows, so a staged "
                                                "copy may not replay it" % obj.name[:64]), frame)
    raise HV._unverifiable(HDS.Unverifiable("%r on %r keeps state between frames, which the staged copy cannot replay"
                                            % (modifier.name[:64], obj.name[:64]), "modifier", modifier.name), frame)


def check_live_time_map(keys_module):
    """A staged grab keys a private stage scene, which starts with default time mapping: the scene the keys will
    play in (the window's, the one the stage stands for) is checked instead (``hand_grab_keys.check_time_map``)."""
    for scene in live_scenes():
        keys_module.check_time_map(scene)
