# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Animation layers on an object's own Action: the one implementation behind the Animation Layers panel, its
operators and the agent's ``anim_layer`` operation. Contract: doc/angelo/animation_layers.rst.

The layers are Blender's (``Action.layers``: ``influence``, ``mix_mode``, ``mute``, ``solo``, ``layers.active``,
``layers.move``, ``layers.merge_down``), so evaluation, keying into the active layer and merging are native
(``animrig/intern/action_layers.cc``). This module adds what a person and the agent do with them: a layer that is
ready to key (its keyframe strip), keys written in the layer's own values, the anchor for channels nothing below
animates (the native rule, ``ActionLayer.keying_anchor``), Merge All, and the facts a receipt reports. Parameters:
``anim_layers_spec``; what is refused before anything is written: ``anim_layer_rules``.
"""

import math

import bpy

from . import anim_layer_rules as rules
from . import anim_layers_spec as spec
from .anim_channels import layer_plays, solo_set
from .refusal_codes import RefusalError, refusal_code

BASE_NAME = "Base"   # The bottom layer's name when an Action gets its first layer from here.


def action_and_slot(obj):
    """The object's assigned Action and slot, or (None, None)."""
    animation = getattr(obj, "animation_data", None)
    action = getattr(animation, "action", None)
    slot = getattr(animation, "action_slot", None)
    return (action, slot) if action is not None and slot is not None else (None, None)


def ensure_action(obj, new_action=None, label=None, assign=True):
    """The object's Action and slot, created and assigned when it has none (an empty Action has no layers yet).
    ``new_action(name)`` makes the Action (the typed kernel's tracks it in its stage); Blender's by default;
    ``label``: the name refusals use. With ``assign`` False the slot is found or made but not assigned yet (the caller
    assigns it once its edit succeeds): assigning an untyped legacy slot gives it the object's ID type and identifier,
    which a refused edit could not take back."""
    rules.editable(obj, label=label)
    action, slot = action_and_slot(obj)
    if action is not None:
        return action, slot
    animation = obj.animation_data or obj.animation_data_create()
    if animation.action is None:
        animation.action = (new_action or bpy.data.actions.new)(obj.name + "Action")
    slot = animation.action_slot
    if slot is None:
        # An unassigned slot made for this kind of datablock is used before a new one is made.
        suitable = list(getattr(animation, "action_suitable_slots", ()))
        slot = suitable[0] if suitable else animation.action.slots.new(obj.id_type, obj.name)
        if assign:
            animation.action_slot = slot
    return animation.action, slot


def keystrip(action, layer):
    """The layer's keyframe strip, added when it has none (every layer holds one infinite keyframe strip)."""
    return layer.strips[0] if len(layer.strips) else layer.strips.new(type='KEYFRAME')


def ensure_base(action):
    """The bottom layer, added (named Base) with its strip when the Action has none."""
    if not len(action.layers):
        keystrip(action, action.layers.new(BASE_NAME))
    return action.layers[0]


def find_layer(action, name):
    """The named layer, or the active one for an empty name (refused naming the layers when absent)."""
    if not name:
        layer = action.layers.active
        if layer is None:
            raise rules.refusal("NO_LAYERS", "%s has no layers" % action.name)
        return layer
    found = [layer for layer in action.layers if layer.name == name]
    if len(found) > 1:   # Names are unique since layers have their own setter; a file from before may repeat one.
        raise rules.refusal("LAYER_AMBIGUOUS", "%d layers are named %s; rename one in the Animation Layers panel"
                            % (len(found), name), layer=name)
    if not found:
        names = ", ".join(item.name for item in action.layers) or "none"
        raise rules.refusal("LAYER_NOT_FOUND", "No layer named %s (layers: %s)" % (name, names), layer=name)
    return found[0]


def channelbag(action, layer, slot, ensure=False):
    if not len(layer.strips):
        if not ensure:
            return None
        keystrip(action, layer)
    return layer.strips[0].channelbag(slot, ensure=ensure)


def _counts(action, layer, slot):
    bag = channelbag(action, layer, slot)
    if bag is None:
        return 0, 0
    return len(bag.fcurves), sum(len(curve.keyframe_points) for curve in bag.fcurves)


def facts(obj):
    """The object's layers bottom first (``spec.layer_fact``), its Action and active layer."""
    action, slot = action_and_slot(obj)
    if action is None:
        return {"action": None, "layers": []}
    active = action.layers.active
    rows = []
    for layer in action.layers:
        channels, keys = _counts(action, layer, slot)
        rows.append(spec.layer_fact(layer.name, layer.mix_mode, layer.influence, layer.mute, layer.solo,
                                    active is not None and layer.name == active.name, channels, keys))
    return {"action": action.name, "slot": slot.identifier, "layers": rows}


def _group_for(path):
    """Pose-bone channels are grouped by bone, as Blender's keying groups them."""
    if path.startswith('pose.bones["'):
        return path[len('pose.bones["'):].split('"]', 1)[0]
    return "Object Transforms" if path in ("location", "rotation_euler", "rotation_quaternion", "rotation_axis_angle",
                                           "scale") else ""


def _curves_of(action, layer, slot):
    """The F-Curves ``layer`` holds for ``slot`` (none without a strip or channelbag)."""
    bag = channelbag(action, layer, slot)
    return bag.fcurves if bag is not None else ()


def _anchor_sites(obj, sites):
    """``sites`` with every element of a quaternion one of them keys: an Offset layer blends the four as one rotation,
    filling the elements it does not key with the identity's, so an anchor of one element alone would snap the pose."""
    out = list(sites)
    for path, _index in sites:
        prop, size = rules.property_of(obj, path)
        if size == 4 and getattr(prop, "subtype", "") == "QUATERNION":
            out += [(path, i) for i in range(4) if (path, i) not in out]
    return out


def _undo_add(obj, had, action, layers_before, previous, slots_before, owned):
    """Put back what a refused ADD made (``had``: the animation data's (action, slot, remembered slot name) before it,
    or None when it had none): the layers past ``layers_before`` (the new one and a Base it added), the active layer,
    a slot or Action it assigned, the remembered slot name, a slot it made in an existing Action (any not in
    ``slots_before``) and animation data it created; an Action it made itself (``owned``: Blender's, not the typed
    kernel's tracked stage copy) is removed."""
    while len(action.layers) > layers_before:
        action.layers.remove(action.layers[-1])
    if previous is not None:
        action.layers.active = previous
    animation = obj.animation_data
    if had is None:
        obj.animation_data_clear()
    elif had[0] is None:
        animation.action = None
    elif had[1] is None:
        animation.action_slot = None
    if had is not None and had[0] is action:
        for made in [item for item in action.slots if item.handle not in slots_before]:
            action.slots.remove(made)
    if had is not None and obj.animation_data is not None:
        try:   # Assigning a slot rewrote the remembered name Blender picks a slot by later.
            obj.animation_data.last_slot_identifier = had[2]
        except (AttributeError, TypeError):
            pass
    if (had is None or had[0] is None) and owned and action.users == 0:
        bpy.data.actions.remove(action)


def write_keys(obj, action, slot, layer, channels, cyclic, frame, label=None):
    """Key ``channels`` (``spec.KEY_CHANNEL``) into ``layer`` in its own values; returns keys written. Every channel
    is admitted first (``anim_layer_rules.admit_keys``), so a refused one leaves nothing written.

    An element no playing layer below animates is anchored in the bottom playing layer at ``frame`` with the value it
    has without this edit: solved, before any key is written, so the stack with the layer as it was shows the current
    value (``ActionLayer.keying_anchor`` and ``anchor_value``, the rule keying from the viewport follows). A first key
    then adds to the pose (an Offset of +2 moves 4 to 6), keys at other frames leave the keyed ones as they played, and
    a key replacing the layer's own value takes the element to the value below it (an Offset of 0: no offset). A
    quaternion is anchored whole. An anchor its layer's mix mode cannot reach is refused (ANCHOR_UNREACHABLE) before
    anything is written."""
    rules.admit_keys(obj, channels, spec.expand, label)
    sites = [(channel["property"], index) for channel in channels for index, _frames in spec.expand(channel)]
    planned = []
    written_sites = set(sites)
    sites = _anchor_sites(obj, sites)
    # A full-strength Replace layer plays every element this write keys at every frame: nothing below it shows, so
    # an anchor there would only add a key the bottom layer never owned (the native rule, layer_keying_anchor).
    soloed = solo_set(action.layers)
    covers = layer.mix_mode == "REPLACE" and layer.influence >= 1.0 and layer_plays(layer, soloed)
    found = {site: layer.keying_anchor(slot=slot, data_path=site[0], index=site[1]) for site in sites}
    anchors = {site: None if covers and site in written_sites else anchor for site, anchor in found.items()}
    for path in {path for path, _index in sites}:
        prop, size = rules.property_of(obj, path)
        anchored = [anchors[(path, i)] for i in range(4) if (path, i) in anchors]
        # Elements animated below (no anchor of their own) joined to elements anchored now, where an Offset layer
        # above the bottom composes the four as one rotation (a layer of another mode reads each element alone, so
        # the parts still play the pose); elements this write covers do not count either way.
        below = [i for i in range(4) if (path, i) in found and found[(path, i)] is None]
        # An Offset layer above the bottom that plays and holds a playing curve for this rotation, receives anchors
        # for it, or is the edited layer receiving keys on an unmuted curve for it composes the rotation; muted,
        # empty, soloed-out or zero-influence layers/curves do not.
        composed = any(rules.layer_composes_quaternion(
            other, layer, path, _curves_of(action, other, slot), written_sites, anchored, soloed)
            for other in list(action.layers)[1:])
        if size == 4 and getattr(prop, "subtype", "") == "QUATERNION" and below and composed and \
                any(a is not None for a in anchored):
            # Some elements of the rotation play from a layer below and others would be anchored: the anchored
            # ones joined to the played ones make another rotation (W keyed at 1 with a 90-degree Y anchored plays
            # 70.5 degrees). A quaternion is anchored whole or not at all.
            layer_name = next(a.name for a in anchored if a is not None)
            raise rules.refusal("ANCHOR_UNREACHABLE", "%s is animated in part below %s, so anchoring the rest would "
                                "change the rotation: key all four elements in the layer below first, or key it in "
                                "another layer" % (path, layer.name), layer=layer_name, path=path)
    for path, index in sites:
        anchor_layer = anchors[(path, index)]
        if anchor_layer is None:
            continue
        try:
            planned.append((anchor_layer, path, index, anchor_layer.anchor_value(
                id=obj, slot=slot, data_path=path, index=index, frame=frame)))
        except RuntimeError:
            raise rules.refusal("ANCHOR_UNREACHABLE", "%s[%d] has no value in %s that keeps its current value (its mix "
                                "mode cannot reach it): key it in another layer, or change %s's mix mode"
                                % (path, index, anchor_layer.name, anchor_layer.name), layer=anchor_layer.name,
                                path=path) from None
    for anchor_layer, path, index, value in planned:
        base_bag = channelbag(action, anchor_layer, slot, ensure=True)
        anchor = base_bag.fcurves.find(path, index=index) or \
            base_bag.fcurves.new(path, index=index, group_name=_group_for(path))
        anchor.keyframe_points.insert(frame, value, options={'FAST'})
        anchor.update()
    written = 0
    for channel in channels:
        path = channel["property"]
        group = _group_for(path)
        for index, frames in spec.expand(channel):
            bag = channelbag(action, layer, slot, ensure=True)
            curve = bag.fcurves.find(path, index=index) or bag.fcurves.new(path, index=index, group_name=group)
            for key_frame, value in frames:
                curve.keyframe_points.insert(key_frame, value, options={'FAST'})
                written += 1
            if cyclic and not any(modifier.type == 'CYCLES' for modifier in curve.modifiers):
                curve.modifiers.new('CYCLES')
            curve.update()
    return written


def _apply_settings(layer, params):
    if params.get("mix_mode", "KEEP") != "KEEP":
        layer.mix_mode = params["mix_mode"]
    if params.get("influence", -1) >= 0:
        layer.influence = params["influence"]
    for flag in ("mute", "solo"):
        if params.get(flag, "KEEP") != "KEEP":
            setattr(layer, flag, params[flag] == "ON")


MARGIN = 1.0   # Frames sampled past each end of the scene's range by default: motion blur reads them.


def frame_range(scene, params):
    """The sampled frames: the operation's frame_range, or the scene's with at least ``MARGIN`` frames past each end,
    a whole number of steps, so the samples stay on the scene's own grid (its first frame sampled at a whole step;
    a fractional step's grid follows the single-precision start and step).
    The margin covers motion blur up to a one-frame shutter on the first and last frames; a longer shutter, or physics
    pre-roll, reads further (doc/angelo/animation_layers.rst, "Merging")."""
    given = params.get("frame_range") or ()
    if len(given) == 2:
        return float(given[0]), float(given[1])
    step = float(params.get("step") or 1.0)
    margin = step * math.ceil(MARGIN / step - 1e-9)
    return float(scene.frame_start) - margin, float(scene.frame_end) + margin


def _merge(action, layer, start, end, step):
    name = layer.name   # The merge frees the layer and invalidates this reference.
    try:
        return action.layers.merge_down(layer, frame_start=start, frame_end=end, step=step)
    except RuntimeError as error:   # A refusal only the samples show (no value replays one); nothing changed.
        raise rules.refusal("MERGE_FAILED", "Merging %s was refused: %s" % (name, str(error)[:200])) from None


def _timeline_fixed(where):
    """A typed merge samples the scene's range; a program that also sets the range (or frame rate) could commit a
    merge short of it, so the range is set in a program of its own first (MERGE_RANGE_SHORT)."""
    if getattr(where, "extras", {}).get("writes_timeline"):
        raise rules.refusal("MERGE_RANGE_SHORT", "This program also sets the scene's frame range or frame rate; set it "
                            "in a program of its own first, then merge, so the merge covers the range that plays")


def merge_down(action, layer, scene, params, bounded=True):
    """Merge ``layer`` into the one below (native ``Action.layers.merge_down``); returns the keys written."""
    refused = rules.merge_down_reason(action, layer)
    if refused:
        raise rules.refusal(refused[0], refused[1], layer=layer.name)
    start, end = frame_range(scene, params)
    step = float(params.get("step") or 1.0)
    below = action.layers[list(action.layers).index(layer) - 1]
    rules.merge_pairs(action, [(layer, below)], scene, start, end, step, bounded)
    return _merge(action, layer, start, end, step)


def flatten(action, scene, params, bounded=True):
    """Merge every playing layer into one (Merge All) in a single native pass (``Action.layers.flatten``): the stack
    is sampled as it plays and the lowest playing layer keyed with it, which becomes the bottom layer; muted layers
    stay, above it. Everything is checked before anything changes, so it is all or nothing; refused while a layer
    is soloed."""
    refused, _muted, playing = rules.flatten_plan(action)
    if refused:
        raise rules.refusal(*refused)
    start, end = frame_range(scene, params)
    step = float(params.get("step") or 1.0)
    rules.flatten_checks(action, playing, scene, start, end, step, bounded)
    try:
        return action.layers.flatten(frame_start=start, frame_end=end, step=step)
    except RuntimeError as error:   # A refusal only the samples show (a discrete value its curve cannot hold).
        raise rules.refusal("MERGE_FAILED", "Merging all layers was refused: %s" % str(error)[:200]) from None


def run(where, obj, params, new_action=None, label=None, bounded=True):
    """Apply one ``anim_layer`` operation to ``obj``; returns the receipt. ``where`` is a context or the typed
    kernel's staged context (its ``scene``); ``new_action(name)`` makes an object's first Action there; ``label`` is
    the name refusals use (a staged copy's own name is private); ``bounded``: the agent's merge bounds apply (the
    panel's buttons pass False)."""
    params = spec.canonical(params)
    label = label or obj.name
    scene = where.scene
    frame = float(scene.frame_current)
    operation = params["operation"]
    merged = None
    if operation == "ADD":
        if params["keys"]:   # Every channel is admitted before the Action or the layer is made.
            rules.admit_keys(obj, params["keys"], spec.expand, label)
        rules.editable(obj, label=label)
        animation = getattr(obj, "animation_data", None)
        had = ((animation.action, animation.action_slot, animation.last_slot_identifier) if animation is not None
               else None)
        existing = had[0] if had is not None else None
        if existing is not None:   # Refused before the edit assigns or makes a slot.
            if len(existing.layers) >= spec.MAX_LAYERS:
                raise rules.refusal("TOO_MANY_LAYERS", "An Action holds at most %d layers here" % spec.MAX_LAYERS,
                                    count=spec.MAX_LAYERS)
            if any(item.name == params["layer"] for item in existing.layers):
                raise rules.refusal("NAME_TAKEN", "A layer named %s exists; name the new one differently"
                                    % params["layer"], layer=params["layer"])
        slots_before = {item.handle for item in existing.slots} if existing is not None else set()
        action, slot = ensure_action(obj, new_action, label, assign=False)   # Assigned once the ADD succeeds.
        layers_before, previous = len(action.layers), action.layers.active
        try:   # A refusal leaves nothing the ADD made: the layer, a Base layer, a slot, the Action, animation data.
            if params["keys"]:   # An anchor into a curve baked to samples would take no key.
                rules.keyed_into_samples(action, slot, {key["property"] for key in params["keys"]})
            ensure_base(action)
            layer = action.layers.new(params["layer"])
            keystrip(action, layer)
            action.layers.active = layer
            _apply_settings(layer, params)
            if params["keys"]:
                write_keys(obj, action, slot, layer, params["keys"], params["cyclic"], frame, label)
            if obj.animation_data.action_slot != slot:
                obj.animation_data.action_slot = slot
        except RefusalError:
            _undo_add(obj, had, action, layers_before, previous, slots_before, owned=new_action is None)
            raise
    else:
        rules.editable(obj, label=label)
        action, slot = action_and_slot(obj)
        if action is None:
            raise rules.refusal("NO_ANIMATION", "%s has no animation, so it has no layers" % label)
        if operation in ("FLATTEN", "MERGE_DOWN"):
            _timeline_fixed(where)
        if operation == "FLATTEN":
            merged = flatten(action, scene, params, bounded)
        else:
            layer = find_layer(action, params["layer"])
            if operation == "SET":
                if params["name"] and any(item.name == params["name"] and item != layer for item in action.layers):
                    raise rules.refusal("NAME_TAKEN", "Another layer is named %s" % params["name"],
                                        layer=params["name"])
                if params["keys"]:   # Admitted before the settings change, so a refusal leaves the layer as it was.
                    rules.admit_keys(obj, params["keys"], spec.expand, label)
                    rules.keyed_into_samples(action, slot, {key["property"] for key in params["keys"]})
                before = (layer.name, layer.mix_mode, layer.influence, layer.mute, layer.solo)
                if params["name"]:
                    layer.name = params["name"]
                _apply_settings(layer, params)
                if params["keys"]:   # Anchored with the layer's settings as the edit leaves them (unmuted, say).
                    try:
                        write_keys(obj, action, slot, layer, params["keys"], params["cyclic"], frame, label)
                    except RefusalError:   # Refused before any key: put the settings back, and nothing changed.
                        layer.name, layer.mix_mode, layer.influence, layer.mute, layer.solo = before
                        raise
            elif operation == "ACTIVATE":
                action.layers.active = layer
            elif operation == "MOVE":
                if params["to_index"] >= len(action.layers):
                    raise rules.refusal("INDEX_RANGE", "to_index is 0-%d" % (len(action.layers) - 1))
                action.layers.move(layer, params["to_index"])
            elif operation == "REMOVE":
                action.layers.remove(layer)
            elif operation == "MERGE_DOWN":
                merged = merge_down(action, layer, scene, params, bounded)
    obj.update_tag(refresh={'TIME'})
    return spec.receipt(params, facts(obj), merged)


def export_section(window, facts):
    """The engine preflight's ``animation_layers`` section (engine_preflight.add_section): exported objects whose
    Action has several layers. An export that samples the animation (FBX, glTF's default) writes what every layer
    plays; one that reads curves (glTF with sampling off) writes the first strip only (the exporter reads the first
    layer that has a strip: io_scene_gltf2 ``get_channelbag_for_slot``). Stated limit: glTF's Actions export finds an
    armature object's own transform channels through that strip before sampling them, so one keyed only on an upper
    layer is left out; merge the layers first."""
    rows = []
    for name in facts.get("exported", ())[:2000]:
        action = action_and_slot(bpy.data.objects.get(name))[0]   # (None, None) for a name no object has.
        if action is not None and len(action.layers) > 1:
            rows.append({"object": name[:64], "action": action.name[:64], "layers": len(action.layers)})
    if not rows:
        return None
    return {"layered": rows[:32], "count": len(rows),
            "note": "Sampled exports (FBX, glTF's default) play every layer; an exporter set to read curves (glTF "
                    "with sampling off) writes only the first strip, and glTF's Actions export can leave out an "
                    "armature's own transform keyed only on an upper layer: merge the layers first (Merge All)"}


def _live_editable(context, target, obj, label):
    """The live Action the staged Action stands for (anim_channels.staged_source), by the panel's rule
    (``anim_layer_rules.editable``): the copy is local, so a linked or overridden Action would pass on it and be
    replaced by a local one at commit, breaking its library link. An Action the program made itself stands for none."""
    from .anim_channels import staged_source
    live = staged_source(context, obj)
    if live is not None:
        rules.editable(obj, live, label)


def apply_typed(context, obj, operation):
    """The typed ``anim_layer`` kernel (anim_structure_spec): the same ``run`` on the staged object's private Action
    copy, which commit puts back (the ``animation`` family). An object with no Action gets one tracked in the stage,
    its slot named after the live object, as ``action_set`` NEW names it. A refusal's code is its
    ``anim_layer_rules`` reason. Drivers: a keyed channel with a driver is refused (DRIVEN); other drivers on the
    object stay, since layer writes never touch them."""
    from .anim_channels import AnimationError, guard
    target, params = operation["target"], operation["parameters"]
    animation = obj.animation_data
    try:
        label = context.extras.get("live_names", {}).get(target, obj.name)
        rules.editable(obj, label=label)   # Tweak mode, before a staged Action is made (staged copies are local).
        _live_editable(context, target, obj, label)
        if animation is not None and animation.action is not None:
            guard(context, target, "object")
            context.require_private(animation.action)
        elif params["operation"] == "ADD":
            live = context.extras.get("live_names", {}).get(target, obj.name)
            animation = animation or obj.animation_data_create()
            action = context.track_id(bpy.data.actions.new(live + "Action"))
            animation.action = action
            animation.action_slot = action.slots.new(id_type=obj.id_type, name=live[:62])
        receipt = run(context, obj, spec.typed_to_run(params), label=label)
    except RefusalError as error:
        if isinstance(error, AnimationError):
            raise
        # The rule's reason as the code, under the shared policy (a correctable VALIDATION, a LIMIT_EXCEEDED...).
        details = dict(getattr(error, "details", {}))
        raise AnimationError(details.pop("reason", "LAYER_REFUSED"), str(error), refusal_code=refusal_code(error),
                             details=details or None) from None
    return receipt
