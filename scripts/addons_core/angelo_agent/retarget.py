# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Retargeting by role (doc/angelo/rigging.rst, "Retargeting").

Bones are paired by the role each plays, found from each rig's layout (``skeleton_roles.map_roles``, the rig check's
mapping), never by name, so Rigify, Mixamo, Auto-Rig Pro, VRoid, a Biped, a BVH and a hand-made rig pair alike.

``retarget(source, target, root_motion, limbs, plant_feet)`` bakes the source's active action onto the target as a
new action. Per frame:

* **Pose matching**: each paired bone takes the source bone's change from its rest pose, turned into the target's
  facing (the rigs may face different ways), applied after turning the target's rest direction onto the source's
  (joint to joint, ``Rig.ends``), so a T-pose source drives an A-pose target and limbs point the same way. Feet
  and toes (``GROUND_ROLES``) take only the turn's yaw (their toes point where the source's do): a standing foot's
  rest slope is the rig's shape, not a pose, so each keeps its own and a flat source foot stays flat on any rig
  (turned onto a source foot that slopes less, a steeper target foot's toes rode 2-3 cm off the floor whenever it was
  planted). A foot within ``STANDING_PITCH`` degrees of vertical at rest on either rig (a BVH whose zero pose points
  the foot along the shin, a toe-less foot whose tail points up) isn't standing there: it keeps the full turn.
* **Hips**: their travel scales by the rigs' hip heights above their floors, turned into the target's facing.
  ``root_motion``: ``KEEP`` as is; ``IN_PLACE`` drops the travel along the floor; ``ROOT`` gives it to the bone above
  the hips.
* Unpaired target bones (extra fingers, twist bones, props) keep their own values; only paired bones are keyed.
* **Twist limits** (``limits``, on by default; ``rig_twist``): the pose asked for each frame has each paired bone's
  twist about its own length turned back within the target's range, measured from its role parent as requested and
  read continuing from the frame before; it keeps where it points (``rig_twist.clamp_desired``, each hold checked).
  The receipt's ``twist_held`` names the roles the request was held for; ``twist_left`` the roles the evaluated rig
  turns past a range on the frames read back after everything is keyed (``_twist_left``, ``twist_checked``): what
  the rig's own constraints, controls or IK make of the request is read, never assumed. Saved ranges are read and
  checked before the target changes.
* **IK controls** (``ik_controls``) on the target: ``limbs='FK'`` keys them off; ``'IK'`` keys each effector where the
  retargeted hand or foot is and each pole on the side that limb bends (``ik_controls.pole_place``), so IK bends it
  the way the source does.
* **Feet planted** (``plant_feet``): frames where a source foot is on the floor and still are found; on the target the
  foot's effector holds one place on the floor for each such stretch (in the travelling frame when the clip is played
  in place), so the feet don't slide; where the source's toes stand still while its ankle doesn't (the heel lifting
  off), the effector moves so the target's toe joint holds one place instead. The legs are switched to IK for it
  (controls are added if the rig has none).

The source is never changed. On a rig whose bones follow its controls (``rig_drive``) the receipt's ``estimate_s``
is the priced cost (the probing measured plus the writes); agent code past one turn is refused (``too_long``).
"""

import math
import time

import bpy
from mathutils import Matrix, Quaternion, Vector

from . import ik_controls, retarget_feet, rig_auto_limits, rig_drive, rig_pose_write, rig_twist, skeleton_profiles, timer_jobs
from .wrapped_op_cost import frame_check
from .game_rig import role_map
from .rig_edit import RigError, frames, scene_time, set_time, top_above, use_action

CONTACT_HEIGHT, CONTACT_SPEED = retarget_feet.CONTACT_HEIGHT, retarget_feet.CONTACT_SPEED
LIMB_ROLES = frozenset({
    "LeftUpperArm", "RightUpperArm", "LeftLowerArm", "RightLowerArm",
    "LeftUpperLeg", "RightUpperLeg", "LeftLowerLeg", "RightLowerLeg",
})
GROUND_ROLES = frozenset({"LeftFoot", "RightFoot", "LeftToes", "RightToes"})   # Keep their own rest (module doc).
STANDING_PITCH = 70.0   # Degrees below horizontal up to which a rest foot counts as standing (high heels included).


def _hand_side(role):
    """Side ('Left' or 'Right') if ``role`` is a hand or finger bone (inherits forearm T/A-pose turn), else None."""
    for side in ("Left", "Right"):
        if role.startswith(side):
            part = role[len(side):]
            if part == "Hand" or part.startswith(("Thumb", "Index", "Middle", "Ring", "Little")):
                return side
    return None


def _leg_scale(source, s_roles, target, t_roles, fallback):
    """Functional leg-length ratio (mean hip-to-ankle height) for vertical hip displacement scaling."""
    s_vals, t_vals = [], []
    for side in ("Left", "Right"):
        su, sf = s_roles.get(side + "UpperLeg"), s_roles.get(side + "Foot")
        tu, tf = t_roles.get(side + "UpperLeg"), t_roles.get(side + "Foot")
        if su and sf and tu and tf:
            s_len = (source.matrix_world @ source.data.bones[su].head_local).z - (
                source.matrix_world @ source.data.bones[sf].head_local).z
            t_len = (target.matrix_world @ target.data.bones[tu].head_local).z - (
                target.matrix_world @ target.data.bones[tf].head_local).z
            if s_len > 1e-4 and t_len > 1e-4:
                s_vals.append(s_len)
                t_vals.append(t_len)
    return (sum(t_vals) / len(t_vals)) / (sum(s_vals) / len(s_vals)) if s_vals else fallback


def _floor_and_height(rig):
    """The lowest joint's height and the rig's height, world space, from its rest joints."""
    zs = [h[2] for h in rig.heads] + [e[2] for e in rig.ends]
    return min(zs), max(max(zs) - min(zs), 1e-6)


def _pitch(direction):
    """Degrees below (or above) horizontal."""
    flat = math.hypot(direction.x, direction.y)
    return math.degrees(math.atan2(abs(direction.z), flat))


def _rest_turn(t_dir, s_dir, ground):
    """The rotation that turns the target's rest direction onto the source's: whole for limbs; only about the vertical
    for a standing foot or toe (module doc)."""
    if not t_dir.length or not s_dir.length:
        return Matrix.Identity(3)
    if not ground or max(_pitch(t_dir), _pitch(s_dir)) > STANDING_PITCH:
        return t_dir.normalized().rotation_difference(s_dir.normalized()).to_matrix()
    yaw = math.atan2(s_dir.y, s_dir.x) - math.atan2(t_dir.y, t_dir.x)
    return Matrix.Rotation(yaw, 3, 'Z')


def _facing_turn(s_mapping, t_mapping):
    """The turn about world Z from the source's facing to the target's."""
    def yaw(mapping):
        f = Vector(mapping.forward) if mapping.forward is not None else Vector((0.0, -1.0, 0.0))
        return math.atan2(f.y, f.x)
    return Quaternion((0.0, 0.0, 1.0), yaw(t_mapping) - yaw(s_mapping)).to_matrix()


_contacts = retarget_feet.contacts


def _within_a_turn(target, names, frame_count, height, managed, priced=None):
    """``rig_drive.within_a_turn`` for retargeting (``too_long``): agent code's retarget onto a rig whose bones follow
    its controls is refused before any work past one turn's budget. Returns the evaluation time measured (or None)."""
    return rig_drive.within_a_turn(target, names, frame_count, height, managed, "too_long", priced)


def _read_back_frames(evaluation, spent, frame_count):
    """How many baked frames the twist read-back reads (``_twist_left``): up to ``CHECKED_FRAMES``; for agent code,
    only as many as fit in what the bake's own priced cost (``spent``) leaves of the turn, one evaluation of the rig
    each, down to none. The read-back is sized to the turn, never a reason to refuse a bake or to pass it."""
    from . import wrapped_op_budget
    most = min(CHECKED_FRAMES, frame_count)
    if evaluation is None:
        return most
    room = int((wrapped_op_budget.TURN_BUDGET_S - spent) // max(evaluation, 1e-9))
    return max(0, min(most, room))


def _priced(target, posed, frame_count, probing, evaluation, kept):
    """``rig_drive.priced`` for retargeting (``too_long``): the retarget's seconds once its controls are known; agent
    code past one turn refused, the switches probing set put back (``kept``)."""
    return rig_drive.priced(target, posed, frame_count, probing, evaluation, kept, "too_long")


def retarget(source, target, root_motion='KEEP', limbs='FK', plant_feet=False, frame_list=None, limits=True,
             limits_from=None, surface=None, preserve_elevation=False, world_space=False):
    """Returns a receipt: {"action", "paired", "unpaired", "planted", "notes", and the twist read-back's keys
    (``_retarget_steps``)}. ``limits_from``: the armature whose twist ranges apply (default the target; a plain copy of
    a control rig takes the person's rig's, bone for bone). ``frame_list`` bakes only those times
    (scene frames, fractional ones as subframes) instead of the source action's whole range: a caller that reads a few
    poses reads each at a key, exactly what the source holds there (motion_poses)."""
    from .motion_steps import drain
    return drain(retarget_steps(source, target, root_motion, limbs, plant_feet, frame_list, limits, limits_from,
                                surface=surface, preserve_elevation=preserve_elevation, world_space=world_space))


def _upright(m):
    """The rotation keeping ``m``'s Y axis (a bone's direction) and the plane of its Y and Z (its roll), nearest
    ``m`` (Gram-Schmidt from Y): exact for a rotation times a uniform scale, a bone's direction kept under any other."""
    y = m.col[1].normalized()
    z = m.col[2] - y * m.col[2].dot(y)
    if z.length < 1e-9:
        z = y.orthogonal()
    z.normalize()
    return Matrix((y.cross(z), y, z)).transposed()


def retarget_steps(source, target, root_motion='KEEP', limbs='FK', plant_feet=False, frame_list=None, limits=True,
                   limits_from=None, surface=None, preserve_elevation=False, world_space=False):
    """``retarget`` as steps (motion_steps): yields after each frame and while keys are written. A source only its
    action moves (rig_pose_write.PlainPoses.plain: a generated motion's source) is read from its curves; any other is
    evaluated frame by frame, and what it is compared with (its facing, its rest in the world, where its hips start) is
    read at the first frame retargeted, not at whatever frame the scene shows: a source that travels or turns as an
    object would otherwise be measured against a rest it reaches later (2.2.0 v6 review M4). The person's frame is put
    back after."""
    if frame_list is not None:   # One sequence (rounded, in order) for the reference frame and the frames keyed.
        frame_list = sorted({round(float(f), 6) for f in frame_list})
    animation = getattr(source, "animation_data", None)
    action = animation.action if animation is not None else None
    if source is target or action is None or rig_pose_write.PlainPoses.plain(source):
        return (yield from _retarget_steps(source, target, root_motion, limbs, plant_feet, frame_list,
                                           limits, limits_from, surface=surface,
                                           preserve_elevation=preserve_elevation, world_space=world_space))
    scene = bpy.context.scene
    kept = (scene.frame_current, scene.frame_subframe)
    first = frame_list[0] if frame_list else float(frames(action)[0])
    scene.frame_set(int(math.floor(first)), subframe=first - math.floor(first))
    try:
        return (yield from _retarget_steps(source, target, root_motion, limbs, plant_feet, frame_list,
                                           limits, limits_from, surface=surface,
                                           preserve_elevation=preserve_elevation, world_space=world_space))
    finally:
        if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
            scene.frame_set(kept[0], subframe=kept[1])


def _retarget_steps(source, target, root_motion, limbs, plant_feet, frame_list, limits=True, limits_from=None,
                    surface=None, preserve_elevation=False, world_space=False):
    """Returns a receipt: {"action", "paired", "unpaired", "planted", "notes", "twist_held" (roles the request was held
    for), "twist_left" (paired roles the evaluated rig turns past a range on the frames read back after everything
    was keyed, "twist_checked"; "twist_left_degrees": {bone: the most degrees past}; a role no control moves is
    listed in "unpaired" yet still read back), "twist_unverified" (ranges apply but the target is not in the working
    view layer, or was not evaluated at a frame to read back: "twist_skipped"), and each role list's bone names
    ("twist_bones", "twist_left_bones"); "twist_unmeasured_bones": bones whose twist was undefined on a frame read
    back, never claimed held)}."""
    if source is target:
        raise RigError("same_rig")
    action = source.animation_data.action if source.animation_data else None
    if action is None:
        raise RigError("no_action")
    s_roles, s_map, s_facts = role_map(source)
    yield
    t_roles, t_map, t_facts = role_map(target)
    yield
    pairs = [(role, s_roles[role], t_roles[role]) for role in skeleton_profiles.ROLE_PARENT
             if role in s_roles and role in t_roles]
    if not any(role == "Hips" for role, _, _ in pairs):
        raise RigError("no_hips")
    scene, current = bpy.context.scene, scene_time(bpy.context.scene)   # Put back after: nothing before moves it.
    body_roles = {r: n for r, n in t_roles.items() if r != "Root"}
    # Read (and checked: rig_twist._stored_range) before the target changes at all.
    twist_ranges = rig_twist.limits(limits_from or target, body_roles) if limits else {}
    # Read back: the paired roles with a range, on a rig in the working view layer (else nothing is claimed). Whether
    # the rig is evaluated (visible) is decided at each frame read back: its visibility can change over the clip.
    checking = {r for r, _, _ in pairs} & rig_twist.measurable(body_roles, twist_ranges)
    unverified = bool(checking) and bpy.context.view_layer.objects.get(target.name) is not target
    if unverified:
        checking = set()
    notes = []
    feet_ik = plant_feet and skeleton_profiles.adds_foot_ik(ik_controls.limbs(target), t_roles)
    if feet_ik:   # Its refusals now, before any change; the controls themselves once the bake is admitted.
        ik_controls.can_add(target)
    s_rig, t_rig = s_facts["rig"], t_facts["rig"]
    s_joint = {n: (Vector(s_rig.heads[i]), Vector(s_rig.ends[i])) for i, n in enumerate(s_rig.names)}
    t_joint = {n: (Vector(t_rig.heads[i]), Vector(t_rig.ends[i])) for i, n in enumerate(t_rig.names)}
    s_floor, s_height = _floor_and_height(s_rig)
    t_floor, _ = _floor_and_height(t_rig)
    face = _facing_turn(s_map, t_map)
    # Linear parts of the objects' world transforms: a bone's direction is compared and set as it shows in the world,
    # through any scale, uniform or not (``_upright``; 2.2.0 v6 review r3: a (2, 1, 1) target bent a 45 degree goal).
    s_world, t_world = source.matrix_world.to_3x3(), target.matrix_world.to_3x3()
    t_world_inv = t_world.inverted()
    t_inv = target.matrix_world.inverted()
    s_hips, t_hips = s_roles["Hips"], t_roles["Hips"]
    s_hips_rest = source.matrix_world @ source.data.bones[s_hips].head_local
    t_hips_rest = target.matrix_world @ target.data.bones[t_hips].head_local
    scale = (t_hips_rest.z - t_floor) / max(s_hips_rest.z - s_floor, 1e-9)
    z_scale = _leg_scale(source, s_roles, target, t_roles, scale)
    limb_turns = {}
    for role, s_name, t_name in pairs:
        if role in LIMB_ROLES:
            s_dir = face @ (s_joint[s_name][1] - s_joint[s_name][0])
            t_dir = t_joint[t_name][1] - t_joint[t_name][0]
            limb_turns[role] = _rest_turn(t_dir, s_dir, False)
    align = {}
    for role, s_name, t_name in pairs:
        if role in LIMB_ROLES:
            turn = limb_turns[role]
        elif role in GROUND_ROLES:
            s_dir = face @ (s_joint[s_name][1] - s_joint[s_name][0])
            t_dir = t_joint[t_name][1] - t_joint[t_name][0]
            turn = _rest_turn(t_dir, s_dir, True)
        else:
            side = _hand_side(role)
            turn = (limb_turns.get(side + "LowerArm") or limb_turns.get(side + "UpperArm")
                    or Matrix.Identity(3)) if side else Matrix.Identity(3)
        s_rest_rot = _upright(s_world @ source.data.bones[s_name].matrix_local.to_3x3())
        t_rest_rot = _upright(t_world @ target.data.bones[t_name].matrix_local.to_3x3())
        align[role] = (s_rest_rot.inverted(), turn @ t_rest_rot)
    frame_list = sorted({round(float(f), 6) for f in frame_list}) if frame_list is not None else list(frames(action))
    # A control rig (Rigify's generated rig): its role bones follow its controls, so the controls are posed instead.
    # Angelo's own IK controls are keyed below (_key_controls); only a rig's own constraints are posed through.
    managed = {(bone, c.name) for limb in ik_controls.limbs(target)
               for bone, c in zip((limb["upper"], limb["lower"], limb["end"]), ik_controls.switches(target, limb))}
    root = top_above(target, t_hips) if root_motion == 'ROOT' else None
    if root_motion == 'ROOT' and root is None:   # Before probing: a refusal leaves no switch set (Codex r2 MUST 4).
        raise RigError("no_root")
    first = {}
    evaluation = _within_a_turn(target, [t for _, _, t in pairs], len(frame_list), _floor_and_height(t_rig)[1],
                                managed, priced=first)
    kept = rig_drive.kept_properties(target) if evaluation is not None else None
    started = time.perf_counter()
    drive, switched, unmoved = rig_drive.controls(target, [t for _, _, t in pairs], _floor_and_height(t_rig)[1],
                                                  managed)
    probing = time.perf_counter() - started
    if switched:
        notes.append("set %s so the limbs follow their FK controls" % ", ".join(k for _, k in sorted(switched)))
    if unmoved:
        notes.append("no control moves %s: left as the rig poses it" % ", ".join(sorted(unmoved)))
        pairs = [(role, s_name, t_name) for role, s_name, t_name in pairs if t_name not in unmoved]
    offset = {t: target.data.bones[t].matrix_local.inverted() @ target.data.bones[c].matrix_local
              for t, c in drive.items()}
    cost = None
    if drive:   # What write will pose each frame: the controls, the other role bones, the root.
        posed = {drive.get(t, t) for _, _, t in pairs} | ({root} if root else set())
        cost = _priced(target, posed, len(frame_list), probing,
                       evaluation if evaluation is not None else rig_drive.evaluation_seconds(target), kept)
    reading = _read_back_frames(evaluation, cost if cost is not None else first.get("cost", 0.0),
                                len(frame_list)) if checking else 0
    if cost is not None and evaluation is not None:
        cost += reading * evaluation
    if feet_ik:   # Admitted (an agent's bake is priced above): only now does the rig gain controls.
        ik_controls.add_ik_controls(target)
        notes.append("added IK controls to plant the feet")
        yield
    baked = bpy.data.actions.new("%s_%s" % (target.name, action.name))
    use_action(target, baked)
    controls = ik_controls.limbs(target)
    feet = {t_roles.get(side + "Foot"): side for side in ("Left", "Right")}
    ik_ends = {l["end"] for l in controls if limbs == 'IK' or (plant_feet and l["end"] in feet)}
    keyed = {drive.get(t, t) for _, _, t in pairs} | ({root} if root else set())
    removed, effector_at, anchors_at = {}, {}, {}
    anchors = {target.data.bones[l[k]].parent.name for l in controls for k in ("effector", "pole")
               if l[k] and target.data.bones[l[k]].parent}
    pole_at, prev_pole, hip_at, limb_mids, limb_u_rot = {}, {}, {}, {}, {}
    pole_rest = {
        l["pole"]: target.data.bones[l["upper"]].matrix_local.to_3x3().inverted() @ (
            target.data.bones[l["pole"]].head_local - target.data.bones[l["lower"]].head_local)
        for l in controls if l["pole"]
    }
    hips_bone = drive.get(t_hips, t_hips)
    hips_parent = target.data.bones[hips_bone].parent.name if target.data.bones[hips_bone].parent else None
    hips_pose = {}
    keys = rig_pose_write.Keys(target)
    twist_held, twist_frames = set(), {}   # {role: the frames its request was held on}
    # Read back even when no control moves them (listed in "unpaired"): what the rig does.
    twist = rig_twist.Prepared(target, body_roles, twist_ranges, write={r for r, _, _ in pairs}, verify=checking)
    hinges = rig_auto_limits.retarget_hinges(target, body_roles) if limits else ()
    read = rig_pose_write.PlainPoses(source) if rig_pose_write.PlainPoses.plain(source) else None
    yield
    s_feet = {s_roles[side + part] for side in ("Left", "Right") for part in ("Foot", "Toes")   # Ankles and balls.
              if side + part in s_roles}
    foot_at, s_matrix = {n: {} for n in s_feet}, source.matrix_world.copy()
    evaluated = False
    try:
        for frame in frame_list:
            frame_check()   # A wrapped call's deadline (wrapped_op_cost); a no-op from the menu.
            if read is not None:
                s_pose = read(frame)
            else:
                whole = int(math.floor(frame))
                scene.frame_set(whole, subframe=frame - whole)
                evaluated = True
                s_pose = {pb.name: pb.matrix for pb in source.pose.bones}
                s_matrix = source.matrix_world.copy()   # Its own travel and turn as an object, at this frame.
                s_world = s_matrix.to_3x3()
            for name in s_feet:
                foot_at[name][frame] = s_matrix @ s_pose[name].translation
            desired = {}
            s_hips_w = s_matrix @ s_pose[s_hips].translation
            if world_space:
                # World-space traversal mode: preserve exact Blender world XY/Z marks & world heading regardless of
                # target armature's object location, Z rotation, or height scale (no double-offset or stair scaling!)
                goal_z = (s_hips_w.z - s_hips_rest.z) + (t_hips_rest.z - t_floor) + s_floor
                travel = Vector((s_hips_w.x - t_hips_rest.x, s_hips_w.y - t_hips_rest.y, goal_z - t_hips_rest.z))
            else:
                raw_travel = face @ (s_hips_w - s_hips_rest)
                travel = Vector((raw_travel.x * scale, raw_travel.y * scale, raw_travel.z * z_scale))
            horizontal = Vector((travel.x, travel.y, 0.0))
            if root_motion in ('IN_PLACE', 'ROOT'):
                travel -= horizontal
            removed[frame] = horizontal if root_motion == 'IN_PLACE' else Vector()
            if root:
                desired[root] = Matrix.Translation(t_inv.to_3x3() @ horizontal) @ target.data.bones[root].matrix_local
            for role, s_name, t_name in pairs:
                s_rest_inv, t_rest_turned = align[role]
                s_pose_rot = _upright(s_world @ s_pose[s_name].to_3x3())
                if world_space:
                    world_rot = s_pose_rot @ s_rest_inv @ face.inverted() @ t_rest_turned
                else:
                    world_rot = face @ s_pose_rot @ s_rest_inv @ face.inverted() @ t_rest_turned
                # The bone turned so it shows ``world_rot``'s direction through the object's scale; a rotation
                # (``_upright``), so the unapplied scale stays on the object, never in a bone's matrix, where it
                # scaled every child (2.2.0 v6 review M2). Uniform scale: the object's rotation alone, inverted.
                local = _upright(t_world_inv @ world_rot).to_4x4()
                if role == "Hips":
                    local.translation = t_inv @ (t_hips_rest + travel + (horizontal if root else Vector()))
                    desired[t_name] = local
                else:
                    desired[t_name] = ("rotation", local)
            rig_auto_limits.fit_hinges(hinges, desired)
            held = rig_twist.clamp_desired(twist, desired)   # The request shaped; the rig read back below.
            for role in held:
                twist_held.add(role)
                twist_frames.setdefault(role, []).append(frame)
            if drive:
                driven = {}
                for name, entry in desired.items():
                    if name in drive:   # The control placed so the bone it moves gets the bone's place.
                        matrix = entry[1] if isinstance(entry, tuple) else entry
                        moved = matrix @ offset[name]
                        driven[drive[name]] = ("rotation", moved) if isinstance(entry, tuple) else moved
                    else:
                        driven[name] = entry
                pose = rig_drive.write(target, driven, frame, keys)
            else:
                pose = rig_pose_write.write(target, desired, frame, keyed, keys=keys)
            hips_pose[frame] = (pose[hips_bone].copy(), pose[hips_parent].copy() if hips_parent else None)
            for limb in controls:
                eff = limb["effector"]
                effector_at.setdefault(eff, {})[frame] = pose[limb["end"]]
                hip_at.setdefault(eff, {})[frame] = pose[limb["upper"]].translation.copy()
                limb_mids.setdefault(eff, {})[frame] = pose[limb["lower"]].translation.copy()
                limb_u_rot.setdefault(eff, {})[frame] = pose[limb["upper"]].to_3x3().copy()
                if limb["pole"]:   # On the side the retargeted limb bends, so IK bends it the same way.
                    last = prev_pole.get(limb["pole"], pose[limb["pole"]])
                    fb = pose[limb["upper"]].to_3x3() @ pole_rest[limb["pole"]]
                    placed = ik_controls.pole_place(limb, pose, last, fb)
                    pole_at.setdefault(limb["pole"], {})[frame] = prev_pole[limb["pole"]] = placed
            anchors_at[frame] = {name: pose[name] for name in anchors}
            yield
        yield from keys.flush_steps()
        for (owner, key), value in switched.items():   # The rig plays the retarget with the switches as set.
            target.pose.bones[owner][key] = value
            target.pose.bones[owner].keyframe_insert('["%s"]' % bpy.utils.escape_identifier(key), frame=frame_list[0])
        hips_drop = {}
        fps = scene.render.fps / (scene.render.fps_base or 1.0)
        planted = (yield from _plant_steps(
            foot_at, s_roles, s_height, s_floor, frame_list, feet, controls, effector_at, removed, target, t_roles,
            clip_contacts=retarget_feet.read_clip_contacts(source), fps=fps, s_joint=s_joint, hip_at=hip_at,
            hips_drop=hips_drop, surface=surface, preserve_elevation=preserve_elevation)) if plant_feet else 0
        if hips_drop:
            yield from retarget_feet.apply_hips_drop_steps(
                target, hips_drop, hips_pose, hips_bone, hips_parent, t_hips, t_inv, drive, anchors_at,
                controls, hip_at, limb_mids)
        if plant_feet:
            retarget_feet.update_planted_poles(
                controls, feet, frame_list, hip_at, limb_mids, limb_u_rot, effector_at, pole_rest, pole_at)
        yield from _key_controls(target, controls, ik_ends, effector_at, anchors_at, frame_list, pole_at)
        twist_checked, twist_skipped = [], []   # After the controls are keyed (IK, planted feet): the rig read back.
        evaluated = evaluated or bool(checking)   # The read-back sets the scene's time: it is put back too.
        twist_unmeasured = set()
        twist_past = (_twist_left(twist, frame_list, twist_frames, twist_checked, twist_skipped, reading,
                                  twist_unmeasured) if checking and reading else {})
        twist_left = sorted(twist_past)
    finally:
        if not timer_jobs.leaving():   # A load or quit frees this with the file: touch nothing then.
            if evaluated:
                set_time(scene, current)
    return {"action": baked, "paired": [r for r, _, _ in pairs],
            "unpaired": sorted(set(t_roles) - {r for r, _, _ in pairs}), "planted": planted, "notes": notes,
            "estimate_s": cost, "twist_held": sorted(twist_held),
            "twist_bones": [t_roles[r] for r in sorted(twist_held)], "twist_left": twist_left,
            "twist_left_bones": [t_roles[r] for r in twist_left], "twist_checked": twist_checked,
            "twist_left_degrees": {t_roles[r]: round(d, 1) for r, d in twist_past.items()},
            "twist_unverified": unverified or bool(twist_skipped) or bool(checking and not reading),
            "twist_skipped": twist_skipped,
            # Roles whose twist was undefined on some frame read back (a collapsed frame, a half-turn swing).
            "twist_unmeasured_bones": sorted(t_roles[r] for r in twist_unmeasured),
            "twist_sampled": reading if checking else 0,   # Frames picked to read back (twist_skipped's included).
            # What the read-back measured (rig_twist.Prepared.read_kind): "none" when no frame was read.
            "twist_read": twist.read_kind() if twist_checked else "none",
            "twist_out_of_time": bool(checking and not reading)}


CHECKED_FRAMES = 24   # The most baked frames the evaluated rig is read back on (_twist_left).


def _twist_left(twist, frame_list, held_frames, checked, skipped, budget=CHECKED_FRAMES, unmeasured=None):
    """The roles past a twist range on the evaluated rig, read back on up to ``CHECKED_FRAMES`` baked frames
    (``twist_limits.pick_frames``: the clip's ends, then held frames by priority within that budget, frames between),
    for every paired role with a range and a role parent (``Prepared.verify``, ``rig_twist.measurable``; those no
    control moves included). A control rig's constraints or a limb switched to IK pose the deforming bones
    themselves, so what was asked is not what the rig
    does; a frame not read back is never claimed: ``checked`` receives the frames read, ``skipped`` those where the
    rig was not evaluated; ``unmeasured`` (a set) the roles whose twist was undefined on a frame read back
    (``rig_twist.past``). Returns {role: the most degrees past its range on a frame read back}."""
    if not twist.verify or not frame_list:
        return {}
    from . import twist_limits
    picked = twist_limits.pick_frames(held_frames, frame_list, budget)
    scene, found = bpy.context.scene, {}
    for frame in picked:
        set_time(scene, frame)
        read = rig_twist.past(twist, unmeasured=unmeasured)
        if read is None:   # Not evaluated at this time (hidden, say): not counted as read back.
            skipped.append(frame)
            continue
        checked.append(frame)
        for role, degrees in read.items():
            found[role] = max(found.get(role, 0.0), degrees)
    return found


_plant_steps = retarget_feet.plant_steps
_plant_toes = retarget_feet.plant_toes


def _key_controls(target, controls, ik_ends, effector_at, anchors_at, frame_list, pole_at):
    for limb in controls:
        influence = 1.0 if limb["end"] in ik_ends else 0.0
        for constraint in ik_controls.switches(target, limb):
            constraint.influence = influence
            constraint.keyframe_insert("influence", frame=frame_list[0])
        if limb["end"] not in ik_ends:
            continue
        controls_keyed = [limb["effector"]] + ([limb["pole"]] if limb["pole"] in pole_at else [])
        keys = rig_pose_write.Keys(target)
        for frame in frame_list:
            desired = {limb["effector"]: effector_at[limb["effector"]][frame]}
            if limb["pole"] in pole_at:
                desired[limb["pole"]] = pole_at[limb["pole"]][frame]
            for name in controls_keyed:
                parent = target.data.bones[name].parent
                if parent:
                    desired[parent.name] = anchors_at[frame][parent.name]
            rig_pose_write.write(target, desired, frame, keyed=set(controls_keyed), keys=keys)
            yield
        yield from keys.flush_steps()
