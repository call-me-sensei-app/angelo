# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The layers of a character's Action as the motion jobs see them (doc/angelo/ai_motion.rst, "The job"; 2.2.0
anim-layers v5 review S8).

An in-between writes absolute poses (the model's, pinned to the character's own values at both ends) into the
character's Action. It writes them into the bottom layer, whatever layer is active, and only while that layer is all
that plays: it plays (not muted, influence above 0, soloed or nothing soloed) and no other playing layer keys the
character. A new,
empty layer (Add Layer makes one and makes it active) changes nothing; a layer with keys of the character's would add
to the in-between (an Offset layer counted twice), so the job refuses until the layers are merged.

The rule and the bottom layer are anim_channels' (``absolute_refusal``, ``bottom_channelbag``): one copy for every
writer of absolute values, the animation-layer bakes and held poses included (anim-layers 2.3.0).
"""


def _slot(rig):
    animation = getattr(rig, "animation_data", None)
    action = getattr(animation, "action", None)
    slot = getattr(animation, "action_slot", None)
    return action, slot


def bags(rig):
    """Every layer's channelbags of the rig's Action slot, bottom layer first (layers without one left out):
    [(layer, channelbag)]."""
    action, slot = _slot(rig)
    if action is None or slot is None:
        return []
    return [(layer, bag) for layer in getattr(action, "layers", ())
            for strip in getattr(layer, "strips", ())
            for bag in (strip.channelbag(slot),) if bag is not None]


def slot_by_handle(action, handle):
    """Resolve an ActionSlot in ``action`` by integer handle, or None when absent/zero."""
    if action is None or not handle:
        return None
    return next((s for s in getattr(action, "slots", ()) if getattr(s, "handle", None) == handle), None)


def action_curves(action, slot):
    """All stored F-Curves of ``action`` for ``slot`` across all layers/strips, or legacy ``action.fcurves``."""
    if action is None:
        return []
    layers = list(getattr(action, "layers", ()))
    if not layers:
        return list(getattr(action, "fcurves", ()))
    if slot is None:
        return []
    return [c for layer in layers for strip in getattr(layer, "strips", ())
            for bag in (strip.channelbag(slot),) if bag is not None for c in bag.fcurves]


def tweak_curves(ad):
    """All F-Curves stored in ``ad.action_tweak_storage`` for its stashed slot handle (or legacy ``fcurves``)."""
    if ad is None:
        return []
    act = getattr(ad, "action_tweak_storage", None)
    if act is None:
        return []
    slot = slot_by_handle(act, getattr(ad, "action_slot_handle_tweak_storage", 0))
    return action_curves(act, slot)


def iter_nla_strips(strips):
    """Yield NLA strips and, recursively, any meta strip's children."""
    for strip in strips:
        yield strip
        yield from iter_nla_strips(getattr(strip, "strips", ()))


def nla_strip_curves(tracks):
    """All F-Curves from every NLA strip's bound Action/slot (layered or legacy) across ``tracks``."""
    out = []
    for track in tracks:
        for strip in iter_nla_strips(getattr(track, "strips", ())):
            act = getattr(strip, "action", None)
            if act is not None:
                out.extend(action_curves(act, getattr(strip, "action_slot", None)))
    return out


def nla_animated(ad):
    """What makes a muted track's state or strips reach the bones as the rig plays (hardening r6 MUST 2, 3), or None:
    an animation setting keyed by active/tweak/legacy/strip actions or driven, or a driver reading animation data."""
    drivers = list(getattr(ad, "drivers", ()))
    paths = [d.data_path for d in drivers]
    paths += [c.data_path for c in action_curves(getattr(ad, "action", None), getattr(ad, "action_slot", None))]
    paths += [c.data_path for c in tweak_curves(ad)]
    if getattr(ad, "use_nla", True) or getattr(ad, "use_tweak_mode", False):
        tracks = getattr(ad, "nla_tracks", ())
        if not getattr(ad, "use_tweak_mode", False):
            solo = [t for t in tracks if getattr(t, "is_solo", False)]
            tracks = solo if solo else [t for t in tracks if not getattr(t, "mute", False)]
        paths += [c.data_path for c in nla_strip_curves(tracks)]
    for path in paths:   # Anywhere in the path: the object's action can key "data.animation_data..." too.
        if "animation_data" in path:
            return path
    for driver in drivers:
        drv = getattr(driver, "driver", None)
        for variable in getattr(drv, "variables", ()):
            for target in getattr(variable, "targets", ()):
                if (variable.type == 'SINGLE_PROP' and "animation_data" in (target.data_path or "")) or (
                        getattr(target, "id_type", None) == 'ACTION'):
                    return "%s (%s)" % (driver.data_path, variable.name)
    return None


def read_curves_inside(target, action, first, last, slot=None):
    """Read ``{(data_path, index): (group, [(frame, value)] in (first, last), val_first, val_last)}`` without
    dropping renamed Blender 5 slots (restoring both ``action`` and ``action_slot`` if temporary binding is needed)."""
    from . import anim_channels
    ad = target.animation_data
    keep_action, keep_slot = ad.action, getattr(ad, "action_slot", None)
    changed = False
    try:
        if slot is None:
            if keep_action == action and keep_slot is not None:
                slot = keep_slot
            else:
                ad.action = action
                changed = True
                slot = getattr(ad, "action_slot", None)
        layers = list(getattr(action, "layers", ()))
        if layers:
            layer = anim_channels.active_layer(action)
            bag = anim_channels.layer_bag(layer, slot) if (layer is not None and slot is not None) else None
            fcurves = bag.fcurves if bag is not None else ()
        else:
            fcurves = getattr(action, "fcurves", ())
        out = {}
        for curve in fcurves:
            points = [(k.co[0], k.co[1]) for k in curve.keyframe_points if first < k.co[0] < last]
            if points:
                out[(curve.data_path, curve.array_index)] = (
                    curve.group.name if curve.group else "", points, curve.evaluate(first), curve.evaluate(last))
        return out
    finally:
        if changed:
            ad.action = keep_action
            if getattr(ad, "action_slot", None) != keep_slot:
                ad.action_slot = keep_slot


def refuse_muted_base(bag, curves, inside):
    """Raise ValueError when any Base-layer curve, curve group, or target group for ``inside`` is muted/disabled."""
    muted = ["%s[%d]" % (p.rsplit(".", 1)[-1], i) for p, i in inside
             if (c := curves.get((p, i))) is not None and (
                 getattr(c, "mute", False) or not getattr(c, "is_valid", True)
                 or getattr(getattr(c, "group", None), "mute", False))]
    if muted:
        raise ValueError("muted Base-layer channel(s) %s would not play the in-between; unmute or remove them first"
                         % ", ".join(muted[:4]))
    groups = getattr(bag, "groups", None)
    muted_groups = sorted({
        group for key, (group, _pts, _s, _e) in inside.items()
        if key not in curves and group and groups is not None and hasattr(groups, "get")
        and getattr(groups.get(group), "mute", False)
    })
    if muted_groups:
        raise ValueError("muted Base-layer group(s) %s would mute generated in-between channels; unmute them first"
                         % ", ".join(muted_groups[:4]))


def base_bag(rig, ensure=False):
    """The bottom layer's channelbag of the rig's Action slot (made when ``ensure``), or None."""
    from .anim_channels import bottom_channelbag
    return bottom_channelbag(rig, ensure)


def curves(rig):
    """Every stored F-Curve of the rig's Action slot, on every layer (for fingerprinting and stored-curve audits)."""
    return [curve for _, bag in bags(rig) for curve in bag.fcurves]


from .anim_channels import (
    curve_plays,
    curve_resolves,
    layer_plays,
    solo_set as has_solo,
)

_plays = layer_plays


def nla_suppresses_action(ad):
    """Whether enabled NLA suppresses direct evaluation of ``ad.action`` (anim_sys.cc): a soloed NLA track (even
    empty or muted) or NLA tweak mode while ``use_nla`` is on."""
    if ad is None or not getattr(ad, "use_nla", True):
        return False
    tracks = getattr(ad, "nla_tracks", ())
    return bool(tracks) and (getattr(ad, "use_tweak_mode", False)
                             or any(getattr(t, "is_solo", False) for t in tracks))


def playing_action_layer_curves(obj, action, slot):
    """``[(layer, [playing F-Curves])]`` for each playing layer of ``action``'s ``slot`` on ``obj``, bottom first."""
    if action is None:
        return []
    layers = list(getattr(action, "layers", ()))
    if not layers:
        found = [c for c in getattr(action, "fcurves", ()) if curve_plays(c, obj)]
        return [(None, found)] if found else []
    if slot is None:
        return []
    soloed = has_solo(layers)
    out = []
    for layer in layers:
        if not layer_plays(layer, soloed):
            continue
        found = [c for strip in getattr(layer, "strips", ())
                 for bag in (strip.channelbag(slot),) if bag is not None
                 for c in bag.fcurves if curve_plays(c, obj)]
        if found:
            out.append((layer, found))
    return out


def playing_action_curves(obj, action, slot):
    """Every playing F-Curve of ``action``'s ``slot`` on ``obj`` across all playing Animation Layers."""
    return [c for _layer, found in playing_action_layer_curves(obj, action, slot) for c in found]


def playing_layer_curves(obj):
    """``[(layer, [playing F-Curves])]`` for each playing layer of ``obj``'s active Action slot, bottom first.
    Returns [] when enabled NLA suppresses the active Action."""
    ad = getattr(obj, "animation_data", None)
    if ad is None or nla_suppresses_action(ad):
        return []
    return playing_action_layer_curves(obj, getattr(ad, "action", None), getattr(ad, "action_slot", None))


def playing_curves(obj):
    """Every playing F-Curve of ``obj``'s active Action slot across all playing Animation Layers, bottom first."""
    return [c for _layer, found in playing_layer_curves(obj) for c in found]


def absolute_refused(rig):
    """Whether absolute poses written into the bottom layer would not play as written (``LAYERED``): the bottom layer
    doesn't play, or another playing layer keys the rig's slot (anim_channels.absolute_refusal, the one rule)."""
    from .anim_channels import absolute_refusal
    return absolute_refusal(rig) is not None


def _playing_bags(rig):
    """[(layer, channelbag)] of the layers Blender evaluates; a muted layer's solo hides no other."""
    action = _slot(rig)[0]
    if action is None:
        return []
    soloed = has_solo(action.layers)   # Solo is Action-wide.
    return [(layer, bag) for layer, bag in bags(rig) if layer_plays(layer, soloed)]


def blended(rig):
    """{(data path, index)} keyed on a playing layer above layer index 0: Blender reserves raw evaluation for the
    bottom layer only (action_layers.cc:544), so any playing layer above index 0 blends over what is below it (or
    over channel defaults when the bottom layer is muted or empty)."""
    ad = getattr(rig, "animation_data", None)
    if ad is None or nla_suppresses_action(ad):
        return set()
    action, slot = _slot(rig)
    if action is None or slot is None:
        return set()
    layers = list(getattr(action, "layers", ()))
    if len(layers) <= 1:
        return set()
    soloed = has_solo(layers)
    return {(c.data_path, c.array_index) for layer in layers[1:] if layer_plays(layer, soloed)
            for strip in getattr(layer, "strips", ())
            for bag in (strip.channelbag(slot),) if bag is not None
            for c in bag.fcurves if curve_plays(c, rig)}


def bind_slot(ad, action, handle):
    """Assign ``action`` on ``ad`` and explicitly bind the slot with ``handle`` (never relying on Blender's name-based
    auto-assign), verifying the resulting bound handle before returning."""
    ad.action = action
    if handle is None:
        if ad.action_slot is not None:
            ad.action_slot = None
        if ad.action_slot is not None:
            raise RuntimeError("couldn't leave the merged action's slot unbound")
        return None
    slot = next((s for s in action.slots if s.handle == handle), None)
    if slot is None:
        raise RuntimeError("the merged action is missing its verified slot (handle %s)" % handle)
    ad.action_slot = slot
    if ad.action_slot is None or ad.action_slot.handle != handle or ad.action_slot_handle != handle:
        raise RuntimeError("couldn't bind the merged action to its verified slot (handle %s)" % handle)
    return slot
