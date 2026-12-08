# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The raw values of every property some actions key, read before an operation plays those actions on an object
(sampling writes what they key back to it) and written back after it, as they were.

Each keyed property is read whole from its owner, never one element through ``path_resolve``: an RNA array as all
its elements, an enum as its identifier (a constraint's mix mode, a rotation mode), a custom property from the ID
property itself (a double stays a double; an array keeps its length and type, restored element by element in place).
A keyed ``rotation_mode`` brings its owner's rotation channels with it, since its setter converts them; enums are
written first and every other value after, so the last write to each channel is the raw value it had, and a value
already in place is not written again (a setter can convert even an unchanged value).

An operation that also writes properties no curve keys yet passes them as ``extra`` (Extract Root Motion: every
transform its writer may key). One that rewrites keys (``restore_after_rewrite``) lets Blender's own evaluation decide
what playback shows: a property whose evaluated value changed shows the new keys, every other one the pose as it was
left, so solo, extrapolation, influence, muted groups and quaternions blended whole are Blender's rules, not a copy.
"""

import re

from .rna_fields import property_declarations

_CUSTOM = re.compile(r'^(.*)\[(["\'])((?:(?!\2)[^\\]|\\.)*)\2\]$')
_ROTATIONS = ("rotation_euler", "rotation_quaternion", "rotation_axis_angle")


def _owner(obj, path):
    """(holder, name, custom): the struct ``path`` ends on and its last name; custom for an ID property key."""
    match = _CUSTOM.match(path)
    if match:
        holder = obj.path_resolve(match.group(1)) if match.group(1) else obj
        return holder, re.sub(r"\\(.)", r"\1", match.group(3)), True
    head, _, name = path.rpartition(".")
    return (obj.path_resolve(head) if head else obj), name, False


def _read(holder, name, custom):
    if custom:
        value = holder[name]
        return value.to_list() if hasattr(value, "to_list") else value
    prop = property_declarations(holder.bl_rna)[name]
    value = getattr(holder, name)
    if prop.type == "ENUM":
        return set(value) if prop.is_enum_flag else value
    return tuple(value) if getattr(prop, "is_array", False) else value


def all_actions(obj):
    """Every Action ``obj`` can play: its active one and each NLA strip's, the children of a meta strip included (an
    evaluation plays a meta strip's children, so what they key is written too)."""
    ad = getattr(obj, "animation_data", None)
    if ad is None:
        return []
    out = [ad.action] if ad.action is not None else []

    def walk(strips):
        for strip in strips:
            if strip.action is not None and strip.action not in out:
                out.append(strip.action)
            walk(getattr(strip, "strips", ()))   # A meta strip's children.

    for track in ad.nla_tracks:
        walk(track.strips)
    return out


def unique(actions):
    """``actions`` in order, each once (an Action two sources name is scanned once)."""
    out = []
    for action in actions:
        if action is not None and action not in out:
            out.append(action)
    return out


def take(obj, actions, extra=()):
    """[(path, name, custom, enum, value)] for every property ``actions`` key (every layer, strip and slot), and every
    property path in ``extra``, that resolves on ``obj``, each once."""
    seen, out = set(), []

    def add(path):
        try:
            holder, name, custom = _owner(obj, path)
            key = (path if custom else path.rpartition(".")[0], name, custom)
            if key in seen:
                return
            value = _read(holder, name, custom)
        except (ValueError, AttributeError, TypeError, KeyError):
            return
        seen.add(key)
        enum = not custom and property_declarations(holder.bl_rna)[name].type == "ENUM"
        out.append((path, name, custom, enum, value))
        if name == "rotation_mode" and not custom:   # Its setter converts these: they are restored after it.
            head = path.rpartition(".")[0]
            for rotation in _ROTATIONS:
                add(head + "." + rotation if head else rotation)

    for action in actions:
        for layer in action.layers:
            for strip in layer.strips:
                for bag in getattr(strip, "channelbags", ()):
                    for curve in bag.fcurves:
                        add(curve.data_path)
    for path in extra:
        add(path)
    return out


def read(obj, snapshot):
    """The current value of each property of ``snapshot``, in its order (None where it no longer resolves)."""
    values = []
    for path, _name, _custom, _enum, _value in snapshot:
        try:
            holder, name, custom = _owner(obj, path)
            values.append(_read(holder, name, custom))
        except (ValueError, AttributeError, TypeError, KeyError):
            values.append(None)
    return values


def restore(obj, snapshot):
    """Write ``snapshot`` (``take``) back: enums first, then every other value; a custom array in place; a value
    already in place is left alone."""
    for path, name, custom, _enum, value in sorted(snapshot, key=lambda item: not item[3]):
        try:
            holder, name, custom = _owner(obj, path)
            if _read(holder, name, custom) == value:   # Read now: a mode written before may have converted it.
                continue
            if not custom:
                setattr(holder, name, value)
            elif isinstance(value, list):
                current = holder[name]
                for index, element in enumerate(value[:len(current)]):
                    current[index] = element
            else:
                holder[name] = value
        except (ValueError, AttributeError, TypeError, KeyError):
            continue


_WHOLE = {"QUATERNION", "AXISANGLE"}   # RNA subtypes restored whole: a rotation is never mixed by element.


def _whole(obj, path, name, custom):
    """Whether the property is a rotation restored whole: an RNA quaternion or axis-angle subtype, or a custom array
    whose UI data gives it one (Blender's NLA reads that metadata to blend it as one rotation)."""
    try:
        holder, name, _custom = _owner(obj, path)
        if custom:
            return holder.id_properties_ui(name).as_dict().get("subtype") in _WHOLE
        return property_declarations(holder.bl_rna)[name].subtype in _WHOLE
    except (ValueError, AttributeError, TypeError, KeyError):
        return False


def _same_quaternion(obj, path, name, custom, before, after):
    """Whether ``before`` and ``after`` are one quaternion with opposite signs (q and -q: one rotation), which a bake
    keeping the track's sign continuous can turn one into the other at a frame it did not change."""
    if not (isinstance(before, (tuple, list)) and isinstance(after, (tuple, list)) and len(before) == len(after) == 4):
        return False
    try:
        holder, prop_name, _custom = _owner(obj, path)
        subtype = (holder.id_properties_ui(prop_name).as_dict().get("subtype") if custom
                   else property_declarations(holder.bl_rna)[prop_name].subtype)
    except (ValueError, AttributeError, TypeError, KeyError):
        return False
    return subtype == "QUATERNION" and all(a == -b for a, b in zip(before, after))


def restore_after_rewrite(obj, snapshot, played_before, evaluate):
    """Put the pose of ``snapshot`` back after an operation rewrote keys: write it, let ``evaluate`` (a frame change at
    the same time) play the animation as Blender does, then write it again wherever the evaluated value is what it was
    before (``played_before``: ``read`` after an evaluation before the operation; exactly, since the bake keeps a key
    it only rounds, rig_pose_write._keep_roundoff),
    element by element for a vector (an X edit stays while the new Z shows) and whole for a rotation (quaternion or
    axis-angle subtype: keeping its parts together is this restore's policy). So only what plays the
    rewritten keys shows them, and a pose edit not keyed yet survives everywhere else. A channel the operation keys for
    the first time shows what Blender's evaluation gives it (a muted clip's channel resets to its default there, as
    it will at every frame change)."""
    restore(obj, snapshot)
    evaluate()
    played_after = read(obj, snapshot)
    again = []
    for entry, before, after in zip(snapshot, played_before, played_after):
        path, name, custom, enum, value = entry
        if before == after:
            again.append(entry)
        elif _same_quaternion(obj, path, name, custom, before, after):
            # The bake turned only the sign: the edit comes back in the evaluated hemisphere (q or -q, one
            # rotation), so keying it later interpolates from the baked keys without a half turn.
            if sum(float(v) * float(a) for v, a in zip(value, after)) < 0.0:
                value = type(value)(-float(v) for v in value)
            again.append((path, name, custom, enum, value))
        elif (not _whole(obj, path, name, custom) and isinstance(value, (tuple, list))
              and isinstance(before, (tuple, list)) and isinstance(after, (tuple, list))
              and len(value) == len(before) == len(after)):
            mixed = [v if b == n else n for v, b, n in zip(value, before, after)]
            again.append((path, name, custom, enum, type(value)(mixed)))
    restore(obj, again)
