# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""World-space stretch bound for a rig's armature space on each motion frame, read without evaluating the person's scene
(doc/angelo/ai_motion.rst, "Control rigs"):

* exact ``|L @ d| * unit`` when neither the rig nor any parent moves over time (``L`` = rig world matrix linear part);
* else ``sigma(frame) * |d| * unit``: product of each chain object's largest ``|scale * delta_scale|`` and parent
  inverse singular value. Callers must pass every queried time to ``of`` unless scale curves have a proven bound.

``unbounded(rig)`` names what puts the rig's world transform or pose-space solve outside what the unparented work copy
covers: object constraints, scale drivers, playing/soloed/tweak/animated NLA (muted unsoloed stashes are admitted),
deforming vertex parents, bone parents while moving, layered scale, or active bone constraints whose solve does not
commute with a moving or sheared/warping world transform (``constraint.cc:278, :774, :2457, :2862, :7370``).
``replacing`` ignores ``rig``'s outgoing Action curves."""

import re

from mathutils import Matrix

from .motion_layers import (
    nla_animated,
    nla_strip_curves as _nla_strip_curves,
    nla_suppresses_action,
    playing_curves as _curves,
    playing_layer_curves as _playing_layer_curves,
    tweak_curves as _tweak_curves,
)
from .motion_world_constraints import (
    ALWAYS_WORLD as _ALWAYS_WORLD,
    NEEDS_TARGET as _NEEDS_TARGET,
    curve_max_abs as _curve_max_abs,
    external_ref as _external_ref,
    largest as _largest,
    linear_animated_reason as _linear_animated_reason,
    neg_det as _neg_det,
    placed_outside as _placed_outside_constraint,
    sheared as _sheared,
    spectral_norm_3x3 as _spectral_norm_3x3,
    subscripts as _subscripts,
    targets as _targets,
)

_SCALE = re.compile(r'^(delta_)?scale$')
_OBJECT_TRANSFORM = re.compile(
    r'^(delta_)?(location|rotation_quaternion|rotation_euler|rotation_axis_angle|scale)$|^rotation_mode$'
)
_BLENDED = object()


def _chain(rig):
    obj, out = rig, []
    while obj is not None and obj not in out:   # A cycle can't evaluate; stop where it repeats.
        out.append(obj)
        obj = obj.parent
    return out


def _scale_channels(obj):
    """Resolve effective playing ``scale``/``delta_scale`` curves per ``(data_path, axis)`` as ``(resolved, blended)``.
    Only layer index 0 (``action_layers.cc:544``) is raw; upper layers blend unless 100% ``REPLACE``."""
    action = getattr(getattr(obj, "animation_data", None), "action", None)
    layers = list(getattr(action, "layers", ())) if action is not None else []
    bottom = layers[0] if layers else None
    resolved = {}
    for layer, layer_curves in _playing_layer_curves(obj):
        is_bottom = layer is None or (bottom is not None and layer == bottom)
        full_replace = (is_bottom or (getattr(layer, "mix_mode", "REPLACE") == "REPLACE"
                                      and float(getattr(layer, "influence", 1.0)) >= 1.0))
        for curve in layer_curves:
            if _SCALE.match(curve.data_path) and 0 <= curve.array_index < 3:
                resolved[(curve.data_path, curve.array_index)] = curve if full_replace else _BLENDED
    return resolved, any(v is _BLENDED for v in resolved.values())


def _layered_scale(obj):
    """Whether any playing ``scale`` or ``delta_scale`` axis on ``obj`` blends across Animation Layers."""
    return _scale_channels(obj)[1]


def _curve_path_parent(obj):
    parent = getattr(obj, "parent", None)
    if parent is None or getattr(parent, "type", None) != 'CURVE':
        return False
    data = getattr(parent, "data", None)
    return data is None or bool(getattr(data, "use_path", False))


def _object_moves(obj, own_action=True):
    """Whether the object's own transform can change over time: keyed/driven transform, NLA, rigid body, curve path,
    or object constraint (a bone's pose is the armature's, not the object's)."""
    if getattr(obj, "rigid_body", None) is not None or _curve_path_parent(obj):
        return True
    ad = getattr(obj, "animation_data", None)
    if ad is not None:
        if own_action and any(_OBJECT_TRANSFORM.match(c.data_path) for c in _curves(obj)):
            return True
        if getattr(ad, "use_tweak_mode", False) or getattr(ad, "action_tweak_storage", None) is not None:
            return True
        if any(_OBJECT_TRANSFORM.match(d.data_path) and not d.mute for d in getattr(ad, "drivers", ())):
            return True
        if ((getattr(ad, "use_nla", True) and any(not t.mute and len(t.strips) for t in getattr(ad, "nla_tracks", ())))
                or nla_suppresses_action(ad)):
            return True
    return len(getattr(obj, "constraints", ())) > 0


def _moves(obj):
    """Whether anything of ``obj`` or its ancestors can change over time (its own transform, or an armature's bones)."""
    for item in _chain(obj):
        if _object_moves(item):
            return True
        ad = getattr(item, "animation_data", None)
        if ad is not None and (getattr(ad, "action", None) is not None
                               or getattr(ad, "action_tweak_storage", None) is not None
                               or getattr(ad, "use_tweak_mode", False)
                               or len(getattr(ad, "drivers", ()))):
            return True
        pose = getattr(item, "pose", None)
        if pose is not None and any(len(pb.constraints) for pb in getattr(pose, "bones", ())):
            return True
    return False


def _nla_unbounded(obj, ad):
    """Effective NLA rule on ``obj``: muted unsoloed stashes (and bypassed ``use_nla=False``) are admitted; tweak mode,
    tweak storage, animated NLA, any soloed track (empty or muted too) or any strip on an unmuted track is refused."""
    if getattr(ad, "use_tweak_mode", False) or getattr(ad, "action_tweak_storage", None) is not None:
        return "NLA tweak mode on %s" % obj.name
    found = nla_animated(ad)
    if found:
        return "animated NLA on %s (%s)" % (obj.name, found)
    if not getattr(ad, "use_nla", True):
        return None
    for track in getattr(ad, "nla_tracks", ()):
        if getattr(track, "is_solo", False):
            return "soloed NLA track %s on %s" % (getattr(track, "name", ""), obj.name)
        if not getattr(track, "mute", False) and len(getattr(track, "strips", ())):
            return "NLA strips on %s" % obj.name
    return None


def unbounded(rig, bones=None, replacing=False, frames=None, scene=None):
    """What puts the rig's world transform or pose-space solve outside what ``of`` and the work copy cover, or None."""
    chain = _chain(rig)
    own_action = not replacing
    moving = any(_object_moves(obj, own_action=not (replacing and obj is rig)) for obj in chain)
    sheared = _sheared(rig.matrix_world)
    for obj in chain:
        if getattr(obj, "rigid_body", None) is not None:
            return "%s's rigid body physics" % obj.name
        if len(obj.constraints):
            return "%s's %s constraint" % (obj.name, obj.constraints[0].name)
        ad = obj.animation_data
        if ad is not None:
            if any(_SCALE.match(d.data_path) for d in ad.drivers):
                return "a driver on %s's scale" % obj.name
            nla = _nla_unbounded(obj, ad)
            if nla is not None:
                return nla
            if not (replacing and obj is rig) and _layered_scale(obj):
                return "layered animation on %s's scale" % obj.name
        if obj is rig:
            data_ad = getattr(getattr(obj, "data", None), "animation_data", None)
            if data_ad is not None:
                nla = _nla_unbounded(obj, data_ad)
                if nla is not None:
                    return nla
        parent = obj.parent
        if _curve_path_parent(obj):
            return "%s's curve path parent on %s" % (obj.name, parent.name)
        if parent is not None and obj.parent_type in ('VERTEX', 'VERTEX_3') and _deforms(parent):
            return "%s's vertex parent on %s, which moves or deforms as it plays" % (obj.name, parent.name)
        if parent is not None and obj.parent_type not in ('OBJECT', 'VERTEX', 'VERTEX_3') and (moving or
                                                                                                _moves(parent)):
            return "%s's %s parent on %s" % (obj.name, obj.parent_type.lower(), parent.name)
    animated, linear_cache = None, []

    def _linear_reason():
        if not linear_cache:
            linear_cache.append(_linear_animated_reason(chain, rig, replacing, _curves))
        return linear_cache[0]

    for pb in getattr(rig.pose, "bones", ()):
        if bones is not None and pb.name not in bones:
            continue
        for c in pb.constraints:
            if not moving and not sheared and not _external_ref(c, rig):
                continue
            if animated is None:
                animated = _constraint_keys(rig, own_action=own_action, effective_nla=True)
            off = not c.enabled and not _keyed(c, rig, ("enabled", "mute"), own_action=own_action,
                                               effective_nla=True, animated=animated)
            if off or not _acts(c, rig, own_action=own_action, effective_nla=True, animated=animated):
                continue
            keyed = lambda con, names=None: _keyed(con, rig, names, own_action=own_action,  # noqa: E731
                                                   effective_nla=True, animated=animated)
            why = _placed_outside_constraint(
                c, rig, moving, sheared, _linear_reason, _moves, keyed,
                neg_det=lambda: _neg_det(rig.matrix_world), deforms_fn=_deforms,
            )
            if why:
                return "%s's %s %s" % (pb.name, c.name, why)
    return None


def _ckey(c):
    """Hashable constraint key: RNA struct in Blender (RNA equality/hash), or ``id(c)`` for stand-in objects."""
    return c if getattr(c, "bl_rna", None) is not None else id(c)


def _constraint_keys(rig, own_action=True, effective_nla=False):
    """``{constraint_key: [prop_suffix, ...]}`` animated by ``rig``'s playing Action, drivers, or NLA (lazy O(1))."""
    ad = rig.animation_data
    if ad is None:
        return {}
    out = {}
    for path in _animated_paths(rig, ad, own_action=own_action, effective_nla=effective_nla):
        for end, segment in _subscripts(path):
            if segment != "constraints":
                continue
            try:
                hit = rig.path_resolve(path[:end + 1])
            except ValueError:
                continue
            if not hit:
                continue
            props = out.setdefault(_ckey(hit), [])
            setting = path[end + 1:].strip(".")
            if setting not in props:
                props.append(setting)
    return out


def _keyed(c, rig, names=None, skip=(), own_action=True, effective_nla=False, animated=None):
    """First animated setting ``"<name> <prop>"`` of ``c`` (filtered by ``names``/``skip``), or None."""
    entries = (_constraint_keys(rig, own_action=own_action, effective_nla=effective_nla)
               if animated is None else animated)
    for setting in entries.get(_ckey(c), ()):
        if (names is None or setting in names) and setting not in skip:
            return "%s %s" % (c.name, setting)
    return None


def takes_over(rig):   # The first animated constraint setting found, as "<owner>: <path>", or None.
    """Whether a constraint on the rig can take its bones over somewhere the probe didn't look (the probe plays the
    gap's first frame). Angelo IK's own constraints write only influence; any other animated setting counts."""
    from .ik_controls import own_constraints
    try:
        angelo = list(own_constraints(rig, tips=False))   # As installed (r13/r14 MUST 1); by RNA equality.
    except TypeError:
        angelo = list(own_constraints(rig))
    owners = [(rig.name, getattr(rig, "constraints", ()))] + [(pb.name, pb.constraints) for pb in rig.pose.bones]
    animated = None
    for owner, constraints in owners:   # Armature object's own too (keyed Child Of: hardening r1 MUST 4).
        for c in constraints:
            if animated is None:
                animated = _constraint_keys(rig, effective_nla=True)
            found = _keyed(c, rig, skip=("influence",) if any(c == own for own in angelo) else (), animated=animated)
            if found:
                return "%s: %s" % (owner, found)
    return None


def _playing_nla_tracks(ad):
    """Tracks that can play under effective NLA: all when tweak/animated, soloed when any solo, else unmuted."""
    if not getattr(ad, "use_nla", True):
        return ()
    tracks = getattr(ad, "nla_tracks", ())
    if getattr(ad, "use_tweak_mode", False) or nla_animated(ad):
        return tuple(tracks)
    if any(getattr(t, "is_solo", False) for t in tracks):
        return tuple(t for t in tracks if getattr(t, "is_solo", False))
    return tuple(t for t in tracks if not getattr(t, "mute", False))


def _animated_paths(rig, ad, own_action=True, effective_nla=False):
    """Paths set by ``rig``'s playing/tweak action (when ``own_action``), drivers, and NLA strips (layered or legacy)."""
    paths = [f.data_path for f in (list(_curves(rig)) + _tweak_curves(ad) if own_action else [])
             + list(getattr(ad, "drivers", ()))]
    tracks = _playing_nla_tracks(ad) if effective_nla else (
        getattr(ad, "nla_tracks", ()) if getattr(ad, "use_nla", True) else ())
    paths += [c.data_path for c in _nla_strip_curves(tracks)]
    return paths


def _acts(c, rig, own_action=True, effective_nla=False, animated=None):
    """Whether a bone constraint can change the pose at all: zero influence, inert Limit Location/Scale, or an unlinked
    target-only constraint does nothing."""
    is_keyed = _keyed(c, rig, own_action=own_action, effective_nla=effective_nla, animated=animated)
    if c.influence == 0.0 and not is_keyed:
        return False
    if c.type in ('LIMIT_LOCATION', 'LIMIT_SCALE'):
        return bool(is_keyed) or any(getattr(c, "use_%s_%s" % (end, axis)) for end in ("min", "max") for axis in "xyz")
    if c.type in _NEEDS_TARGET and getattr(c, "target", None) is None:
        return False
    return True   # Limit Rotation acts with no axis on too: it removes shear from the bone's matrix (r7 MUST 3).


_TIME_MODIFIERS = frozenset({'CLOTH', 'SOFT_BODY', 'FLUID', 'DYNAMIC_PAINT', 'OCEAN', 'WAVE', 'EXPLODE',
                             'PARTICLE_SYSTEM', 'MESH_CACHE', 'MESH_SEQUENCE_CACHE', 'COLLISION', 'NODES'})


def plan_bones(rig, plan, replacing=False):
    """The bones a control rig's motion depends on: its body bones, its controls, and every ancestor of them.
    ``replacing``: ignore constraints animated only by ``rig``'s outgoing Action."""
    if plan is None:
        return None
    names = list(set(plan.roles.values()) | set(getattr(plan, "order", ())) | set(plan.handles.values()))
    animated = None
    out = set()
    while names:   # Each bone's ancestors, and the rig's bones its constraints read (a Copy Transforms helper: r6 M6).
        bone = rig.data.bones.get(names.pop())
        while bone is not None and bone.name not in out:
            out.add(bone.name)
            pb = rig.pose.bones.get(bone.name)
            for c in (pb.constraints if pb is not None else ()):
                if not c.enabled:
                    if animated is None:
                        animated = _constraint_keys(rig, own_action=not replacing, effective_nla=True)
                    if not _keyed(c, rig, ("enabled", "mute"), own_action=not replacing,
                                  effective_nla=True, animated=animated):
                        continue   # Muted for good: Blender doesn't evaluate it, nothing it reads counts (r7, r8 M4).
                for target in _targets(c):
                    if target[0] is rig and target[1] and target[1] not in out:
                        names.append(target[1])
            bone = bone.parent
    return out


def _deforms(mesh):
    """Whether a vertex/geometry target's mesh or any ancestor can move or deform over time."""
    if any(_moves(obj) for obj in _chain(mesh)):
        return True
    data = getattr(mesh, "data", None)
    keys = getattr(data, "shape_keys", None) if data is not None else None
    if any(_animated(i) for i in (data, keys) if i is not None):   # NLA strips too (r6 MUST 6).
        return True
    for modifier in getattr(mesh, "modifiers", ()):
        if modifier.type in _TIME_MODIFIERS:
            return True
        armature = getattr(modifier, "object", None) if modifier.type == 'ARMATURE' else None
        if armature is not None and any(_moves(obj) for obj in _chain(armature)):
            return True
    return False


def _animated(block):
    """Whether a datablock's own animation can change it: an action, tweak storage, driver, or playing NLA strip."""
    ad = getattr(block, "animation_data", None)
    return ad is not None and (getattr(ad, "action", None) is not None
                               or getattr(ad, "action_tweak_storage", None) is not None
                               or getattr(ad, "use_tweak_mode", False)
                               or len(getattr(ad, "drivers", ())) > 0
                               or (getattr(ad, "use_nla", True)
                                   and any(not t.mute and len(t.strips) for t in getattr(ad, "nla_tracks", ()))))


class World:
    """``metres(d, frame)``: how long the armature-space vector ``d`` is in the world at ``frame`` (scene unit
    scale included); exact (``linear``) or a bound (``stretch``). Callers querying unlisted times are admitted only
    within ``[min(frames), max(frames)]`` when ``proven`` (Bezier/Linear/Constant curves without modifiers/samples)."""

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
    refused (ValueError) when ``unbounded``."""
    if isinstance(scene, (int, float)):
        unit, remap = float(scene), 1.0
    else:
        unit = scene.unit_settings.scale_length or 1.0
        render = scene.render
        remap = render.frame_map_old / render.frame_map_new if render.frame_map_new else 1.0
    why = unbounded(rig, bones, replacing=replacing, frames=frames,
                    scene=None if isinstance(scene, (int, float)) else scene)
    if why is not None:   # Changed since the job's rig stage refused such a rig (job_motion.refuse_scaling).
        raise ValueError("the character's size can now change while it plays (%s)" % why)
    chain = _chain(rig)
    if not any(_object_moves(obj, own_action=not (replacing and obj is rig)) for obj in chain):
        return World(unit, linear=rig.matrix_world.to_3x3())   # Nothing turns or scales over time: exact.
    factors = []   # Per object: its parent inverse's stretch, its keyed scale curves by axis, its scale and delta.
    for obj in chain:
        keyed = {}
        if not (replacing and obj is rig):   # A replaced action's curves no longer play on the rig.
            for (path, axis), curve in _scale_channels(obj)[0].items():
                keyed.setdefault(axis, {})[path] = curve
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
                ds_max, ds_ok = (_curve_max_abs(curves["delta_scale"], lo, hi)
                                 if "delta_scale" in curves else (abs(delta[i]), True))
                proven = proven and s_ok and ds_ok
                most_axis = max(most_axis, s_max * ds_max)
            bound *= most_axis * inverse
        interval_most = bound
    return World(unit, stretch=stretch, most=interval_most, proven=proven, span=span)


def static(matrix, unit):
    """A rig that stands still: its world matrix's linear part, exactly."""
    return World(unit, linear=Matrix(matrix).to_3x3())
