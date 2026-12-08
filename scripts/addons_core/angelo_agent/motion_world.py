# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""World-space stretch bound for a rig's armature space on each motion frame, read without evaluating the person's scene
(doc/angelo/ai_motion.rst, "Control rigs"):

* exact ``|L @ d| * unit`` when neither the rig nor any parent moves as an object;
* else ``sigma(frame) * |d| * unit``: product of each chain object's largest ``|scale * delta_scale|`` and parent
  inverse singular value. Callers must pass every queried time to ``of`` unless scale curves have a proven bound.

``unbounded(rig)`` names transforms outside that: constraints on the rig/parents, scale drivers, playing/soloed/tweak/
animated NLA (muted unsoloed stashes are admitted), deforming vertex parents, bone parents while moving, and active
world/custom-space bone limits on chain bones while moving. ``replacing`` ignores the rig's outgoing action curves."""

import re

from mathutils import Matrix

_SCALE = re.compile(r'^(delta_)?scale$')
_OBJECT_TRANSFORM = re.compile(r'^(delta_)?(location|rotation_quaternion|rotation_euler|rotation_axis_angle|scale)$')


def _chain(rig):
    obj, out = rig, []
    while obj is not None and obj not in out:   # A cycle can't evaluate; stop where it repeats.
        out.append(obj)
        obj = obj.parent
    return out


def _curves(obj):
    """What the object's action plays: every playing layer's evaluated curves (never the active layer alone, which may
    be an empty one above the layer that plays: r4 MUST 1, anim-layers)."""
    from .motion_layers import playing_curves
    return playing_curves(obj)


def _object_moves(obj, own_action=True):
    """Whether the object's own transform can change over time: a keyed transform channel (``own_action``: of its
    action), a driven one, NLA strips, a constraint (a bone's pose is the armature's, not the object's)."""
    ad = obj.animation_data
    if ad is not None:
        if own_action and any(_OBJECT_TRANSFORM.match(c.data_path) for c in _curves(obj)):
            return True
        if any(_OBJECT_TRANSFORM.match(d.data_path) and not d.mute for d in ad.drivers):
            return True
        if any(not t.mute and len(t.strips) for t in ad.nla_tracks):
            return True
    return len(obj.constraints) > 0


def _moves(obj):
    """Whether anything of ``obj`` can change over time (its own transform, or an armature's bones)."""
    if _object_moves(obj):
        return True
    ad = obj.animation_data
    if ad is not None and (ad.action is not None or len(ad.drivers)):
        return True
    pose = getattr(obj, "pose", None)
    return pose is not None and any(len(pb.constraints) for pb in pose.bones)


def nla_animated(ad):
    """What makes a muted track's state or strips reach the bones as the rig plays (hardening r6 MUST 2, 3), or None:
    an animation setting (``animation_data``, the armature's ``data.animation_data`` included: a track's mute or solo,
    a strip's influence or time, the NLA switch) keyed by the owner's active action or driven, or a driver whose
    variable reads animation data or an action (a muted strip's scale, say). Either can change what plays while the
    track itself stays muted."""
    paths = [d.data_path for d in ad.drivers]
    action, slot = ad.action, ad.action_slot
    if action is not None and slot is not None:
        for layer in action.layers:
            for strip in layer.strips:
                bag = strip.channelbag(slot)
                paths += [c.data_path for c in (bag.fcurves if bag is not None else ())]
    for path in paths:   # Anywhere in the path: the object's action can key "data.animation_data..." too.
        if "animation_data" in path:
            return path
    for driver in ad.drivers:
        for variable in driver.driver.variables:
            for target in variable.targets:
                if (variable.type == 'SINGLE_PROP' and "animation_data" in (target.data_path or "")) or (
                        getattr(target, "id_type", None) == 'ACTION'):
                    return "%s (%s)" % (driver.data_path, variable.name)
    return None


def _nla_unbounded(obj, ad):
    """A's effective NLA rule on ``obj``: muted, unsoloed stashes play nothing and are admitted; tweak mode, animated
    NLA, any soloed track (empty or muted too) or any strip on an unmuted track is refused."""
    if ad.use_tweak_mode:
        return "NLA tweak mode on %s" % obj.name
    found = nla_animated(ad)
    if found:
        return "animated NLA on %s (%s)" % (obj.name, found)
    for track in ad.nla_tracks:
        if track.is_solo:
            return "soloed NLA track %s on %s" % (track.name, obj.name)
        if not track.mute and len(track.strips):
            return "NLA strips on %s" % obj.name
    return None


def unbounded(rig, bones=None):
    """What puts the rig's world transform outside what ``of`` covers (see the module), or None. ``bones``: the bones
    the motion's chain depends on (its body bones, its controls and every ancestor of them); a bone constraint counts
    only on one of those (all, when None)."""
    chain = _chain(rig)
    moving = any(_object_moves(obj) for obj in chain)
    from .motion_layers import blended
    for obj in chain:
        if len(obj.constraints):
            return "%s's %s constraint" % (obj.name, obj.constraints[0].name)
        layered = sorted(path for path, _ in blended(obj) if _OBJECT_TRANSFORM.match(path))
        if layered:   # Any playing layer above index 0 blends over below/defaults (action_layers.cc:544).
            return "%s's %s keyed on a playing animation layer above the bottom layer" % (obj.name, layered[0])
        ad = obj.animation_data
        if ad is not None:
            if any(_SCALE.match(d.data_path) for d in ad.drivers):
                return "a driver on %s's scale" % obj.name
            nla = _nla_unbounded(obj, ad)
            if nla is not None:
                return nla
        parent = obj.parent
        if parent is not None and obj.parent_type in ('VERTEX', 'VERTEX_3') and _deforms(parent):
            return "%s's vertex parent on %s, which deforms as it plays" % (obj.name, parent.name)
        if parent is not None and obj.parent_type not in ('OBJECT', 'VERTEX', 'VERTEX_3') and (moving or
                                                                                                _moves(parent)):
            return "%s's %s parent on %s" % (obj.name, obj.parent_type.lower(), parent.name)
    for pb in getattr(rig.pose, "bones", ()):
        if bones is not None and pb.name not in bones:
            continue
        for c in pb.constraints:
            off = not c.enabled and not _keyed(c, rig, ("enabled", "mute"), effective_nla=True)
            if c.type not in _WORLD_BOUND or off or not _acts(c, rig, effective_nla=True):
                continue
            why = _placed_outside(c, rig, moving)
            if why:
                return "%s's %s in %s" % (pb.name, c.name, why)
    return None


def _placed_outside(c, rig, moving):
    """Where a bone constraint's space lies outside the rig and moves, so the standing work copy would play it
    otherwise (2.2.0 ai-motion v6 review r5 MUST 9, as the coordinator scoped it), else None. World space moves with
    the rig's own motion; a custom space with the rig's motion if it is another object's, or with that object's
    (one inside the rig itself, as Rigify's IK leg limit's, moves with the rig: never refused); a target outside the
    rig with its own motion."""
    space_object = getattr(c, "space_object", None)
    target = getattr(c, "target", None)
    outside = target is not None and target is not rig   # A target space matters only for a target (one of the
    spaces = [getattr(c, "owner_space", "")]              # rig's own bones moves with the rig).
    if outside:
        spaces.append(getattr(c, "target_space", ""))
    for space in spaces:
        if space == 'WORLD' and (moving or outside and _moves(target)):
            return "world space while it moves"
        if space == 'CUSTOM' and space_object is not None and space_object is not rig and (moving or
                                                                                          _moves(space_object)):
            return "the space of %s, which moves" % space_object.name
    return None


def _keyed(c, rig, names=None, skip=(), effective_nla=False):
    """Whether ``rig``'s animation sets ``c``'s settings (``names``: only those). With ``effective_nla=True``,
    dormant muted unsoloed NLA stashes are skipped (while Solo/tweak/animated-NLA remain covered)."""
    ad = rig.animation_data
    if ad is None:
        return False
    for path in _animated_paths(rig, ad, effective_nla=effective_nla):
        for end, segment in _subscripts(path):
            if segment != "constraints":
                continue
            try:
                hit = rig.path_resolve(path[:end + 1]) == c
            except ValueError:
                hit = False
            setting = path[end + 1:].strip(".")
            if hit and (names is None or setting in names) and setting not in skip:
                return "%s %s" % (c.name, setting)   # Truthy: what is animated, for the refusal's words.
    return None


def takes_over(rig):   # The first animated constraint setting found, as "<owner>: <path>", or None.
    """Whether a constraint on the rig can take its bones over somewhere the probe didn't look (the probe plays the
    gap's first frame): its influence, enable or mute (an Armature constraint's target weights too) is keyed, driven or
    played by the NLA (r11/r12 MUST 1). Angelo IK's own constraints on its installed limbs are the FK rig's (its
    effectors carry their keys); its mechanism tip's IK isn't, since nothing of Angelo's animates it (r14 MUST 1)."""
    from .ik_controls import own_constraints
    angelo = list(own_constraints(rig, tips=False))   # As installed (r13/r14 MUST 1); by RNA equality, not address.
    owners = [(rig.name, rig.constraints)] + [(pb.name, pb.constraints) for pb in rig.pose.bones]
    for owner, constraints in owners:   # The armature object's own too (a keyed Child Of: hardening r1 MUST 4).
        for c in constraints:
            # Angelo IK's switch writes only the influence: its other settings count (ai-motion r1a MUST 2). Any other
            # constraint takes over through any animated setting: an influence, an Armature constraint's target
            # weights (r12 MUST 1), an IK's pole angle or chain (r1a MUST 1).
            found = _keyed(c, rig, skip=("influence",) if any(c == own for own in angelo) else ())
            if found:
                return "%s: %s" % (owner, found)
    return None


def _playing_nla_tracks(ad):
    """Tracks that can play under A's effective NLA rule: all when tweak/animated, soloed when any solo, else unmuted."""
    if not ad.use_nla:
        return ()
    if ad.use_tweak_mode or nla_animated(ad):
        return tuple(ad.nla_tracks)
    if any(t.is_solo for t in ad.nla_tracks):
        return tuple(t for t in ad.nla_tracks if t.is_solo)
    return tuple(t for t in ad.nla_tracks if not t.mute)


def _animated_paths(rig, ad, effective_nla=False):
    """Paths set by ``rig``'s action, drivers, and NLA strips (bound slot only; effective tracks only when
    ``effective_nla``, else every track for conservative FK takeover scans)."""
    paths = [f.data_path for f in list(_curves(rig)) + list(ad.drivers)]
    tracks = _playing_nla_tracks(ad) if effective_nla else (ad.nla_tracks if ad.use_nla else ())
    for strip in (s for t in tracks for s in _strips(t.strips)):
        action, slot = strip.action, getattr(strip, "action_slot", None)
        if action is None or slot is None:
            continue
        for layer in action.layers:
            for keyed in layer.strips:
                bag = keyed.channelbag(slot)
                paths += [c.data_path for c in (bag.fcurves if bag is not None else ())]
    return paths


def _strips(strips):
    """NLA strips and, however deep, a meta strip's children."""
    for strip in strips:
        yield strip
        yield from _strips(getattr(strip, "strips", ()))


def _subscripts(path):
    """(index of its closing ``]``, the name it subscripts) for each top-level ``[...]`` of an RNA path."""
    out, i, start = [], 0, 0
    while i < len(path):
        if path[i] == "[":
            end = _subscript_end(path, i + 1)
            if end < 0:
                break
            out.append((end, path[start:i].rstrip(".").rsplit(".", 1)[-1]))
            i = start = end + 1
            continue
        if path[i] == "." and not path.startswith("[", i + 1):   # ``constraints.[0]`` names the same member.
            start = i + 1
        i += 1
    return out


def _subscript_end(path, start):
    """The index of the ``]`` closing the RNA subscript that starts at ``start`` (a quoted name, its ``\\"`` and
    ``\\\\`` escapes skipped, or a number), or -1."""
    i = start
    if i < len(path) and path[i] == '"':
        i += 1
        while i < len(path) and path[i] != '"':
            i += 2 if path[i] == "\\" else 1
        i += 1
    while i < len(path) and path[i] != "]":
        i += 1
    return i if i < len(path) else -1


def _acts(c, rig, effective_nla=False):
    """Whether a bone constraint can change the pose at all: zero influence or inert Limit Location/Scale does nothing."""
    animated = _keyed(c, rig, effective_nla=effective_nla)
    if c.influence == 0.0 and not animated:
        return False
    if c.type in ('LIMIT_LOCATION', 'LIMIT_SCALE'):
        return animated or any(getattr(c, "use_%s_%s" % (end, axis)) for end in ("min", "max") for axis in "xyz")
    return True   # Limit Rotation acts with no axis on too: it removes shear from the bone's matrix (r7 MUST 3).


# Constraints whose result depends on where the bone is in the world when they work in world or custom space.
_WORLD_BOUND = frozenset({'LIMIT_LOCATION', 'LIMIT_ROTATION', 'LIMIT_SCALE', 'LIMIT_DISTANCE', 'TRANSFORM', 'FLOOR'})
# Modifiers whose result can change from frame to frame by themselves (a simulation, a wave).
_TIME_MODIFIERS = frozenset({'CLOTH', 'SOFT_BODY', 'FLUID', 'DYNAMIC_PAINT', 'OCEAN', 'WAVE', 'EXPLODE',
                             'PARTICLE_SYSTEM', 'MESH_CACHE', 'MESH_SEQUENCE_CACHE', 'COLLISION', 'NODES'})


def plan_bones(rig, plan):
    """The bones a control rig's motion depends on: its body bones, its controls, and every ancestor of them."""
    if plan is None:
        return None
    names = list(set(plan.roles.values()) | set(getattr(plan, "order", ())) | set(plan.handles.values()))
    out = set()
    while names:   # Each bone's ancestors, and the rig's bones its constraints read (a Copy Transforms helper: r6 M6).
        bone = rig.data.bones.get(names.pop())
        while bone is not None and bone.name not in out:
            out.add(bone.name)
            pb = rig.pose.bones.get(bone.name)
            for c in (pb.constraints if pb is not None else ()):
                if not c.enabled and not _keyed(c, rig, ("enabled", "mute"), effective_nla=True):
                    continue   # Muted for good: Blender doesn't evaluate it, nothing it reads counts (r7, r8 MUST 4).
                for target in _targets(c):
                    if target[0] is rig and target[1] and target[1] not in out:
                        names.append(target[1])
            bone = bone.parent
    return out


def _targets(c):
    """(object, bone name) pairs a constraint reads: its target (or each of an Armature constraint's targets), its
    pole target, and the object and bone of a custom space (r7 MUST 4)."""
    out = [(t.target, t.subtarget) for t in c.targets] if c.type == 'ARMATURE' else \
        [(getattr(c, "target", None), getattr(c, "subtarget", ""))]
    for obj, bone in (("pole_target", "pole_subtarget"), ("space_object", "space_subtarget")):
        if getattr(c, obj, None) is not None and (obj != "space_object" or 'CUSTOM' in (
                getattr(c, "owner_space", ""), getattr(c, "target_space", ""))):
            out.append((getattr(c, obj), getattr(c, bone, "")))
    return out


def _deforms(mesh):
    """Whether a vertex parent's mesh can move or change shape over time: it moves as an object, its shape keys are
    animated, a modifier is keyed or driven or changes by itself, or an Armature modifier follows a moving rig."""
    if _moves(mesh):
        return True
    keys = getattr(mesh.data, "shape_keys", None)
    if any(_animated(i) for i in (mesh.data, keys) if i is not None):   # NLA strips too (r6 MUST 6).
        return True
    for modifier in mesh.modifiers:
        if modifier.type in _TIME_MODIFIERS:
            return True
        armature = getattr(modifier, "object", None) if modifier.type == 'ARMATURE' else None
        if armature is not None and _moves(armature):
            return True
    return False


def _animated(block):
    """Whether a datablock's own animation can change it: an action, a driver, or an NLA strip that plays."""
    ad = block.animation_data
    return ad is not None and (ad.action is not None or len(ad.drivers) > 0 or ad.use_nla and   # NLA on (r7 M4).
                               any(not t.mute and len(t.strips) for t in ad.nla_tracks))


def _largest(matrix):
    """The largest singular value of a 3x3 matrix: the most it stretches any direction."""
    import numpy as np
    return float(np.linalg.norm(np.array([list(row) for row in matrix]), 2))


def _curve_max_abs(curve, lo, hi):
    """(upper bound on ``|curve.evaluate(t)|`` for ``t in [lo, hi]``, proven): exact convex-hull bound (``proven=True``)
    for Bezier/Linear/Constant curves without active modifiers or baked samples; ``proven=False`` otherwise (callers
    must supply every queried time to ``of``)."""
    import numpy as np
    most = max(abs(curve.evaluate(lo)), abs(curve.evaluate(hi)))
    if any(not m.mute for m in curve.modifiers) or len(curve.sampled_points):
        return most, False
    points = curve.keyframe_points
    count = len(points)
    if not count:
        return most, True
    times = np.empty(2 * count)
    points.foreach_get("co", times)
    times = times[0::2]
    order = np.argsort(times, kind="stable") if np.any(np.diff(times) < 0) else None
    if order is not None:
        times = times[order]

    def pt(i):
        return points[int(order[i]) if order is not None else i]
    start = max(int(np.searchsorted(times, lo, side="right")) - 1, 0)
    stop = min(int(np.searchsorted(times, hi, side="left")), count - 1)
    for i in range(start, stop + 1):
        if lo <= times[i] <= hi:
            most = max(most, abs(pt(i).co.y))
    for i in range(start, stop):
        a, b = pt(i), pt(i + 1)
        if b.co.x <= lo or a.co.x >= hi:
            continue
        if a.interpolation == 'BEZIER':
            most = max(most, abs(a.co.y), abs(a.handle_right.y), abs(b.handle_left.y), abs(b.co.y))
        elif a.interpolation in ('CONSTANT', 'LINEAR'):
            most = max(most, abs(a.co.y), abs(b.co.y))
        else:
            return most, False
    return most, True


class World:
    """``metres(d, frame)``: how long the armature-space vector ``d`` is in the world at ``frame`` (scene unit
    scale included); exact (``linear``) or a bound (``stretch``). Callers querying unlisted times are admitted only
    within the covered ``[min(frames), max(frames)]`` span and when ``proven`` (Bezier/Linear/Constant curves without
    modifiers/samples); otherwise supply all queried times."""

    def __init__(self, unit, linear=None, stretch=None, most=None, proven=True, span=None):
        self.unit, self.linear, self._proven = unit, linear, proven
        self._stretch = {round(float(f), 6): v for f, v in (stretch or {}).items()}
        computed = max(self._stretch.values(), default=1.0)
        self._most = max(computed, float(most)) if most is not None else computed
        self._exact = _largest(linear) if linear is not None else None
        if span is not None:
            lo, hi = round(float(span[0]), 6), round(float(span[1]), 6)
            self._span = (min(lo, hi), max(lo, hi))
        else:
            self._span = (min(self._stretch), max(self._stretch)) if self._stretch else None

    def stretch(self, frame):
        """The most a direction stretches at ``frame`` (1 for an unscaled rig)."""
        if self._exact is not None:
            return self._exact
        key = round(float(frame), 6)
        if key in self._stretch:
            return self._stretch[key]
        if not self._proven or self._span is None or not (self._span[0] <= key <= self._span[1]):
            raise ValueError("time %s is outside the interval covered by motion_world.of (%s) or has no proven bound"
                             % (frame, self._span))
        return self._most

    def metres(self, d, frame):
        if self.linear is not None:
            return (self.linear @ d).length * self.unit
        return self.stretch(frame) * d.length * self.unit

    def _key(self):
        linear = tuple(round(v, 6) for row in self.linear for v in row) if self.linear is not None else None
        return (round(self.unit, 6), linear, round(self._most, 6), self._proven, self._span,
                tuple(sorted((round(float(f), 6), round(v, 6)) for f, v in self._stretch.items())))

    def __eq__(self, other):
        return isinstance(other, World) and self._key() == other._key()

    def __hash__(self):
        return hash(self._key())


def of(rig, frames, scene, replacing=False, bones=None):
    """The rig's ``World`` over ``frames`` in ``scene`` (unit scale and Time Remapping, or numeric unit scale);
    refused (ValueError) when ``unbounded``. Callers must supply every time they will query unless the queried time
    lies within the covered ``[min(frames), max(frames)]`` interval and the curve form has a proven interval bound."""
    if isinstance(scene, (int, float)):
        unit, remap = float(scene), 1.0
    else:
        unit = scene.unit_settings.scale_length or 1.0
        render = scene.render
        remap = render.frame_map_old / render.frame_map_new if render.frame_map_new else 1.0
    why = unbounded(rig, bones)
    if why is not None:   # Changed since the job's rig stage refused such a rig (job_motion.refuse_scaling).
        raise ValueError("the character's size can now change while it plays (%s)" % why)
    chain = _chain(rig)
    if not any(_object_moves(obj, own_action=not (replacing and obj is rig)) for obj in chain):
        return World(unit, linear=rig.matrix_world.to_3x3())   # Nothing turns or scales over time: exact.
    factors = []   # Per object: its parent inverse's stretch, its keyed scale curves by axis, its scale and delta.
    for obj in chain:
        keyed = {}
        if not (replacing and obj is rig):   # A replaced action's curves no longer play on the rig.
            for curve in _curves(obj):
                if _SCALE.match(curve.data_path):
                    keyed.setdefault(curve.array_index, {})[curve.data_path] = curve
        inverse = _largest(obj.matrix_parent_inverse.to_3x3()) if obj.parent is not None else 1.0
        factors.append((inverse, keyed, tuple(obj.scale), tuple(obj.delta_scale)))
    stretch = {}
    for frame in frames:
        total = 1.0
        for inverse, keyed, scale, delta in factors:
            most = 0.0
            for i in range(3):
                curves = keyed.get(i, {})
                at = frame * remap   # The animation time this frame plays.
                s = curves["scale"].evaluate(at) if "scale" in curves else scale[i]
                ds = curves["delta_scale"].evaluate(at) if "delta_scale" in curves else delta[i]
                most = max(most, abs(s * ds))
            total *= most * inverse
        stretch[round(float(frame), 6)] = total
    interval_most, proven, span = None, True, ((min(frames), max(frames)) if frames else None)
    if frames:
        lo, hi = min(frames) * remap, max(frames) * remap
        if hi < lo:
            lo, hi = hi, lo
        bound = 1.0
        for inverse, keyed, scale, delta in factors:
            most_axis = 0.0
            for i in range(3):
                curves = keyed.get(i, {})
                s_max, s_ok = _curve_max_abs(curves["scale"], lo, hi) if "scale" in curves else (abs(scale[i]), True)
                ds_max, ds_ok = _curve_max_abs(curves["delta_scale"], lo, hi) if "delta_scale" in curves else (
                    abs(delta[i]), True)
                proven = proven and s_ok and ds_ok
                most_axis = max(most_axis, s_max * ds_max)
            bound *= most_axis * inverse
        interval_most = bound
    return World(unit, stretch=stretch, most=interval_most, proven=proven, span=span)


def static(matrix, unit):
    """A rig that stands still: its world matrix's linear part, exactly."""
    return World(unit, linear=Matrix(matrix).to_3x3())
