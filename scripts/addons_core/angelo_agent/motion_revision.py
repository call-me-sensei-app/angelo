# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""What a motion job made its motion from, recorded when the work copy is made and compared at the hand-over, so a
motion made and measured for one rig never lands on a rig that changed since (doc/angelo/ai_motion.rst, "The
hand-over"; 2.2.0 ai-motion v6 review r4 MUST 4, 5):

* ``rig_print``: everything of the rig a pose depends on but a key doesn't set: its parent and parenting, its object
  and bones' constraints (every setting: an IK's pole, subtarget and angle included), its drivers (expressions and
  variables), its bones' rest and inheritance, its pose bones' settings and custom properties (switches), the scene's
  unit scale. Read generically, from each struct's RNA properties, so a setting added to Blender later counts too.
* ``pose_values``: every pose bone's transform values; ``unkeyed_changed`` compares only the channels the action that
  lands doesn't key, since those play the values the rig holds (a control the motion doesn't move).
* ``action_print``: the action as it plays: the action and slot, its layers, every curve's channel, mute,
  extrapolation and modifiers, and every key (frame, value, handles, interpolation, easing and its settings).
"""

import array

import bpy

_TRANSFORM = ("location", "rotation_quaternion", "rotation_euler", "rotation_axis_angle", "scale", "rotation_mode")
_EVALUATED = ("matrix", "matrix_basis", "matrix_channel", "head", "tail", "length")   # Results, not settings.
_VALUES = _TRANSFORM[:-1]   # A pose bone's transform values (its rotation mode is a setting: compared).
_SKIP = {"rna_type", "is_valid", "is_override_data_editable", "active", "show_expanded", "is_proxy_local",
         "error_location", "error_rotation", "select", "select_head", "select_tail", "hide", "hide_select",
         "bone_color", "color", "is_active"}


def rna_values(struct, skip=(), path=None, animated=frozenset(), collections=False):
    """Every readable, non-collection RNA property of ``struct`` as a comparable tuple: numbers rounded to 1e-6,
    arrays and matrices flattened, an ID or struct pointer by its name; with ``path`` (the struct's data path on the
    rig), a property whose path is in ``animated`` is left out."""
    out = []
    for prop in struct.bl_rna.properties:
        name = prop.identifier
        if name in _SKIP or name in skip:
            continue
        if prop.type == 'COLLECTION':   # A constraint's targets, a modifier's control points: with ``collections``.
            if collections:
                try:
                    items = getattr(struct, name)   # Each item by its indexed path: a keyed weight is skipped too.
                    out.append((name, tuple(rna_values(item, path=None if path is None else "%s%s[%d]." % (
                        path, name, i), animated=animated) for i, item in enumerate(items))))
                except (AttributeError, TypeError, RuntimeError):
                    pass
            continue
        if path is not None and path + name in animated:   # ``path``: the struct's data path and a dot.
            continue
        try:
            value = getattr(struct, name)
        except (AttributeError, TypeError, RuntimeError):
            continue
        out.append((name, _plain(value)))
    return tuple(out)


def _plain(value):
    if isinstance(value, float):
        return round(value, 6)
    if isinstance(value, (bool, int, str)) or value is None:
        return value
    if hasattr(value, "bl_rna"):   # A pointer: an ID or a struct, by its name.
        return ("->", getattr(value, "name", type(value).__name__))
    try:
        return tuple(_plain(v) for v in value)   # Vectors, matrices, colours, sets.
    except TypeError:
        return repr(value)


def _custom(holder, path="", animated=frozenset()):
    return tuple(sorted((k, _plain(holder[k]) if not hasattr(holder[k], "to_dict") else repr(holder[k].to_dict()))
                        for k in holder.keys() if '%s["%s"]' % (path, k) not in animated))


def animated_paths(rig, action=True):
    """The data paths something sets as the rig plays: its drivers, and with ``action`` its active action's playing
    curves (excluding suppressed layers and muted/empty curves; stored curves stay fingerprinted by ``action_print``)."""
    out = set()
    ad = rig.animation_data
    if ad is None:
        return out
    out.update(d.data_path for d in ad.drivers)
    if action:
        from .motion_layers import playing_curves
        out.update(c.data_path for c in playing_curves(rig))
    return out


def _quoted(name):
    return '"%s"' % bpy.utils.escape_identifier(name)


def rig_print(rig, skip_action=False, scene=None):
    """The rig's record (see the module), comparable with ``==``. A driven property is compared by its driver, not
    its value; ``skip_action``: a property the rig's action keys too (an in-between keeps the action, whose own record
    is ``action_print``; a new motion replaces it, so what the old one leaves set counts by value)."""
    animated = animated_paths(rig, action=skip_action)
    scene = scene if scene is not None else bpy.context.scene   # The job's scene: a timer's context may be another's.
    out = [("unit", round(scene.unit_settings.scale_length or 1.0, 6)),
           ("remap", scene.render.frame_map_old, scene.render.frame_map_new),
           ("pose_position", rig.data.pose_position)]   # Rest Position plays no key at all.
    obj, seen = rig, []
    while obj is not None and obj not in seen:   # The rig and its parents, as they place it.
        seen.append(obj)
        mine = animated if obj is rig else frozenset()
        anc = None
        if obj is not rig:
            p_ad = getattr(obj, "animation_data", None)
            if p_ad is not None:
                from .motion_layers import slot_by_handle
                tw_act = getattr(p_ad, "action_tweak_storage", None)
                tw_slot = slot_by_handle(tw_act, getattr(p_ad, "action_slot_handle_tweak_storage", 0))
                p_info = (
                    getattr(p_ad, "use_nla", True), getattr(p_ad, "use_tweak_mode", False),
                    _slot_print(getattr(p_ad, "action", None), getattr(p_ad, "action_slot", None)),
                    _slot_print(tw_act, tw_slot),
                    _nla_tracks_print(getattr(p_ad, "nla_tracks", ())),
                    tuple(("driver", d.data_path, d.array_index, d.mute, _driver_print(d))
                          for d in getattr(p_ad, "drivers", ())),
                )
            else:
                p_info = None
            anc = (_plain(obj.matrix_world), p_info)
        out.append(("object", obj.name, obj.parent_type, obj.parent_bone, _plain(obj.matrix_parent_inverse),
                    tuple(rna_values(c, path="constraints[%s]." % _quoted(c.name), animated=mine, collections=True)
                          for c in obj.constraints),
                    anc))
        obj = obj.parent
    ad = rig.animation_data
    if ad is not None:
        for driver in ad.drivers:   # Its expression, variables and its own curve (keys, modifiers: r3 MUST 1).
            out.append(("driver", driver.data_path, driver.array_index, driver.mute, _driver_print(driver)))
    for bone in rig.data.bones:
        out.append(("bone", bone.name, _plain(bone.matrix_local), bone.parent.name if bone.parent else None,
                    bone.inherit_scale, bone.use_inherit_rotation, bone.use_local_location, bone.use_connect,
                    bone.use_deform))
    for pb in rig.pose.bones:
        base = "pose.bones[%s]" % _quoted(pb.name)
        out.append(("pose", pb.name, rna_values(pb, skip=_VALUES + _EVALUATED, path=base + ".", animated=animated),
                    _custom(pb, base, animated),
                    tuple(rna_values(c, path="%s.constraints[%s]." % (base, _quoted(c.name)), animated=animated,
                                     collections=True) for c in pb.constraints)))
    out.append(("custom", _custom(rig, "", animated)))
    return tuple(out)


def playback_owners(rig):
    """The datablocks whose animation plays the rig's bones: the armature object and its armature (a bone's own
    settings, such as Inherit Rotation, are keyed or played there)."""
    return (rig, rig.data)


def playback_print(rig):
    """How the rig's active action plays beyond its keys, for an In-between, which refuses NLA strips that can play,
    a soloed track and tweak mode on every ``playback_owners`` (``job_motion_between._refuse_nla``) and so binds only
    these: the AnimData's NLA switch, the action's blend, influence and extrapolation, and the armature's own action
    and drivers, each driver with its curve (2.3.0 hardening r2-r5: a strip's every input can change while a job
    waits, so playing strips are refused, not recorded)."""
    out = []
    for owner, label in zip(playback_owners(rig), ("anim", "data")):
        ad = owner.animation_data
        if ad is None:
            out.append((label, None))
            continue
        out.append((label, ad.use_nla, ad.action_blend_type, round(ad.action_influence, 6), ad.action_extrapolation,
                    None if owner is rig else _slot_print(ad.action, ad.action_slot)))
        if owner is not rig:
            out.extend(("data-driver", d.data_path, d.array_index, d.mute, _driver_print(d)) for d in ad.drivers)
    return tuple(out)


def _driver_print(driver):
    d = driver.driver
    return (d.type, d.expression, d.use_self, tuple((v.name, v.type, tuple(rna_values(t) for t in v.targets))
                                                    for v in d.variables), _curve_print(driver))


def pose_values(rig):
    """{(data path, index): value} of every pose bone transform channel."""
    out = {}
    for pb in rig.pose.bones:
        for name in _VALUES:
            path = 'pose.bones["%s"].%s' % (bpy.utils.escape_identifier(pb.name), name)
            for i, value in enumerate(getattr(pb, name)):
                out[(path, i)] = round(float(value), 6)
    return out


_UNSET = object()


def _dest_slot(rig, action, slot=_UNSET):
    """Resolve the destination ActionSlot in ``action`` for ``rig`` (an ActionSlot, handle, identifier, or the rig's).
    Explicit ``slot=None`` means unbound (never falls back to ``slots[0]``)."""
    if slot is None:
        return None
    slots = getattr(action, "slots", ())
    if slot is not _UNSET:
        if isinstance(slot, int) and not isinstance(slot, bool):
            return next((s for s in slots if getattr(s, "handle", None) == slot), None)
        if isinstance(slot, str):
            return slots.get(slot) if hasattr(slots, "get") else next((s for s in slots if getattr(s, "identifier", None) == slot), None)
        handle = getattr(slot, "handle", None)
        if handle is not None and slots:
            found = next((s for s in slots if getattr(s, "handle", None) == handle), None)
            if found is not None:
                return found
        ident = getattr(slot, "identifier", None)
        if ident and slots:
            found = slots.get(ident) if hasattr(slots, "get") else next((s for s in slots if getattr(s, "identifier", None) == ident), None)
            if found is not None:
                return found
        return slot
    ad = getattr(rig, "animation_data", None)
    cur = getattr(ad, "action_slot", None)
    if cur is None:
        return None
    handle = getattr(cur, "handle", None)
    if handle is not None and slots:
        found = next((s for s in slots if getattr(s, "handle", None) == handle), None)
        if found is not None:
            return found
    ident = getattr(cur, "identifier", None)
    if ident:
        found = slots.get(ident) if hasattr(slots, "get") else next((s for s in slots if getattr(s, "identifier", None) == ident), None)
        if found is not None:
            return found
    return None


def unkeyed_changed(before, rig, action, slot=_UNSET):
    """The channels ``action`` doesn't play on ``rig``'s destination slot whose live value differs from ``before``
    (``pose_values``): muted/empty/unresolved curves and other slots never exempt live pose edits."""
    keyed = set()
    if action is not None:
        from .motion_layers import nla_suppresses_action, playing_action_curves
        if not nla_suppresses_action(getattr(rig, "animation_data", None)):
            dest = _dest_slot(rig, action, slot)
            keyed.update((c.data_path, c.array_index) for c in playing_action_curves(rig, action, dest))
    now = pose_values(rig)
    return sorted(k[0] for k, v in before.items() if k not in keyed and abs(now.get(k, v) - v) > 1e-6)


def action_print(rig):
    """The rig's active action as it plays (see the module), comparable with ``==``; None without one."""
    from .motion_layers import _slot
    action, slot = _slot(rig)
    if action is None:
        return None
    # By session_uid and slot handle (never reused, survives display-name renames), not addresses: an action replaced
    # by another at the freed address must not compare equal, while a renamed slot still binds cleanly by handle.
    out = [action.session_uid, slot.handle if slot is not None else 0,
           (action.use_frame_range, action.use_cyclic, round(action.frame_start, 6), round(action.frame_end, 6))]
    for layer in getattr(action, "layers", ()):
        out.append(("layer", getattr(layer, "mix_mode", ""), round(getattr(layer, "influence", 1.0), 6),
                    bool(getattr(layer, "mute", False)), bool(getattr(layer, "solo", False))))
        if slot is not None:
            for strip in getattr(layer, "strips", ()):
                bag = strip.channelbag(slot)
                if bag is not None:
                    out.extend(_curve_print(curve) for curve in bag.fcurves)
    return tuple(out)


def _curve_print(curve):
    """An F-Curve as it plays: its channel, mute, extrapolation and modifiers, and every key (frame, value, handles,
    interpolation, easing and its settings) or baked sample."""
    points = curve.keyframe_points
    values = array.array("f", [0.0]) * (len(points) * 9)
    for name, offset, width in (("co", 0, 2), ("handle_left", 2, 2), ("handle_right", 4, 2)):
        part = array.array("f", [0.0]) * (len(points) * width)
        points.foreach_get(name, part)
        values[offset::9], values[offset + 1::9] = part[0::2], part[1::2]
    for name, offset in (("back", 6), ("amplitude", 7), ("period", 8)):
        part = array.array("f", [0.0]) * len(points)
        points.foreach_get(name, part)
        values[offset::9] = part
    interp = array.array("i", [0]) * len(points)
    easing = array.array("i", [0]) * len(points)
    if len(points):
        points.foreach_get("interpolation", interp)
        points.foreach_get("easing", easing)
    sampled = array.array("f", [0.0]) * (len(curve.sampled_points) * 2)
    if len(curve.sampled_points):   # A baked curve plays its samples, not keys.
        curve.sampled_points.foreach_get("co", sampled)
    group = curve.group   # A muted group mutes its curves in playback (hardening r4 MUST 4).
    return (curve.data_path, curve.array_index, curve.mute, bool(group is not None and group.mute), curve.extrapolation,
            values.tobytes(), interp.tobytes(), easing.tobytes(), sampled.tobytes(),
            tuple(rna_values(m, collections=True) for m in curve.modifiers))


def _nla_strips_print(strips):
    out = []
    for s in strips:
        out.append((
            getattr(s, "name", ""), getattr(s, "type", ""), bool(getattr(s, "mute", False)),
            round(float(getattr(s, "frame_start", 0.0)), 6), round(float(getattr(s, "frame_end", 0.0)), 6),
            round(float(getattr(s, "action_frame_start", 0.0)), 6),
            round(float(getattr(s, "action_frame_end", 0.0)), 6),
            getattr(s, "blend_type", ""), round(float(getattr(s, "influence", 1.0)), 6),
            getattr(s, "extrapolation", ""),
            _slot_print(getattr(s, "action", None), getattr(s, "action_slot", None)),
            _nla_strips_print(getattr(s, "strips", ())),
        ))
    return tuple(out)


def _nla_tracks_print(tracks):
    return tuple(
        (getattr(t, "name", ""), bool(getattr(t, "mute", False)), bool(getattr(t, "is_solo", False)),
         _nla_strips_print(getattr(t, "strips", ())))
        for t in tracks
    )


def _slot_print(action, slot):
    """What ``action`` plays for ``slot``: every layer's settings and its curves for that slot."""
    if action is None:
        return None
    out = [action.session_uid, getattr(slot, "handle", None)]
    layers = list(getattr(action, "layers", ()))
    if layers:
        for layer in layers:
            out.append(("layer", rna_values(layer)))
            for strip in getattr(layer, "strips", ()):
                bag = strip.channelbag(slot) if slot is not None else None
                out.extend(_curve_print(c) for c in (bag.fcurves if bag is not None else ()))
    else:
        out.extend(_curve_print(c) for c in getattr(action, "fcurves", ()))
    return tuple(out)
