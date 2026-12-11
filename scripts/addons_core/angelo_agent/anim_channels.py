# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Channels, keys and the private-Action guard shared by the staged animation kernels.

Channels are read and written through the owner's assigned Action slot and its
channelbag (Blender 5 layered Actions), never ``Action.fcurves``. A kernel may
edit an Action only when it is the program's private staged copy
(``require_private``) and the live Action it stands for is used by nothing but
the target object and its own data (``anim_stage`` records the live use at
staging): an Action another object, an NLA strip or a fake user also keeps is
refused (``ACTION_SHARED``) rather than edited for everyone or silently split;
``action_set`` ``SINGLE_USER`` isolates it explicitly. Drivers and NLA tweak
mode are refused, as for ``keyframe_insert``.

Bounds: an operation reads or writes at most ``MAX_KEYS`` keys over at most
``MAX_CHANNELS`` channels; the kernels check before writing. ``MAX_KEYS`` stays
under the observation budget (``scene_queries.MAX_METADATA_ITEMS``, 12,000
items, about one per key) and the keyframes check's 8,192 keys, so an edited
object stays bindable by an exact revision and checkable; every key operation
is linear in the keys but DECIMATE (n log n).
"""

from .refusal_codes import RefusalError


FRAME_EPSILON = .0001
MAX_KEYS = 8000
MAX_CHANNELS = 1024
SHARED = "action_shared"      # extras: handle -> {"object"|"data": other live users of that Action}
ASSIGNED = "action_assigned"  # extras: handle -> live Action uid an ASSIGN keeps until commit


# Only intentional domain refusals grant correction. Wrapper-only codes (such as
# STRIP_OVERLAP) stay unknown unless their underlying error supplied a policy.
_REFUSAL_CODES = {
    **dict.fromkeys((
        "ACTION_ASSIGNED", "ACTION_ID", "ACTION_LAYERED", "CURVE_SAMPLED", "ACTION_NOT_SHARED", "ACTION_ORPHANED", "ACTION_SHARED",
        "ALREADY_ASSIGNED",
        "CHANNEL_MISMATCH", "CHANNEL_NOT_FOUND", "FMODIFIER_NOT_FOUND", "KEYS_NOT_FOUND", "KEY_NOT_FOUND",
        "MARKER_AMBIGUOUS", "MARKER_CAMERA_UNDECLARED", "MARKER_NOT_FOUND", "NAME_TAKEN", "NOTHING_TO_STASH",
        "NOT_A_CAMERA", "NO_ACTION", "NO_DATA", "NO_NLA", "OWNER_TYPE_MISMATCH", "RNA_ARRAY_LENGTH",
        "SLOT_AMBIGUOUS", "SLOT_NOT_FOUND", "SLOT_TYPE", "STRIP_NOT_FOUND", "TRACK_AMBIGUOUS", "TRACK_NOT_FOUND",
        "TWEAK_MODE",
    ), "VALIDATION"),
    **dict.fromkeys(("ACTION_LINKED", "DRIVEN", "FMODIFIER_UNSUPPORTED", "STRIP_ANIMATED", "STRIP_UNSUPPORTED"),
                    "UNSUPPORTED"),
    **dict.fromkeys(("FMODIFIER_COST", "TOO_MANY_CHANNELS", "TOO_MANY_FMODIFIERS", "TOO_MANY_KEYS",
                     "TOO_MANY_MARKERS", "TOO_MANY_STRIPS", "TOO_MANY_TRACKS"), "LIMIT_EXCEEDED"),
    **dict.fromkeys(("ACTION_EXPIRED", "ACTION_NOT_FOUND"), "STALE_DEPENDENCY"),
    **dict.fromkeys(("VALUE_NOT_RETAINED", "STRIP_VALUE_NOT_RETAINED"), "INTERNAL_ERROR"),
}


class AnimationError(RefusalError):
    """A refused animation edit; domain ``code`` stays stable for existing callers."""

    def __init__(self, code, reason, *, refusal_code=None, details=None):
        policy = _REFUSAL_CODES.get(code, "UNKNOWN") if refusal_code is None else refusal_code
        super().__init__("%s: %s" % (code, reason), code=policy, details=details)
        self.refusal_code = policy
        self.code = code


def owner_and_path(obj, path):
    """(ID that owns the channel, path inside it): ``data.`` paths belong to the object data."""
    if path is not None and path.startswith("data."):
        if obj.data is None:
            raise AnimationError("NO_DATA", "the object has no data to animate")
        return obj.data, path[len("data."):]
    return obj, path


def active_layer(action):
    """The Action's active animation layer (``layers.active``; the first layer where the collection has none, as in
    stock Blender), or None without layers."""
    layers = action.layers
    active = getattr(layers, "active", None)
    if active is None and len(layers):
        active = layers[0]
    return active


def channelbag(owner, ensure=False, slot=None):
    """The channelbag of ``owner``'s assigned Action slot (or ``slot``) on the active layer, or None (created when
    ensure)."""
    animation = getattr(owner, "animation_data", None)
    action = getattr(animation, "action", None)
    slot = slot if slot is not None else getattr(animation, "action_slot", None)
    if action is None or slot is None:
        return None
    # The active animation layer's (the one keys go into and the editors show; doc/angelo/animation_layers.rst).
    layer = active_layer(action)
    for strip in (layer.strips if layer is not None else ()):
        bag = strip.channelbag(slot)
        if bag is not None:
            return bag
    if not ensure:
        return None
    if layer is None:
        layer = action.layers.new("Layer")
    strip = layer.strips[0] if len(layer.strips) else layer.strips.new(type="KEYFRAME")
    return strip.channelbag(slot, ensure=True)


def layer_bag(layer, slot):
    """``layer``'s channelbag for ``slot`` (its first strip that has one), or None."""
    return next((found for found in (strip.channelbag(slot) for strip in layer.strips) if found is not None), None)


def solo_set(layers):
    """Whether a layer is soloed and plays: a muted layer's solo is ignored (native action_has_solo_layer)."""
    return any(getattr(layer, "solo", False) and not getattr(layer, "mute", False) for layer in layers)


def layer_plays(layer, soloed):
    """Whether a layer contributes: not muted, influence above 0, and soloed or no playing layer soloed (``soloed``:
    ``solo_set``), as the native layer stack evaluates (layer_is_evaluated and the influence-0 skip)."""
    return (not getattr(layer, "mute", False) and getattr(layer, "influence", 1.0) > 0.0
            and (getattr(layer, "solo", False) or not soloed))


def curve_resolves(owner, curve):
    """Whether ``curve``'s RNA path and array index resolve to an animatable target on ``owner``
    (``BKE_animsys_rna_path_resolve`` in ``anim_sys.cc``)."""
    resolve = getattr(owner, "path_resolve", None)
    if not callable(resolve):
        return True   # Minimal host-test stand-in without path_resolve.
    path = getattr(curve, "data_path", None)
    if path is None:
        return True
    if not path:
        return False
    index = int(getattr(curve, "array_index", 0))
    try:
        try:
            raw = resolve(path, False)
        except TypeError:
            raw = resolve(path)
    except (ValueError, KeyError, IndexError, AttributeError):
        return False
    kind = type(raw).__name__
    if kind in ("bpy_prop", "bpy_prop_array"):
        clean = path.rstrip(".")
        holder = getattr(raw, "data", None)
        bl_rna = getattr(holder, "bl_rna", None)
        prop, sub_index = None, None
        if bl_rna is not None:
            from .rna_fields import property_declarations
            decls = property_declarations(bl_rna)
            if not clean.endswith("]"):
                prop = decls.get(clean.rsplit(".", 1)[-1])
            else:
                import re
                m_str = re.search(r'\[(["\'])((?:(?!\1)[^\\]|\\.)*)\1\]$', clean)
                if m_str is not None:
                    key = re.sub(r"\\(.)", r"\1", m_str.group(2))
                    prop = decls.get(key)
                else:
                    m_idx = re.search(r'\[(-?\d+)\]$', clean)
                    if m_idx is not None:
                        base = clean[:m_idx.start()].rstrip(".")
                        prop = decls.get(base.rsplit(".", 1)[-1])
                        sub_index = int(m_idx.group(1))
        if prop is not None:
            prop_type = getattr(prop, "type", None)
            if prop_type is not None and prop_type not in ("BOOLEAN", "INT", "FLOAT", "ENUM"):
                return False
            if not prop.is_animatable:
                return False
            if getattr(prop, "is_array", False):
                check_idx = sub_index if sub_index is not None else index
                return 0 <= check_idx < prop.array_length
            return True
        if kind == "bpy_prop_array":
            length = len(raw)
            return 0 <= index < length and isinstance(raw[0], (bool, int, float))
        try:
            val = resolve(path)
        except (ValueError, KeyError, IndexError, AttributeError):
            return False
        if isinstance(val, (bool, int, float)):
            return True
        raw_rna = getattr(raw, "bl_rna", None) or getattr(raw, "rna_type", None)
        return (isinstance(val, str) and getattr(raw_rna, "type", None) == "ENUM"
                and bool(getattr(raw_rna, "is_animatable", True)))
    if hasattr(owner, "bl_rna"):
        return False   # Real Blender animatable targets always resolve to bpy_prop / bpy_prop_array above.
    if isinstance(raw, (bool, int, float)):
        return True
    if raw is None or isinstance(raw, (str, bytes, dict)) or hasattr(raw, "bl_rna") or kind == "bpy_prop_collection":
        return False
    if hasattr(raw, "__len__") and hasattr(raw, "__getitem__"):
        return 0 <= index < len(raw) and isinstance(raw[index], (bool, int, float))
    return False


def curve_plays(curve, owner=None):
    """Whether an F-Curve is evaluated (native is_fcurve_evaluatable + BKE_animsys_rna_path_resolve): a non-blank
    path, not muted, not empty by Blender's own test (``FCurve.is_empty``: no keys, no sampled points, no modifier
    that generates values), and (when ``owner`` is supplied) resolvable to an animatable target on ``owner``."""
    path = getattr(curve, "data_path", None)
    if path is not None and not path:
        return False
    if getattr(curve, "mute", False):
        return False
    if not getattr(curve, "is_valid", True):
        return False
    group = getattr(curve, "group", None)
    if group is not None and getattr(group, "mute", False):
        return False
    empty = getattr(curve, "is_empty", None)
    if empty is None:   # A stand-in without Blender's test.
        kpts = getattr(curve, "keyframe_points", None)
        if kpts is not None:
            empty = not (len(kpts) or len(getattr(curve, "modifiers", ())) or len(getattr(curve, "sampled_points", ())))
        else:
            empty = False
    if empty:
        return False
    return True if owner is None else curve_resolves(owner, curve)


def every_curve(action, slot):
    """Every F-Curve of ``action`` for ``slot`` on every layer, bottom first: what "the Action animates" means to a
    reader asking whether something is animated at all (the active layer's channelbag is only the one keys go into
    and the editors show)."""
    if action is None or slot is None:
        return []
    return [curve for layer in action.layers for bag in (layer_bag(layer, slot),) if bag is not None
            for curve in bag.fcurves]


def owner_curves(owner):
    """``every_curve`` for ``owner``'s assigned Action and slot."""
    animation = getattr(owner, "animation_data", None)
    return every_curve(getattr(animation, "action", None), getattr(animation, "action_slot", None))


def action_editable(action):
    """Whether edits to ``action`` stay in this file: local and not a library override (upstream's keying rule,
    ``!ID_IS_EDITABLE || ID_IS_OVERRIDE_LIBRARY`` refuses)."""
    return bool(getattr(action, "is_editable", True)) and getattr(action, "override_library", None) is None


SILENT = "the bottom layer does not play"   # layered_refusal's answer when only the bottom layer is wrong.


def layered_refusal(action, slot, owner=None):
    """Why absolute values written into ``action``'s bottom layer for ``slot`` would not play as written, or None when
    they would: the bottom layer plays and no other playing layer has an evaluated F-Curve for the slot. The bottom
    layer is taken whole (its mix mode and influence aside), so with nothing above it playing its values are the
    pose. Any number of layers, one included (a muted single layer plays nothing). No layer: None."""
    layers = list(getattr(action, "layers", ())) if action is not None else []
    if not layers:
        return None
    soloed = solo_set(layers)
    others = [layer.name for layer in layers[1:] if slot is not None and layer_plays(layer, soloed) and any(
        curve_plays(curve, owner)
        for strip in getattr(layer, "strips", ())
        for bag in (strip.channelbag(slot),) if bag is not None
        for curve in bag.fcurves)]
    if layer_plays(layers[0], soloed) and not others:
        return None
    if not layer_plays(layers[0], soloed) and not others:
        return SILENT
    return ", ".join(others[:4])


def absolute_refusal(owner):
    """``layered_refusal`` for ``owner``'s assigned Action and slot (None without an Action)."""
    animation = getattr(owner, "animation_data", None)
    action = getattr(animation, "action", None)
    return layered_refusal(action, getattr(animation, "action_slot", None), owner=owner) if action is not None else None


def absolute_check(action, slot, owner=None):
    """Refuse writing absolute values into ``action`` for ``slot`` (a bake, a held pose, constant rest keys): a
    linked or overridden Action (``ACTION_LINKED``: the keys would be lost on reload), or one whose bottom layer is not
    all that plays (``ACTION_LAYERED``). A writer of several Actions checks them all before its first write."""
    if action is None:
        return
    if not action_editable(action):
        raise AnimationError("ACTION_LINKED", "%s is linked or overridden, so keys written into it would be lost "
                             "on reload; make it local first" % action.name[:64], details={"action": action.name[:64]})
    reason = layered_refusal(action, slot, owner=owner)
    if reason == SILENT:
        raise AnimationError("ACTION_LAYERED", "%s's bottom layer is muted or has no influence, so absolute keys "
                             "written into it would not play; unmute it or raise its influence first"
                             % action.name[:64], details={"action": action.name[:64], "bottom": "silent"})
    if reason is not None:
        raise AnimationError("ACTION_LAYERED", "%s plays from more than its bottom layer (%s), and absolute keys "
                             "would mix with the other layers; merge them first (Merge All)"
                             % (action.name[:64], reason), details={"action": action.name[:64], "bottom": "covered"})
    layers = list(action.layers)
    bag = layer_bag(layers[0], slot) if layers and slot is not None else None
    sampled = [curve.data_path for curve in (bag.fcurves if bag is not None else ())
               if len(getattr(curve, "sampled_points", ())) and not len(curve.keyframe_points)]
    if sampled:   # Keys need a keyframe array: a curve baked to samples (Keys to Samples) has none.
        raise AnimationError("CURVE_SAMPLED", "%s has a curve baked to samples (%s); convert it to keyframes first "
                             "(Graph Editor: Key > Samples to Keys)" % (action.name[:64], sampled[0][:80]),
                             details={"action": action.name[:64]})


def bottom_channelbag(owner, ensure=False, slot=None):
    """The bottom layer's channelbag of ``owner``'s Action slot (or ``slot``, one a writer is about to assign; made,
    with a first layer, when ``ensure``), or None. Whether absolute values written there play as written is
    ``absolute_refusal``'s question."""
    animation = getattr(owner, "animation_data", None)
    action = getattr(animation, "action", None)
    slot = slot if slot is not None else getattr(animation, "action_slot", None)
    if action is None or slot is None:
        return None
    if not len(action.layers):
        if not ensure:
            return None
        action.layers.new("Layer")
    bottom = action.layers[0]
    found = layer_bag(bottom, slot)
    if found is not None or not ensure:
        return found
    strip = bottom.strips[0] if len(bottom.strips) else bottom.strips.new(type="KEYFRAME")
    return strip.channelbag(slot, ensure=True)


def absolute_channelbag(owner, ensure=False, slot=None):
    """The channelbag a writer of absolute values writes: the bottom layer's, after ``absolute_check`` (refused for a
    linked or overridden Action, or while another layer plays for the slot). The one rule for every such writer; AI
    in-betweens read it through motion_layers (doc/angelo/animation_layers.rst, "RNA and Python"). ``slot``: the slot
    a writer is about to assign (its admission checked before anything is written), else the assigned one."""
    animation = getattr(owner, "animation_data", None)
    slot = slot if slot is not None else getattr(animation, "action_slot", None)
    absolute_check(getattr(animation, "action", None), slot, owner=owner)
    return bottom_channelbag(owner, ensure, slot)


def staged_source(context, obj):
    """The live Action that ``obj``'s staged Action stands for (the stage's ``action_sources``), or None: an Action
    the program made itself stands for none."""
    from .anim_stage import find_action
    animation = getattr(obj, "animation_data", None)
    staged = getattr(animation, "action", None)
    uid = context.extras.get("action_sources", {}).get(staged.name) if staged is not None else None
    return find_action(uid) if uid is not None else None


def require_editable_source(context, obj, label):
    """Refuse a typed write into a staged copy of a linked or overridden Action (``ACTION_LINKED``): the copy is
    local, so it would pass every check on it and replace the linked Action at commit, breaking its library link."""
    live = staged_source(context, obj)
    if live is not None and not action_editable(live):
        raise AnimationError("ACTION_LINKED", "%s's Action %s is linked or overridden; make it local first"
                             % (label, live.name[:64]), details={"action": live.name[:64]})


def guard(context, target, family):
    """Refuse an Action the live scene shares with other users, or one an ASSIGN keeps live."""
    if context.extras.get(ASSIGNED, {}).get(target) is not None and family == "object":
        raise AnimationError("ACTION_ASSIGNED", "this program assigns an existing Action, which commit uses unedited; "
                             "edit its keys in a later program")
    others = context.extras.get(SHARED, {}).get(target, {}).get(family, 0)
    if others:
        raise AnimationError("ACTION_SHARED", "the Action is also used by %d other user(s) (objects, NLA strips or a "
                             "fake user); give this object its own copy first with action_set mode SINGLE_USER, or "
                             "edit it for every user with reviewed Python" % others)


def private_animation(context, obj, target, path):
    """(owner, path in owner, its private staged Action) for an edit of ``path``'s channels."""
    owner, inner = owner_and_path(obj, path)
    animation = getattr(owner, "animation_data", None)
    if animation is None or animation.action is None:
        raise AnimationError("KEYS_NOT_FOUND", "the %s has no Action with keys" % ("data" if owner != obj else "object"))
    if len(animation.drivers):
        raise AnimationError("DRIVEN", "animation with drivers needs reviewed Python; driver expressions are not "
                             "evaluated natively")
    if animation.use_tweak_mode:
        raise AnimationError("TWEAK_MODE", "the NLA is in tweak mode; exit it first")
    guard(context, target, "data" if owner != obj else "object")
    action = context.require_private(animation.action)
    return owner, inner, action


def select_curves(bag, path, index):
    """F-Curves of ``path`` (every channel when None) at ``index`` (-1: every array index)."""
    if bag is None:
        return []
    found = [curve for curve in bag.fcurves if (path is None or curve.data_path == path)
             and (index < 0 or curve.array_index == index)]
    if len(found) > MAX_CHANNELS:
        raise AnimationError("TOO_MANY_CHANNELS", "at most %d channels per operation" % MAX_CHANNELS)
    return found


def edit_curves(context, obj, target, params):
    """The selected, keyed F-Curves of a private staged Action, with the key budget checked."""
    owner, inner, _action = private_animation(context, obj, target, params.get("property"))
    curves = select_curves(channelbag(owner), inner, params.get("index", -1))
    if not curves:
        raise AnimationError("CHANNEL_NOT_FOUND", "no animated %s channel%s" % (
            params.get("property") or "object", "" if params.get("index", -1) < 0 else " at index %d" % params["index"]))
    if sum(len(curve.keyframe_points) for curve in curves) > MAX_KEYS:
        raise AnimationError("TOO_MANY_KEYS", "the channels hold more than %d keys" % MAX_KEYS)
    return owner, curves


def in_selection(frame, frames, frame_range):
    if frames:
        return any(abs(frame - wanted) < FRAME_EPSILON for wanted in frames)
    if frame_range is not None:
        return frame_range[0] - FRAME_EPSILON <= frame <= frame_range[1] + FRAME_EPSILON
    return True


def selected_points(curve, frames=(), frame_range=None):
    """Keyframe points of ``curve`` at ``frames`` or inside ``frame_range`` (every key when neither)."""
    return [point for point in curve.keyframe_points if in_selection(point.co.x, frames, frame_range)]


def require_frames(curves, frames, path):
    """Raise when an explicitly named frame has no key on a selected channel."""
    for curve in curves:
        for frame in frames:
            if not any(abs(point.co.x - frame) < FRAME_EPSILON for point in curve.keyframe_points):
                raise AnimationError("KEY_NOT_FOUND", "no %s[%d] key at frame %d" % (
                    (path or curve.data_path)[:128], curve.array_index, frame))


def finish(curves):
    """Sort keys, merge exact duplicates and recalculate automatic handles after an edit."""
    for curve in curves:
        curve.keyframe_points.sort()
        curve.keyframe_points.deduplicate()
        curve.keyframe_points.handles_recalc()
        curve.update()


def remove_empty(owner, curves):
    """Remove channels an edit left without keys (and without modifiers), as Delete Keyframes does."""
    bag = channelbag(owner)
    removed = 0
    for curve in curves:
        if not len(curve.keyframe_points) and not len(curve.modifiers) and bag is not None:
            bag.fcurves.remove(curve)
            removed += 1
    return removed


def _slot_paths(action, slot):
    """Every layer's curve paths of ``slot`` in ``action`` (animation layers, anchors on lower layers included)."""
    paths = set()
    for layer in getattr(action, "layers", ()):
        for strip in layer.strips:
            bag = strip.channelbag(slot)
            paths |= {curve.data_path for curve in (bag.fcurves if bag is not None else ())}
    return paths


def own_animated_paths(owner):
    """The data paths ``owner``'s own animation writes: its drivers, the curves of its assigned Action slot and those
    of each NLA strip's own slot (an Action shared between IDs holds other slots too, never these ID's); ``*`` for a
    strip it cannot read through (a meta strip, a strip with no slot)."""
    animation = getattr(owner, "animation_data", None)
    if animation is None:
        return set()
    paths = {driver.data_path for driver in animation.drivers}
    action, slot = getattr(animation, "action", None), getattr(animation, "action_slot", None)
    if action is not None and slot is not None:
        paths |= _slot_paths(action, slot)
    for track in animation.nla_tracks:
        for strip in track.strips:
            strip_action, strip_slot = getattr(strip, "action", None), getattr(strip, "action_slot", None)
            if strip_action is None or strip_slot is None:
                return paths | {"*"}
            paths |= _slot_paths(strip_action, strip_slot)
    return paths
