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
    """Every layer's channelbag of the rig's Action slot, bottom layer first (layers without one left out):
    [(layer, channelbag)]."""
    from .anim_channels import layer_bag
    action, slot = _slot(rig)
    if action is None or slot is None:
        return []
    return [(layer, bag) for layer in action.layers for bag in (layer_bag(layer, slot),) if bag is not None]


def base_bag(rig, ensure=False):
    """The bottom layer's channelbag of the rig's Action slot (made when ``ensure``), or None."""
    from .anim_channels import bottom_channelbag
    return bottom_channelbag(rig, ensure)


def curves(rig):
    """Every F-Curve of the rig's Action slot, on every layer."""
    return [curve for _, bag in bags(rig) for curve in bag.fcurves]


def _playing_bags(rig):
    """[(layer, channelbag)] of the layers Blender evaluates; a muted layer's solo hides no other (hardening r1 MUST 1)."""
    from .anim_channels import layer_plays, solo_set
    action = _slot(rig)[0]
    if action is None:
        return []
    soloed = solo_set(action.layers)   # Solo is Action-wide.
    return [(layer, bag) for layer, bag in bags(rig) if layer_plays(layer, soloed)]


def playing_curves(rig):
    """The F-Curves of the rig's Action slot that play: on a layer that plays (not muted, influence above 0, soloed
    or nothing soloed) and themselves evaluated (anim_channels.layer_plays and curve_plays, the native rule). What a
    reader of "the action as it plays" takes, so a muted layer's keys never stand in for the values that play."""
    from .anim_channels import curve_plays
    return [curve for _, bag in _playing_bags(rig) for curve in bag.fcurves if curve_plays(curve)]


def absolute_refused(rig):
    """Whether absolute poses written into the bottom layer would not play as written (``LAYERED``): the bottom layer
    doesn't play, or another playing layer keys the rig's slot (anim_channels.absolute_refusal, the one rule)."""
    from .anim_channels import absolute_refusal
    return absolute_refusal(rig) is not None


def blended(rig):
    """{(data path, index)} keyed on a playing layer above layer index 0: Blender reserves raw evaluation for the
    bottom layer only (action_layers.cc), so any playing layer above index 0 blends over what is below it (or over
    channel defaults when the bottom layer is muted or empty), which a world bound reading curves can't follow."""
    from .anim_channels import curve_plays, layer_bag, layer_plays, solo_set
    action, slot = _slot(rig)
    if action is None or slot is None:
        return set()
    layers = list(action.layers)
    if len(layers) <= 1:
        return set()
    soloed = solo_set(layers)
    return {(c.data_path, c.array_index) for layer in layers[1:] if layer_plays(layer, soloed)
            for bag in (layer_bag(layer, slot),) if bag is not None
            for c in bag.fcurves if curve_plays(c)}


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
