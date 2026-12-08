# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Which keys on a sky World are Sky and Sun's own (doc/angelo/sky_atmosphere.rst, "Keys"): it keeps them apart by
construction, never by guessing, so no Apply, preview or Cancel removes animation a person made.

* The World's node tree is rebuilt on every Apply, so its keys are the sky's: a keyed sky gives the tree an Action of
  its own (``own_tree_action``, tagged ``TREE_TAG``), never letting Blender key it into a slot of the World's Action,
  and a later Apply removes that Action (``drop_tree_action``). A NODETREE slot already in the World's Action (an
  earlier build's, a person's other take) is never touched.
* On the World itself a keyed sky keys ``WORLD_PATHS`` (its shadow's angular size and the wind's drift), each curve in
  the channel group ``GROUP``; a later Apply removes those curves only (``drop_world_keys``), from every layer and
  strip of the World's slot. Before writing, a World Action another ID uses is made this World's own copy.
* What the sky wrote is recorded, still or keyed (``record``: its grouped World curves and the node tree's whole
  animation, every field read through RNA, ``_rna``; versioned, ``FORMAT``); a later Apply first checks it
  (``guard``): any edit to those (a key, its easing, a modifier's setting, a driver, a strip), an Action on the tree
  the sky did not make (a key a person inserts on a node makes one), a person's own key or driver on ``WORLD_PATHS``,
  NLA tweak mode on the World or its tree, or a World Action with several animation layers refuses Apply before
  anything changes, with what to do. A record of another format is never taken as unchanged.
* Removing a sky World whole (Cancel of a first preview, Take Off) checks ``deletable``: any animation on it but the
  sky's own, exactly as recorded, keeps it (Cancel refuses; Take Off keeps it with a fake user).

Codex r8 to r11 of the sky star merge (27860b63ab8 to a935108dbce)."""

import hashlib

# A keyed sky's cloud drift in metre-frames (the wind's integral over frames), keyed as a property of the sky's World
# (never a node of the tree it drives: a driver reading its own tree is a dependency cycle); the deck's Offset.x is
# driven by it over the scene's frame rate, so the drift follows the rate as a still sky's does (sky_keyed._key_wind).
OWNER = "_angelo_sky_owner"         # On a made World: the scene that made it (ID pointer; re-exported by sky_system).
WIND_DRIFT_PROP = "angelo_wind_drift"
WORLD_PATHS = ("sun_angle", '["%s"]' % WIND_DRIFT_PROP)
GROUP = "Angelo Sky"           # The channel group of the sky's own World curves (data, never translated).
TREE_TAG = "angelo_sky_tree"   # On the Action a keyed sky made for the World's node tree.
TREE_ACTION = "Angelo Sky Tree"
RECORD = "angelo_sky_keys"   # On the World: the fingerprint of what the sky keyed (``record``).
TWEAKING = "this World's animation is in NLA tweak mode: leave tweak mode, then apply the sky"
LAYERED = ("this World's Action has animation layers: merge them first (Merge All), then apply the sky, whose keys "
           "would otherwise add to the other layers")
NLA_BLEND = ("this World's animation plays through NLA strips or blends its Action: keys the sky writes as values "
             "would not play as written; push the strips down into one Action or clear them, then apply the sky")
EDITED = ("the sky's own keys on this World were edited by hand (a key, a driver or a strip added): keep them by "
          "copying the World first, or remove those edits, then apply the sky")
PERSON_KEYED = ("this World's %s is keyed or driven by its own animation, not the sky's: remove those keys or that "
                "driver, then apply the sky")
PERSON_TREE = ("this World's nodes are animated by an Action, driver or strip of your own, not the sky's, which applying "
               "the sky would remove: copy the World first, or remove that animation, then apply the sky")
KEEPS = ("this sky's World holds animation you made (a key, a driver, a strip or an Action of your own on it or its "
         "nodes), which taking the sky off would delete: copy the World first, or remove that animation")
FORMAT = "4:"   # The record's format; a record of another (an earlier build's) is never taken as unchanged.
OLD_FORMAT = ("this sky's keys were written by an earlier Angelo build, so they can't be checked: copy the World first, "
              "or take the sky off, then apply the sky")
TOO_MUCH = ("this World's animation is too large to check before the sky changes it: copy the World first, or take "
            "the sky off, then apply the sky")
# Fields that say nothing about how animation plays: selection, display, UI state; a group's list of its own channels
# (each curve is read where it lives); derived flags.
_UI = frozenset({"rna_type", "select", "select_control_point", "select_left_handle", "select_right_handle", "hide",
                 "color", "color_mode", "is_valid", "show_expanded", "active", "is_empty", "is_simple_expression",
                 "is_name_valid", "channels", "show_expanded_graph", "use_pin", "is_solo"})
BUDGET = 20000000   # Values read for one record at most (the sky's own MAX_SAMPLES keys are far under):
# past it the check refuses safely (TOO_MUCH), never guesses.


class _TooMuch(Exception):
    pass


def _slot_curves(action, slot):
    for layer in getattr(action, "layers", ()):
        for strip in layer.strips:
            bag = strip.channelbag(slot)
            for curve in (bag.fcurves if bag is not None else ()):
                yield bag, curve


def _theirs(curve):
    return curve.data_path in WORLD_PATHS and (curve.group is None or curve.group.name != GROUP)


def _put(hasher, *parts):
    hasher.update(repr(parts).encode())


def _bulk(collection, item_type):
    """Each plain field of every item of ``collection`` read in one C call (``foreach_get``): a key collection of
    thousands of keys costs a few calls, not a Python read per key and field. None when an item has a field that is not
    plain (a struct, a collection, a string: read item by item instead)."""
    import array
    fields = [p for p in item_type.properties if p.identifier not in _UI]
    if any(p.type in {'POINTER', 'COLLECTION', 'STRING'} for p in fields):
        return None
    count, out = len(collection), []
    for prop in fields:
        width = max(1, getattr(prop, "array_length", 0) or 1)
        kind = "d" if prop.type == 'FLOAT' else "q"
        values = array.array(kind, bytes(8 * count * width))
        try:
            collection.foreach_get(prop.identifier, values)
        except (TypeError, AttributeError, RuntimeError, ValueError):
            return None
        out.append((prop.identifier, values))
    return out


def _id_token(value, bindings):
    """Stable identity for an ID pointer: bound sky datablocks by role (survives renames, full copies and .blend
    reloads), any other ID by type, ``session_uid`` and library filepath (never by name, so actual retargeting is
    always detected)."""
    if value is None:
        return None
    for role, bound in bindings:
        if bound is not None and value == bound:
            return ("bound", role)
    return ("other", getattr(value, "id_type", type(value).__name__), getattr(value, "session_uid", None),
            getattr(getattr(value, "library", None), "filepath", None))


def _rna(struct, hasher, budget, bindings=(), depth=0):
    """Every field of ``struct`` that changes how its animation plays, read through RNA (a field Blender adds is read
    too) into ``hasher``: values and arrays exactly, its own collections (layers, strips, channel bags, curves, keys,
    sampled points, modifiers, a driver's variables and targets, NLA tracks and strips; plain ones in bulk, ``_bulk``)
    and its own structs (a slot, a curve's driver, a channel group with its mute and lock); an ID by its sky binding or
    identity (``_id_token``, never its name). ``budget`` ([values left]) bounds the work: past it, ``_TooMuch``."""
    import bpy
    for prop in struct.bl_rna.properties:
        name = prop.identifier
        if name in _UI:
            continue
        budget[0] -= 1
        if budget[0] < 0:
            raise _TooMuch()
        value = getattr(struct, name, None)
        if prop.type == 'POINTER':
            if value is None or isinstance(value, bpy.types.ID):
                _put(hasher, name, _id_token(value, bindings))
            elif depth < 8:
                _put(hasher, name, "{")
                _rna(value, hasher, budget, bindings, depth + 1)
                _put(hasher, "}")
        elif prop.type == 'COLLECTION':
            if depth >= 8:
                continue
            _put(hasher, name, "[", len(value))
            bulk = _bulk(value, prop.fixed_type) if len(value) > 1 else None
            if bulk is not None:
                for field, values in bulk:
                    budget[0] -= len(values)
                    if budget[0] < 0:
                        raise _TooMuch()
                    _put(hasher, field)
                    hasher.update(values.tobytes())
            else:
                for item in value:
                    _rna(item, hasher, budget, bindings, depth + 1)
            _put(hasher, "]")
        elif getattr(prop, "array_length", 0):
            _put(hasher, name, tuple(value))
        else:
            _put(hasher, name, sorted(value) if isinstance(value, set) else value)


def _own_curves(world):
    animation = getattr(world, "animation_data", None)
    action, slot = getattr(animation, "action", None), getattr(animation, "action_slot", None)
    return [c for _b, c in _slot_curves(action, slot) if not _theirs(c) and c.data_path in WORLD_PATHS] \
        if action is not None and slot is not None else []


def _fingerprint(world):
    """What the animation the sky owns on ``world`` is now: its grouped World curves, the node tree's whole animation
    data (its Action and slot, playback settings, drivers, NLA tracks) and, when that Action is the sky's, the whole
    Action (every layer with its mute and influence, every strip, slot and channel bag), each read field by field
    (``_rna``). Raises ``_TooMuch`` past ``BUDGET``."""
    import bpy
    budget, hasher = [BUDGET], hashlib.sha1()
    node_tree = getattr(world, "node_tree", None)
    tree = getattr(node_tree, "animation_data", None)
    action = getattr(tree, "action", None)
    owner = world.get(OWNER) if hasattr(world, "get") else None
    tree_action = action if (action is not None and action.get(TREE_TAG)
                             and getattr(action, "library", None) is None) else None
    bindings = (("owner", owner if isinstance(owner, bpy.types.ID) else None),
                ("world", world),
                ("node_tree", node_tree),
                ("tree_action", tree_action))
    for curve in _own_curves(world):
        _put(hasher, "world curve")
        _rna(curve, hasher, budget, bindings)
    _put(hasher, "tree", tree is not None)
    if tree is not None:
        _rna(tree, hasher, budget, bindings)
    if action is not None and action.get(TREE_TAG):
        for part in (action.layers, action.slots):
            _put(hasher, "action", len(part))
            for item in part:
                _rna(item, hasher, budget, bindings)
    return FORMAT + hasher.hexdigest()


def record(world):
    """What the sky just wrote on ``world`` (a still sky too), for the next Apply's ``guard`` and ``deletable``."""
    try:
        world[RECORD] = _fingerprint(world)
    except _TooMuch:
        world[RECORD] = FORMAT + "unchecked"   # Too large to read: never matches, so a later change refuses safely.


def _state(world):
    """``"none"`` (no record), ``"old"`` (an earlier format's), ``"large"`` (past ``BUDGET``), ``"same"`` or
    ``"edited"``: the record against the animation now, read once."""
    written = world.get(RECORD)
    if written is None:
        return "none"
    if not (isinstance(written, str) and written.startswith(FORMAT)):
        return "old"
    try:
        return "same" if written == _fingerprint(world) else "edited"
    except _TooMuch:
        return "large"


def _tree_foreign(world):
    """True when the node tree carries animation the sky did not make: an Action not tagged as the sky's (a key a
    person inserts on a node makes one), or, with no record of the sky's, any driver or NLA track (r11)."""
    tree = getattr(getattr(world, "node_tree", None), "animation_data", None)
    if tree is None:
        return False
    if tree.action is not None and not tree.action.get(TREE_TAG):
        return True
    return world.get(RECORD) is None and bool(len(tree.drivers) or len(tree.nla_tracks))


def _orphans_foreign(world):
    """True when removing ``world`` would drop an Action's last user while it holds anything but the sky's own
    grouped curves in its assigned slot: another slot's take, a curve of the person's, an empty assigned slot beside a
    filled one (r12). One pass over every slot, by slot identifier and channel group: never Python object identity."""
    animation = getattr(world, "animation_data", None)
    action = getattr(animation, "action", None)
    if action is None or action.users - int(action.use_fake_user) > 1:
        return False   # Nothing is orphaned: another user keeps it.
    assigned = getattr(animation.action_slot, "identifier", None)
    for slot in action.slots:
        for _bag, curve in _slot_curves(action, slot):
            if slot.identifier != assigned or _theirs(curve) or curve.data_path not in WORLD_PATHS:
                return True
    return False


def deletable(world):
    """Whether removing ``world`` whole (Cancel of a first preview, Take Off) loses nothing a person made: no driver or
    strip on it, no Action it would orphan holding anything but the sky's own curves, no foreign animation on its node
    tree, and what the sky wrote unchanged since its record (r11, r12)."""
    if world is None:
        return True
    animation = getattr(world, "animation_data", None)
    if animation is not None and (len(animation.drivers) or len(animation.nla_tracks)):
        return False
    if _orphans_foreign(world) or _tree_foreign(world):
        return False
    tree = getattr(getattr(world, "node_tree", None), "animation_data", None)
    nothing = not _own_curves(world) and (tree is None or (tree.action is None and not len(tree.drivers)
                                                           and not len(tree.nla_tracks)))
    return nothing or _state(world) == "same"   # Animated by the sky: only exactly as it wrote it.


def guard(world, error, keyed=False):
    """Raise ``error(message)`` when an Apply would change animation that is not the sky's on ``world``, the World it
    will rebuild (None: a new one): NLA tweak mode on the World or its tree, a World Action with several layers, a
    person's own curve or driver on ``WORLD_PATHS``, or the sky's own animation changed since it was written."""
    if world is None:
        return
    animation = getattr(world, "animation_data", None)
    tree = getattr(getattr(world, "node_tree", None), "animation_data", None)
    if any(getattr(data, "use_tweak_mode", False) for data in (animation, tree)):
        raise error(TWEAKING)
    if animation is not None:
        action, slot = getattr(animation, "action", None), getattr(animation, "action_slot", None)
        if keyed and action is not None and len(getattr(action, "layers", ())) > 1:
            raise error(LAYERED)
        if keyed and (any(len(track.strips) for track in animation.nla_tracks)
                      or animation.action_influence < 1.0 or animation.action_blend_type != 'REPLACE'):
            raise error(NLA_BLEND)   # The sky's absolute keys would blend with the strips under them (r10).
        driven = [d.data_path for d in animation.drivers if d.data_path in WORLD_PATHS]
        keyed = [c.data_path for _b, c in _slot_curves(action, slot) if _theirs(c)] \
            if action is not None and slot is not None else []
        for track in animation.nla_tracks:   # The sky keys no strip: any of these paths there is the person's.
            for strip in track.strips:
                if getattr(strip, "action", None) is not None and getattr(strip, "action_slot", None) is not None:
                    keyed += [c.data_path for _b, c in _slot_curves(strip.action, strip.action_slot)
                              if c.data_path in WORLD_PATHS]
        if driven or keyed:
            raise error(PERSON_KEYED % (driven + keyed)[0].replace('["%s"]' % WIND_DRIFT_PROP, "wind drift"))
    if _tree_foreign(world):
        raise error(PERSON_TREE)
    found = _state(world)   # Read once per Apply.
    if found == "old":
        raise error(OLD_FORMAT)
    if found == "large":
        raise error(TOO_MUCH)
    if found == "edited":
        raise error(EDITED)


def drop_world_keys(world, writing=False):
    """The sky's own World curves (``GROUP``) removed from every layer and strip of the World's assigned slot. An
    Action another ID uses too (a duplicated World) is first made this World's own copy, so no other World changes."""
    world.pop(RECORD, None)   # Checked already (guard); what the next keyed sky writes is recorded anew.
    animation = world.animation_data
    action, slot = getattr(animation, "action", None), getattr(animation, "action_slot", None)
    if action is None:
        return
    own = [c for _b, c in _slot_curves(action, slot) if c.data_path in WORLD_PATHS and not _theirs(c)] \
        if slot is not None else []
    # A shared Action is copied only before a write: curves removed here, or the keys a keyed Apply writes next (a
    # slot Blender adds included); a still sky over a shared Action leaves it shared (r9, r10).
    if (own or writing) and action.users - int(action.use_fake_user) > 1:
        identifier = slot.identifier if slot is not None else None
        action = animation.action = action.copy()
        # The copy keeps the assignment as it was: assigning an Action lets Blender pick a slot (its last used),
        # which would reactivate one the person left unassigned and let the keys write into its curves (r11).
        slot = animation.action_slot = next(s for s in action.slots if s.identifier == identifier) \
            if identifier is not None else None
    if slot is None:
        return
    for bag, curve in [(b, c) for b, c in _slot_curves(action, slot) if c.data_path in WORLD_PATHS and not _theirs(c)]:
        bag.fcurves.remove(curve)


def drop_tree_action(world):
    """The World's node tree lets its animation go; the Action a keyed sky made for it (``TREE_TAG``) is removed once
    nothing else uses it. Any other Action the tree had is only unassigned, never edited."""
    import bpy
    tree = getattr(world, "node_tree", None)
    animation = getattr(tree, "animation_data", None)
    if animation is None:
        return
    action = animation.action
    tree.animation_data_clear()
    if action is not None and action.get(TREE_TAG) and action.users == 0:
        bpy.data.actions.remove(action)


def own_tree_action(world):
    """An Action of the sky's own for the World's node tree, assigned before any key, so Blender never keys the tree
    into a slot of the World's Action."""
    import bpy
    tree = world.node_tree
    animation = tree.animation_data_create()
    if animation.action is None or not animation.action.get(TREE_TAG):
        action = bpy.data.actions.new(TREE_ACTION)
        action[TREE_TAG] = True
        animation.action = action
    return animation.action
