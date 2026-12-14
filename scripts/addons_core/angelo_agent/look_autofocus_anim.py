# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Whether a camera's animation can set one of its depth-of-field settings, by a conservative test of text.

Camera autofocus (``look_autofocus``) asks this before any mode writes the toggle, and Bake
(``look_autofocus_bake``) before it keys the focus distance. Predicting what Blender's evaluators play (mute and solo,
NLA on or off, Tweak Mode and what returns when it ends, path spellings the resolver accepts) proved wrong case after
case, so this module does not predict: a setting counts as animated when any curve or driver that can ever reach it
names the property in its path. Every place that holds one counts, whatever its state: drivers, muted or not; the
active action, the action NLA Tweak Mode set aside, and every strip's action on every track, muted, soloed or not,
meta strips included, each on every animation layer (not only the active one); on the camera data and on each object
that uses it (an object's ``data.dof...`` paths). An RNA path can only reach a property through its identifier as
written, a whole token, so a path without that token cannot write it (``use_autofocus_weights`` is another
identifier). Paths are compared as text only: nothing is resolved, so no add-on getter runs. The cost is a refusal or
warning for animation that would not play now (a muted curve, say); the message tells the user what to remove.

Limit: animation of another datablock whose path runs through pointers into this camera (a scene action on
``camera.data.dof.use_autofocus``) is not scanned.
"""

import re

AUTOFOCUS = "use_autofocus"
FOCUS_DISTANCE = "focus_distance"
_TOKENS = {}


# A quoted lookup key as Blender's path parser reads one (rna_path.cc rna_path_token_in_brackets): a double quote
# right after "[", to the next unescaped double quote. Anything else (a stray ' in an index, say) is not a key.
_QUOTED = re.compile(r'\["(?:[^"\\]|\\.)*"')


def _names(path, name):
    """Whether ``path`` holds ``name`` as a whole identifier (not part of a longer one) outside a quoted lookup key
    (``["use_autofocus"]`` names a custom property or a collection item, never the RNA member)."""
    token = _TOKENS.get(name)
    if token is None:
        token = _TOKENS[name] = re.compile(r"(?<![A-Za-z0-9_])%s(?![A-Za-z0-9_])" % re.escape(name))
    return token.search(_QUOTED.sub('[""', path)) is not None


def _slot_curves(action, handle):
    """``action``'s curves for the slot ``handle`` (its curves for this datablock) on EVERY layer and keyframe strip,
    each channelbag once. With Animation Layers an action holds several layers, all of which play (muted or not, as
    every state counts here); ``anim_utils.action_get_channelbag_for_slot`` gives only the active layer's, the one
    editing and keying use, so a lower layer's keys would go unseen."""
    if action is None:
        return []
    slot = next((item for item in action.slots if item.handle == handle), None)
    if slot is None:
        return []
    seen, found = set(), []
    for layer in action.layers:
        for strip in layer.strips:
            bag = strip.channelbag(slot) if getattr(strip, "type", "KEYFRAME") == "KEYFRAME" else None
            if bag is None or bag.as_pointer() in seen:
                continue
            seen.add(bag.as_pointer())
            found.extend(bag.fcurves)
    return found


def _strip_curves(strip):
    found = list(_slot_curves(strip.action, strip.action_slot_handle))
    for inner in strip.strips:   # A meta strip's own strips.
        found.extend(_strip_curves(inner))
    return found


def _places_all(owner):
    """``(place, curve)`` of every curve and driver ``owner``'s animation holds, in any state: ``"driver"``,
    ``"action"`` (the active action's slot), ``"tweak"`` (the action Tweak Mode set aside) or ``"strip"``."""
    animation = owner.animation_data
    if animation is None:
        return []
    found = [("driver", driver) for driver in animation.drivers]
    found.extend(("action", curve) for curve in _slot_curves(animation.action, animation.action_slot_handle))
    if animation.use_tweak_mode:   # The action set aside, the active one again once Tweak Mode ends.
        found.extend(("tweak", curve) for curve in _slot_curves(animation.action_tweak_storage,
                                                                animation.action_slot_handle_tweak_storage))
    for track in animation.nla_tracks:
        for strip in track.strips:
            found.extend(("strip", curve) for curve in _strip_curves(strip))
    return found


def _places(owner):
    """``_places_all`` with each curve once: NLA strips reusing one action and slot reach the same curves again, which
    would count one curve twice (review r41 NIT)."""
    seen, found = set(), []
    for place, curve in _places_all(owner):
        pointer = curve.as_pointer()
        if pointer not in seen:
            seen.add(pointer)
            found.append((place, curve))
    return found


def _owners(camera):
    """The camera data and every object that uses it: their animation can reach its settings."""
    data = camera.data
    yield data
    yield camera
    if data.users > 1:   # Other objects can share the data; only then is the scene's object list read.
        import bpy
        yield from (obj for obj in bpy.data.objects if obj.data == data and obj != camera)


def animation_paths(owner):
    """Every curve and driver path ``owner``'s animation holds, in any state (drivers, the active and set-aside
    actions, every NLA strip's), as a list."""
    return [curve.data_path for _place, curve in _places(owner)]


def count_naming(camera, name):
    """How many curves and drivers that can reach ``camera``'s property ``name`` name it in their paths (the same
    text rule as ``can_set``). Camera Look counts the lens's: a count above the one breathing driver it made means
    the person's own keys or driver are there (``look_system``)."""
    return sum(1 for _found in naming(camera, name))


def naming(camera, name):
    """``(owner, place, curve)`` of every curve and driver that can reach ``camera``'s depth-of-field property
    ``name`` and names it in its path (``_places``), on the camera data or an object using it."""
    for owner in _owners(camera):
        for place, curve in _places(owner):
            if _names(curve.data_path, name):
                yield owner, place, curve


def can_set(camera, name):
    """Whether any animation that can reach ``camera``'s depth-of-field property ``name`` names it in its path."""
    return next(naming(camera, name), None) is not None
