# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Writing a pose by armature-space matrices without side effects (doc/angelo/rigging.rst, "How poses are written").

Retargeting, the game rig's bake, root motion and the IK/FK snap all know where a bone should end up in the armature's
space and need the local values that put it there. ``write`` works parents first from the rest pose and the bones'
current local values, so no view-layer update runs between bones, and:

* writes and keys only the bones it is told to (``keyed``); every other bone keeps its own values and curves;
* writes each bone in its own rotation mode (quaternion, axis-angle or any Euler order, continuous with the value it
  had), so a rig animated with Euler curves keeps playing them;
* keeps a quaternion on the same side as the previous one, so baked keys never flip the long way round.

Constraints are not evaluated: the chain is the bones' own transforms, which is what a key sets.

A bake passes ``keys`` (a ``Keys``): the values are recorded, and ``Keys.flush`` writes each curve once, through the
action slot's channelbag. Keying frame by frame re-sorted and re-handled a whole curve on every key, so a bake grew with
the square of its frames (a 1000-frame retarget of a 25-bone rig took 10.5 s, 12.6 times its 250-frame time).
"""

import bpy
from mathutils import Matrix

ROTATION_PATH = {"QUATERNION": "rotation_quaternion", "AXIS_ANGLE": "rotation_axis_angle"}


def ordered(obj):
    """The armature's bones, parents first."""
    return sorted(obj.data.bones, key=lambda b: len(b.parent_recursive))


def rest_in_parent(bone):
    return bone.parent.matrix_local.inverted() @ bone.matrix_local if bone.parent else bone.matrix_local.copy()


class Layout:
    """The armature's bones parents first, each as (name, parent name or None, rest in its parent's space). A bake
    takes it once (``Keys.layout``): the rest pose can't change while a bake runs (that needs Edit Mode), and
    working it out on every frame was a third of a long retarget (2.2.0 break-it S14: 3.1 s of a 60 s motion's apply
    went to re-sorting the bones). ``signature`` notices bones added or removed between two writes."""

    def __init__(self, obj):
        self.signature = signature(obj)
        self.bones = [(b.name, b.parent.name if b.parent else None, rest_in_parent(b)) for b in ordered(obj)]


def signature(obj):
    return obj.data.session_uid, len(obj.data.bones)


_ROUNDOFF = 16 * 1.1920929e-07   # Sixteen float32 steps of the magnitudes a value went through.


def _keep_roundoff(pb, path, before, bound):
    """Put back each element of ``pb.<path>`` the write moved from ``before`` (the sample's own local value) by no
    more than ``bound``, an absolute float roundoff of the magnitudes it came through (a key of 0.1 on a rig 1000
    units tall comes back as 0.0999756), so a bake that only re-expresses a sample keeps its value exactly."""
    now = getattr(pb, path)
    for i, old in enumerate(before):
        if now[i] != old and abs(now[i] - old) <= bound:
            now[i] = old


def _unit_rotation(path, values):
    """``values`` of a whole-rotation path as a unit quaternion's components in double precision (w, x, y, z), or None
    for one that names no rotation (a zero quaternion or axis)."""
    import math
    if path == "rotation_quaternion":
        q = [float(v) for v in values]
    else:   # rotation_axis_angle: (angle, x, y, z), the axis any length.
        angle, axis = float(values[0]), [float(v) for v in values[1:]]
        length = math.sqrt(sum(v * v for v in axis))
        if length == 0.0:
            return None
        half = 0.5 * angle
        q = [math.cos(half)] + [math.sin(half) * v / length for v in axis]
    length = math.sqrt(sum(v * v for v in q))
    return [v / length for v in q] if length > 0.0 else None


def _keep_rotation(pb, path, before, bound, decomposed):
    """A quaternion or axis-angle is one rotation: put back the sample's own components (``before``, as its curves play
    them, unnormalized in between two keys) whole when the write gives the same rotation within ``bound`` per unit
    component, since a matrix decomposition returns it normalized (0.854 played, 0.924 decomposed, one orientation).
    The comparison is with the ``decomposed`` quaternion itself, before any conversion (an axis-angle's float
    ``acosf`` round trip moves a 0.01-radian tilt to 0.0100068). A quaternion is put back with the sign the writer
    chose (``_set_rotation``: continuous with the frame before), so the track never crosses through zero between
    frames. A rotation the write changed is written whole as decomposed."""
    now = getattr(pb, path)
    a = _unit_rotation(path, before)
    b = _unit_rotation("rotation_quaternion", tuple(decomposed))
    if a is None or b is None:
        _keep_roundoff(pb, path, before, bound)
        return
    sign = -1.0 if sum(x * y for x, y in zip(a, b)) < 0.0 else 1.0   # q and -q: one rotation.
    if max(abs(sign * x - y) for x, y in zip(a, b)) > bound:
        return
    if path == "rotation_quaternion":
        written = -1.0 if sum(float(x) * float(y) for x, y in zip(before, now)) < 0.0 else 1.0
        for i, old in enumerate(before):
            now[i] = written * old
    else:
        for i, old in enumerate(before):
            now[i] = old


def _set_rotation(pb, quaternion, reference=None):
    mode = pb.rotation_mode
    if mode == 'QUATERNION':
        ref = pb.rotation_quaternion if reference is None else reference
        if ref.dot(quaternion) < 0.0:
            quaternion.negate()
        pb.rotation_quaternion = quaternion
    elif mode == 'AXIS_ANGLE':
        axis, angle = quaternion.to_axis_angle()
        if reference is not None and (reference[1] * axis.x + reference[2] * axis.y + reference[3] * axis.z) < 0.0:
            axis, angle = -axis, -angle
        pb.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
    else:
        pb.rotation_euler = quaternion.to_euler(mode, pb.rotation_euler if reference is None else reference)


def continuous_rotation(pb, previous=None):
    """Normalize ``pb``'s current rotation in place to stay continuous with ``previous`` (same quaternion hemisphere,
    compatible Euler branch, or matching axis sign), returning a copy for the next frame."""
    mode = pb.rotation_mode
    if mode == 'QUATERNION':
        q = pb.rotation_quaternion.copy()
        if previous is not None and previous.dot(q) < 0.0:
            q.negate()
            pb.rotation_quaternion = q
        return q.copy()
    if mode == 'AXIS_ANGLE':
        aa = tuple(pb.rotation_axis_angle)
        if previous is not None and (previous[1] * aa[1] + previous[2] * aa[2] + previous[3] * aa[3]) < 0.0:
            aa = (-aa[0], -aa[1], -aa[2], -aa[3])
            pb.rotation_axis_angle = aa
        return aa
    e = pb.rotation_euler.copy()
    if previous is not None:
        e = e.to_quaternion().to_euler(mode, previous)
        pb.rotation_euler = e
    return e.copy()


def turned(frame, exact, own):
    """The local 3x3 a bone whose channels act in ``frame`` (3x3) holds to point as ``exact`` (an armature-space 3x3:
    its posed basis turned) with its own basis ``own`` (3x3: its scale and mirror kept): Gram-Schmidt from Y in that
    frame, so its direction and roll plane follow the turn and whatever it inherits stays its parent's (Pose Body's
    "turned" entries: a turn of nothing leaves the bone as it was). None when ``frame`` or ``own`` is collapsed."""
    from mathutils import Vector
    lengths = [frame.col[i].length for i in range(3)] + [own.col[i].length for i in range(3)]
    if min(lengths) <= 1e-9 * max(lengths) or abs(frame.determinant()) <= 1e-12 or abs(own.determinant()) <= 1e-12:
        return None
    m = frame.inverted() @ exact
    y = m.col[1].normalized()
    z = m.col[2] - y * m.col[2].dot(y)
    z = z.normalized() if z.length > 1e-9 else y.orthogonal().normalized()
    size = Vector([own.col[i].length for i in range(3)])
    if own.determinant() < 0.0:
        size.x = -size.x
    return Matrix((y.cross(z), y, z)).transposed() @ Matrix.Diagonal(size)


def chain(obj, desired, layout=None):
    """{bone: armature-space matrix} for every bone once ``desired`` is applied (see ``write``), without writing."""
    pose, identity, bones = {}, Matrix.Identity(4), obj.pose.bones
    for name, parent_name, rest in (layout or Layout(obj)).bones:
        natural = (pose[parent_name] if parent_name else identity) @ rest
        entry = desired.get(name)
        if entry is None:
            pose[name] = natural @ bones[name].matrix_basis
        elif isinstance(entry, tuple):   # ("rotation", m): m's rotation, the position its parent gives it.
            local = turned(natural.to_3x3(), entry[1].to_3x3(), bones[name].matrix_basis.to_3x3()) \
                if entry[0] == "turned" else None   # ("turned", m): squared in its own frame (``turned``).
            target = (natural.to_3x3() @ local).to_4x4() if local is not None else entry[1].to_3x3().normalized().to_4x4()
            target.translation = (natural @ bones[name].matrix_basis).translation
            pose[name] = target
        else:
            pose[name] = entry
    return pose


class Keys:
    """A bake's keys for one object and its current action slot, held until ``flush``. With ``keep_played`` a curve
    that already plays every recorded value exactly is left as it is (Extract Root Motion: a channel it only
    re-expresses keeps its keys and the interpolation between them); other bakes key every recorded frame."""

    def __init__(self, obj, keep_played=False, scale=True, active_layer=False):
        self.obj, self.keep_played, self.scale, self.active_layer = obj, keep_played, scale, active_layer
        self.points, self._layouts, self._paths, self._prev_rot = {}, {}, {}, {}

    def layout(self, obj):
        """``obj``'s ``Layout``, worked out once for this bake (again only if its bones changed)."""
        key = obj.session_uid   # Never an address a freed object's successor may take.
        found = self._layouts.get(key)
        if found is None or found.signature != signature(obj):
            found = self._layouts[key] = Layout(obj)
        return found

    def last(self, pb, path):
        """The last value recorded for ``pb.<path>`` in this bake, or None before its first."""
        base = 'pose.bones["%s"].' % bpy.utils.escape_identifier(pb.name)
        size = len(getattr(pb, path))
        found = [self.points.get((base + path, index, pb.name)) for index in range(size)]
        return None if not all(found) else tuple(points[-1][1] for points in found)

    def record(self, pb, frame):
        mode = pb.rotation_mode
        rkey = (pb.name, mode)
        if not self.keep_played:   # keep_played preserves exact sampled channel values and handles continuity in write.
            self._prev_rot[rkey] = continuous_rotation(pb, self._prev_rot.get(rkey))
        paths = self._paths.get(rkey)
        if paths is None:
            base = 'pose.bones["%s"].' % bpy.utils.escape_identifier(pb.name)
            names = ("location", ROTATION_PATH.get(mode, "rotation_euler")) + (("scale",) if self.scale else ())
            paths = self._paths[rkey] = [
                (path, [(base + path, index, pb.name) for index in range(4 if path != "location" and path != "scale"
                                                                          and mode in ROTATION_PATH else 3)])
                for path in names]
        points, at = self.points, float(frame)
        for path, keys in paths:
            for key, value in zip(keys, getattr(pb, path)):
                points.setdefault(key, []).append((at, float(value)))

    def flush(self):
        """Write every recorded curve at once (``flush_steps`` run to its end)."""
        for _ in self.flush_steps():
            pass

    def flush_steps(self, per_step=4):
        """Write every recorded curve: a new curve filled in one call, an existing one with each key put in without
        re-handling, then each curve's handles computed once. Yields after every ``per_step`` curves, so a caller
        working in time slices (motion_steps) never holds the main thread for a long bake's whole write."""
        from . import anim_channels
        if not self.points:
            return
        bag = (anim_channels.channelbag(self.obj, ensure=True) if self.active_layer
               else anim_channels.absolute_channelbag(self.obj, ensure=True))   # Baked poses are absolute values.
        for count, ((data_path, index, group), points) in enumerate(list(self.points.items()), 1):
            curve = bag.fcurves.find(data_path, index=index)
            if curve is None:
                curve = bag.fcurves.new(data_path, index=index)
                found = bag.groups.get(group) if hasattr(bag.groups, "get") else None
                curve.group = found or bag.groups.new(group)
            keys = curve.keyframe_points
            if self.keep_played and (len(keys) or anim_channels.curve_plays(curve)) and \
                    all(curve.evaluate(frame) == value for frame, value in points):
                # It already plays every recorded value exactly (a channel the bake only re-expressed), by its
                # keys (muted or not: a muted curve's keys that match stay its own) or a modifier that generates
                # them (Blender's own playable test, so a Generator-only curve is not given keys its modifier
                # would add to again): left as it is, so its keys, handles, modifiers and the interpolation
                # between frames stay its own.
                if count % per_step == 0:
                    yield
                continue
            if not len(keys):
                keys.add(len(points))
                keys.foreach_set("co", [value for point in points for value in point])
            else:
                for frame, value in points:
                    keys.insert(frame, value, options={'FAST'})
            curve.update()
            if count % per_step == 0:
                yield
        self.points.clear()


class PlainPoses:
    """The armature-space pose of an armature whose bones only its action moves (no constraint, driver or NLA track:
    ``plain``) at any frame, computed from the action's curves: the rest pose times each bone's keyed values, parents
    first. No scene evaluation, so reading a pose costs nothing beyond the armature itself (2.2.0 break-it S14:
    retargeting evaluated the whole scene, the person's rig and meshes included, on every frame to read the source)."""

    def __init__(self, obj):
        from . import anim_channels
        self.obj, self.layout = obj, Layout(obj)
        bag = anim_channels.channelbag(obj)
        self.curves = {(c.data_path, c.array_index): c for c in (bag.fcurves if bag is not None else ())}
        self.bases = {name: 'pose.bones["%s"].' % bpy.utils.escape_identifier(name) for name, _, _ in self.layout.bones}

    @staticmethod
    def plain(obj):
        """Whether only the action's bone channels move ``obj``: no driver, NLA track or constraint, and its object
        transform still (no object-level channel in the action, no object constraint, no parent that could move it).
        A source that travels as an object is evaluated frame by frame instead (2.2.0 v6 review M4: its world
        transform was read once, and the object's own travel was lost)."""
        from . import anim_channels
        ad = obj.animation_data
        if ad is None or ad.action is None or ad.drivers or len(ad.nla_tracks):
            return False
        layers = list(ad.action.layers)
        if len(layers) > 1 or (layers and not anim_channels.layer_plays(layers[0], False)):
            return False   # The pose is what plays (the stack, a muted or silent layer's nothing), not the curves.
        bag = anim_channels.channelbag(obj)
        if bag is not None and any(not c.data_path.startswith("pose.bones[") or not anim_channels.curve_plays(c)
                                   for c in bag.fcurves):
            return False   # A muted or empty curve plays nothing: evaluated playback reads that, the curves would not.
        # The armature's own animation (bone settings, custom properties a driver reads) can change the pose: such a
        # rig is evaluated, never computed (ai-motion r12 MUST 4).
        data_ad = obj.data.animation_data
        if data_ad is not None and (data_ad.action is not None or data_ad.drivers or len(data_ad.nla_tracks)):
            return False
        return (not obj.constraints and obj.parent is None
                and not any(pb.constraints for pb in obj.pose.bones)
                and all(b.use_inherit_rotation and b.inherit_scale == 'FULL' and not b.use_connect
                        for b in obj.data.bones))

    def __call__(self, frame):
        from mathutils import Euler, Quaternion, Vector
        pose, curves = {}, self.curves
        for name, parent, rest in self.layout.bones:
            base, pb = self.bases[name], self.obj.pose.bones[name]

            def value(prop, index, default):
                curve = curves.get((base + prop, index))
                return curve.evaluate(frame) if curve is not None else default
            location = Vector([value("location", i, pb.location[i]) for i in range(3)])
            mode = pb.rotation_mode
            if mode == 'QUATERNION':
                rotation = Quaternion([value("rotation_quaternion", i, pb.rotation_quaternion[i]) for i in range(4)])
                rotation.normalize()
            elif mode == 'AXIS_ANGLE':
                angle, x, y, z = [value("rotation_axis_angle", i, pb.rotation_axis_angle[i]) for i in range(4)]
                rotation = Quaternion(Vector((x, y, z)).normalized() if (x, y, z) != (0, 0, 0) else Vector((0, 1, 0)),
                                      angle)
            else:
                rotation = Euler([value("rotation_euler", i, pb.rotation_euler[i]) for i in range(3)],
                                 mode).to_quaternion()
            scale = Vector([value("scale", i, pb.scale[i]) for i in range(3)])
            pose[name] = (pose[parent] if parent else Matrix.Identity(4)) @ rest @ Matrix.LocRotScale(
                location, rotation, scale)
        return pose

def write(obj, desired, frame=None, keyed=None, keys=None, sampled=None):
    """Pose ``obj`` so each bone in ``desired`` ({bone: armature-space Matrix, or ("rotation", Matrix)}) gets it.

    Writes (and, with ``frame``, keys) only the bones in ``keyed`` (default: those in ``desired``); with ``keys`` the keys
    are recorded there for one write per curve. ``sampled`` ({bone: {path: values}}, the local channel values this
    frame was sampled with) keeps each value the write only rounded (``_keep_roundoff``): a bake that re-keys a clip's
    own channels (Extract Root Motion) leaves what it does not change exactly as it was. Other bakes pass none, so a
    real movement is never held. Returns the resulting armature-space matrices of every bone."""
    keyed = set(desired) if keyed is None else set(keyed)
    layout = keys.layout(obj) if keys is not None else Layout(obj)
    pose, identity, bones = chain(obj, desired, layout), Matrix.Identity(4), obj.pose.bones
    for name, parent_name, rest in layout.bones:
        if name not in keyed:
            continue
        basis = ((pose[parent_name] if parent_name else identity) @ rest).inverted() @ pose[name]
        location, rotation, scale = basis.decompose()
        pb = bones[name]
        rotation_path = ROTATION_PATH.get(pb.rotation_mode, "rotation_euler")
        pb.location, pb.scale = location, scale
        own = (sampled or {}).get(name)
        if own and rotation_path == "rotation_quaternion" and rotation_path in own:
            # The sign is chosen continuous with this bake's previous frame of the bone, or, on its first, with the
            # sample's own (not whatever the pose held after sampling), so an unchanged clip keeps its own sign.
            previous = keys.last(pb, rotation_path) if keys is not None else None
            pb.rotation_quaternion = previous if previous is not None else own[rotation_path]
        _set_rotation(pb, rotation)
        if own:
            # A location came through translations as long as the chain's: its roundoff scales with them.
            span = max(1.0, pose[name].translation.length, rest.translation.length,
                       pose[parent_name].translation.length if parent_name else 0.0)
            for path, magnitude in (("location", span), (rotation_path, 1.0), ("scale", 1.0)):
                if path in own:
                    if path in ("rotation_quaternion", "rotation_axis_angle"):
                        _keep_rotation(pb, path, own[path], _ROUNDOFF, rotation)   # Unit components: magnitude 1.
                        continue
                    bound = _ROUNDOFF * max(magnitude, max((abs(v) for v in own[path]), default=0.0))
                    _keep_roundoff(pb, path, own[path], bound)
        if frame is not None and keys is not None:
            keys.record(pb, frame)
        elif frame is not None:
            for path in ("location", ROTATION_PATH.get(pb.rotation_mode, "rotation_euler"), "scale"):
                pb.keyframe_insert(path, frame=frame, group=name)
    return pose
