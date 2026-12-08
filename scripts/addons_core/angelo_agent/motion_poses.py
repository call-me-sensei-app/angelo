# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Keyframes and hand or foot targets from the person's own pose (doc/angelo/ai_motion.rst, "Paths and targets").

Kimodo's full-body keyframes and end-effector targets pin a whole pose of its own skeleton: the root, the heading and
the joints' rotations at a frame. The person sets them the way they animate: by posing their own character (any
humanoid rig, Angelo's IK rigs included) at the frames that matter. Then:

1. the model's skeleton at rest (the worker's ``skeleton`` answer) becomes an armature (``motion_clip``);
2. 2.1.0's role-based retargeting carries the character's animation onto it (``retarget.retarget``), which is
   exactly the inverse of how the generated motion will come back, so a pose lands where it was set whatever the
   character's size, proportions or facing;
3. at each chosen frame, the model skeleton's joint rotations (from rest) and root position are read and written in
   Kimodo's frame (Y up, facing +Z, meters) as a ``fullbody`` constraint, or as ``left-hand`` / ``right-hand`` /
   ``left-foot`` / ``right-foot`` targets (the same pose, only that end constrained).

``constraints_from_poses`` needs Blender; ``local_axis_angles`` and ``model_frames`` are pure (numpy).
"""

import math

import numpy as np

from . import live_target

KINDS = ("fullbody", "left-hand", "right-hand", "left-foot", "right-foot")
_MODEL_FROM_BLENDER = np.array([[1.0, 0.0, 0.0], [0.0, 0.0, 1.0], [0.0, -1.0, 0.0]])   # (x, y, z) -> (x, z, -y).


def model_frames(scene_frames, start, scene_fps, model_fps=30.0):
    """Scene frames to the model's frames, counted from the motion's first frame."""
    return [int(round((f - start) * model_fps / scene_fps)) for f in scene_frames]


def local_axis_angles(world_rotations, parents):
    """Per joint, its rotation relative to its parent's, as axis-angle vectors [J, 3], from world rotations from
    rest [J, 3, 3] (the root's is its world rotation)."""
    out = np.zeros((len(parents), 3))
    for j, parent in enumerate(parents):
        local = world_rotations[j] if parent < 0 else world_rotations[parent].T @ world_rotations[j]
        cos = max(-1.0, min(1.0, (np.trace(local) - 1.0) / 2.0))
        angle = math.acos(cos)
        if angle < 1e-8:
            continue
        axis = np.array([local[2, 1] - local[1, 2], local[0, 2] - local[2, 0], local[1, 0] - local[0, 1]])
        norm = np.linalg.norm(axis)
        if norm < 1e-8:   # Half a turn: the axis from the symmetric part.
            values, vectors = np.linalg.eigh((local + np.eye(3)) / 2.0)
            axis = vectors[:, int(np.argmax(values))]
            norm = 1.0
        out[j] = axis / norm * angle
    return out


def skeleton_clip(skeleton):
    """A two-frame clip of the model skeleton at rest (``motion_clip.from_data``'s input), from the worker's answer,
    standing on the floor (its lowest joint at height 0, as the model's motion stands): retargeting then puts the
    character's pose on it in the model's own start frame (at the origin, facing +Z, the travel scaled by the hip
    heights), which is where a pose constraint's root position is measured."""
    from . import motion_clip
    rest = np.asarray(skeleton["rest"], dtype=float)
    rest = rest - np.array([0.0, rest[:, 1].min(), 0.0])
    positions = np.stack([rest, rest])
    rotations = np.tile(np.eye(3), (2, len(rest), 1, 1))
    header = {"format": motion_clip.FORMAT, "version": motion_clip.VERSION, "joints": skeleton["joints"],
              "parents": skeleton["parents"], "fps": skeleton.get("fps", 30.0), "up": "Y", "forward": "+Z"}
    return motion_clip.from_data(header, {"positions": positions, "rotations": rotations})


class _ModelRig:
    """The model skeleton as a temporary armature carrying ``character``'s animation (role-based retargeting, the
    inverse of how generated motion comes back), removed on exit."""

    scene = live_target.SceneAttribute()   # By identity: read again at each use, never a freed scene.

    def __init__(self, character, skeleton, scene, frames=None, canonical=False):
        self.character, self.skeleton, self.scene, self.canonical = character, skeleton, scene, canonical
        self.model = self.collection = None
        # Only the times asked for, each baked as a key (a fractional one as a subframe), so every pose is read at a
        # key: exactly the character's pose there, whatever the curves' smoothing does between keys (Blender's
        # continuous-acceleration smoothing makes a value between keys depend on every key). Break-it S14: the whole
        # action was baked to read eight poses.
        self.frames = None if frames is None else sorted({round(float(f), 6) for f in frames})

    def __enter__(self):
        import bpy

        from . import motion_clip, retarget
        self.clip = skeleton_clip(self.skeleton)
        self.collection = bpy.data.collections.new("Angelo motion poses")
        live_target.require(lambda: self.scene, "the scene was closed").collection.children.link(self.collection)
        try:
            self.model = motion_clip.build_source(self.clip, "MotionPoses", self.collection, self.scene)
            rest_action = self.model.animation_data.action
            self.model.animation_data.action = None
            if rest_action.users == 0:   # Every removal of the job's: only what nobody else holds (r9 MUST 1).
                bpy.data.actions.remove(rest_action)
            retarget.retarget(self.character, self.model, root_motion='KEEP', frame_list=self.frames)
        except Exception:
            self.__exit__(None, None, None)
            raise
        self.rest = {b.name: b.matrix_local.to_3x3() for b in self.model.data.bones}
        return self

    def pose(self, frame):
        """World rotations from rest [J, 3, 3] and joint positions [J, 3] at scene ``frame`` (may be fractional), in
        the model's frame (Y up, facing +Z)."""
        import bpy  # noqa: F401
        whole = math.floor(frame)
        live_target.require(lambda: self.scene, "the scene was closed").frame_set(int(whole),
                                                                                  subframe=float(frame - whole))
        rotations, positions = [], []
        for name in self.clip.joints:
            bone = self.model.pose.bones[name]
            from_rest = np.array(bone.matrix.to_3x3() @ self.rest[name].inverted())            # Blender's frame.
            rotations.append(_MODEL_FROM_BLENDER @ from_rest @ _MODEL_FROM_BLENDER.T)
            positions.append(_MODEL_FROM_BLENDER @ np.array(self.model.matrix_world @ bone.head))
        rotations, positions = np.array(rotations), np.array(positions)
        if not self.canonical:
            return rotations, positions
        rest = self.clip.rest_positions() @ _MODEL_FROM_BLENDER.T   # Blender's frame (Z up) -> the model's.
        return canonical_twist(list(self.clip.joints), rest, rotations, positions), positions

    def __exit__(self, *exc):
        import bpy
        if self.model is not None:
            action = self.model.animation_data.action if self.model.animation_data else None
            data = self.model.data
            bpy.data.objects.remove(self.model)
            bpy.data.armatures.remove(data)
            if action is not None and action.users == 0:   # Nobody took it meanwhile (a fake user counts).
                bpy.data.actions.remove(action)
            self.model = None
        if self.collection is not None:
            bpy.data.collections.remove(self.collection)
            self.collection = None
        return False


def world_poses(character, skeleton, frames, scene, canonical=False):
    """``character``'s pose at each scene frame in ``frames`` (fractions allowed) on the model skeleton: (rotations
    [N, J, 3, 3] from rest, positions [N, J, 3]) in the model's frame. The character's animation is not changed and
    the scene returns to its frame. ``canonical``: limb twist set from the limb (``canonical_twist``; the In-between's
    context poses)."""
    current, sub = scene.frame_current, scene.frame_subframe
    with _ModelRig(character, skeleton, scene, frames, canonical) as rig:
        try:
            poses = [rig.pose(frame) for frame in frames]
        finally:
            scene.frame_set(current, subframe=sub)
    return np.array([r for r, _ in poses]), np.array([p for _, p in poses])


def constraints_from_poses(character, skeleton, frames, kinds, scene, start):
    """Kimodo constraints for ``character``'s pose at each scene frame in ``frames``: one ``fullbody`` set, or one
    set per end-effector kind in ``kinds``, timed from ``start`` (the scene frame the generated motion begins on).
    The character's animation must evaluate to the pose at those frames; it is not changed."""
    unknown = set(kinds) - set(KINDS)
    if unknown or not frames:
        raise ValueError("kinds are %s, and at least one frame" % ", ".join(KINDS))
    parents = list(skeleton["parents"])
    rotations, positions = world_poses(character, skeleton, [int(f) for f in frames], scene)
    root = parents.index(-1)
    from .motion_workspace import scene_fps   # A work scene answers its job's rate (r10 MUST 3).
    indices = model_frames(frames, start, scene_fps(scene), skeleton.get("fps", 30.0))
    if min(indices) < 0:
        raise ValueError("a pose comes before the motion starts")
    body = {"frame_indices": indices,
            "local_joints_rot": [local_axis_angles(r, parents).round(6).tolist() for r in rotations],
            "root_positions": [[round(float(v), 6) for v in p[root]] for p in positions]}
    return [dict(body, type=kind) for kind in kinds]


LIMBS = tuple(((side + upper, side + lower, side + end), bends) for side in ("Left", "Right")
              for upper, lower, end, bends in (("Leg", "Shin", "Foot", -1.0), ("Arm", "ForeArm", "Hand", 1.0)))
# ``bends``: the side of a clearly bent joint's hinge (square to the bone and the facing) on the model's skeleton: a
# knee bends with the shin going back, an elbow with the forearm going forward (read off FK rigs' context poses).
BENT_DEG = 15.0   # A joint bent at least this much bends the way its kind does; a straighter one keeps the nearer side.
FORWARD = np.array([0.0, 0.0, 1.0])   # The model's facing, in its frame.
STRAIGHT_SIN = math.sin(math.radians(2.0))   # A limb bent less than this has no hinge to set a twist from.


def canonical_twist(joints, rest, rotations, positions):
    """``rotations`` (world rotations from rest [J, 3, 3], the model's frame) with each limb bone's turn about its own
    length set from the limb, not from the rig: its elbow's or knee's hinge (the normal of the plane through the
    limb's three joints) put square to both the bone's rest direction and the model's facing, on the side its kind of
    joint bends (a knee back, an elbow forward) when bent at least ``BENT_DEG``, else on the side nearer the upper
    bone's (the least turn); the lower bone, on one hinge with it, on the same side. No joint moves. A
    character's limb twist is its rig's: an IK solve leaves a thigh turned 55 degrees about its own length where an
    FK rig has none, with every joint in the same place, and the model, reading joint turns, then made another
    motion of it (2.3.0 lane VM: a hand-built IK rig's in-between settled 7.5 cm into the floor where its FK twin
    settled 2.4 cm). A limb bent less than 2 degrees (no hinge worth the name), or a bone along the facing, is
    left as read."""
    out = np.array(rotations, dtype=float)
    index = {name: i for i, name in enumerate(joints)}
    for chain, bends in LIMBS:
        if any(name not in index for name in chain):
            continue
        a, b, c = (index[name] for name in chain)
        upper, lower = positions[b] - positions[a], positions[c] - positions[b]
        u_len, l_len = float(np.linalg.norm(upper)), float(np.linalg.norm(lower))
        if u_len < 1e-9 or l_len < 1e-9:
            continue   # Zero-length segment: no bend or hinge.
        hinge = np.cross(upper, lower)
        h_len = float(np.linalg.norm(hinge))
        if h_len < STRAIGHT_SIN * u_len * l_len:
            continue   # Too straight (or folded back) for a hinge: its direction would be noise.
        bent = math.degrees(math.atan2(h_len, float(upper.dot(lower))))   # Between the two bones' lines: 0 straight.
        hinge = hinge / h_len
        side = bends if bent >= BENT_DEG else None   # Else the upper bone's nearer side; the lower takes the same.
        for bone, child in ((a, b), (b, c)):
            along = rest[child] - rest[bone]
            if np.linalg.norm(along) < 1e-9:
                continue
            along /= np.linalg.norm(along)
            square = np.cross(along, FORWARD)
            if np.linalg.norm(square) < 1e-3:
                continue
            square /= np.linalg.norm(square)
            seen = out[bone].T @ hinge   # The hinge in the bone's rest frame.
            seen -= along * seen.dot(along)
            if np.linalg.norm(seen) < 1e-6:
                continue
            seen /= np.linalg.norm(seen)
            if side is None:
                side = 1.0 if seen.dot(square) >= 0.0 else -1.0
            target = square * side
            angle = math.atan2(np.dot(along, np.cross(target, seen)), np.dot(target, seen))
            out[bone] = out[bone] @ _about(along, angle)   # Turned in its rest frame about its own length.
    return out


def _about(axis, angle):
    """The rotation matrix of ``angle`` (radians) about the unit ``axis``."""
    x, y, z = axis
    c, s, t = math.cos(angle), math.sin(angle), 1.0 - math.cos(angle)
    return np.array([[t * x * x + c, t * x * y - s * z, t * x * z + s * y],
                     [t * x * y + s * z, t * y * y + c, t * y * z - s * x],
                     [t * x * z - s * y, t * y * z + s * x, t * z * z + c]])
