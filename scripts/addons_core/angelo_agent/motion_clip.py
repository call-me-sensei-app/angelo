# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""A generated motion clip, read and turned into a source armature for retargeting (doc/angelo/ai_motion.rst).

A motion model (Kimodo, MotionBricks, any later one) writes its result as a **clip**: two files side by side,
``<name>.json`` (the header) and ``<name>.npz`` (the arrays, read with ``allow_pickle=False``). Nothing in this module
knows a model or a skeleton by name: the clip says which joints it has and how they hang together, and the rest pose
is recovered from the motion itself.

Header (JSON object): ``format`` = ``"angelo-motion-clip"``, ``version`` = 1, ``joints`` (names, unique, at most
``MAX_JOINTS``), ``parents`` (one index per joint, -1 for the one root, each parent before its child), ``fps``,
``up`` (``"Y"`` or ``"Z"``), ``forward`` (``"+Z"``, ``"-Z"``, ``"+Y"`` or ``"-Y"``: the way the character faces at
rest; it must be horizontal for ``up``), ``units_per_meter`` (1 for meters, 100 for centimeters), optional
``contacts`` (joint names, one per column of ``contacts``) and ``source`` (free text, never shown as an instruction).

Arrays: ``positions`` [T, J, 3] (each joint's world position), ``rotations`` [T, J, 3, 3] (each joint's world
rotation from its rest orientation, so a joint at rest has the identity), optional ``contacts`` [T, K] (bool: that
joint is on the ground). This is what Kimodo's own output holds (``posed_joints``, ``global_rot_mats``,
``foot_contacts``) and what forward kinematics gives for any skeleton.

The rest pose: a child's offset from its parent in the parent's rest frame is ``R_parent^T (p_child - p_parent)``. For
a rigid skeleton it is the same on every frame; ``read`` checks that (``RIGID_TOLERANCE`` of the skeleton's height)
and refuses a clip whose bones stretch, so a broken file never becomes a broken rig. The rest pose puts the lowest
joint on the floor (z = 0) with the root above the origin.

``build_source`` makes an armature from it in Blender's frame (Z up, facing -Y), one deforming bone per joint, keyed
on every clip frame at the scene's frame rate. ``retarget.retarget`` then pairs it with any humanoid by role
(``skeleton_roles``), so the person's own character gets the motion.
"""

import json
import math
from pathlib import Path

import numpy as np

FORMAT, VERSION = "angelo-motion-clip", 1
MAX_JOINTS, MAX_FRAMES = 256, 30 * 120   # 2 minutes at 30 fps.
RIGID_TOLERANCE = 0.002                  # Fraction of the rest skeleton's height a bone may change length by.
ORTHONORMAL_TOLERANCE = 1e-3
_AXES = {"+X": (0, 1.0), "-X": (0, -1.0), "+Y": (1, 1.0), "-Y": (1, -1.0), "+Z": (2, 1.0), "-Z": (2, -1.0)}


class ClipError(Exception):
    """A clip that can't be used, with a short code (``code``) and what was wrong (``detail``)."""

    def __init__(self, code, detail=""):
        super().__init__("%s: %s" % (code, detail) if detail else code)
        self.code, self.detail = code, detail


class Clip:
    """A checked clip in Blender's frame (Z up, meters, facing -Y)."""

    def __init__(self, joints, parents, fps, positions, rotations, offsets, contacts, contact_joints, source):
        self.joints, self.parents, self.fps = joints, parents, fps
        self.positions, self.rotations = positions, rotations   # [T, J, 3], [T, J, 3, 3]
        self.offsets = offsets                                  # [J, 3]: each joint from its parent at rest.
        self.contacts, self.contact_joints, self.source = contacts, contact_joints, source

    @property
    def frames(self):
        return self.positions.shape[0]

    def rest_positions(self):
        """Each joint's rest position: offsets accumulated from the root, the lowest joint on the floor."""
        rest = np.zeros_like(self.offsets)
        for j, parent in enumerate(self.parents):
            rest[j] = self.offsets[j] if parent < 0 else rest[parent] + self.offsets[j]
        rest[:, 2] -= rest[:, 2].min()
        root = self.parents.index(-1)
        rest[:, :2] -= rest[root, :2]
        return rest


GROUND_EASE_S = 0.1   # Seconds a lift off the floor eases in and out over (keep_on_floor).
GROUND_SHARE = 0.05   # Without contact labels: the joints within this share of the height of the floor at rest.


def _ground_joints(clip, rest, height):
    if clip.contact_joints:
        return [clip.joints.index(name) for name in clip.contact_joints if name in clip.joints]
    return [j for j in range(len(clip.joints)) if rest[j, 2] <= GROUND_SHARE * height]


PINNED_EASE_S = 0.25   # settle_on_floor(pinned=True): seconds the shift eases in from each end (at most a third).


def settle_on_floor(clip, pinned=False):
    """The motion's standing level on the rest floor: a model puts a planted foot's joints where its own floor is, a
    joint's width above the sole (Kimodo's toe joints sit about 2 cm up), while the rest pose puts the lowest joint on
    the floor; retargeting reads each rig's floor from its rest pose, so the person's character would hover that much
    on every frame. The whole motion moves down (or up) by how far the ground joints sit above their rest heights
    while planted: the median over the clip's own contact frames (a clip without contact labels says nothing about
    where its feet stand, and is left as it is); never more than ``GROUND_SHARE`` of the height. The rest pose, and
    with it travel and places in hip heights, is unchanged. In place; returns the shift in meters (positive: the motion
    moved down). ``pinned``: the first and last frames stay where they are (an in-between's ends are the person's own
    poses) and the shift eases in from each over ``PINNED_EASE_S``, at most a third of the clip."""
    if clip.contacts is None or not clip.contact_joints:
        return 0.0
    rest = clip.rest_positions()
    height = float(np.ptp(rest[:, 2])) or 1.0
    ground = _ground_joints(clip, rest, height)
    if not ground:
        return 0.0
    above = clip.positions[:, ground, 2] - rest[ground, 2][None, :]   # [T, G]
    columns = [list(clip.contact_joints).index(clip.joints[j]) for j in ground]
    planted = np.asarray(clip.contacts, dtype=bool)[:, columns]
    if not planted.any():
        return 0.0
    shift = float(np.median(above[planted]))
    shift = float(np.clip(shift, -GROUND_SHARE * height, GROUND_SHARE * height))
    weight = np.ones(clip.frames)
    if pinned:
        n = clip.frames
        ramp = max(1, min(int(round(PINNED_EASE_S * clip.fps)), (n - 1) // 3))
        x = np.clip(np.minimum(np.arange(n), n - 1 - np.arange(n)) / ramp, 0.0, 1.0)
        weight = x * x * (3.0 - 2.0 * x)   # Smoothstep: 0 at both ends, 1 inside.
    clip.positions[:, :, 2] -= (shift * weight)[:, None].astype(clip.positions.dtype)
    return shift


def keep_on_floor(clip):
    """Never a foot in the floor: on each frame where a ground joint is below the height it has at rest, the whole
    skeleton is lifted by that much, eased over ``GROUND_EASE_S`` on both sides so no frame jumps (a moving maximum,
    then a moving mean of it, never less than the frame's own depth). The ground joints are the clip's contact joints,
    else those within ``GROUND_SHARE`` of the floor at rest. A model's feet dip a few centimetres now and then; the
    contact labels and the frames that don't dip are unchanged. In place; returns the largest lift in meters."""
    rest = clip.rest_positions()
    height = float(np.ptp(rest[:, 2])) or 1.0
    ground = _ground_joints(clip, rest, height)
    if not ground:
        return 0.0
    depth = np.maximum(0.0, (rest[ground, 2][None, :] - clip.positions[:, ground, 2]).max(axis=1))
    if not depth.any():
        return 0.0
    w, frames = max(1, int(round(GROUND_EASE_S * clip.fps))), len(depth)
    peak = np.array([depth[max(0, t - w):t + w + 1].max() for t in range(frames)])
    lift = np.array([peak[max(0, t - w):t + w + 1].mean() for t in range(frames)])
    clip.positions[:, :, 2] += lift[:, None].astype(clip.positions.dtype)
    return float(lift.max())


def _to_blender(up, forward):
    """The rotation taking the clip's frame to Blender's (Z up, the character facing -Y)."""
    if up not in ("Y", "Z") or forward not in _AXES:
        raise ClipError("bad_axes", "up %r, forward %r" % (up, forward))
    up_axis = np.zeros(3)
    up_axis["XYZ".index(up)] = 1.0
    f_index, f_sign = _AXES[forward]
    fwd = np.zeros(3)
    fwd[f_index] = f_sign
    if abs(float(fwd @ up_axis)) > 0.5:
        raise ClipError("bad_axes", "forward %s is not horizontal for up %s" % (forward, up))
    left = np.cross(up_axis, fwd)   # The character's left in the clip's frame.
    # Rows: where each Blender axis comes from. Facing -Y, a character's left is +X; up is +Z.
    axes = np.stack([left, -fwd, up_axis])
    assert np.linalg.det(axes) > 0.5   # A turn, never a mirror (a mirror swaps left and right).
    return axes


def read(path):
    """The clip at ``path`` (either file of the pair, or the stem), checked; raises ClipError."""
    stem = Path(path).with_suffix("")
    try:
        header = json.loads(stem.with_suffix(".json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        raise ClipError("unreadable_header", str(error)) from None
    try:
        with np.load(stem.with_suffix(".npz"), allow_pickle=False) as data:
            arrays = {key: data[key] for key in data.files}
    except (OSError, ValueError) as error:
        raise ClipError("unreadable_arrays", str(error)) from None
    return from_data(header, arrays)


def from_data(header, arrays):
    """A Clip from a header dict and an arrays dict; raises ClipError."""
    if not isinstance(header, dict) or header.get("format") != FORMAT or header.get("version") != VERSION:
        raise ClipError("not_a_clip")
    joints, parents = header.get("joints"), header.get("parents")
    if (not isinstance(joints, list) or not joints or len(joints) > MAX_JOINTS
            or not all(isinstance(n, str) and 0 < len(n) <= 63 for n in joints) or len(set(joints)) != len(joints)):
        raise ClipError("bad_joints")
    if (not isinstance(parents, list) or len(parents) != len(joints)
            or not all(isinstance(p, int) and not isinstance(p, bool) and -1 <= p < i for i, p in enumerate(parents))
            or parents.count(-1) != 1):
        raise ClipError("bad_parents", "one root, each parent listed before its child")
    fps = header.get("fps")
    if not isinstance(fps, (int, float)) or isinstance(fps, bool) or not 1 <= fps <= 240:
        raise ClipError("bad_fps")
    scale = header.get("units_per_meter", 1)
    if not isinstance(scale, (int, float)) or isinstance(scale, bool) or not 0.001 <= scale <= 1000:
        raise ClipError("bad_units")
    axes = _to_blender(header.get("up"), header.get("forward"))
    positions, rotations = arrays.get("positions"), arrays.get("rotations")
    n = len(joints)
    if (positions is None or rotations is None or positions.ndim != 3 or positions.shape[1:] != (n, 3)
            or rotations.shape != positions.shape[:2] + (3, 3)):
        raise ClipError("bad_shapes", "positions [T, %d, 3] and rotations [T, %d, 3, 3]" % (n, n))
    frames = positions.shape[0]
    if not 2 <= frames <= MAX_FRAMES:
        raise ClipError("bad_length", "%d frames" % frames)
    positions, rotations = positions.astype(np.float64) / scale, rotations.astype(np.float64)
    if not (np.isfinite(positions).all() and np.isfinite(rotations).all()):
        raise ClipError("not_finite")
    ortho = np.abs(np.einsum("tjik,tjil->tjkl", rotations, rotations) - np.eye(3)).max()
    if ortho > ORTHONORMAL_TOLERANCE or (np.linalg.det(rotations) < 0).any():
        raise ClipError("bad_rotations", "rotations must be proper rotation matrices")
    # Into Blender's frame: p' = A p, R' = A R A^T (a world rotation, its rest the identity in both frames).
    positions = positions @ axes.T
    rotations = np.einsum("ab,tjbc,dc->tjad", axes, rotations, axes)
    offsets = np.zeros((n, 3))
    spread = 0.0
    for j, parent in enumerate(parents):
        if parent < 0:
            continue
        local = np.einsum("tba,tb->ta", rotations[:, parent], positions[:, j] - positions[:, parent])
        offsets[j] = local.mean(axis=0)
        spread = max(spread, float(np.abs(local - offsets[j]).max()))
    clip = Clip(list(joints), list(parents), float(fps), positions, rotations, offsets, None, [],
                str(header.get("source", ""))[:200])
    height = float(np.ptp(clip.rest_positions()[:, 2])) or 1.0
    if spread > RIGID_TOLERANCE * height:
        raise ClipError("not_rigid", "a bone changes length by %.1f%% of the body's height" % (100 * spread / height))
    contacts, names = arrays.get("contacts"), header.get("contacts") or []
    if contacts is not None:
        if (contacts.shape != (frames, len(names)) or not all(name in joints for name in names)):
            raise ClipError("bad_contacts")
        clip.contacts, clip.contact_joints = contacts.astype(bool), list(names)
    return clip


def write(path, header, arrays):
    """Write a clip pair (the motion worker's side, and tests). ``header`` without format/version."""
    from . import owned_paths
    stem = Path(path).with_suffix("")
    owned_paths.require_writable(stem.parent).mkdir(parents=True, exist_ok=True)
    np.savez_compressed(owned_paths.require_writable(stem.with_suffix(".npz")), **arrays)
    owned_paths.require_writable(stem.with_suffix(".json")).write_text(json.dumps(dict(header, format=FORMAT, version=VERSION)), encoding="utf-8")
    return stem


TIE = 0.04   # Children whose direction is this close (cosine) to the best one's share the bone's tail.
LEAF_ALIGN = math.cos(math.radians(30.0))   # Leaf-only children (eyes, jaw) bent farther off incoming don't steer the tail.


def _tail_children(clip, j, children):
    """The children a joint's bone points at (its tail is their mean head): the one continuing the parent's direction
    (a spine into the neck, a hand into its middle finger) with any that tie with it, or for the root the child with
    the most joints below it (the spine, not a leg). A joint whose only children are leaves angled off its incoming
    axis (a head's eyes and jaw) extends along its own incoming axis instead of pitching forward."""
    kids = children[j]
    if len(kids) <= 1:
        return kids
    parent = clip.parents[j]
    if parent < 0:
        def below(k):
            return 1 + sum(below(c) for c in children[k])
        return [max(kids, key=below)]
    incoming = clip.offsets[j] / (np.linalg.norm(clip.offsets[j]) or 1.0)
    score = {k: float(incoming @ (clip.offsets[k] / (np.linalg.norm(clip.offsets[k]) or 1.0))) for k in kids}
    best = max(score.values())
    if all(not children[k] for k in kids) and best < LEAF_ALIGN:
        return []
    return [k for k in kids if score[k] >= best - TIE]


def bone_layout(clip):
    """Per joint: (head, tail) at rest, Blender's frame. A leaf bone continues its parent's direction at half its
    parent's length (a toe, a fingertip), so every joint is a bone with a direction."""
    rest = clip.rest_positions()
    children = {j: [] for j in range(len(clip.joints))}
    for j, parent in enumerate(clip.parents):
        if parent >= 0:
            children[parent].append(j)
    layout = {}
    height = float(np.ptp(rest[:, 2])) or 1.0
    for j in range(len(clip.joints)):
        kids = _tail_children(clip, j, children)
        tail = np.mean([rest[k] for k in kids], axis=0) if kids else None
        if tail is None or np.linalg.norm(tail - rest[j]) <= 1e-4 * height:
            parent = clip.parents[j]
            along = clip.offsets[j] if parent >= 0 else np.array([0.0, 0.0, 1.0])
            length = np.linalg.norm(along)
            along = along / length if length > 1e-9 else np.array([0.0, 0.0, 1.0])
            size = max(0.5 * length, 0.02 * height)
            tail = rest[j] + along * size
            if tail[2] < 0.0 and np.linalg.norm(along[:2]) > 1e-6:
                # Never below the floor (a toe tipped down): retargeting reads the floor from the bones' ends, and
                # the travel scale (motion_constraints.Placement) must see the same floor as the clip.
                flat = np.array([along[0], along[1], 0.0])
                tail = rest[j] + flat / np.linalg.norm(flat) * size
        layout[j] = (rest[j], tail)
    return layout


def build_source(clip, name, collection, scene, start_frame=1):
    """An armature in ``collection`` playing ``clip`` from ``start_frame`` at ``scene``'s frame rate. Returns it."""
    from .motion_steps import drain
    return drain(build_source_steps(clip, name, collection, scene, start_frame))


def build_source_steps(clip, name, collection, scene, start_frame=1):
    """``build_source`` as steps (motion_steps): yields after each frame keyed and while the keys are written. The
    scene's rate is read here, so the steps hold no scene across their yields (live_target)."""
    from .motion_workspace import scene_fps   # A work scene answers its job's rate (r10 MUST 3).
    return _source_steps(clip, name, collection, scene_fps(scene), start_frame)


def _source_steps(clip, name, collection, scene_fps, start_frame):
    import bpy
    from mathutils import Matrix, Vector

    from . import rig_pose_write
    from .rig_edit import edit_bones, new_bone, use_action

    data = bpy.data.armatures.new(name)
    obj = bpy.data.objects.new(name, data)
    collection.objects.link(obj)
    layout = bone_layout(clip)
    with edit_bones(obj) as edit:
        made = []
        for j, joint in enumerate(clip.joints):
            head, tail = (Vector(v) for v in layout[j])
            y = (tail - head).normalized()
            z = Vector((0.0, -1.0, 0.0)) if abs(y.z) > 0.9 else Vector((0.0, 0.0, 1.0))   # Roll: a stable up.
            x = y.cross(z).normalized()
            z = x.cross(y).normalized()
            matrix = Matrix((x, y, z)).transposed().to_4x4()
            matrix.translation = head
            bone = new_bone(edit, joint, matrix, (tail - head).length)
            bone.use_deform = True
            made.append(bone)
        for j, parent in enumerate(clip.parents):
            if parent >= 0:
                made[j].parent = made[parent]
    names = [b.name for b in sorted(data.bones, key=lambda b: clip.joints.index(b.name))]
    rest = {n: data.bones[n].matrix_local.copy() for n in names}
    action = bpy.data.actions.new(name)
    use_action(obj, action)
    for pb in obj.pose.bones:
        pb.rotation_mode = 'QUATERNION'
    step = scene_fps / clip.fps
    keys = rig_pose_write.Keys(obj)
    for t in range(clip.frames):
        desired = {}
        for j, joint in enumerate(clip.joints):
            world = Matrix(clip.rotations[t, j].tolist()) @ rest[joint].to_3x3()
            m = world.to_4x4()
            m.translation = Vector(clip.positions[t, j].tolist())
            desired[joint] = m
        rig_pose_write.write(obj, desired, frame=start_frame + t * step, keys=keys)
        yield
    yield from keys.flush_steps()
    if clip.contacts is not None and clip.contact_joints:
        runs = {}
        for col, jname in enumerate(clip.contact_joints):
            flags = np.asarray(clip.contacts[:, col], dtype=bool)
            segs, s0 = [], None
            for idx, on in enumerate(list(flags) + [False]):
                if on and s0 is None:
                    s0 = idx
                elif not on and s0 is not None:
                    segs.append([s0, idx - 1])
                    s0 = None
            runs[jname] = segs
        data["angelo_clip_contacts"] = json.dumps({
            "fps": float(clip.fps), "scene_fps": float(scene_fps), "start": float(start_frame),
            "frames": int(clip.frames), "joints": runs})
    return obj


def end_frame(clip, scene, start_frame=1):
    """The scene frame the clip's last frame lands on."""
    from .motion_workspace import scene_fps
    return start_frame + int(math.ceil((clip.frames - 1) * scene_fps(scene) / clip.fps))
