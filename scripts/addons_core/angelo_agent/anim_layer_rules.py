# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""The rules an animation-layer edit is checked against before it writes anything: one table for the panel's polls,
its buttons, ``angelo.anim_layer`` and the typed ``anim_layer`` kind. Contract: doc/angelo/animation_layers.rst.

Each refusal carries a reason (``REASONS``: the agent's code, under the shared refusal policy) and is raised before
any change, so an operation is all or nothing:

* channels (``admit_channel``): a key path must resolve on the object to a numeric, animatable, writable property of
  the object itself; ``data.`` paths (the object data's own Action, shape keys included) and paths into another
  datablock (``parent``, ``active_material``, a constraint's target) are refused, as are drivers' channels;
* bounds: the shared animation bounds (``anim_channels.MAX_KEYS``, ``MAX_CHANNELS``) for keys written, and for the
  samples a merge writes on the agent's routes (the panel's Merge Down and Merge All are the person's own bake,
  as Blender's Bake Action is: not bounded);
* merges (``merge_pairs`` for Merge Down, ``flatten_checks`` for Merge All's single pass): checked before anything
  changes, as the native code checks them: the layer merged into plays (influence above 0), every slot a merged
  layer animates has a user, every merged curve resolves and plays (else its keys would be lost), the curves
  rewritten take keys, the sampled range covers the scene's frames (outside it neither the merged layers nor the
  F-Curve modifiers below would play any more) and stays within the native sample cap;
* the animation (``editable``): an Action that is linked or overridden is refused (``LINKED``: edits through RNA
  functions skip bpy's editability check and would be lost on reload; the RNA functions refuse it too), and so is
  an object in NLA tweak mode (``TWEAK_MODE``: its Action plays in strip time, not the scene's).
"""

import math
import struct

from . import read_only
from .anim_channels import MAX_CHANNELS, MAX_KEYS, action_editable, curve_plays, layer_plays, solo_set
from .refusal_codes import RefusalError
from .rna_fields import property_declarations

MAX_SAMPLES = 144000   # Samples per channel a merge writes (action_layers.cc MERGE_MAX_SAMPLES).
LEAF_TYPES = frozenset({"BOOLEAN", "INT", "FLOAT"})
# Segments that are another datablock or animation, file or script state (rna_rules.DENIED_SEGMENTS' words).
DENIED_SEGMENTS = frozenset({"animation_data", "library", "override_library", "id_data", "parent", "shape_keys",
                             "node_tree", "texture", "image", "font", "rigidbody_world", "original"})
SCRIPT_WORDS = ("driver", "expression", "script", "python", "text_block", "filepath", "file_path", "directory")

REASONS = read_only.frozen({
    **dict.fromkeys(("LAYER_NOT_FOUND", "LAYER_AMBIGUOUS", "NAME_TAKEN", "NO_LAYERS", "NO_ANIMATION", "NOTHING_BELOW",
                     "LAYER_MUTED", "LAYER_ZERO_INFLUENCE", "SOLO_SET", "ONE_PLAYING", "MERGE_RANGE_SHORT",
                     "SLOT_NO_USER", "MERGE_SAMPLED", "CURVE_SAMPLED", "MERGE_UNRESOLVED", "MERGE_LOCKED",
                     "LAYER_SILENT", "ANCHOR_UNREACHABLE", "NO_PROPERTY", "RNA_ARRAY_LENGTH", "OWNER_TYPE_MISMATCH",
                     "INDEX_RANGE", "TWEAK_MODE", "MERGE_FAILED"),
                    "VALIDATION"),
    **dict.fromkeys(("ID_POINTER", "NOT_ANIMATABLE", "DRIVEN", "LINKED"), "UNSUPPORTED"),
    **dict.fromkeys(("TOO_MANY_LAYERS", "TOO_MANY_KEYS", "TOO_MANY_CHANNELS", "MERGE_TOO_MANY_SAMPLES"),
                    "LIMIT_EXCEEDED"),
})


def refusal(reason, message, **details):
    """A RefusalError whose ``details["reason"]`` is the agent's code (``REASONS``)."""
    return RefusalError(message, code=REASONS[reason], details=dict(details, reason=reason))


def reason_of(error):
    return getattr(error, "details", {}).get("reason")


def editable(obj, action=None, label=None):
    """Refuse a linked object or Action, an overridden Action, and NLA tweak mode (the panel's polls and ``run``);
    ``label``: the name refusals use (a staged copy's own name is private)."""
    name = label or obj.name
    if getattr(obj, "library", None) is not None:
        raise refusal("LINKED", "%s is linked from a library; its animation cannot change here" % name)
    animation = getattr(obj, "animation_data", None)
    if animation is not None and animation.use_tweak_mode:
        raise refusal("TWEAK_MODE", "%s's NLA is in tweak mode; exit it first" % name)
    action = action or getattr(animation, "action", None)
    if action is not None and not action_editable(action):
        raise refusal("LINKED", "%s's Action %s is linked or overridden, so its layers cannot change here; make "
                      "it local first" % (name, action.name), action=action.name[:64])


def _segments(path):
    """The identifiers of a data path, its ["subscripts"] left out."""
    out, word, depth = [], "", 0
    for char in path:
        if char == "[":
            depth += 1
        elif char == "]":
            depth -= 1
        elif depth == 0 and char == ".":
            out.append(word)
            word = ""
        elif depth == 0:
            word += char
    return [segment for segment in out + [word] if segment]


def _split(path):
    """(head, leaf): ``pose.bones["Arm"].scale`` -> (``pose.bones["Arm"]``, ``scale``); ``["prop"]`` -> ("", it)."""
    depth = 0
    for position in range(len(path) - 1, -1, -1):
        char = path[position]
        if char == "]":
            depth += 1
        elif char == "[":
            depth -= 1
            if depth == 0 and path.endswith("]") and _closing(path, position) == len(path) - 1:
                return path[:position], path[position:]
        elif char == "." and depth == 0:
            return path[:position], path[position + 1:]
    return "", path


def _closing(path, opening):
    """The index of the bracket closing the one at ``opening``."""
    depth = 0
    for position in range(opening, len(path)):
        depth += {"[": 1, "]": -1}.get(path[position], 0)
        if depth == 0:
            return position
    return -1


def admit_channel(obj, path, index, label=None):
    """The number of elements ``path`` keys on ``obj`` (1 for a scalar), after the channel rules (raises refusal)."""
    label = label or obj.name
    if path.startswith("data.") or path == "data":
        raise refusal("OWNER_TYPE_MISMATCH", "%s is the object data's channel: animation layers here are %s's own "
                      "Action; key the data's settings with keyframe_insert" % (path[:96], label), path=path[:96])
    segments = [segment.lower() for segment in _segments(path)]
    denied = [segment for segment in segments if segment in DENIED_SEGMENTS]
    state = [segment for segment in segments if segment.startswith("bl_") or any(word in segment
                                                                                   for word in SCRIPT_WORDS)]
    if denied or state:   # Another datablock; or type, script and file state, never a channel.
        raise refusal("ID_POINTER" if denied else "NOT_ANIMATABLE", "%s goes through %s, which layers do not key"
                      % (path[:96], (denied or state)[0]), path=path[:96])
    head, leaf = _split(path)
    try:
        holder = obj.path_resolve(head) if head else obj
        value = holder.path_resolve(leaf) if leaf.startswith("[") else getattr(holder, leaf)
    except (ValueError, KeyError, AttributeError, TypeError, IndexError):
        raise refusal("NO_PROPERTY", "%s has no property %s" % (label, path[:96]), path=path[:96]) from None
    if getattr(holder, "bl_rna", None) is None:   # Inside a value (location.x): the channel is the property.
        raise refusal("NO_PROPERTY", "%s has no property %s; name the property and its index" % (label, path[:96]),
                      path=path[:96])
    owner = getattr(holder, "id_data", None)
    if owner is None or owner != obj:
        raise refusal("ID_POINTER", "%s belongs to another datablock (%s), not %s; layers key %s's own channels"
                      % (path[:96], getattr(owner, "name", "none")[:64], label, label), path=path[:96])
    if leaf.startswith("["):   # A custom property: a number or a list of numbers.
        size = len(value) if hasattr(value, "__len__") and not isinstance(value, str) else None
        items = list(value) if size is not None else [value]
        if isinstance(value, str) or not items or not all(isinstance(item, (int, float)) for item in items):
            raise refusal("NOT_ANIMATABLE", "%s is not a number, so it cannot be keyed" % path[:96], path=path[:96])
    else:
        prop = property_declarations(holder.bl_rna).get(leaf)
        if prop is None:
            raise refusal("NO_PROPERTY", "%s has no property %s" % (label, path[:96]), path=path[:96])
        if prop.type not in LEAF_TYPES or not prop.is_animatable or prop.is_readonly:
            raise refusal("NOT_ANIMATABLE", "%s is not an animatable number, so it cannot be keyed" % path[:96],
                          path=path[:96])
        size = prop.array_length if getattr(prop, "is_array", False) and prop.array_length else None
    if size is None:
        if index > 0:
            raise refusal("INDEX_RANGE", "%s has one element; index %d is outside it" % (path[:96], index),
                          path=path[:96])
        return 1
    if index >= size:
        raise refusal("INDEX_RANGE", "%s has %d elements; index %d is outside them" % (path[:96], size, index),
                      path=path[:96])
    return size


def admit_keys(obj, channels, expand, label=None):
    """Check every channel of ``keys`` before any is written: the channel rules, drivers and the shared bounds."""
    animation = getattr(obj, "animation_data", None)
    driven = {(curve.data_path, curve.array_index) for curve in animation.drivers} if animation is not None else set()
    elements = keys = 0
    for channel in channels:
        path = channel["property"]
        size = admit_channel(obj, path, max(channel.get("index", -1), 0), label)
        for index, frames in expand(channel):
            if index >= size:
                raise refusal("RNA_ARRAY_LENGTH", "%s has %d elements; the values give %d" % (path[:96], size,
                                                                                         index + 1), path=path[:96])
            if (path, index) in driven:
                raise refusal("DRIVEN", "%s[%d] is driven; a driver overrides keys, so it is not keyed"
                              % (path[:96], index), path=path[:96])
            elements += 1
            keys += len(frames)
    if elements > MAX_CHANNELS:
        raise refusal("TOO_MANY_CHANNELS", "at most %d channels per operation" % MAX_CHANNELS)
    if keys > MAX_KEYS:
        raise refusal("TOO_MANY_KEYS", "the keys hold %d keys; at most %d per operation" % (keys, MAX_KEYS))
    return keys


def _f32(value):
    return struct.unpack("f", struct.pack("f", value))[0]


def sample_count(start, end, step):
    """The frames a merge samples from ``start`` to ``end``, both ends included: action_layers.cc sample_count, in the
    same doubles from the same single-precision inputs (RNA's float parameters), so the agent's bounds and the native
    refusal count the same frames. A range past ``MAX_SAMPLES`` intervals counts as ``MAX_SAMPLES + 1``."""
    start, end, step = _f32(start), _f32(end), _f32(step)
    intervals = (end - start) / step
    if not intervals <= MAX_SAMPLES:
        return MAX_SAMPLES + 1
    count = math.floor(intervals + 1e-4)
    last = start + count * step
    return count + 1 + (1 if last < end - 1e-4 else 0)


def _property(user, path):
    """(RNA property, element count) of ``path`` on ``user``, or (None, 0) when it does not resolve."""
    owner_path, name = _split(path)
    try:
        owner = user.path_resolve(owner_path) if owner_path else user
        prop = property_declarations(owner.bl_rna)[name] if not name.endswith("]") else None
        if prop is None:   # A custom property: one value, or an array of its own length.
            value = user.path_resolve(path)
            return "custom", len(value) if hasattr(value, "__len__") else 1
    except (ValueError, AttributeError, TypeError, KeyError):
        return None, 0
    return prop, (prop.array_length or 1) if getattr(prop, "type", "") in {"FLOAT", "INT", "BOOLEAN"} else 1


def property_of(owner, path):
    """(RNA property, element count) of ``path`` on ``owner``, or (None, 0) when it does not resolve."""
    return _property(owner, path)


def _quaternion(prop, size):
    """Whether a property blends as one rotation (the native ``ChannelMix::Quaternion``: subtype and length)."""
    return size == 4 and getattr(prop, "subtype", "") == "QUATERNION"


def layer_composes_quaternion(other, layer, path, curves, written_sites, anchored, soloed):
    """Whether ``other`` (above the bottom layer) contributes and composes ``path`` as one rotation after a write:
    Offset mode, playing (not muted, influence > 0, solo-aware), and either holding a playing curve for ``path``
    (unmuted, non-empty, element 0-3), receiving anchors for ``path``, or being the edited layer writing an unmuted
    curve for ``path``."""
    if other.mix_mode != "OFFSET" or not layer_plays(other, soloed):
        return False
    if any(c.data_path == path and 0 <= c.array_index < 4 and curve_plays(c) for c in curves):
        return True
    if any(a == other for a in anchored):
        return True
    if other == layer:
        by_index = {c.array_index: c for c in curves if c.data_path == path}
        return any(not getattr(by_index.get(i), "mute", False) for i in range(4) if (path, i) in written_sites)
    return False


def _user(bag):
    slot = getattr(bag, "slot", None)
    users = list(slot.users()) if slot is not None else []
    return users[0] if users else None


def _merged_curves(layer, label, slot_of, staying=False):
    """{(slot, path, index): is a quaternion} for ``layer``'s curves a merge writes, after refusing any whose keys would
    be lost: a path or element that does not resolve (MERGE_UNRESOLVED) or a muted curve (MERGE_LOCKED), as the native
    merge refuses them. A ``staying`` layer (Merge All's promoted target) keeps such curves as they are instead."""
    found = {}
    for strip in layer.strips:
        for bag in getattr(strip, "channelbags", ()):
            # A curve that plays nothing (no keys, samples or generating modifier) writes nothing; a staying layer's
            # muted curve stays as it is: neither asks for the slot's user.
            curves = [curve for curve in bag.fcurves if not getattr(curve, "is_empty", False)
                      and not (staying and curve.mute)]
            if not curves:
                continue
            user = _user(bag)
            if user is None:
                raise refusal("SLOT_NO_USER", "%s animates slot %s, which nothing uses, so its channels cannot be "
                              "sampled" % (label, getattr(bag.slot, "identifier", "?")), layer=label)
            for curve in curves:
                prop, size = _property(user, curve.data_path)
                if staying and (prop is None or not 0 <= curve.array_index < size):
                    continue
                if prop is None or not 0 <= curve.array_index < size:
                    raise refusal("MERGE_UNRESOLVED", "%s[%d] in %s does not resolve, so its keys would be lost; fix "
                                  "or remove the curve first" % (curve.data_path, curve.array_index, label),
                                  layer=label, path=curve.data_path)
                if curve.mute:
                    raise refusal("MERGE_LOCKED", "%s in %s is muted, so its keys would be lost; unmute or remove it "
                                  "first" % (curve.data_path, label), layer=label, path=curve.data_path)
                found[(slot_of(bag), curve.data_path, curve.array_index)] = _quaternion(prop, size)
    return found


def _written(curves, whole):
    """The elements written for ``curves`` ({key: is quaternion}): all four of a quaternion when ``whole``."""
    out = set()
    for (slot, path, index), quaternion in curves.items():
        out.update((slot, path, i) for i in (range(4) if quaternion and whole else (index,)))
    return out


def _target_takes(target, written, slot_of):
    """The target layer's curves the merge rewrites take keys: none baked to samples in a written slot
    (MERGE_SAMPLED), none muted or locked among the written ones (MERGE_LOCKED)."""
    slots = {slot for slot, _path, _index in written}
    for strip in target.strips:
        for bag in getattr(strip, "channelbags", ()):
            for curve in bag.fcurves:
                if slot_of(bag) in slots and sampled(curve):
                    raise refusal("MERGE_SAMPLED", "%s in %s is baked to samples, so the merge has no keys to "
                                  "replace; convert it to keys first (Graph Editor: Key > Samples to Keys)"
                                  % (curve.data_path, target.name), layer=target.name, path=curve.data_path)
                group = getattr(curve, "group", None)
                if (slot_of(bag), curve.data_path, curve.array_index) in written and (
                        curve.mute or curve.lock or (group is not None and group.lock)):
                    raise refusal("MERGE_LOCKED", "%s in %s is muted or locked; unmute or unlock it first"
                                  % (curve.data_path, target.name), layer=target.name, path=curve.data_path)


def _range_checks(scene, start, end, step):
    if start > scene.frame_start or end < scene.frame_end:
        raise refusal("MERGE_RANGE_SHORT", "the merge samples frames %g-%g but the scene plays %d-%d: outside the "
                      "sampled frames the merged layer and the F-Curve modifiers below it would no longer play; "
                      "sample at least the scene's range" % (start, end, scene.frame_start, scene.frame_end),
                      needed=[scene.frame_start, scene.frame_end])
    samples = sample_count(start, end, step)
    if samples > MAX_SAMPLES:   # The native refusal's own count (sample_count).
        raise refusal("MERGE_TOO_MANY_SAMPLES", "the range has %d samples per channel; at most %d (use a larger step "
                      "or a shorter range)" % (samples, MAX_SAMPLES))
    return samples


def _bound(label, samples, written, bounded):
    if bounded and samples * len(written) > MAX_KEYS:
        raise refusal("TOO_MANY_KEYS", "merging %s writes about %d keys (%d channels x %d samples); the agent's "
                      "edits write at most %d per operation, so the result stays checkable: use a larger step, "
                      "or ask the person to use Merge Down or Merge All in the Animation Layers panel"
                      % (label, samples * len(written), len(written), samples, MAX_KEYS))


def _slot_of(bag):
    return bag.slot.handle if getattr(bag, "slot", None) is not None else None


def merge_pairs(action, pairs, scene, start, end, step, bounded):
    """Check a Merge Down ((upper, lower), one pair) before it runs, as the native merge checks it (action_layers.cc
    layer_merge_down): a quaternion either layer offsets is written whole."""
    samples = _range_checks(scene, start, end, step)
    for upper, lower in pairs:
        if lower.influence <= 0:
            raise refusal("LAYER_ZERO_INFLUENCE", "%s has influence 0, so it does not play and nothing merged into it "
                          "would; raise its influence above 0 or remove it" % lower.name, layer=lower.name)
        # The blend that applies: the bottom layer plays whole, whatever its mix mode.
        lower_offset = lower.mix_mode == "OFFSET" and lower != action.layers[0]
        written = _written(_merged_curves(upper, upper.name, _slot_of), upper.mix_mode == "OFFSET" or lower_offset)
        _target_takes(lower, written, _slot_of)
        _bound(upper.name, samples, written, bounded)


def flatten_checks(action, playing, scene, start, end, step, bounded):
    """Check a Merge All before it runs, as the native single pass checks it (action_layers.cc layer_flatten): every
    merged layer's curves play into the result, and the lowest playing layer takes the samples (all of its own
    curves too when it played over a muted bottom layer)."""
    samples = _range_checks(scene, start, end, step)
    target = playing[0]
    written = set()
    # A quaternion is written whole where an Offset layer blends it (all four elements); a layer of another mode
    # supplies only the elements it keys (native layer_flatten samples what the stack gives).
    for layer in playing[1:]:
        written |= _written(_merged_curves(layer, layer.name, _slot_of), layer.mix_mode == "OFFSET")
    if target != action.layers[0]:   # Promoted over a muted bottom: its playing curves are rewritten too.
        written |= _written(_merged_curves(target, target.name, _slot_of, staying=True), target.mix_mode == "OFFSET")
    _target_takes(target, written, _slot_of)
    _bound(", ".join(layer.name for layer in playing[1:]), samples, written, bounded)


def sampled(curve):
    """Whether an F-Curve is baked to samples (Keys to Samples): it has no keyframe array to key into."""
    return bool(len(getattr(curve, "sampled_points", ()))) and not len(curve.keyframe_points)


def keyed_into_samples(action, slot, paths):
    """Refuse keys on ``paths`` while any layer holds such a curve baked to samples (CURVE_SAMPLED): the key layer's
    curve or the anchor's would take no key, so the edit would land in part."""
    for layer in action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(slot) if slot is not None else None
            for curve in (bag.fcurves if bag is not None else ()):
                if curve.data_path in paths and sampled(curve):
                    raise refusal("CURVE_SAMPLED", "%s in %s is baked to samples; convert it to keys first (Graph "
                                  "Editor: Key > Samples to Keys)" % (curve.data_path, layer.name), layer=layer.name)


def merge_down_reason(action, layer):
    """Why ``layer`` cannot merge down now, as (reason, message), or None (the panel's poll and ``merge_down``)."""
    layers = list(action.layers)
    index = layers.index(layer)
    if index == 0:
        return "NOTHING_BELOW", "%s is the bottom layer; there is nothing below it to merge into" % layer.name
    below = layers[index - 1]
    if layer.mute or below.mute:
        return "LAYER_MUTED", "Unmute %s and %s to merge them, or remove the muted one" % (layer.name, below.name)
    if layer.influence <= 0:
        return "LAYER_SILENT", ("%s has no influence, so merging it would only delete its keys: raise its influence "
                                "first, or remove it" % layer.name)
    if below.influence <= 0:
        return "LAYER_ZERO_INFLUENCE", ("%s has influence 0, so nothing merged into it would play; raise its "
                                        "influence above 0" % below.name)
    return None


def flatten_plan(action):
    """(refused, muted layers, the playing layers bottom first) for Merge All; ``refused`` is (reason, message) or
    None (the panel's poll and ``flatten``)."""
    layers = list(action.layers)
    if any(layer.solo for layer in layers):
        return ("SOLO_SET", "Clear solo before merging all, so that every playing layer is merged"), [], []
    playing = [layer for layer in layers if not layer.mute]
    if len(playing) < 2:
        return ("ONE_PLAYING", "Only one layer plays, so there is nothing to merge"), [], []
    zero = [layer.name for layer in playing if layer.influence <= 0]
    if zero:
        return ("LAYER_ZERO_INFLUENCE", "%s has influence 0, so nothing merged into it would play; raise its "
                                        "influence above 0 or mute it" % zero[0]), [], []
    return None, [layer for layer in layers if layer.mute], playing
